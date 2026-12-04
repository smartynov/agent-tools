# Agent Tools

A collection of skills and plugins for AI coding agents.

## Interactive Screencasts

Turn a web interface into a self-running demo with a choreographed cursor, real interface interactions, and optional narration or music. The [skill](skills/record-interactive-screencasts/SKILL.md) includes a browser recording engine. Open the generated demo in desktop Chrome or Edge and grant tab capture when you want to record it. FFmpeg is optional for compressing the exported recording.

### Codex

```sh
codex plugin marketplace add smartynov/agent-tools
codex plugin add interactive-screencasts@smartynov-agent-tools
```

### Claude Code

Run these commands in a Claude Code session.

```text
/plugin marketplace add smartynov/agent-tools
/plugin install interactive-screencasts@smartynov-agent-tools
```

### Install the skill on its own

Use the skills CLI and select your agent when prompted.

```sh
npx skills add smartynov/agent-tools --skill record-interactive-screencasts
```

### Try it

> Use the Interactive Screencasts skill to make a 40-second demo of this interface. Show the dashboard, open a record, and finish with a preview and a Record video button.

## Codex Dialog Export

Export the current Codex chat, a chat by ID, or every chat in a project to Markdown. The [skill](skills/codex-dialog-export/SKILL.md) reads local SQLite and JSONL history mechanically, preserving user text and final assistant answers without rewriting them through an LLM. Reasoning and tool traces are excluded.

It follows saved fork boundaries and compaction snapshots. Project exports contain one file per chat, a combined `ALL.md`, a linked `INDEX.md`, and a manifest with message hashes and completeness warnings. Shared ancestry repeats in each standalone branch.

### Install on each Codex host

Install it on the machine where the Codex session runs, including each SSH server and remote user account. A local installation is not automatically copied to other hosts.

In a Codex chat on the target host, ask:

> Use $skill-installer to install the skill from https://github.com/smartynov/agent-tools/tree/main/skills/codex-dialog-export

Or use the skills CLI:

```sh
npx skills add smartynov/agent-tools --skill codex-dialog-export --agent codex --global
```

Codex detects newly installed skills automatically; restart Codex if it does not appear. The exporter requires Python 3.10+ with SQLite support and no third-party Python packages. It supports macOS and Linux; copying to the clipboard is available only on macOS, when explicitly requested.

### Use it

```text
$codex-dialog-export export this chat to Markdown
$codex-dialog-export export chat <thread-id>
$codex-dialog-export export every chat in this project
$codex-dialog-export export only my messages
```

Files are saved under `~/Documents/Codex Exports/<timestamp>/` on the execution host, or to a destination you specify. For an SSH chat, this is a directory on the server; transfer the resulting files to your computer separately when needed. The exporter does not upload transcripts.

Project selection includes archived user chats, nested working directories, saved app-project membership, and known fork descendants. Worktrees outside these roots without saved membership or ancestry require separate selection. Missing sources or unknown fork boundaries produce explicit warnings. Attachments are represented by references; their binary content is not copied. This exports persisted Codex history on that host, not cloud-only ChatGPT chats.

### Run the tests

```sh
python3 -m unittest discover -s skills/codex-dialog-export/tests -v
```

## License

[MIT](LICENSE)

