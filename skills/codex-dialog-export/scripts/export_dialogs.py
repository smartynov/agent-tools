#!/usr/bin/env python3
"""Local, read-only Codex history extraction; no network or third-party dependencies."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys


class ExportError(Exception):
    pass


def readonly(path):
    conn = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA query_only=ON')
    conn.execute('BEGIN')  # stable snapshot, WAL-aware; never use immutable on a live DB
    return conn


def newest(home, pattern):
    paths = list(home.glob(pattern))
    return max(paths, key=lambda p: int(re.search(r'_(\d+)\.sqlite$', p.name)[1])) if paths else None


def canonical(item, ordinal, origin):
    kind = item.get('type', '').replace('_', '').lower()
    if kind not in ('usermessage', 'agentmessage'):
        return None
    role = 'user' if kind == 'usermessage' else 'assistant'
    attachments = []
    if role == 'user':
        parts = []
        for part in item.get('content', []):
            if part.get('type', '').lower() in ('text', 'input_text'):
                parts.append(part.get('text', ''))
            else:
                # Keep only an explicit reference, never expand data URLs or file contents.
                ref = part.get('path') or part.get('url') or part.get('type', 'unknown')
                if str(ref).startswith('data:'):
                    ref = 'inline attachment'
                attachments.append(str(ref))
                parts.append('\n[Вложение: ' + str(ref) + ']\n')
        text = ''.join(parts)
    else:
        text = item.get('text')
        if text is None:
            text = ''.join(p.get('text', '') for p in item.get('content', []) if p.get('type', '').lower() == 'text')
    return dict(id=item.get('id'), role=role, text=text, phase=item.get('phase'),
                ordinal=ordinal, origin=origin, attachments=attachments)


def snapshot_id(path, fallback):
    if path is None:
        return fallback
    match = re.search(r'([0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})$', path.stem, re.I)
    return match[1] if match else fallback


class History:
    def __init__(self, home):
        self.home = home.resolve()
        self.threads, self.meta, self.segments, self.heads, self.cache = {}, {}, {}, {}, {}
        self.projects, self.roots = [], []
        state = newest(home, 'state_*.sqlite')
        self.state = readonly(state) if state else None
        hp = newest(home, 'thread_history_*.sqlite')
        self.history = readonly(hp) if hp else None
        self.projections = {}
        if self.history:
            tables = {r[0] for r in self.history.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'thread_history_projection_state' in tables:
                self.projections = {r['thread_id']: r['next_rollout_ordinal'] for r in
                    self.history.execute('SELECT thread_id,next_rollout_ordinal FROM thread_history_projection_state')}
        if self.state:
            self.threads = {r['id']: dict(r) for r in self.state.execute('SELECT * FROM threads')}
            tables = {r[0] for r in self.state.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'projects' in tables:
                self.projects = [dict(r) for r in self.state.execute('SELECT id,name FROM projects')]
            if 'project_roots' in tables:
                self.roots = [dict(r) for r in self.state.execute('SELECT project_id,path FROM project_roots')]
        paths = set()
        for folder in ('sessions', 'archived_sessions'):
            paths.update((home / folder).rglob('*.jsonl'))
        paths.update(Path(t['rollout_path']) for t in self.threads.values() if t.get('rollout_path'))
        for path in sorted(paths):
            if not path.is_file():
                continue
            with path.open(encoding='utf-8') as f:
                try:
                    row = json.loads(f.readline())
                except (ValueError, UnicodeError):
                    continue
            if row.get('type') != 'session_meta':
                continue
            m = row.get('payload', {})
            tid = m.get('id')
            if not tid:
                continue
            sid = snapshot_id(path, tid)
            self.segments[sid] = dict(path=path, meta=m, logical=tid)
            # Preserve original fork metadata across later compaction windows.
            if tid not in self.meta or m.get('forked_from_id'):
                self.meta[tid] = m
            self.threads.setdefault(tid, dict(id=tid, title=tid, cwd=m.get('cwd', ''),
                thread_source=m.get('thread_source', ''), source=m.get('source'),
                archived='archived_sessions' in path.parts, created_at=m.get('timestamp', ''),
                rollout_path=str(path)))
        for tid, t in self.threads.items():
            indexed = Path(t['rollout_path']) if t.get('rollout_path') else None
            sid = snapshot_id(indexed, tid) if indexed else tid
            if sid not in self.segments:
                # Missing logs can still have canonical SQLite UI items under the physical ID.
                self.segments[sid] = dict(path=None, meta={}, logical=tid)
            self.heads[tid] = sid

    def close(self):
        for conn in (self.state, self.history):
            if conn:
                conn.close()

    def parent(self, tid):
        return self.meta.get(tid, {}).get('forked_from_id') or self.threads[tid].get('attached_thread_parent_id')

    def cutoff(self, tid):
        m = self.meta.get(tid, {})
        return m.get('forked_from_ordinal_exclusive')

    def segment_own(self, sid):
        if sid in self.cache:
            return self.cache[sid]
        seg = self.segments[sid]
        path, meta = seg['path'], seg['meta']
        items, warnings, provenance = {}, [], []
        if self.history:
            rows = self.history.execute('SELECT item_json,rollout_ordinal FROM thread_items '
                'WHERE thread_id=? AND item_type IN (?,?) ORDER BY rollout_ordinal,item_id',
                (sid, 'userMessage', 'agentMessage'))
            for r in rows:
                try:
                    item = canonical(json.loads(r['item_json']), r['rollout_ordinal'], sid)
                except ValueError:
                    warnings.append('Invalid SQLite message JSON; message omitted.')
                    continue
                if item:
                    items[item['id']] = item
            if items:
                provenance.append(f'thread_history SQLite UI items ({sid})')
        legacy = []
        if path:
            provenance.append(path.name)
            hb = meta.get('history_base') or {}
            base = hb.get('end_ordinal_exclusive', meta.get('forked_from_ordinal_exclusive', 0)) or 0
            with path.open(encoding='utf-8') as f:
                for i, line in enumerate(f):
                    try:
                        row = json.loads(line)
                    except ValueError:
                        warnings.append(f'Malformed JSONL record {path.name}:{i+1}; omitted.')
                        continue
                    p = row.get('payload', {})
                    ordinal = base + i
                    if row.get('type') == 'event_msg' and p.get('type') == 'item_completed':
                        item = canonical(p.get('item', {}), ordinal, sid)
                        if item:
                            # Already projected records follow the canonical UI database. Only add a fresh log tail.
                            if sid not in self.projections or ordinal >= self.projections[sid]:
                                items.setdefault(item['id'], item)
                    elif row.get('type') == 'response_item' and p.get('type') == 'message':
                        role = p.get('role')
                        if role not in ('user', 'assistant'):
                            continue
                        text = ''.join(c.get('text', '') for c in p.get('content', []))
                        if role == 'user' and re.fullmatch(
                            r'\s*(?:<environment_context>.*?</environment_context>|'
                            r'<permissions instructions>.*?</permissions instructions>|'
                            r'<skill>.*?</skill>|# AGENTS\.md instructions for .*?)\s*', text, re.S):
                            continue
                        legacy.append(dict(id=p.get('id') or f'legacy-{i}', role=role,
                            text=text, phase=p.get('phase'), ordinal=ordinal, origin=sid, attachments=[]))
                    elif row.get('type') == 'event_msg' and any(x in p.get('type', '') for x in ('rolled_back', 'rollback')):
                        warnings.append('Rollback event encountered; only projected SQLite UI items can be treated as authoritative for rollback visibility.')
        else:
            warnings.append(f'JSONL source missing for snapshot {sid}; using persisted SQLite UI history only.')
        if not items and legacy and sid not in self.projections:
            items = {x['id']: x for x in legacy}
            warnings.append('Legacy response_item fallback: injected user context may be indistinguishable; no UI-message completeness guarantee.')
        if not items:
            warnings.append(f'No persisted visible messages found for snapshot {sid}.')
        result = (sorted(items.values(), key=lambda x: (x['ordinal'], x['id'] or '')), warnings, provenance)
        self.cache[sid] = result
        return result

    def segment(self, sid, seen=()):
        if sid in seen:
            return [], ['Cycle in history ancestry; stopped.'], []
        own, warnings, provenance = self.segment_own(sid)
        warnings = list(warnings)
        seg = self.segments[sid]
        meta = seg['meta']
        hb = meta.get('history_base') or {}
        # history_base references a physical snapshot, which can differ from the logical fork parent.
        parent = hb.get('thread_id') or meta.get('forked_from_id')
        cutoff = hb.get('end_ordinal_exclusive', meta.get('forked_from_ordinal_exclusive'))
        if not parent and sid == self.heads.get(seg['logical']):
            parent = self.parent(seg['logical'])
        inherited = []
        if parent:
            if parent not in self.segments and self.history and self.history.execute(
                    'SELECT 1 FROM thread_items WHERE thread_id=? LIMIT 1', (parent,)).fetchone():
                self.segments[parent] = dict(path=None, meta={}, logical=parent)
            if not isinstance(cutoff, int):
                warnings.append(f'Parent {parent} linked but fork boundary unavailable; inherited history NOT reconstructed.')
            elif parent not in self.segments:
                warnings.append(f'Parent snapshot {parent} unavailable; inherited history incomplete.')
            else:
                inherited, pw, pp = self.segment(parent, seen + (sid,))
                inherited = [m for m in inherited if m['ordinal'] < cutoff]
                warnings.extend(f'Ancestor {parent}: {w}' for w in pw)
                provenance = pp + provenance
        merged = {}
        for m in inherited + own:
            merged[(m['id'], m['role'])] = m
        return list(merged.values()), list(dict.fromkeys(warnings)), list(dict.fromkeys(provenance))

    def transcript(self, tid):
        return self.segment(self.heads[tid])

    def select_project(self, spec):
        matches = [p for p in self.projects if spec in (p['id'], p['name'])]
        if len(matches) > 1:
            raise ExportError('Ambiguous project name; use its ID or absolute path.')
        roots = []
        pids = set()
        if matches:
            pids.add(matches[0]['id'])
            roots = [Path(r['path']).resolve() for r in self.roots if r['project_id'] in pids]
        else:
            root = Path(spec).expanduser().resolve()
            roots = [root]
            pids.update(r['project_id'] for r in self.roots if Path(r['path']).resolve() == root)
        def below(cwd):
            if not cwd:
                return False
            p = Path(cwd).resolve()
            return any(p == r or r in p.parents for r in roots)
        eligible = {k for k, t in self.threads.items() if t.get('thread_source') not in
                    ('subagent', 'guardian_review') and not isinstance(t.get('source'), dict)}
        ids = {k for k in eligible if below(self.threads[k].get('cwd')) or
               self.threads[k].get('project_id') in pids}
        while True:
            children = {k for k in eligible if self.parent(k) in ids}
            if children <= ids:
                break
            ids |= children
        return sorted(ids, key=lambda k: (str(self.threads[k].get('created_at', '')), k))


def filtered(items, args):
    return [m for m in items if m['role'] == 'user' or (not args.users_only and
        (m['phase'] in (None, 'final', 'final_answer') or
         (args.include_commentary and m['phase'] == 'commentary')))]


def safe_name(tid):
    return re.sub(r'[^a-zA-Z0-9_-]', '_', tid) + '.md'


def render(history, tid, items, warnings, sources):
    t = history.threads[tid]
    title = str(t.get('title') or tid).replace('\n', ' ')
    out = [f'# {title}\n\n', f'Thread ID: `{tid}`\n\n',
           f'Рабочая папка: `{t.get("cwd", "")}`\n\n',
           f'Источники: {", ".join(sources) or "нет"}\n\n']
    if history.parent(tid):
        out.append(f'Родитель: `{history.parent(tid)}`; граница (exclusive ordinal): `{history.cutoff(tid)}`.\n\n')
    for w in warnings:
        out.append(f'> Предупреждение: {w}\n\n')
    for i, m in enumerate(items, 1):
        label = 'Пользователь' if m['role'] == 'user' else 'Ассистент'
        if m.get('phase') == 'commentary':
            label += ' (промежуточное сообщение)'
        out.append(f'---\n\n## {i}. {label}\n\n')
        out.append(m['text'])  # Do not trim, summarize, escape, or otherwise rewrite message text.
        out.append('\n\n')
    return ''.join(out)


def private_write(path, text):
    # Exclusive creation also refuses existing symlinks and prevents accidental overwrite.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8', newline='') as f:
        f.write(text)


def run(args):
    h = History(args.codex_home.expanduser())
    try:
        if args.command == 'list':
            ids = h.select_project(args.project) if args.project else [k for k, t in h.threads.items()
                if t.get('thread_source') not in ('subagent', 'guardian_review') and not isinstance(t.get('source'), dict)]
            data = [{k: h.threads[i].get(k) for k in ('id', 'title', 'cwd', 'thread_source', 'archived')} for i in ids]
            print(json.dumps(data, ensure_ascii=False, indent=2))
            return 0
        if args.current:
            tid = os.environ.get('CODEX_THREAD_ID') or os.environ.get('CODEX_SESSION_ID')
            if not tid:
                raise ExportError('Current thread ID unavailable; list threads and select --thread explicitly.')
            ids = [tid]
        elif args.thread:
            ids = [args.thread]
        else:
            ids = h.select_project(args.project)
        if not ids or any(tid not in h.threads for tid in ids):
            raise ExportError('No matching persisted threads found.')
        is_project = bool(args.project)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
        output = args.output.expanduser() if args.output else Path.home() / 'Documents' / 'Codex Exports' / stamp
        output = output.absolute()
        file_mode = not is_project and output.suffix.lower() == '.md'
        directory = output.parent if file_mode else output
        resolved = directory.resolve()
        if resolved == h.home or h.home in resolved.parents:
            raise ExportError('Refusing to write inside Codex source storage.')
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Check all destinations; exclusive writes below enforce the no-overwrite rule.
        destinations = [output if file_mode else directory / safe_name(tid) for tid in ids]
        manifest_path = output.with_suffix('.manifest.json') if file_mode else directory / 'manifest.json'
        extra = [manifest_path]
        if is_project:
            extra += [directory / 'ALL.md', directory / 'INDEX.md']
        if any(p.exists() or p.is_symlink() for p in destinations + extra):
            raise ExportError('Output file already exists; choose a new output directory/file.')
        manifest = dict(exported_at_utc=stamp, project=args.project, threads=[], warnings=[])
        rendered = []
        for tid, dest in zip(ids, destinations):
            raw, warnings, sources = h.transcript(tid)
            unknown = sorted({str(m['phase']) for m in raw if m['role'] == 'assistant' and
                              m['phase'] not in (None, 'final', 'final_answer', 'commentary')})
            if unknown:
                warnings.append('Unknown assistant phases omitted: ' + ', '.join(unknown))
            items = filtered(raw, args)
            if any(m['attachments'] for m in items):
                warnings.append('Attachment references exported as markers; binary files not copied.')
            text = render(h, tid, items, warnings, sources)
            private_write(dest, text)
            rendered.append(text)
            manifest['threads'].append(dict(id=tid, title=h.threads[tid].get('title'), file=dest.name,
                parent=h.parent(tid), fork_ordinal_exclusive=h.cutoff(tid), sources=sources,
                counts=dict(Counter(m['role'] for m in items)), warnings=warnings,
                messages=[dict(id=m['id'], role=m['role'], phase=m['phase'], origin=m['origin'],
                    ordinal=m['ordinal'], sha256=hashlib.sha256(m['text'].encode()).hexdigest()) for m in items]))
        copy_text = rendered[0]
        if is_project:
            copy_text = '# Экспорт диалогов проекта\n\nОбщая история повторяется в самостоятельных ветках.\n\n' + '\n\n'.join(rendered)
            private_write(directory / 'ALL.md', copy_text)
            index = ['# Диалоги проекта\n\n', 'Ссылки на родителей отражают сохранённые связи; неизвестные связи не угадываются.\n\n']
            for t in manifest['threads']:
                title = str(t['title'] or t['id']).replace('\n', ' ').replace('[', '\\[').replace(']', '\\]')
                parent = t['parent']
                link = f' → родитель [{parent}]({safe_name(parent)})' if parent in ids else f' → родитель `{parent}` (вне выгрузки)' if parent else ''
                index.append(f'- [{title}]({t["file"]}){link}; сообщений: {sum(t["counts"].values())}\n')
            private_write(directory / 'INDEX.md', ''.join(index))
            manifest['warnings'].append('Worktrees outside project roots without app project membership or known fork ancestry are not selected.')
        private_write(manifest_path, json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
        if args.clipboard:
            if sys.platform != 'darwin':
                raise ExportError(f'Files saved in {directory}; clipboard is supported only on macOS.')
            subprocess.run(['/usr/bin/pbcopy'], input=copy_text.encode('utf-8'), check=True)
        print(json.dumps(dict(output=str(output), threads=len(ids),
            counts=dict(sum((Counter(t['counts']) for t in manifest['threads']), Counter())),
            warnings=manifest['warnings'] + [f'{t["id"]}: {w}' for t in manifest['threads'] for w in t['warnings']]), ensure_ascii=False, indent=2))
        return 0
    finally:
        h.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--codex-home', type=Path, default=Path(os.environ.get('CODEX_HOME', Path.home()/'.codex')))
    sub = parser.add_subparsers(dest='command', required=True)
    listing = sub.add_parser('list')
    listing.add_argument('--project')
    export = sub.add_parser('export')
    scope = export.add_mutually_exclusive_group(required=True)
    scope.add_argument('--current', action='store_true')
    scope.add_argument('--thread')
    scope.add_argument('--project')
    export.add_argument('--output', type=Path)
    export.add_argument('--include-commentary', action='store_true')
    export.add_argument('--users-only', action='store_true')
    export.add_argument('--clipboard', action='store_true')
    try:
        return run(parser.parse_args())
    except (ExportError, OSError, sqlite3.Error, ValueError, subprocess.SubprocessError) as e:
        print(f'Export error: {e}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
