import importlib.util, json, os, pathlib, sqlite3, tempfile, unittest
from types import SimpleNamespace
from unittest.mock import patch
S=pathlib.Path(__file__).resolve().parents[1]/'scripts'/'export_dialogs.py'
spec=importlib.util.spec_from_file_location('exporter',S);e=importlib.util.module_from_spec(spec);spec.loader.exec_module(e)

class ExportTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.root=pathlib.Path(self.temp.name);self.home=self.root/'home';self.home.mkdir();(self.home/'sessions').mkdir()
  self.db=sqlite3.connect(self.home/'state_5.sqlite')
  self.db.executescript('CREATE TABLE threads(id TEXT PRIMARY KEY,title TEXT,cwd TEXT,rollout_path TEXT,thread_source TEXT,source TEXT,archived INT,attached_thread_parent_id TEXT,project_id TEXT);CREATE TABLE projects(id TEXT,name TEXT);CREATE TABLE project_roots(project_id TEXT,path TEXT);')
  self.hd=sqlite3.connect(self.home/'thread_history_1.sqlite')
  self.hd.execute('CREATE TABLE thread_items(thread_id TEXT,item_id TEXT,item_type TEXT,item_json TEXT,rollout_ordinal INT)')
 def tearDown(self):self.db.close();self.hd.close();self.temp.cleanup()
 def thread(self,id,cwd='/project',parent=None,cut=None,source='user',archived=0,log=True):
  path=self.home/'sessions'/f'{id}.jsonl';meta=dict(id=id,cwd=cwd,thread_source=source)
  if parent:meta['forked_from_id']=parent
  if cut is not None:meta['forked_from_ordinal_exclusive']=cut
  if log:path.write_text(json.dumps(dict(type='session_meta',payload=meta))+'\n')
  self.db.execute('INSERT INTO threads VALUES(?,?,?,?,?,?,?,?,?)',(id,id,cwd,str(path),source,'desktop',archived,parent,None));self.db.commit();return path
 def item(self,tid,id,text,ordinal,role='user',phase=None):
  typ='userMessage' if role=='user' else 'agentMessage';item=dict(id=id,type=typ,phase=phase)
  if role=='user':item['content']=[dict(type='text',text=text)]
  else:item['text']=text
  self.hd.execute('INSERT INTO thread_items VALUES(?,?,?,?,?)',(tid,id,typ,json.dumps(item),ordinal));self.hd.commit();return item
 def test_verbatim_whitespace_repeated_messages_and_filtering(self):
  self.thread('a');text='  Привет\n\n```py\nx = 1\n```\n  \n'
  self.item('a','u1',text,1);self.item('a','u2',text,2)
  self.item('a','c','STATUS',3,'assistant','commentary');self.item('a','f','ANSWER\n',4,'assistant','final_answer')
  self.hd.execute('INSERT INTO thread_items VALUES(?,?,?,?,?)',('a','r','reasoning',json.dumps(dict(type='reasoning',text='SECRET')),5));self.hd.commit()
  h=e.History(self.home)
  try:
   raw,ws,ps=h.transcript('a');items=e.filtered(raw,SimpleNamespace(users_only=False,include_commentary=False))
   self.assertEqual([m['text'] for m in items],[text,text,'ANSWER\n'])
   rendered=e.render(h,'a',items,ws,ps);self.assertEqual(rendered.count(text),2);self.assertNotIn('SECRET',rendered);self.assertNotIn('STATUS',rendered)
   self.assertEqual(len(e.filtered(raw,SimpleNamespace(users_only=True,include_commentary=True))),2)
  finally:h.close()
 def test_nested_fork_exact_exclusive_boundary(self):
  self.thread('root');self.item('root','r1','early',1);self.item('root','r10','after fork',10)
  self.thread('child',parent='root',cut=10);self.item('child','c1','child',11)
  self.thread('grandchild',parent='child',cut=12);self.item('grandchild','g1','grandchild',13)
  h=e.History(self.home)
  try:self.assertEqual([m['text'] for m in h.transcript('grandchild')[0]],['early','child','grandchild'])
  finally:h.close()
 def test_missing_cutoff_warns_without_future_parent_leak(self):
  self.thread('root');self.item('root','r1','unrelated parent future',99)
  self.thread('child',parent='root',log=False);self.item('child','c1','own',100)
  h=e.History(self.home)
  try:
   items,w,_=h.transcript('child');self.assertEqual([m['text'] for m in items],['own']);self.assertTrue(any('NOT reconstructed' in x for x in w))
  finally:h.close()
 def test_jsonl_only_native_ui_and_pascal_agent_content(self):
  p=self.thread('a');u=dict(type='UserMessage',id='u',content=[dict(type='text',text='USER\n')]);a=dict(type='AgentMessage',id='a',content=[dict(type='Text',text='FINAL\n')],phase='final_answer')
  with p.open('a') as f:
   for item in (u,a):f.write(json.dumps(dict(type='event_msg',payload=dict(type='item_completed',item=item)))+'\n')
   f.write('{partial')
  h=e.History(self.home)
  try:
   msgs,ws,_=h.transcript('a');self.assertEqual([m['text'] for m in msgs],['USER\n','FINAL\n']);self.assertTrue(any('Malformed' in x for x in ws))
  finally:h.close()
 def test_sqlite_and_jsonl_duplicates_and_fresh_tail(self):
  p=self.thread('a');u=self.item('a','u','canonical',1)
  with p.open('a') as f:
   for item in (u,dict(type='AgentMessage',id='new',phase='final_answer',content=[dict(type='Text',text='fresh')])):
    f.write(json.dumps(dict(type='event_msg',payload=dict(type='item_completed',item=item)))+'\n')
  h=e.History(self.home)
  try:self.assertEqual([m['text'] for m in h.transcript('a')[0]],['canonical','fresh'])
  finally:h.close()
 def test_project_archives_nested_forks_membership_and_internal_exclusion(self):
  self.thread('root');self.thread('archive',archived=1);self.thread('nested',cwd='/project/sub');self.thread('other',cwd='/project-other');self.thread('internal',source='guardian_review');self.thread('sub',source='subagent');self.thread('fork',cwd='/external-worktree',parent='root',cut=10);self.thread('member',cwd='/other-root')
  self.db.execute('INSERT INTO projects VALUES(?,?)',('pid','My Project'));self.db.execute('INSERT INTO project_roots VALUES(?,?)',('pid','/project'));self.db.execute('UPDATE threads SET project_id=? WHERE id=?',('pid','member'));self.db.commit()
  h=e.History(self.home)
  try:self.assertEqual(set(h.select_project('My Project')),{'root','archive','nested','fork','member'})
  finally:h.close()
 def test_exclusive_write_and_symlink_refusal(self):
  p=self.root/'out';p.write_text('KEEP')
  with self.assertRaises(FileExistsError):e.private_write(p,'new')
  link=self.root/'link';link.symlink_to(p)
  with self.assertRaises(FileExistsError):e.private_write(link,'new')
  self.assertEqual(p.read_text(),'KEEP')
 def test_readonly_database(self):
  h=e.History(self.home)
  try:
   with self.assertRaises(sqlite3.OperationalError):h.state.execute('DELETE FROM threads')
  finally:h.close()
 def test_current_missing_id_fails_instead_of_guessing(self):
  self.thread('a')
  with patch.dict(os.environ,{},clear=True):
   with self.assertRaises(e.ExportError):e.run(SimpleNamespace(codex_home=self.home,command='export',current=True,thread=None,project=None))
 def test_legacy_fallback_no_reasoning_or_developer(self):
  p=self.thread('a')
  with p.open('a') as f:
   for role,text in [('developer','PROMPT'),('user','<environment_context>x</environment_context>'),('user','keep <skill>literal</skill>\n'),('assistant','answer')]:
    f.write(json.dumps(dict(type='response_item',payload=dict(type='message',role=role,content=[dict(type='text',text=text)])))+'\n')
   f.write(json.dumps(dict(type='response_item',payload=dict(type='reasoning',summary='SECRET')))+'\n')
  h=e.History(self.home)
  try:
   items,w,_=h.transcript('a');self.assertEqual([m['text'] for m in items],['keep <skill>literal</skill>\n','answer']);self.assertTrue(any('Legacy' in x for x in w))
  finally:h.close()

 def test_compaction_snapshot_truncates_old_tail_and_preserves_order(self):
  root='00000000-0000-0000-0000-000000000001';snap='00000000-0000-0000-0000-000000000002'
  self.thread(root);self.item(root,'early','early',1);self.item(root,'obsolete','old interrupted tail',10)
  path=self.home/'sessions'/f'rollout-{root}_{snap}.jsonl'
  meta=dict(id=root,history_base=dict(thread_id=root,end_ordinal_exclusive=10))
  path.write_text(json.dumps(dict(type='session_meta',payload=meta))+'\n')
  self.db.execute('UPDATE threads SET rollout_path=? WHERE id=?',(str(path),root));self.db.commit()
  self.item(snap,'new','new after compact',11)
  h=e.History(self.home)
  try:self.assertEqual([m['text'] for m in h.transcript(root)[0]],['early','new after compact'])
  finally:h.close()
 def test_fork_uses_physical_history_base_instead_of_parent_current_head(self):
  root='00000000-0000-0000-0000-000000000001';snap='00000000-0000-0000-0000-000000000002'
  self.thread(root);self.item(root,'early','early',1)
  path=self.home/'sessions'/f'rollout-{root}_{snap}.jsonl'
  path.write_text(json.dumps(dict(type='session_meta',payload=dict(id=root,history_base=dict(thread_id=root,end_ordinal_exclusive=10))))+'\n')
  self.db.execute('UPDATE threads SET rollout_path=? WHERE id=?',(str(path),root));self.db.commit();self.item(snap,'middle','middle',11);self.item(snap,'future','future',20)
  child=self.thread('child',parent=root,cut=20)
  child.write_text(json.dumps(dict(type='session_meta',payload=dict(id='child',forked_from_id=root,forked_from_ordinal_exclusive=20,history_base=dict(thread_id=snap,end_ordinal_exclusive=20))))+'\n')
  self.item('child','own','own',21)
  h=e.History(self.home)
  try:self.assertEqual([m['text'] for m in h.transcript('child')[0]],['early','middle','own'])
  finally:h.close()
 def test_projection_does_not_resurrect_removed_items(self):
  path=self.thread('root');self.item('root','keep','keep',1)
  self.hd.execute('CREATE TABLE thread_history_projection_state(thread_id TEXT,next_rollout_ordinal INT)');self.hd.execute('INSERT INTO thread_history_projection_state VALUES(?,?)',('root',3));self.hd.commit()
  with path.open('a') as f:
   for id in ('keep','removed','fresh'):
    f.write(json.dumps(dict(type='event_msg',payload=dict(type='item_completed',item=dict(type='UserMessage',id=id,content=[dict(type='text',text=id)]))))+'\n')
  h=e.History(self.home)
  try:self.assertEqual([m['text'] for m in h.transcript('root')[0]],['keep','fresh'])
  finally:h.close()

if __name__=='__main__':unittest.main(verbosity=2)
