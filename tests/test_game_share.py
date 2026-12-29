import unittest, importlib.machinery, importlib.util, argparse, copy, tempfile, sys, io, json, shutil, subprocess, time
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch
REAL_SLEEP=time.sleep
ROOT=Path(__file__).resolve().parent.parent
loader=importlib.machinery.SourceFileLoader('game_share',str(ROOT/'game-share'))
spec=importlib.util.spec_from_loader(loader.name,loader); g=importlib.util.module_from_spec(spec); loader.exec_module(g)
# Never touch an installed game-share: on a Pi where it is already set up,
# running this suite as root must not overwrite /var/lib/game-share or read
# /etc/game-share. Every test sees private, empty paths instead.
_ISOLATED=tempfile.TemporaryDirectory(prefix='game-share-test-')
g.DIR=Path(_ISOLATED.name)/'state'; g.DB=g.DIR/'rules.json'
g.crawler_nets,REAL_CRAWLER_NETS=(lambda s:{}),g.crawler_nets
g.CONFIG=Path(_ISOLATED.name)/'config.json'; g.PRESET_FILE=Path(_ISOLATED.name)/'game-presets.json'
# main() insists on root, but everything it would touch is redirected above.
g.os.geteuid=lambda: 0
def live_for(s,ts,guard_only=False):
 # Realistic nft -j shape: both families, base-chain metadata, verdict exprs.
 enabled=sum(len(g.keys(r)) for r in s['rules'] if r['enabled'])
 reserved=len({tuple(x) for x in s['reserved']})
 rev=g.fingerprint(s,ts)
 live=[{'metainfo':{'version':'1.1.3','release_name':'test','json_schema_version':1}},
       {'table':{'family':'ip','name':g.TABLE}},
       {'metainfo':{'version':'1.1.3','release_name':'test','json_schema_version':1}},
       {'table':{'family':'ip6','name':g.TABLE}}]
 chains={('ip',rev):{},('ip','prerouting'):{'type':'nat','hook':'prerouting','prio':-101,'policy':'accept'},
  ('ip','postrouting'):{'type':'nat','hook':'postrouting','prio':99,'policy':'accept'},
  ('ip','gate'):{},('ip','forward'):{'type':'filter','hook':'forward','prio':-5,'policy':'accept'},
  ('ip','input'):{'type':'filter','hook':'input','prio':-5,'policy':'accept'},
  ('ip6',rev):{},('ip6','prerouting'):{'type':'nat','hook':'prerouting','prio':-101,'policy':'accept'},
  ('ip6','postrouting'):{'type':'nat','hook':'postrouting','prio':99,'policy':'accept'},
  ('ip6','output'):{'type':'filter','hook':'output','prio':-5,'policy':'accept'},
  ('ip6','forward'):{'type':'filter','hook':'forward','prio':-5,'policy':'accept'},
  ('ip6','input'):{'type':'filter','hook':'input','prio':-5,'policy':'accept'}}
 for (fam,name),meta in chains.items():
  live.append({'chain':{'family':fam,'table':g.TABLE,'name':name,**meta}})
 def rules(fam,chain,verdict,n):
  return [{'rule':{'family':fam,'table':g.TABLE,'chain':chain,
                   'expr':[{'counter':{'packets':0,'bytes':0}},{verdict:None}]}} for _ in range(n)]
 for (fam,chain),verdicts in g.expected_rule_verdicts(s,ts,guard_only=guard_only).items():
  for v in verdicts:
   if v=='jump':
    live.append({'rule':{'family':fam,'table':g.TABLE,'chain':chain,'expr':[{'jump':{'target':'gate'}}]}})
   else:
    live+=rules(fam,chain,v,1)
 return live
class Tests(unittest.TestCase):
 def setUp(self): self.s={'next_id':1,'rules':[],'reserved':[]}; self.ts='100.100.10.20'
 def add(self,proto='both',off=False,target='192.168.1.100',port=25565):
  g.mutate(self.s,argparse.Namespace(cmd='add',proto=proto,port=port,target=target,target_port=12345,name='test',off=off))
 def op(self,cmd,*ids): g.mutate(self.s,argparse.Namespace(cmd=cmd,ids=list(ids)))
 def test_both(self):
  self.add(); r=g.render(self.s,self.ts); self.assertIn('tcp dport 25565 counter dnat to 192.168.1.100:12345',r); self.assertIn('udp dport 25565 counter dnat',r); self.assertIn('ct reply proto-src 12345 return',r)
 def test_off_on(self):
  self.add(); self.op('off','1'); r=g.render(self.s,self.ts); self.assertNotIn('counter dnat to',r); self.assertIn('counter drop',r); self.op('on','1'); self.assertIn('counter dnat to',g.render(self.s,self.ts))
 def test_delete_stable_id(self):
  self.add(); self.op('del','1'); self.assertIn('counter drop',g.render(self.s,self.ts)); self.add(); self.assertEqual(self.s['rules'][0]['id'],2)
 def test_conflict(self):
  self.add(); self.add('tcp',True); self.assertRaises(ValueError,self.op,'on','2')
 def test_invalid_target(self): self.assertRaises(ValueError,self.add,target='8.8.8.8')
 def test_missing_id(self): self.assertRaises(ValueError,self.op,'off','99')
 def test_revision(self):
  self.add(); live=live_for(self.s,self.ts); self.assertTrue(g.matches(live,self.s,self.ts)); self.op('off','1'); self.assertFalse(g.matches(live,self.s,self.ts))
 def test_batch(self):
  self.add(); b=g.batch(self.s,self.ts,live_for(self.s,self.ts))
  self.assertTrue(b.startswith('delete table ip game_share_managed\ndelete table ip6 game_share_managed\n'))
  self.assertNotIn('flush ruleset',b); self.assertIn('table ip6 game_share_managed',b)
 def test_save_load(self):
  self.add();
  with tempfile.TemporaryDirectory() as d, patch.object(g,'DIR',Path(d)),patch.object(g,'DB',Path(d)/'rules.json'):
   g.save(self.s); self.assertEqual(g.load(),self.s)
 def test_apply_failure(self):
  self.add();
  with patch.object(g,'run',side_effect=['',RuntimeError('test')]),patch.object(g,'save') as save:
   with self.assertRaisesRegex(RuntimeError,'OLD kernel rules'): g.commit(self.s,self.ts,None,check=False)
   save.assert_called_once()
 def test_check_failure_no_save(self):
  self.add();
  with patch.object(g,'run',side_effect=RuntimeError('test')),patch.object(g,'save') as save:
   with self.assertRaises(RuntimeError): g.commit(self.s,self.ts,None,check=False)
   save.assert_not_called()
 def test_profiles(self):
  self.add(); self.add('tcp',True); self.s['rules'][0]['profile']='A'; self.s['rules'][1]['profile']='B'
  self.assertEqual(len(list(g.conflicts(self.s))),1)
  g.switch(self.s,'B'); self.assertEqual([r['enabled'] for r in self.s['rules']],[False,True])
 def test_profile_selector(self):
  self.add(); self.s['rules'][0]['profile']='ARK'
  g.mutate(self.s,argparse.Namespace(cmd='off',ids=[],profile='ARK')); self.assertFalse(self.s['rules'][0]['enabled'])
 def test_protocol_independence(self):
  self.add('tcp'); self.add('udp'); self.assertEqual(list(g.conflicts(self.s)),[])
 def test_conflict_detail(self):
  self.add(); self.add('tcp',True)
  with self.assertRaisesRegex(ValueError,r'#1.*#2.*tcp/25565'): self.op('on','2')
 def test_legacy_profile(self):
  self.add(); del self.s['rules'][0]['profile']; g.validate(self.s)
 def test_default_alias(self):
  self.assertEqual(g.resolve_target(None,{'default_target':'games','hosts':{'games':'192.168.1.50'}}),'192.168.1.50')
 def test_dns(self):
  with patch.object(g.socket,'getaddrinfo',return_value=[(2,1,6,'',('192.168.1.51',0))]): self.assertEqual(g.resolve_target('games.local',{}),'192.168.1.51')
 def test_ambiguous_dns(self):
  with patch.object(g.socket,'getaddrinfo',return_value=[(2,1,6,'',('192.168.1.51',0)),(2,1,6,'',('192.168.1.52',0))]): self.assertRaises(ValueError,g.resolve_target,'games.local',{})
 def test_preset_off(self):
  result=g.register_profile(self.s,'V','valheim','192.168.1.50',{}); self.assertEqual(len(result['rules']),2); self.assertFalse(any(r['enabled'] for r in result['rules'])); self.assertEqual(self.s['rules'],[])
 def test_import_atomic(self):
  c={'default_target':'192.168.1.50','profiles':{'A':{'preset':'palworld'},'B':{'preset':'bad'}}}; self.assertRaises(ValueError,g.import_profiles,self.s,c); self.assertEqual(self.s['rules'],[])
 def test_retarget(self):
  self.add(off=True); self.s['rules'][0]['profile']='A'; r=g.retarget(self.s,'A','192.168.1.51',{}); self.assertEqual(r['rules'][0]['target'],'192.168.1.51'); self.assertEqual(r['rules'][0]['id'],1)
 def test_retarget_active(self):
  self.add(); self.s['rules'][0]['profile']='A'; self.assertRaises(ValueError,g.retarget,self.s,'A','192.168.1.51',{})
class V5Tests(unittest.TestCase):
 setUp=Tests.setUp
 add=Tests.add
 def test_duration(self):
  self.assertEqual(g.duration('3h'),10800)
  with self.assertRaises(argparse.ArgumentTypeError): g.duration('1s')
 def test_expire(self):
  self.add(); self.s['rules'][0]['expires']=100
  g.expire_rules(self.s,99); self.assertTrue(self.s['rules'][0]['enabled'])
  g.expire_rules(self.s,100); self.assertFalse(self.s['rules'][0]['enabled'])
 def test_sync_idempotent(self):
  c={'default_target':'192.168.1.100','profiles':{'MC':{'preset':'minecraft-java'}}}
  a=g.sync_profiles(self.s,c); b=g.sync_profiles(a,c); self.assertEqual(a,b)
 def test_sync_active_change_rejected(self):
  c={'default_target':'192.168.1.100','profiles':{'MC':{'preset':'minecraft-java'}}}
  a=g.sync_profiles(self.s,c); a['rules'][0]['enabled']=True; c['default_target']='192.168.1.101'
  with self.assertRaises(ValueError): g.sync_profiles(a,c)
 def test_refresh(self):
  c={'default_target':'games','hosts':{'games':'192.168.1.100'}}
  a=g.register_profile(self.s,'MC','minecraft-java',None,c); c['hosts']['games']='192.168.1.101'
  self.assertEqual(g.refresh_targets(a,c)['rules'][0]['target'],'192.168.1.101')
 def test_listener(self):
  self.add(); responses=['LISTEN 0 128 0.0.0.0:25565 0.0.0.0:*','','{"nftables": []}']
  with patch.object(g,'run',side_effect=responses): self.assertTrue(any('Local listener' in x for x in g.external_warnings(self.s,self.ts)))

class CatalogTests(unittest.TestCase):
 def test_count(self): self.assertEqual(len(g.catalog({})),54)
 def test_duplicate(self):
  with self.assertRaises(ValueError): g.validate_entries('test',[{'proto':'both','port':1234},{'proto':'tcp','port':1234}])
 def test_bad_protocol(self):
  with self.assertRaises(ValueError): g.validate_entries('test',[{'proto':'icmp','port':1234}])
 def test_override(self): self.assertEqual(g.catalog({'presets':{'valheim':[{'proto':'udp','port':1234}]}})['valheim'],[('udp',1234,'Game')])
 def test_candidate_on(self):
  with self.assertRaisesRegex(ValueError,'Candidate preset'): g.register_profile({'next_id':1,'rules':[],'reserved':[]},'MC','minecraft-java','192.168.1.10',{},True)
 def test_external_file(self):
  with tempfile.TemporaryDirectory() as d:
   path=Path(d)/'catalog.json'; path.write_text('{"schema":1,"games":{}}')
   with self.assertRaisesRegex(ValueError,'Empty preset catalog'): g.catalog({'preset_file':str(path)})

class ReviewTests(unittest.TestCase):
 def test_duplicate_json(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'x.json'; p.write_text('{"games": {}, "games": {}}')
   with self.assertRaisesRegex(ValueError,'duplicate JSON key'): g.read_json(p)
 def test_control_character(self):
  with self.assertRaises(ValueError): g.validate_entries('x',[{'proto':'tcp','port':1234,'name':'bad\x1b'}])
 def test_typo_field(self):
  with self.assertRaises(ValueError): g.validate_entries('x',[{'proto':'tcp','port':1234,'target_port':4321}])
 def test_bad_config_profile(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'x.json'; p.write_text('{"profiles":{"x":{"presett":"valheim"}}}')
   with self.assertRaisesRegex(ValueError,'Invalid profile definition'): g.read_config(p)
 def test_off_clears_expiry(self):
  s={'next_id':1,'rules':[],'reserved':[]}; g.mutate(s,argparse.Namespace(cmd='add',proto='tcp',port=7777,target='192.168.1.10',target_port=None,name='test',off=False)); s['rules'][0]['expires']=12345
  g.mutate(s,argparse.Namespace(cmd='off',ids=['1'])); self.assertNotIn('expires',s['rules'][0])
 def test_gateway_route_rejected(self):
  s={'rules':[{'enabled':True,'target':'192.168.2.10'}]}
  with patch.object(g.Path,'read_text',return_value='1'), patch.object(g,'run',return_value='[{"dev":"eth0","gateway":"192.168.1.1"}]'):
   with self.assertRaisesRegex(RuntimeError,'directly reachable'): g.check_routes(s)
 def test_schema_bool(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'x.json'; p.write_text('{"schema":true,"games":{}}')
   with self.assertRaises(ValueError): g.preset_metadata({'preset_file':str(p)})

class FixTests(unittest.TestCase):
 def setUp(self): self.s={'next_id':1,'rules':[],'reserved':[]}; self.ts='100.100.10.20'
 def add(self,off=False,port=25565):
  g.mutate(self.s,argparse.Namespace(cmd='add',proto='tcp',port=port,target='192.168.1.100',target_port=None,name='t',off=off))
 def test_oneshot_schedule_systemd(self):
  self.add(); self.s['rules'][0]['expires']=int(time.time())+3600
  calls=[]
  def fake_capture(args): calls.append(args); return 0,''
  with patch.object(g,'init_system',return_value='systemd'), patch.object(g,'capture',side_effect=fake_capture):
   self.assertTrue(g.schedule_expiry(self.s))
  self.assertTrue(any(c[0]=='systemd-run' and any(x.startswith('--on-calendar=@') for x in c) for c in calls))
  # no timed rules: cancels and installs nothing
  calls.clear(); self.s['rules'][0].pop('expires')
  with patch.object(g,'init_system',return_value='systemd'), patch.object(g,'capture',side_effect=fake_capture):
   self.assertTrue(g.schedule_expiry(self.s))
  self.assertFalse(any(c[0]=='systemd-run' for c in calls))
 def test_rearming_without_systemd_leaves_no_sleep_behind(self):
  # Real processes: every renewal of an allow re-arms the timer.
  def group(pid):
   out=subprocess.run(['ps','-A','-o','pgid=,stat=,args='],capture_output=True,text=True).stdout
   return [l for l in out.splitlines() if l.split()[0]==str(pid) and not l.split()[1].startswith('Z')]
  def until(check):
   for _ in range(100):
    if check(): return True
    time.sleep(.05)
   return False
  with tempfile.TemporaryDirectory() as d,patch.object(g,'DIR',Path(d)),patch.object(g,'init_system',return_value='openrc'):
   log=Path(d)/'log'; exe=Path(d)/'exe'; exe.write_text(f'#!/bin/sh\necho start >> {log}\nsleep 1\necho end >> {log}\n'); exe.chmod(0o755)
   read=lambda: log.read_text() if log.exists() else ''
   with patch.object(g,'executable_path',return_value=str(exe)):
    try:
     with patch.object(g,'next_wakeup',return_value=int(time.time())+600):
      self.assertTrue(g.schedule_expiry(self.s)); old=int(g.oneshot_pidfile().read_text())
      self.assertTrue(until(lambda: len(group(old))==2),group(old))
      self.assertTrue(g.schedule_expiry(self.s))
      self.assertTrue(until(lambda: not group(old)),group(old)); self.assertEqual(read(),'')
     with patch.object(g,'next_wakeup',return_value=int(time.time())):
      self.assertTrue(g.schedule_expiry(self.s))
     # Cancelling while expire runs, as expire itself does, lets it finish.
     self.assertTrue(until(lambda: 'start' in read())); g.cancel_oneshot()
     self.assertTrue(until(lambda: 'end' in read()))
    finally: g.cancel_oneshot()
 def test_oneshot_schedule_openrc_sleep(self):
  self.add(); self.s['rules'][0]['expires']=int(time.time())+3600
  with tempfile.TemporaryDirectory() as d, \
       patch.object(g,'DIR',Path(d)), patch.object(g,'init_system',return_value='openrc'), \
       patch.object(g.subprocess,'Popen') as popen:
   popen.return_value.pid=4242
   self.assertTrue(g.schedule_expiry(self.s))
   self.assertEqual((Path(d)/'expire-oneshot.pid').read_text().strip(),'4242')
   cmd=popen.call_args[0][0][2]
   self.assertIn('game-share-expire-oneshot',cmd); self.assertIn('expire',cmd)
 def test_boot_hook_enabled_openrc(self):
  with patch.object(g,'init_system',return_value='openrc'), \
       patch.object(g,'capture',return_value=(0,'game-share-expire | default')):
   self.assertTrue(g.boot_hook_enabled())
  with patch.object(g,'init_system',return_value='openrc'), \
       patch.object(g,'capture',return_value=(0,'game-share-expire | shutdown')):
   self.assertFalse(g.boot_hook_enabled())
 def test_apply_expiry_boot_deletes_unfired(self):
  self.add(); self.s['rules'][0]['expires']=1
  g.apply_expiry(self.s,100,boot=True)
  self.assertEqual(self.s['rules'],[]); self.assertEqual(self.s['last_expire'],100)
  self.add(); self.s['rules'][0]['expires']=1
  g.apply_expiry(self.s,100,boot=False)
  self.assertEqual(len(self.s['rules']),1); self.assertFalse(self.s['rules'][0]['enabled'])
 def test_alias_chain_cycle_and_ip_precedence(self):
  c={'hosts':{'a':'b','b':'192.168.1.50'}}
  self.assertEqual(g.resolve_target('a',c),'192.168.1.50')
  with self.assertRaisesRegex(ValueError,'cycle'):
   g.resolve_target('a',{'hosts':{'a':'b','b':'a'}})
  # an IP literal is never redirected by a same-named alias
  self.assertEqual(g.resolve_target('192.168.1.9',{'hosts':{'192.168.1.9':'192.168.1.50'}}),'192.168.1.9')
 def test_config_strictness(self):
  with tempfile.TemporaryDirectory() as d:
   missing=Path(d)/'nope.json'
   self.assertEqual(g.read_config(missing),{})
   with self.assertRaisesRegex(ValueError,'not found'): g.read_config(missing,required=True)
   for payload in ('{"hosts":{"a":123}}',
                   '{"presets":{"x":[{"proto":"icmp","port":1}]}}',
                   '{"profiles":{"x":{"presett":"valheim"}}}'):
    p=Path(d)/'c.json'; p.write_text(payload)
    with self.assertRaises(ValueError): g.read_config(p)
   # 6.1-accepted configs stay accepted: relative preset_file resolves
   # against the config directory, IP-literal alias keys and non-ASCII
   # custom preset names are tolerated.
   p=Path(d)/'c.json'
   p.write_text('{"preset_file":"cat.json","hosts":{"192.168.1.9":"192.168.1.50"},'
                '"presets":{"日本語 ゲーム":[{"proto":"tcp","port":1}]}}')
   cfg=g.read_config(p)
   self.assertEqual(cfg['preset_file'],str(Path(d).resolve()/'cat.json'))
   self.assertIn('日本語 ゲーム',cfg['presets'])
   p.write_text('{}')
   with patch.object(g.os,'access',return_value=False):
    with redirect_stderr(io.StringIO()):
     self.assertEqual(g.read_config(p,allow_unreadable=True),{})
    with self.assertRaisesRegex(ValueError,'sudo'): g.read_config(p)
 def test_validate_malformed_db(self):
  self.add()
  bad=copy.deepcopy(self.s); del bad['rules'][0]['target']
  with self.assertRaises(ValueError): g.validate(bad)
  bad=copy.deepcopy(self.s); bad['rules'][0]['target_spec']=123
  with self.assertRaises(ValueError): g.validate(bad)
  legacy=copy.deepcopy(self.s); legacy['reserved']=legacy['reserved']*2
  legacy['rules'][0]['name']='x'*500  # 6.1-creatable state must still load/stop
  g.validate(legacy)
  bad=copy.deepcopy(self.s); bad['last_ts']='192.168.1.1'
  with self.assertRaises(ValueError): g.validate(bad)
 def test_bad_port_is_value_error(self):
  with self.assertRaises(ValueError): g.validate_entries('x',[{'proto':'tcp','port':70000}])
 def test_catalog_strictness(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'cat.json'
   for payload in ('{"schema":1,"games":{"x":{"title":"X","status":"bogus","ports":[{"proto":"tcp","port":1}]}}}',
                   '{"schema":1,"games":{"x":{"title":"X","status":"candidate","ports":[{"proto":"tcp","port":70000}]}}}',
                   '{"schema":2,"games":{}}'):
    p.write_text(payload)
    with self.assertRaises(ValueError): g.preset_metadata({'preset_file':str(p)})
   # Forward compatibility: unknown fields / http sources are tolerated.
   p.write_text('{"schema":1,"future":1,"games":{"x":{"title":"X","status":"candidate",'
                '"source":"http://e.example/","extra":1,"ports":[{"proto":"tcp","port":1}]}}}')
   self.assertIn('x',g.preset_metadata({'preset_file':str(p)}))
 def test_explicit_preset_file_no_fallback(self):
  with tempfile.TemporaryDirectory() as d:
   missing=Path(d)/'game-presets.json'
   with patch.object(g,'PRESET_FILE',missing):
    with self.assertRaises(ValueError): g.preset_metadata({'preset_file':str(missing)})
    self.assertEqual(len(g.preset_metadata({})),54)  # bundle fallback only when unset
 def test_matches_strict_counts(self):
  self.add(); live=live_for(self.s,self.ts)
  flushed=[x for x in live if x.get('rule',{}).get('chain')!='prerouting']
  self.assertFalse(g.matches(flushed,self.s,self.ts))
  extra=live+[{'rule':{'family':'ip','table':g.TABLE,'chain':'input'}}]
  self.assertFalse(g.matches(extra,self.s,self.ts))
  foreign=[{'table':{'family':'ip','name':g.TABLE}},{'chain':{'family':'ip','table':g.TABLE,'name':'mine'}}]
  self.assertFalse(g.is_ours(foreign)); self.assertFalse(g.matches(foreign,self.s,self.ts))
 def test_commit_refuses_foreign_table(self):
  self.add()
  foreign=[{'chain':{'family':'ip','table':g.TABLE,'name':'mine'}}]
  with patch.object(g,'save') as save, patch.object(g,'run') as run:
   with self.assertRaisesRegex(RuntimeError,'refusing to replace'): g.commit(self.s,self.ts,foreign,check=False)
   save.assert_not_called(); run.assert_not_called()
  self.s['rules'][0]['enabled']=False
  with patch.object(g,'save') as save, patch.object(g,'run') as run:
   with self.assertRaisesRegex(RuntimeError,'refusing to replace'): g.commit(self.s,self.ts,foreign,check=False)
   save.assert_called_once(); run.assert_not_called()  # OFF state recorded, table untouched
 def test_switch_preserves_selected_ttl(self):
  self.add(port=1111); self.add(off=True,port=2222)
  self.s['rules'][0]['profile']='A'; self.s['rules'][1]['profile']='B'
  self.s['rules'][0]['expires']=9999999999; self.s['rules'][1]['expires']=8888888888
  g.switch(self.s,'B')
  self.assertEqual(self.s['rules'][1]['expires'],8888888888)
  self.assertNotIn('expires',self.s['rules'][0])
 def test_sync_metadata_and_expiry_preserved(self):
  c={'default_target':'games','hosts':{'games':'192.168.1.100'},'profiles':{'MC':{'preset':'minecraft-java'}}}
  a=g.sync_profiles(self.s,c); a['rules'][0]['enabled']=True
  c2={'default_target':'other','hosts':{'other':'192.168.1.100'},'profiles':{'MC':{'preset':'minecraft-java'}}}
  b=g.sync_profiles(a,c2)
  self.assertEqual(b['rules'][0]['target_spec'],'other'); self.assertTrue(b['rules'][0]['enabled'])
  a['rules'][0]['enabled']=False; a['rules'][0]['expires']=7777777777
  self.assertNotIn('expires',g.sync_profiles(a,c2)['rules'][0])  # OFF rules carry no TTL
 def test_parse_ids(self):
  self.assertIsNone(g.parse_ids(['all']))
  self.assertEqual(g.parse_ids(['1','2','2']),{1,2})
  with self.assertRaisesRegex(ValueError,'IDs must be'): g.parse_ids(['all','1'])
  with self.assertRaisesRegex(ValueError,'IDs must be'): g.parse_ids(['x'])
 def test_display_expired_and_orphan(self):
  self.add(); self.s['rules'][0]['expires']=1; self.s['reserved'].append(['tcp',22])
  out=io.StringIO()
  with redirect_stdout(out): g.display(self.s,True)
  self.assertIn('EXPIRED',out.getvalue()); self.assertIn('tcp/22',out.getvalue())
 def test_doctor_timed_timer_inactive(self):
  self.add(); self.s['rules'][0]['expires']=int(time.time())+3600
  with tempfile.TemporaryDirectory() as d, \
       patch.object(g,'DIR',Path(d)), patch.object(g,'DB',Path(d)/'rules.json'), \
       patch.object(g,'run',side_effect=[self.ts,'status','nftables v1','net.ipv4.ip_forward = 1']), \
       patch.object(g,'oneshot_present',return_value=False), patch.object(g,'boot_hook_enabled',return_value=True), patch.object(g,'schedule_expiry',return_value=False), \
       patch.object(g,'ts_ip',return_value=self.ts), \
       patch.object(g,'inspect',return_value=live_for(self.s,self.ts)), \
       patch.object(g,'external_warnings',return_value=[]), \
       patch.object(g,'check_routes',return_value=None):
   out=io.StringIO()
   with redirect_stdout(out): rc=g.doctor(self.s,Path(d)/'config.json',False)
  self.assertEqual(rc,1); self.assertIn('one-shot MISSING',out.getvalue())

class IsolationTests(unittest.TestCase):
 def test_suite_never_uses_installed_paths(self):
  for path in (g.DIR,g.DB,g.CONFIG,g.PRESET_FILE):
   self.assertTrue(str(path).startswith(_ISOLATED.name),path)

class MainTests(unittest.TestCase):
 def run_main(self,argv,state,inspect_value=None,extra_patches=(),config_text=None):
  with tempfile.TemporaryDirectory() as d:
   d=Path(d); db=d/'rules.json'; db.write_text(json.dumps(state))
   if config_text is not None: (d/'config.json').write_text(config_text)
   captured={}
   def fake_commit(s,ts,live,persist=True,check=True,**kw): captured['s']=copy.deepcopy(s); captured['kw']=kw
   patches=[patch.object(g,'DIR',d),patch.object(g,'DB',db),
            patch.object(g,'CONFIG',d/'config.json'),
            patch.object(g,'ts_ip',return_value='100.100.10.20'),
            patch.object(g,'inspect',return_value=inspect_value),
            patch.object(g,'commit',side_effect=fake_commit),
            patch.object(g,'external_warnings',return_value=[]),
            patch.object(g,'schedule_expiry',return_value=True),
            patch.object(sys,'argv',['game-share']+argv)]
   for p in patches+list(extra_patches): p.start()
   err=io.StringIO()
   try:
    with redirect_stdout(io.StringIO()), redirect_stderr(err):
     result=g.main()
   finally:
    captured['stderr']=err.getvalue()
    for p in patches+list(extra_patches): p.stop()
   saved=json.loads(db.read_text()) if db.exists() else None
   return result,captured,saved,d
 def state(self,enabled=True,expires=None):
  s={'next_id':2,'rules':[{'id':1,'name':'t','proto':'tcp','port':25565,'target':'192.168.1.100',
     'target_port':25565,'enabled':enabled,'profile':'MC'}],'reserved':[['tcp',25565]]}
  if expires: s['rules'][0]['expires']=expires
  return s
 def test_expire_installs_guard_when_table_missing(self):
  s=self.state(expires=1)
  result,captured,saved,_=self.run_main(['expire'],s,inspect_value=None)
  self.assertIn('s',captured)  # guard commit happened despite live=None
  self.assertFalse(captured['s']['rules'][0]['enabled'])
  self.assertFalse(saved['rules'][0]['enabled'])
 def test_expire_no_reopen_when_not_due(self):
  s=self.state(expires=int(time.time())+3600)
  result,captured,saved,_=self.run_main(['expire'],s,inspect_value=None)
  # After a reboot, rules that are still valid are restored once the
  # expiry check has run.
  self.assertFalse(captured['kw'].get('guard_only'))
  self.assertTrue(saved['rules'][0]['enabled'])
 def test_on_preserves_ttl_and_no_ttl_clears(self):
  exp=int(time.time())+3600; s=self.state(expires=exp)
  result,captured,_,_=self.run_main(['on','1'],s,inspect_value=live_for(s,'100.100.10.20'),
      extra_patches=[])
  self.assertEqual(captured['s']['rules'][0]['expires'],exp)
  result,captured,_,_=self.run_main(['on','1','--no-ttl'],s,inspect_value=live_for(s,'100.100.10.20'),
      extra_patches=[])
  self.assertNotIn('expires',captured['s']['rules'][0])
 def test_on_ttl_schedule_failure_warns(self):
  s=self.state(enabled=False)
  result,captured,_,_=self.run_main(['on','1','--ttl','1h'],s,inspect_value=live_for(s,'100.100.10.20'),
      extra_patches=[patch.object(g,'schedule_expiry',return_value=False)])
  self.assertEqual(result,1); self.assertIn('one-shot',captured['stderr'])
 def test_unreserve(self):
  s={'next_id':1,'rules':[],'reserved':[['tcp',22]]}
  result,captured,_,_=self.run_main(['unreserve','tcp','22','--yes'],s,
      inspect_value=live_for(s,'100.100.10.20'))
  self.assertEqual(captured['s']['reserved'],[])
 def test_explicit_missing_config_rejected(self):
  with patch.object(sys,'argv',['game-share','--config','/nonexistent-xyz/config.json','validate-config']):
   with self.assertRaisesRegex(ValueError,'not found'): g.main()
 def test_confirm_before_lock(self):
  s=self.state()
  with tempfile.TemporaryDirectory() as d:
   d=Path(d); db=d/'rules.json'; db.write_text(json.dumps(s)); state_dir=d/'state'
   with patch.object(g,'DIR',state_dir), patch.object(g,'DB',db), \
        patch.object(sys,'argv',['game-share','del','1']), \
        patch.object(sys.stdin,'isatty',return_value=False):
    out=io.StringIO()
    with redirect_stdout(out): g.main()
   self.assertIn('Cancelled',out.getvalue())
   self.assertFalse(state_dir.exists())  # no lock/state dir created while prompting


class SelfReviewTests(unittest.TestCase):
 def setUp(self): self.s={'next_id':1,'rules':[],'reserved':[]}; self.ts='100.100.10.20'
 def add(self,off=False,port=25565,profile=''):
  g.mutate(self.s,argparse.Namespace(cmd='add',proto='tcp',port=port,target='192.168.1.100',target_port=None,name='t',off=off,profile=profile))
 def test_fingerprint_metadata_only(self):
  self.add(); a=g.fingerprint(self.s,self.ts)
  self.s['rules'][0].update(name='renamed',expires=123,target_spec='games',preset='x')
  self.s['last_ts']=self.ts; self.s['next_id']=99
  self.assertEqual(g.fingerprint(self.s,self.ts),a)
  self.s['rules'][0]['enabled']=False
  self.assertNotEqual(g.fingerprint(self.s,self.ts),a)
 def test_matches_same_count_tamper(self):
  self.add(); live=live_for(self.s,self.ts); self.assertTrue(g.matches(live,self.s,self.ts))
  tampered=copy.deepcopy(live)
  for x in tampered:
   if 'rule' in x: x['rule']['expr']=[{'accept':None}]
  self.assertFalse(g.matches(tampered,self.s,self.ts))
  tampered=copy.deepcopy(live)
  for x in tampered:
   if x.get('chain',{}).get('name')=='input' and x['chain']['family']=='ip':
    x['chain']['prio']=999
  self.assertFalse(g.matches(tampered,self.s,self.ts))
  foreign=[{'table':{'family':'ip','name':g.TABLE}},
           {'chain':{'family':'ip','table':g.TABLE,'name':'rev_'+'0'*24}},
           {'chain':{'family':'ip','table':g.TABLE,'name':'mine'}}]
  self.assertFalse(g.is_ours(foreign))
 def test_render_ipv6_guard_and_ts_validation(self):
  self.add(); r=g.render(self.s,self.ts)
  self.assertIn('table ip6 game_share_managed',r)
  self.assertIn('iifname != "lo" tcp dport 25565 counter drop',r.split('table ip6')[1])
  guard=g.render(self.s,self.ts,guard_only=True)
  self.assertNotIn('dnat to',guard); self.assertIn('counter drop',guard)
  with self.assertRaises(ValueError): g.render(self.s,'100.100.10.20 } evil {')
 def test_read_json_special_and_deep(self):
  with self.assertRaises(ValueError): g.read_json('/dev/null')
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'deep.json'; p.write_text('['*200000+']'*200000)
   with self.assertRaises(ValueError): g.read_json(p)
 def test_external_warnings_ipv6_device_and_malformed(self):
  self.add()
  ss='LISTEN 0 128 [fd7a:115c:a1e0::1]:25565 [::]:*\nLISTEN 0 128 0.0.0.0%tailscale0:25565 0.0.0.0:*\n'
  with patch.object(g,'run',side_effect=[ss,'', '{"nftables":["oops",{"rule":{"family":"inet","table":"x","chain":"c","expr":[123]}}]}']):
   w=g.external_warnings(self.s,self.ts)
  self.assertEqual(sum(x.startswith('Local listener') for x in w),2)
 def test_check_routes_multipath_and_malformed(self):
  self.add()
  route='[{"dst":"192.168.1.100","prefsrc":"192.168.1.2","nexthops":[{"dev":"eth0"},{"dev":"eth1"}]}]'
  with patch.object(g.Path,'read_text',return_value='1'), patch.object(g,'run',return_value=route):
   g.check_routes(self.s)
  with patch.object(g.Path,'read_text',return_value='1'), patch.object(g,'run',return_value='[{"dev":"eth0"}]'):
   with self.assertRaisesRegex(RuntimeError,'no source'): g.check_routes(self.s)
  with patch.object(g.Path,'read_text',return_value='1'), patch.object(g,'run',return_value='["oops"]'):
   with self.assertRaisesRegex(RuntimeError,'unexpected route'): g.check_routes(self.s)
 def test_config_static_checks(self):
  entries=g.catalog({})
  with self.assertRaisesRegex(ValueError,'cycle'):
   g.config_static_checks({'hosts':{'a':'b','b':'a'},'default_target':'a'},entries)
  with self.assertRaisesRegex(ValueError,'RFC1918'):
   g.config_static_checks({'default_target':'8.8.8.8'},entries)
  g.config_static_checks({'default_target':'8.8.8.8','allow_global_targets':True},entries)
  g.config_static_checks({'default_target':'100.64.0.1','allow_global_targets':True},entries)
  w=g.config_static_checks({'default_target':'192.168.1.10',
    'hosts':{'192.168.1.9':'192.168.1.50'},
    'presets':{'valheim':[{'proto':'tcp','port':22}]}},entries)
  self.assertTrue(any('shadowed by the IP literal' in x for x in w))
  self.assertTrue(any('shadows the catalog' in x for x in w))
 def test_allow_global_targets(self):
  self.assertEqual(g.target_ip('192.168.1.10'),'192.168.1.10')
  with self.assertRaisesRegex(ValueError,'allow_global_targets'): g.target_ip('8.8.8.8')
  self.assertEqual(g.target_ip('8.8.8.8',True),'8.8.8.8')
  self.assertEqual(g.target_ip('100.64.0.1',True),'100.64.0.1')
  # CGNAT does not need allow_global_targets, but needs mode both/public
  self.assertEqual(g.target_ip('100.64.0.1'),'100.64.0.1')
  self.assertEqual(g.target_ip('100.64.0.1',False,'public'),'100.64.0.1')
  with self.assertRaisesRegex(ValueError,'mode both or public'): g.target_ip('100.64.0.1',True,'tailscale')
  self.assertEqual(g.resolve_target('100.64.0.1',{'mode':'public'}),'100.64.0.1')
  with self.assertRaisesRegex(ValueError,'mode both or public'): g.resolve_target('100.64.0.1',{'mode':'tailscale'})
  with self.assertRaisesRegex(ValueError,'RFC1918'): g.target_ip('127.0.0.1',True)
  self.assertEqual(g.resolve_target('8.8.8.8',{'allow_global_targets':True}),'8.8.8.8')
  with self.assertRaisesRegex(ValueError,'RFC1918'): g.resolve_target('8.8.8.8',{})
  s={'next_id':2,'allow_global_targets':True,'reserved':[['tcp',25565]],'rules':[{'id':1,'name':'t','proto':'tcp','port':25565,'target':'8.8.8.8','target_port':25565,'enabled':True,'profile':'MC'}]}
  g.validate(s)
  s['allow_global_targets']=False
  with self.assertRaisesRegex(ValueError,'RFC1918'): g.validate(s)
  with tempfile.TemporaryDirectory() as d:
   cfg=Path(d)/'c.json'; cfg.write_text('{"allow_global_targets":"yes"}')
   with self.assertRaisesRegex(ValueError,'allow_global_targets'): g.read_config(cfg)
   cfg.write_text('{"allow_global_targets":true,"hosts":{"ext":"8.8.8.8"},"default_target":"ext"}')
   self.assertTrue(g.read_config(cfg)['allow_global_targets'])
 def test_check_routes_global_via_gateway(self):
  s={'next_id':2,'allow_global_targets':True,'reserved':[['tcp',25565]],'rules':[{'id':1,'name':'t','proto':'tcp','port':25565,'target':'8.8.8.8','target_port':25565,'enabled':True,'profile':'MC'}]}
  route='[{"dst":"8.8.8.8","gateway":"192.168.1.1","dev":"eth0","prefsrc":"192.168.1.2"}]'
  with patch.object(g.Path,'read_text',return_value='1'), patch.object(g,'run',return_value=route):
   g.check_routes(s)
   s['allow_global_targets']=False
   with self.assertRaisesRegex(RuntimeError,'directly reachable'): g.check_routes(s)
 def test_check_routes_cgnat_via_tailscale(self):
  # No allow_global_targets needed; mode both/public + tailscale0 route only
  s={'next_id':2,'mode':'public','reserved':[['tcp',25565]],'rules':[{'id':1,'name':'t','proto':'tcp','port':25565,'target':'100.100.10.30','target_port':25565,'enabled':True,'profile':'MC'}]}
  route='[{"dst":"100.100.10.30","dev":"tailscale0","prefsrc":"100.100.10.20"}]'
  with patch.object(g.Path,'read_text',return_value='1'), patch.object(g,'run',return_value=route):
   g.check_routes(s)
   s['mode']='tailscale'
   with self.assertRaisesRegex(RuntimeError,'mode both or public'): g.check_routes(s)
   s['mode']='both'
  eth='[{"dst":"100.100.10.30","dev":"eth0","prefsrc":"192.168.1.2"}]'
  with patch.object(g.Path,'read_text',return_value='1'), patch.object(g,'run',return_value=eth):
   with self.assertRaisesRegex(RuntimeError,'must route via tailscale0'): g.check_routes(s)
 def doctor_run(self,state,live,warnings):
  with tempfile.TemporaryDirectory() as d, \
       patch.object(g,'run',side_effect=[self.ts,'status','nftables v1','net.ipv4.ip_forward = 1']), \
       patch.object(g,'oneshot_present',return_value=False), patch.object(g,'boot_hook_enabled',return_value=False), \
       patch.object(g,'ts_ip',return_value=self.ts), \
       patch.object(g,'inspect',return_value=live), \
       patch.object(g,'external_warnings',return_value=warnings), \
       patch.object(g,'check_routes',return_value=None), \
       patch.object(g,'save',return_value=None):
   out=io.StringIO()
   with redirect_stdout(out): rc=g.doctor(state,Path(d)/'config.json',False)
  return rc,out.getvalue()
 def test_doctor_fresh_install_ok(self):
  rc,out=self.doctor_run({'next_id':1,'rules':[],'reserved':[]},None,[])
  self.assertEqual(rc,0); self.assertIn('initial state',out)
 def test_doctor_external_nat_note_vs_listener_problem(self):
  self.add(); live=live_for(self.s,self.ts)
  rc,_=self.doctor_run(copy.deepcopy(self.s),live,['External NAT rule (manual overlap check): ip x/y'])
  self.assertEqual(rc,0)
  rc,_=self.doctor_run(copy.deepcopy(self.s),live,['Local listener overlaps tcp/25565: 0.0.0.0:25565'])
  self.assertEqual(rc,1)
 def test_systemd_unit_state_directory(self):
  unit=(ROOT/'services/systemd/game-share-expire.service').read_text()
  self.assertIn('StateDirectory=game-share',unit)
  self.assertIn('TimeoutStartSec=',unit)

class SelfReviewMainTests(MainTests):
 def test_on_expired_requires_explicit_ttl_choice(self):
  s=self.state(expires=1)
  with self.assertRaisesRegex(RuntimeError,'already elapsed'):
   self.run_main(['on','1'],s,inspect_value=live_for(s,'100.100.10.20'),
       extra_patches=[])
  result,captured,_,_=self.run_main(['on','1','--no-ttl'],s,inspect_value=live_for(s,'100.100.10.20'),
      extra_patches=[])
  self.assertNotIn('expires',captured['s']['rules'][0])
 def test_switch_expired_rejected(self):
  s=self.state(expires=1)
  with self.assertRaisesRegex(RuntimeError,'already elapsed'):
   self.run_main(['switch','MC','--yes'],s,inspect_value=live_for(s,'100.100.10.20'))
 def test_expire_mismatch_not_due_keeps_permanent(self):
  s=self.state()  # permanent ON
  old=self.state(enabled=False)
  result,captured,saved,_=self.run_main(['expire'],s,inspect_value=live_for(old,'100.100.10.20'))
  self.assertEqual(result,1); self.assertNotIn('s',captured); self.assertTrue(saved['rules'][0]['enabled'])
 def test_expire_mismatch_due_keeps_permanent(self):
  s=self.state(); s['next_id']=3
  s['rules'].append({'id':2,'name':'t','proto':'udp','port':8211,'target':'192.168.1.100',
                     'target_port':8211,'enabled':True,'profile':'PW','expires':1})
  s['reserved'].append(['udp',8211])
  old=copy.deepcopy(s); old['rules'][0]['enabled']=False; old['rules'][1]['enabled']=False
  del old['rules'][1]['expires']
  result,captured,saved,_=self.run_main(['expire'],s,inspect_value=live_for(old,'100.100.10.20'))
  self.assertTrue(captured['s']['rules'][0]['enabled'])
  self.assertFalse(captured['s']['rules'][1]['enabled'])
  self.assertFalse(captured['kw'].get('guard_only'))
 def test_expire_guard_only_after_table_missing(self):
  s=self.state(); s['next_id']=3
  s['rules'].append({'id':2,'name':'t','proto':'udp','port':8211,'target':'192.168.1.100',
                     'target_port':8211,'enabled':True,'profile':'PW','expires':1})
  s['reserved'].append(['udp',8211])
  result,captured,saved,_=self.run_main(['expire'],s,inspect_value=None)
  self.assertFalse(captured['kw'].get('guard_only'))
  self.assertTrue(saved['rules'][0]['enabled'])  # desired state kept, not reopened
 def test_expire_all_off_reserved_installs_guard(self):
  s={'next_id':1,'rules':[],'reserved':[['tcp',22]]}
  result,captured,_,_=self.run_main(['expire'],s,inspect_value=None)
  self.assertIn('s',captured); self.assertFalse(captured['kw'].get('guard_only'))
 def test_targeted_stop_in_mismatch(self):
  s=self.state()
  result,captured,_,_=self.run_main(['off','1'],s,inspect_value=None)
  self.assertFalse(captured['s']['rules'][0]['enabled'])
  s2=self.state(); s2['next_id']=3
  s2['rules'].append({'id':2,'name':'t','proto':'udp','port':8211,'target':'192.168.1.100',
                      'target_port':8211,'enabled':True,'profile':'PW'})
  s2['reserved'].append(['udp',8211])
  with self.assertRaisesRegex(RuntimeError,'targeted stop'):
   self.run_main(['off','1'],s2,inspect_value=None)
 def test_candidate_warning_legacy_and_bad_config(self):
  s=self.state(enabled=False); s['rules'][0]['profile']='minecraft-java'
  result,captured,_,_=self.run_main(['on','1'],s,inspect_value=live_for(s,'100.100.10.20'),
      config_text='{"hosts":{"a":123}}')
  self.assertIn('cannot check candidate',captured['stderr'])
  result,captured,_,_=self.run_main(['on','1'],s,inspect_value=live_for(s,'100.100.10.20'))
  self.assertIn('unverified candidates',captured['stderr'])
 def test_sync_candidate_warning(self):
  s={'next_id':1,'rules':[],'reserved':[]}
  result,captured,_,_=self.run_main(['sync-config'],s,inspect_value=live_for(s,'100.100.10.20'),
      config_text='{"default_target":"192.168.1.100","profiles":{"MC":{"preset":"minecraft-java"}}}')
  self.assertIn('unverified candidates',captured['stderr'])
 def test_profile_all_rejected_and_unreserve_both_partial(self):
  s=self.state()
  with self.assertRaisesRegex(ValueError,'numeric IDs'):
   self.run_main(['profile','NEW','all'],s,inspect_value=live_for(s,'100.100.10.20'))
  s2={'next_id':1,'rules':[],'reserved':[['tcp',22]]}
  result,captured,_,_=self.run_main(['unreserve','both','22','--yes'],s2,
      inspect_value=live_for(s2,'100.100.10.20'))
  self.assertEqual(captured['s']['reserved'],[])
 def test_explicit_missing_config_stop_allowed_on_blocked(self):
  s=self.state()
  result,captured,_,_=self.run_main(['--config','/nonexistent-xyz/c.json','off','1'],s,
      inspect_value=live_for(s,'100.100.10.20'))
  self.assertFalse(captured['s']['rules'][0]['enabled'])
  with self.assertRaisesRegex(ValueError,'not found'):
   self.run_main(['--config','/nonexistent-xyz/c.json','on','1'],s,
       inspect_value=live_for(s,'100.100.10.20'))
 def test_inspect_failure_suspend_records_off(self):
  s=self.state()
  with self.assertRaisesRegex(RuntimeError,'desired stopping state was recorded'):
   self.run_main(['suspend'],s,extra_patches=[
       patch.object(g,'inspect',side_effect=RuntimeError('nft broken'))])
 def test_preview_foreign_refused(self):
  s=self.state()
  foreign=[{'table':{'family':'ip','name':g.TABLE}},
           {'chain':{'family':'ip','table':g.TABLE,'name':'mine'}}]
  with self.assertRaisesRegex(RuntimeError,'no batch to preview'):
   self.run_main(['preview'],s,inspect_value=foreign)
 def test_cancel_returns_1_and_snapshot_toctou(self):
  s=self.state()
  with tempfile.TemporaryDirectory() as d:
   d=Path(d); db=d/'rules.json'; db.write_text(json.dumps(s))
   with patch.object(g,'DIR',d/'state'), patch.object(g,'DB',db), \
        patch.object(sys,'argv',['game-share','del','all']), \
        patch.object(sys.stdin,'isatty',return_value=True), \
        patch('builtins.input',return_value='n'):
    with redirect_stdout(io.StringIO()): self.assertEqual(g.main(),1)
   def sneaky(prompt):
    changed=copy.deepcopy(s); changed['next_id']=3
    changed['rules'].append({'id':2,'name':'t','proto':'udp','port':8211,'target':'192.168.1.100',
                             'target_port':8211,'enabled':False,'profile':''})
    changed['reserved'].append(['udp',8211]); db.write_text(json.dumps(changed))
    return 'y'
   db.write_text(json.dumps(s))
   with patch.object(g,'DIR',d/'state'), patch.object(g,'DB',db), \
        patch.object(sys,'argv',['game-share','del','all']), \
        patch.object(sys.stdin,'isatty',return_value=True), \
        patch('builtins.input',side_effect=sneaky):
    with self.assertRaisesRegex(RuntimeError,'State changed while confirming'): g.main()

 def test_preflight_errors_are_value_errors(self):
  s=self.state()
  with self.assertRaisesRegex(ValueError,'Use IDs or --profile'):
   self.run_main(['del','1','--profile','MC'],s,inspect_value=live_for(s,'100.100.10.20'))
  with self.assertRaisesRegex(ValueError,'still uses that port'):
   self.run_main(['unreserve','tcp','25565','--yes'],s,inspect_value=live_for(s,'100.100.10.20'))

 def test_add_after_doctor_created_empty_db(self):
  # doctor/expire persist last_ts on a fresh install, creating the DB
  # before any table exists; the first add must not call that a mismatch.
  s={'next_id':1,'rules':[],'reserved':[],'last_ts':'100.100.10.20'}
  result,captured,_,_=self.run_main(['add','tcp','25565','192.168.1.100'],s,inspect_value=None)
  self.assertTrue(captured['s']['rules'][0]['enabled'])
 def test_expire_lock_busy_returns_1(self):
  import fcntl as _fcntl
  s=self.state(expires=1)
  with tempfile.TemporaryDirectory() as d:
   d=Path(d); db=d/'rules.json'; db.write_text(json.dumps(s))
   lock=open(d/'lock','a'); _fcntl.flock(lock,_fcntl.LOCK_EX)
   try:
    with patch.object(g,'DIR',d), patch.object(g,'DB',db), \
         patch.object(sys,'argv',['game-share','expire']), patch.object(g.time,'sleep',lambda *_: None):
     with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
      self.assertEqual(g.main(),1)
   finally: lock.close()


class V651Tests(unittest.TestCase):
 run_main=MainTests.run_main; state=MainTests.state
 def test_expire_after_reboot_permanent_on_installs_guard(self):
  # Reboot with a permanent ON rule and no TTL: restored, not guard-only.
  s=self.state()
  result,captured,saved,_=self.run_main(['expire'],s,inspect_value=None)
  self.assertIn('s',captured)
  self.assertFalse(captured['kw'].get('guard_only'))
  self.assertTrue(captured['s']['rules'][0]['enabled'])
 def test_expire_nothing_registered_no_table(self):
  s={'next_id':1,'rules':[],'reserved':[]}
  result,captured,_,_=self.run_main(['expire'],s,inspect_value=None)
  self.assertNotIn("s",captured); self.assertEqual(result,0)
 def test_expire_guard_then_stable(self):
  # Next timer tick sees the guard-only table and leaves it alone (exit 0).
  s=self.state()
  live=live_for(s,'100.100.10.20',guard_only=True)
  self.assertTrue(g.guard_only_matches(live,s,'100.100.10.20'))
  result,captured,_,_=self.run_main(['expire'],s,inspect_value=live)
  self.assertIn("s",captured)
 def test_normal_expiry_has_no_mismatch_warning(self):
  # Kernel in sync and a TTL due is the normal case: no mismatch warning.
  s=self.state(expires=1)
  result,captured,saved,_=self.run_main(['expire'],s,inspect_value=live_for(s,'100.100.10.20'))
  self.assertFalse(captured['s']['rules'][0]['enabled'])
  self.assertNotIn('mismatch',captured['stderr'])
 def test_real_mismatch_expiry_still_warns(self):
  s=self.state(expires=1); old=self.state(enabled=False)
  result,captured,_,_=self.run_main(['expire'],s,inspect_value=live_for(old,'100.100.10.21'))
  self.assertIn('mismatch',captured['stderr'])

class AllowTests(unittest.TestCase):
 def state(self, expires=None):
  now=int(time.time())
  return {'next_id':2,'reserved':[['tcp',25565]],'last_ts':'100.100.10.20',
          'rules':[{'id':1,'name':'t','proto':'tcp','port':25565,'target':'192.168.1.100',
                    'target_port':25565,'enabled':True,'profile':'MC'}],
          'allows':[{'profile':'MC','ip':'8.8.4.4','expires':expires or now+3600,'daddr':'8.8.8.8'}]}
 def test_validate_allow_global_only(self):
  s=self.state(); g.validate(s)
  s['allows'][0]['ip']='192.168.1.5'; self.assertRaises(ValueError,g.validate,s)
 def test_validate_allow_daddr_global(self):
  s=self.state(); s['allows'][0]['daddr']='10.0.0.1'; self.assertRaises(ValueError,g.validate,s)
 def test_render_allow_saddr_daddr(self):
  out=g.render(self.state(),'100.100.10.20')
  self.assertIn('ip saddr 8.8.4.4 ip daddr 8.8.8.8 tcp dport 25565',out)
  self.assertIn('masquerade',out)
 def test_expired_allow_not_rendered(self):
  out=g.render(self.state(expires=1),'100.100.10.20')
  self.assertNotIn('8.8.4.4',out)
  self.assertEqual(g.allow_rule_count(self.state(expires=1)),0)
 def test_allow_rule_count(self):
  self.assertEqual(g.allow_rule_count(self.state()),1)
 def test_apply_expiry_drops_allow(self):
  s=self.state(expires=1); g.apply_expiry(s,int(time.time()))
  self.assertEqual(s['allows'],[])
 def test_nearest_expiry_includes_allow(self):
  s=self.state(); s['allows'][0]['expires']=int(time.time())+120
  self.assertEqual(g.nearest_expiry(s),s['allows'][0]['expires'])
 def test_allow_counters_parse(self):
  expr=[{'match':{'left':{'payload':{'field':'saddr'}},'right':'8.8.4.4'}},
    {'match':{'left':{'meta':{'key':'l4proto'}},'right':'tcp'}},
    {'match':{'left':{'ct':{'key':'proto-dst','dir':'original'}},'right':25565}},
    {'counter':{'packets':42,'bytes':100}}]
  live=[{'rule':{'chain':'forward','expr':expr+[{'accept':None}]}},
        {'rule':{'chain':'forward','expr':expr[:3]+[{'counter':{'packets':7}},{'drop':None}]}}]
  self.assertEqual(g.allow_counters(live),{('8.8.4.4','tcp',25565):42})
 def test_fingerprint_includes_allow(self):
  a=g.fingerprint(self.state(),'100.100.10.20')
  s=self.state(); s['allows']=[]
  self.assertNotEqual(a,g.fingerprint(s,'100.100.10.20'))


class BotLogicTests(unittest.TestCase):
 def test_rate_limit_window(self):
  a={}
  self.assertFalse(g.rate_limited(a,'u',2,600,now=1000))
  self.assertFalse(g.rate_limited(a,'u',2,600,now=1001))
  self.assertTrue(g.rate_limited(a,'u',2,600,now=1002))
  self.assertFalse(g.rate_limited(a,'u',2,600,now=1700))
 def test_issue_token_hashed(self):
  tokens={}; seg,tok=g.issue_token(tokens,'42','MC',600,now=1000)
  self.assertEqual((len(seg),len(tok)),(64,64))
  self.assertNotIn(tok,tokens); self.assertNotIn(seg,tokens)
  entry=list(tokens.values())[0]
  self.assertEqual(entry['user'],'42'); self.assertEqual(entry['expires'],1600)
  self.assertIn('seg_hash',entry)
 def test_rate_limit_per_user(self):
  a={}
  g.rate_limited(a,'u1',1,600,now=1000)
  self.assertFalse(g.rate_limited(a,'u2',1,600,now=1000))

class StateTransitionTests(unittest.TestCase):
 def base(self,allow_expires):
  return {'next_id':2,'reserved':[['udp',7777]],
   'rules':[{'id':1,'name':'x','profile':'mc','proto':'udp','port':7777,'target':'192.168.1.100','target_port':7777,'enabled':True,'expires':0}],
   'allows':[{'profile':'mc','ip':'8.8.8.8','expires':allow_expires}]}
 def test_live_allow_forward_accept(self):
  out=g.render(self.base(int(time.time())+3600),'100.100.10.20')
  flow='ct status dnat meta l4proto udp ct original proto-dst 7777 ct reply ip saddr 192.168.1.100 ct reply proto-src 7777'
  self.assertIn(f'ip saddr 8.8.8.8 {flow} ip saddr @allowed counter accept',out)
  self.assertIn(f'ip daddr 8.8.8.8 {flow} ip daddr @allowed counter accept',out)
  self.assertIn(f'ip saddr 8.8.8.8 {flow} limit rate over 200/second burst 400 packets counter drop',out)
 def test_expired_allow_no_forward_accept(self):
  out=g.render(self.base(int(time.time())-10),'100.100.10.20')
  self.assertNotIn('8.8.8.8',out)
 def test_dormant_allow_has_no_rules(self):
  live=int(time.time())+3600
  off=self.base(live); off['rules'][0]['enabled']=False
  ts_only=self.base(live); ts_only['mode']='tailscale'
  for s in (off,ts_only):
   rules=[l for l in g.render(s,'100.100.10.20').splitlines() if '8.8.8.8' in l and 'elements =' not in l]
   self.assertEqual(rules,[])
 def test_accept_is_bound_to_the_current_target(self):
  s=self.base(int(time.time())+3600); s['next_id']=3
  s['rules'].append({**s['rules'][0],'id':2,'profile':'other','target':'192.168.1.101','enabled':False})
  for l in g.render(s,'100.100.10.20').splitlines():
   if '8.8.8.8' in l and l.endswith('accept'): self.assertIn('ct reply ip saddr 192.168.1.100 ct reply proto-src 7777',l)
 def test_moved_ports_are_flushed(self):
  s=self.base(0); before=g.public_targets(s)
  with patch.object(g,'cmd_path',return_value='conntrack'),patch.object(g.subprocess,'run') as run:
   g.flush_moved(before,s); run.assert_not_called()
   s['rules'][0]['target']='192.168.1.101'; g.flush_moved(before,s)
  self.assertEqual(run.call_args[0][0],['conntrack','-D','-p','udp','--dport','7777'])
  with patch.object(g,'cmd_path',return_value='conntrack'),patch.object(g.subprocess,'run') as run:
   g.flush_moved({},s); self.assertEqual(run.call_count,1)                      # newly opened
   g.flush_moved(g.public_targets(s),s,True); self.assertEqual(run.call_count,2)  # table was missing
 def test_flush_spares_a_port_another_allow_still_opens(self):
  s=self.base(int(time.time())+3600); s['next_id']=3
  s['rules'].append({**s['rules'][0],'id':2,'profile':'other','enabled':False})
  gone={'profile':'other','ip':'8.8.8.8','expires':1}
  with patch.object(g,'cmd_path',return_value='conntrack'),patch.object(g.subprocess,'run') as run:
   g.flush_conntrack(s,removed_allows=[gone]); run.assert_not_called()
   s['allows']=[]; g.flush_conntrack(s,removed_allows=[gone]); self.assertEqual(run.call_count,1)
 def test_flush_skips_enabled_ports(self):
  s=self.base(int(time.time())+3600); calls=[]
  orig=g.subprocess.run
  g.subprocess.run=lambda *a,**k: calls.append(a)
  try: g.flush_conntrack(s)
  finally: g.subprocess.run=orig
  self.assertEqual(calls,[])


class DiscordMockTests(unittest.TestCase):
    def test_rate_limit_per_user(self):
        attempts={}
        for i in range(5):
            self.assertFalse(g.rate_limited(attempts,'u1',5,600,now=1000+i))
        self.assertTrue(g.rate_limited(attempts,'u1',5,600,now=1010))
        self.assertFalse(g.rate_limited(attempts,'u2',5,600,now=1010))
    def test_issue_token_hashed_single(self):
        tokens={}
        seg,tok=g.issue_token(tokens,'u1','MC',300,now=1000)
        self.assertEqual((len(seg),len(tok)),(64,64))
        self.assertNotIn(tok,tokens)
        self.assertEqual(list(tokens.values())[0]['user'],'u1')
    def test_ban_history_permanent_and_ignore(self):
        g.BAN_HISTORY.clear(); g.IGNORE_IPS.clear(); g.IGNORE_IPS.add('1.2.3.4')
        self.assertEqual(g.ban_ip('1.2.3.4'),0)
        import tempfile
        with tempfile.TemporaryDirectory() as d, patch.object(g,'DIR',Path(d)), patch.object(g.subprocess,'run') as run:
            g.ban_ip('5.6.7.8'); g.ban_ip('5.6.7.8'); g.ban_ip('5.6.7.8')
            last=run.call_args[0][0][-1]
            self.assertNotIn('timeout',last)
        g.BAN_HISTORY.clear(); g.IGNORE_IPS.clear()
    def test_mode_tailscale_no_allows(self):
        s={'rules':[],'reserved':[],'mode':'tailscale','allows':[{'profile':'MC','ip':'8.8.8.8','expires':9999999999}]}
        self.assertEqual(g.live_allows(s),[])



class LeakFixTests(unittest.TestCase):
    def state(self):
        return {'next_id':2,'reserved':[['tcp',25565]],'mode':'both',
                'rules':[{'id':1,'name':'mc','proto':'tcp','port':25565,'target':'192.168.1.100','target_port':25565,'enabled':True,'profile':'MC'}],
                'allows':[{'profile':'MC','ip':'8.8.8.8','expires':9999999999}]}
    def test_matches_follows_render(self):
        s=self.state(); live=live_for(s,'100.100.10.20')
        self.assertTrue(g.matches(live,s,'100.100.10.20'))
        live2=live[:-1]
        self.assertFalse(g.matches(live2,s,'100.100.10.20'))
    def test_guard_matches_render(self):
        s=self.state()
        want=g.expected_rule_verdicts(s,'100.100.10.20',guard_only=True)
        self.assertEqual(want[('ip','prerouting')],['drop'])  # registered port stays closed
        self.assertTrue(want[('ip','forward')])
    def test_ignore_ips_excluded_from_ban_rules(self):
        s=self.state(); s['ignore_ips']=['1.2.3.4']
        r=g.render(s,'100.100.10.20')
        self.assertIn('127.0.0.0/8, 1.2.3.4 }',r)
        self.assertIn('meter dosban_',r)
    def test_flush_removed_allow(self):
        s=self.state(); s['allows']=[]
        with patch.object(g,'cmd_path',return_value='/usr/sbin/conntrack'), patch.object(g.subprocess,'run') as run:
            g.flush_conntrack(s,removed_allows=[{'profile':'MC','ip':'8.8.8.8','expires':1}])
            calls=[c[0][0] for c in run.call_args_list]
            self.assertTrue(any('-s' in c and '8.8.8.8' in c for c in calls))
    def test_permanent_ban_persisted_load(self):
        import tempfile, json as _json
        with tempfile.TemporaryDirectory() as d, patch.object(g,'DIR',Path(d)):
            (Path(d)/'bot-tokens.json').write_text(_json.dumps({'ban_history':{'9.9.9.9':3,'8.8.4.4':1}}))
            out=g._load_persisted_set_elements()
            self.assertIn({'ip':'9.9.9.9','expires_at':None},out.get('ban',[]))
            self.assertNotIn('8.8.4.4',out.get('ban',[]))


class LeakFix631Tests(unittest.TestCase):
 def run_main(self,argv,state,inspect_value=None,extra_patches=(),config_text=None):
  with tempfile.TemporaryDirectory() as d:
   d=Path(d); db=d/'rules.json'; db.write_text(json.dumps(state))
   if config_text is not None: (d/'config.json').write_text(config_text)
   captured={}
   def fake_commit(s,ts,live,persist=True,check=True,**kw): captured['s']=copy.deepcopy(s); captured['kw']=kw
   patches=[patch.object(g,'DIR',d),patch.object(g,'DB',db),
            patch.object(g,'CONFIG',d/'config.json'),
            patch.object(g,'ts_ip',return_value='100.100.10.20'),
            patch.object(g,'inspect',return_value=inspect_value),
            patch.object(g,'commit',side_effect=fake_commit),
            patch.object(g,'external_warnings',return_value=[]),
            patch.object(g,'schedule_expiry',return_value=True),
            patch.object(sys,'argv',['game-share']+argv)]
   for p in patches+list(extra_patches): p.start()
   err=io.StringIO()
   try:
    with redirect_stdout(io.StringIO()), redirect_stderr(err):
     result=g.main()
   finally:
    captured['stderr']=err.getvalue()
    for p in patches+list(extra_patches): p.stop()
   saved=json.loads(db.read_text()) if db.exists() else None
   return result,captured,saved,d

 def test_ban_persistence_absolute_expiry(self):
     import tempfile
     with tempfile.TemporaryDirectory() as d, patch.object(g,'DIR',Path(d)):
         g._persist_set_elements({'ban':[{'elem':{'val':'8.8.8.8','timeout':600}},
                                         {'elem':{'val':'9.9.9.9'}}]}, now=1000)
         out=g._load_persisted_set_elements(now=1300)
         self.assertEqual(g._ban_element_parts(out['ban'],now=1300),
                          ['8.8.8.8 timeout 300s','9.9.9.9'])
         out=g._load_persisted_set_elements(now=2000)
         self.assertEqual(g._ban_element_parts(out['ban'],now=2000),['9.9.9.9'])
 def test_sync_ban_history_counts_episode_once_and_promotes(self):
     import tempfile
     with tempfile.TemporaryDirectory() as d, patch.object(g,'DIR',Path(d)), patch.object(g.subprocess,'run') as run:
         g.BAN_HISTORY.clear()
         ep=lambda exp:[{'elem':{'val':'8.8.8.8','timeout':exp}}]
         g.sync_ban_history(ep(3600),now=1000)
         g.sync_ban_history(ep(3500),now=1100)  # same episode
         self.assertEqual(g.load_ban_state()['history']['8.8.8.8'],1)
         g.sync_ban_history([],now=5000)
         g.sync_ban_history(ep(3600),now=6000)
         g.sync_ban_history([],now=10000)
         r=g.sync_ban_history(ep(3600),now=11000)
         self.assertEqual(r['promoted'],['8.8.8.8'])
         self.assertTrue(any('delete element' in str(c) for c in run.call_args_list))
         g.BAN_HISTORY.clear()
 def test_unban_clears_history_and_persisted(self):
     import tempfile, json as _json
     with tempfile.TemporaryDirectory() as d, patch.object(g,'DIR',Path(d)), patch.object(g.subprocess,'run'):
         g.save_ban_state({'history':{'8.8.8.8':3},'seen':{'8.8.8.8':None}})
         g._persist_set_elements({'ban':['8.8.8.8']},now=1000)
         (Path(d)/'bot-tokens.json').write_text(_json.dumps({'ban_history':{'8.8.8.8':3}}))
         self.assertEqual(g.unban_ip('8.8.8.8'),'8.8.8.8')
         self.assertEqual(g.load_ban_state()['history'],{})
         self.assertEqual(g._load_persisted_set_elements(now=1000).get('ban',[]),[])
 def test_blocklist_atomic_single_transaction_and_caps(self):
     self.assertEqual(g.parse_blocklist_text('8.8.8.0/24 ; x\n10.0.0.0/8\n# c\n0.0.0.0/0\n192.0.0.0/8\n8.0.0.0/5\n'),['8.8.8.0/24'])
     import urllib.request
     class Resp:
         def __enter__(self): return self
         def __exit__(self,*a): return False
         def read(self,n=-1): return b'8.8.8.0/24\n'
     with patch.object(urllib.request,'urlopen',return_value=Resp()), patch.object(g.subprocess,'run') as run:
         run.return_value.returncode=0; run.return_value.stderr=''
         import tempfile
         with tempfile.TemporaryDirectory() as d, patch.object(g,'DIR',Path(d)):
             self.assertEqual(g.update_blocklist(feeds=['https://example.invalid/x']),1)
             self.assertNotIn('Python',urllib.request.urlopen.call_args[0][0].get_header('User-agent'))
         batch=run.call_args[1]['input']
         self.assertIn('flush set',batch); self.assertIn('add element',batch)
         self.assertEqual(sum('input' in c.kwargs for c in run.call_args_list),1)
     with patch.object(urllib.request,'urlopen',side_effect=OSError('down')):
         with self.assertRaises(ValueError):
             g.update_blocklist(feeds=['https://example.invalid/x'])
 def test_mode_tailscale_rejects_allow(self):
     s={'next_id':2,'mode':'tailscale','reserved':[['tcp',25565]],'allows':[],
        'rules':[{'id':1,'name':'t','proto':'tcp','port':25565,'target':'192.168.1.100',
                  'target_port':25565,'enabled':True,'profile':'MC'}]}
     with self.assertRaisesRegex(ValueError,'mode=tailscale'):
         self.run_main(['allow','MC','8.8.8.8'],s,inspect_value=live_for(s,'100.100.10.20'))

 def test_ban_expiry_not_authorized(self):
  s={'allows':[{'profile':'MC','ip':'8.8.8.8','issued':100,'expires':99999},
               {'profile':'MC','ip':'8.8.4.4','issued':100,'expires':99999}]}
  removed=g.remove_allows_for_banned(s,[('8.8.8.8',4600)],now=1000)
  self.assertEqual([a['ip'] for a in removed],['8.8.8.8'])
  self.assertEqual([a['ip'] for a in s['allows']],['8.8.4.4'])
  # re-allow after ban start (same IP) is kept
  s['allows'].append({'profile':'MC','ip':'8.8.8.8','issued':2000,'expires':99999})
  removed=g.remove_allows_for_banned(s,[('8.8.8.8',4600)],now=3000)
  self.assertEqual(removed,[])
  self.assertIn('8.8.8.8',[a['ip'] for a in s['allows']])

 def test_ban_right_after_allow_still_removes_it(self):
  s={'allows':[{'profile':'MC','ip':'8.8.8.8','issued':1000,'expires':99999}]}
  g.remove_allows_for_banned(s,[('8.8.8.8',999+3600)],now=1001)
  self.assertEqual(s['allows'],[])

 def test_connlimit_bans_at_50(self):
  s={'next_id':2,'mode':'both','reserved':[['tcp',25565]],
     'rules':[{'id':1,'name':'t','proto':'tcp','port':25565,'target':'192.168.1.100',
               'target_port':25565,'enabled':True,'profile':'MC'}],
     'allows':[{'profile':'MC','ip':'8.8.8.8','issued':1,'expires':9999999999}]}
  r=g.render(s,'100.100.10.20')
  self.assertIn('ct count over 50',r)
  self.assertIn('add @ban { ip saddr timeout 1h } counter drop',r)
  self.assertNotIn('ct count over 200',r)

 def test_allow_link_format_and_verify(self):
  tokens={}; seg,tok=g.issue_token(tokens,'u1','MC',300,now=1000)
  url=g.make_allow_url('https://games.example.com','startup123',seg,tok)
  self.assertEqual(url,f'https://games.example.com/startup123/allow/{seg}?token={tok}')
  h,t=g.verify_allow_link(tokens,'startup123',f'/startup123/allow/{seg}',tok,now=1100)
  self.assertIsNotNone(t)
  self.assertEqual(g.verify_allow_link(tokens,'wrong',f'/startup123/allow/{seg}',tok,now=1100),(None,None))
  self.assertEqual(g.verify_allow_link(tokens,'startup123',f'/startup123/allow/{"0"*64}',tok,now=1100),(None,None))
  self.assertEqual(g.verify_allow_link(tokens,'startup123',f'/startup123/allow/{seg}','0'*64,now=1100),(None,None))
  self.assertEqual(g.verify_allow_link(tokens,'startup123',f'/startup123/allow/{seg}',tok,now=2000),(None,None))


class SelfReview6311Tests(unittest.TestCase):
 def test_startup_seg_first_startup_only(self):
  seg,created=g.load_or_create_startup_seg({},generate=lambda:'a'*32)
  self.assertEqual((seg,created),('a'*32,True))
  seg2,created2=g.load_or_create_startup_seg({'startup_seg':seg},generate=lambda:'b'*32)
  self.assertEqual((seg2,created2),('a'*32,False))
  seg3,created3=g.load_or_create_startup_seg({'startup_seg':'bad'},generate=lambda:'c'*32)
  self.assertEqual((seg3,created3),('c'*32,True))
 def test_old_granted_ip_unallow_on_overwrite(self):
  granted={('u1','MC'):{'ip':'8.8.8.8','expires':999}}
  old=lambda user,*new: g.old_granted_ips(granted,user,'MC',new)
  self.assertEqual(old('u1','8.8.4.4'),['8.8.8.8'])
  self.assertEqual(old('u1','8.8.8.8'),[])
  self.assertEqual(old('u2','8.8.4.4'),[])
  granted[('u2','Other')]={'ip':'8.8.8.8'}; self.assertEqual(old('u1','8.8.4.4'),['8.8.8.8'])
  granted[('u2','MC')]={'ip':'8.8.8.8'}; self.assertEqual(old('u1','8.8.4.4'),[])  # same household
  granted[('u3','MC')]={'ip':'8.8.8.8','ips':['8.8.8.8','2600:1::/64']}
  self.assertEqual(old('u3','8.8.4.4'),['2600:1::/64'])  # the shared IPv4 address stays
  self.assertEqual(old('u3','8.8.4.4','2600:1::/64'),[])
 def test_profile_off_ticker_no_renew(self):
  enabled=g.parse_enabled_profiles('MC: 1/1 saved ON\nValheim: 0/2 saved ON\nMy Game: 1/2 saved ON\n')
  self.assertEqual(enabled,{'MC','My Game'})
  self.assertTrue(g.should_renew_granted('MC',enabled))
  self.assertFalse(g.should_renew_granted('Valheim',enabled))
  self.assertFalse(g.should_renew_granted('MC',None))
 def test_unban_not_resurrected_by_bot_tokens(self):
  import tempfile, json as _json
  with tempfile.TemporaryDirectory() as d, patch.object(g,'DIR',Path(d)):
   (Path(d)/'bot-tokens.json').write_text(_json.dumps({'ban_history':{'8.8.8.8':3}}))
   g.save_ban_state({'history':{},'seen':{}})
   out=g._load_persisted_set_elements(now=1000)
   self.assertNotIn('8.8.8.8',[e.get('ip') if isinstance(e,dict) else e for e in out.get('ban',[])])
 def test_verify_link_non_ascii_and_ttl_clamp(self):
  tokens={}; seg,tok=g.issue_token(tokens,'u1','MC',300,now=1000)
  self.assertEqual(g.verify_allow_link(tokens,'a'*32,f'/\u65e5\u672c/allow/{seg}',tok,now=1100),(None,None))
  self.assertEqual(g.clamp_token_ttl(10),60)
  self.assertEqual(g.clamp_token_ttl(99999),3600)
  self.assertEqual(g.clamp_token_ttl('300'),300)
  self.assertEqual(g.clamp_token_ttl(True),300)
 def test_sync_bans_rerenders_when_allow_removed(self):
  # sync-bans must go through commit (re-render), not just save DB.
  state={'next_id':2,'mode':'both','reserved':[['tcp',25565]],
   'rules':[{'id':1,'name':'t','proto':'tcp','port':25565,'target':'192.168.1.100',
             'target_port':25565,'enabled':True,'profile':'MC'}],
   'allows':[{'profile':'MC','ip':'8.8.8.8','issued':100,'expires':9999999999}]}
  helper=LeakFix631Tests('test_connlimit_bans_at_50')
  with patch.object(g,'sync_ban_history',return_value={'promoted':[],'removed_allows':[state['allows'][0]]}) as sync:
   # emulate removal inside sync
   def fake(state_dict=None):
    state_dict['allows']=[]; return {'promoted':[],'removed_allows':[{'profile':'MC','ip':'8.8.8.8'}]}
   sync.side_effect=fake
   result,captured,saved,_d=helper.run_main(['sync-bans'],state,inspect_value=live_for(state,'100.100.10.20'))
  self.assertIn('s',captured)
  self.assertEqual(captured['s']['allows'],[])


class ProfileAlias632Tests(unittest.TestCase):
 CFG={'profiles':{
  'Minecraft':{'preset':'minecraft-java','aliases':['MC','マイクラ']},
  'Palworld':{'preset':'palworld','aliases':['パルワールド','MC']},
  'MC':{'preset':'palworld','aliases':['Minecraft','パル']}}}
 def test_alias_map_first_wins_and_name_precedence(self):
  mapping,warnings=g.profile_alias_map(self.CFG)
  # MC is a profile name itself, so Minecraft's alias MC is invalid;
  # Palworld's duplicate MC is invalid too. Other aliases survive.
  self.assertNotIn('MC',mapping)
  self.assertEqual(mapping['マイクラ'],'Minecraft')
  self.assertEqual(mapping['パルワールド'],'Palworld')
  self.assertEqual(mapping['パル'],'MC')
  self.assertNotIn('Minecraft',mapping)  # alias == profile name
  self.assertEqual(len(warnings),3)
  self.assertTrue(any("'MC' of 'Minecraft'" in w for w in warnings))
  self.assertTrue(any("'MC' of 'Palworld'" in w for w in warnings))
 def test_alias_duplicate_later_only_invalidated(self):
  cfg={'profiles':{'A':{'preset':'x','aliases':['shared','a1']},
                   'B':{'preset':'y','aliases':['shared','b1']}}}
  mapping,warnings=g.profile_alias_map(cfg)
  self.assertEqual(mapping,{'shared':'A','a1':'A','b1':'B'})
  self.assertEqual(len(warnings),1)
  self.assertIn("'shared' of 'B'",warnings[0])
 def test_resolve_profile_name(self):
  self.assertEqual(g.resolve_profile_name('マイクラ',self.CFG),'Minecraft')
  self.assertEqual(g.resolve_profile_name('Minecraft',self.CFG),'Minecraft')
  self.assertEqual(g.resolve_profile_name('MC',self.CFG),'MC')  # name wins
  self.assertEqual(g.resolve_profile_name('unknown',self.CFG),'unknown')
  self.assertEqual(g.resolve_profile_name(None,self.CFG),None)
 def test_read_config_aliases_validation(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'c.json'
   p.write_text(json.dumps({'profiles':{'Minecraft':{'preset':'minecraft-java','aliases':['MC','マイクラ']}}}))
   self.assertEqual(g.read_config(p)['profiles']['Minecraft']['aliases'],['MC','マイクラ'])
   for bad in ('"MC"', '[123]', '[""]', '["x"]*21'):
    p.write_text('{"profiles":{"Minecraft":{"preset":"minecraft-java","aliases":'+bad+'}}}')
    if bad=='["x"]*21':
     p.write_text(json.dumps({'profiles':{'Minecraft':{'preset':'minecraft-java','aliases':['x']*21}}}))
    with self.assertRaisesRegex(ValueError,'aliases'): g.read_config(p)
 def test_config_static_checks_warns_duplicate_alias(self):
  warnings=g.config_static_checks(
   {'default_target':'192.168.1.100','profiles':self.CFG['profiles']},
   {'minecraft-java':[],'palworld':[]})
  self.assertTrue(any('profile alias' in w for w in warnings))
 def test_choose_allow_profile_alias_and_last(self):
  allowed=['Minecraft','Palworld']
  last={}
  self.assertEqual(g.choose_allow_profile('マイクラ','u1',last,self.CFG,allowed),('Minecraft',None))
  self.assertEqual(g.choose_allow_profile(None,'u1',last,self.CFG,allowed),(None,'no_last'))
  g.record_last_profile(last,'u1','Minecraft')
  self.assertEqual(g.choose_allow_profile(None,'u1',last,self.CFG,allowed),('Minecraft',None))
  self.assertEqual(g.choose_allow_profile('', 'u1',last,self.CFG,allowed),('Minecraft',None))
  # another account has no history
  self.assertEqual(g.choose_allow_profile(None,'u2',last,self.CFG,allowed),(None,'no_last'))
  # unknown / no longer allowed
  self.assertEqual(g.choose_allow_profile('nope','u1',last,self.CFG,allowed),(None,'unknown'))
  self.assertEqual(g.choose_allow_profile(None,'u1',last,self.CFG,['Palworld']),(None,'unknown'))
  # stored alias in history still resolves
  self.assertEqual(g.choose_allow_profile(None,'u1',{'u1':'マイクラ'},self.CFG,allowed),('Minecraft',None))
 def test_load_last_profiles(self):
  self.assertEqual(g.load_last_profiles({'last_profile':{'1':'Minecraft','2':123,'3':''}}),{'1':'Minecraft'})
  self.assertEqual(g.load_last_profiles({}),{})
  self.assertEqual(g.load_last_profiles({'last_profile':'x'}),{})
 def test_format_profile_choices(self):
  self.assertEqual(g.format_profile_choices(self.CFG,['Minecraft','Palworld']),
                   'Minecraft (マイクラ), Palworld (パルワールド)')
 def test_cli_allow_unallow_resolve_alias(self):
  helper=MainTests('test_unreserve')
  state={'next_id':2,'mode':'both','reserved':[['tcp',25565]],
   'rules':[{'id':1,'name':'t','proto':'tcp','port':25565,'target':'192.168.1.100',
             'target_port':25565,'enabled':True,'profile':'Minecraft'}],'allows':[]}
  config=json.dumps({'default_target':'192.168.1.100','profiles':{
   'Minecraft':{'preset':'minecraft-java','aliases':['MC','マイクラ']}}})
  result,captured,saved,_=helper.run_main(
   ['allow','マイクラ','8.8.8.8'],state,
   inspect_value=live_for(state,'100.100.10.20'),config_text=config)
  self.assertEqual(captured['s']['allows'][0]['profile'],'Minecraft')
  state2=copy.deepcopy(state); state2['allows']=captured['s']['allows']
  result,captured,saved,_=helper.run_main(
   ['unallow','MC','8.8.8.8'],state2,
   inspect_value=live_for(state2,'100.100.10.20'),config_text=config)
  self.assertEqual(captured['s']['allows'],[])
 def test_cli_profile_selector_resolves_alias(self):
  helper=MainTests('test_unreserve')
  state={'next_id':2,'reserved':[['tcp',25565]],
   'rules':[{'id':1,'name':'t','proto':'tcp','port':25565,'target':'192.168.1.100',
             'target_port':25565,'enabled':True,'profile':'Minecraft'}]}
  config=json.dumps({'default_target':'192.168.1.100','profiles':{
   'Minecraft':{'preset':'minecraft-java','aliases':['MC']}}})
  result,captured,saved,_=helper.run_main(
   ['off','--profile','MC'],state,
   inspect_value=live_for(state,'100.100.10.20'),config_text=config)
  self.assertFalse(captured['s']['rules'][0]['enabled'])
 def test_resolve_allowed_profiles_alias_entries(self):
  self.assertEqual(g.resolve_allowed_profiles(['MC','マイクラ','Palworld','マイクラ'],self.CFG),
                   ['MC','Minecraft','Palworld'])
  self.assertEqual(g.resolve_allowed_profiles([],self.CFG),[])
 def test_cli_canonical_works_without_config(self):
  # No config file: canonical names (and stopping) must not break.
  helper=MainTests('test_unreserve')
  state={'next_id':2,'mode':'both','reserved':[['tcp',25565]],
   'rules':[{'id':1,'name':'t','proto':'tcp','port':25565,'target':'192.168.1.100',
             'target_port':25565,'enabled':True,'profile':'Minecraft'}],
   'allows':[{'profile':'Minecraft','ip':'8.8.8.8','expires':9999999999}]}
  result,captured,saved,_=helper.run_main(
   ['unallow','Minecraft','8.8.8.8'],state,
   inspect_value=live_for(state,'100.100.10.20'))
  self.assertEqual(captured['s']['allows'],[])


class SelfReview6333Tests(unittest.TestCase):
 def test_alias_cjk_width_case_normalization(self):
  cfg={'profiles':{'Minecraft':{'preset':'x','aliases':['MC','マイクラ','が']},
                   'Palworld':{'preset':'y','aliases':['mc','ＭＣ','か\u3099','ﾊﾟﾙ']}}}
  mapping,warnings=g.profile_alias_map(cfg)
  self.assertEqual(g.resolve_profile_name('mc',cfg),'Minecraft')
  self.assertEqual(g.resolve_profile_name('ＭＣ',cfg),'Minecraft')
  self.assertEqual(g.resolve_profile_name('ﾏｲｸﾗ',cfg),'Minecraft')
  self.assertEqual(g.resolve_profile_name('か\u3099',cfg),'Minecraft')
  self.assertEqual(g.resolve_profile_name(' MC ',cfg),'Minecraft')
  self.assertEqual(g.resolve_profile_name('パル',cfg),'Palworld')
  self.assertEqual(len(warnings),3)
 def test_last_profiles_bounded_and_clean(self):
  raw={str(i):'Minecraft' for i in range(20000)}
  self.assertEqual(len(g.load_last_profiles({'last_profile':raw})),10000)
  self.assertEqual(g.load_last_profiles({'last_profile':{'1':'bad\nname'}}),{})
 def test_global_multicast_target_rejected(self):
  with self.assertRaises(ValueError): g.target_ip('224.0.0.1',True,'both')
 def test_expire_disables_cgnat_in_tailscale_mode(self):
  s={'next_id':2,'mode':'tailscale','reserved':[['tcp',25565]],'allows':[],
     'rules':[{'id':1,'name':'t','proto':'tcp','port':25565,'target':'100.64.0.2',
               'target_port':25565,'enabled':True,'profile':'MC'}]}
  g.apply_expiry(s,1000,boot=True)
  self.assertFalse(s['rules'][0]['enabled'])


class DosbanRateTests(unittest.TestCase):
 def state(self):
  return {'next_id':2,'reserved':[['tcp',25565]],'mode':'both',
          'rules':[{'id':1,'name':'mc','proto':'tcp','port':25565,'target':'192.168.1.100','target_port':25565,'enabled':True,'profile':'MC'}],
          'allows':[{'profile':'MC','ip':'8.8.8.8','expires':9999999999}]}
 def test_default_200_burst_400(self):
  self.assertIn('limit rate over 200/second burst 400 packets',g.render(self.state(),'100.100.10.20'))
 def test_configured_rate_and_burst(self):
  s=self.state(); s['dosban_rate_pps']=500
  r=g.render(s,'100.100.10.20')
  self.assertIn('limit rate over 500/second burst 1000 packets',r)
  self.assertNotRegex(r,r'meter dosban\S* \{ ip saddr limit rate over 200/second')
 def test_fingerprint_includes_rate(self):
  a=self.state(); b=self.state(); b['dosban_rate_pps']=500
  self.assertNotEqual(g.fingerprint(a,'100.100.10.20'),g.fingerprint(b,'100.100.10.20'))
 def test_sync_and_validation(self):
  s=g.sync_profiles(self.state(),{'dosban_rate_pps':350,'profiles':{}})
  self.assertEqual(s['dosban_rate_pps'],350)
  self.assertEqual(g.sync_profiles(self.state(),{'profiles':{}})['dosban_rate_pps'],200)
  import tempfile
  for bad in (0,-1,100001,'200',True,1.5):
   with tempfile.TemporaryDirectory() as d:
    cfg=Path(d)/'config.json'; cfg.write_text(json.dumps({'dosban_rate_pps':bad}))
    with self.assertRaises(ValueError): g.read_config(cfg)



class PublicHostTests(unittest.TestCase):
 TS='100.100.10.20'
 state=DosbanRateTests.state
 def cfg(self,**kw):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'c.json'; p.write_text(json.dumps(kw)); return g.read_config(p)
 def test_config_values_that_reach_nft_are_validated(self):
  for bad in ({'dosban_ports':['22 accept']},{'dosban_ports':[0]},{'dosban_ports':[True]},{'dosban_profile_ports':'no'},
              {'lan_ban_exempt':1},{'discord':[]},{'discord':{'ignore_ips':['x']}},{'discord':{'allow_ttl':'soon'}},{'discord':{'max_allow_lifetime':5}},
              {'profiles':{'A':{'preset':'p','rate_pps':'fast'}}},{'profiles':{'A':{'preset':'p','rate_pps':0}}}):
   with self.subTest(bad), self.assertRaises(ValueError): self.cfg(**bad)
  self.cfg(dosban_ports=[22],discord={'ignore_ips':['8.8.8.8'],'allow_ttl':'1h'})
 def test_rate_pps_reaches_stopped_and_imported_profiles(self):
  config={'default_target':'192.168.1.100','presets':{'p':[{'proto':'udp','port':7777}]},'profiles':{'A':{'preset':'p','rate_pps':50}}}
  empty={'next_id':1,'rules':[],'reserved':[]}
  with patch.object(g,'preset_metadata',return_value={}):
   for s in (g.sync_profiles(empty,config),g.import_profiles(empty,config)):
    self.assertEqual(s['rules'][0]['rate_pps'],50)
 def test_fingerprint_with_mixed_rates_in_one_profile(self):
  s=self.state(); s['next_id']=3; s['reserved'].append(['udp',1])
  s['rules'].append(dict(s['rules'][0],id=2,proto='udp',port=1,rate_pps=5))
  self.assertTrue(g.fingerprint(s,self.TS))
 def test_ban_uses_remaining_time_not_configured_lifetime(self):
  e=[{'elem':{'val':'8.8.8.8','timeout':3600,'expires':10}}]
  self.assertEqual(g._ban_element_parts(e,now=0),['8.8.8.8 timeout 10s'])
  self.assertEqual(g._ban_episodes(e,now=100),[('8.8.8.8',110)])
 def test_large_blocklist_restored_over_stdin_with_ranges(self):
  with tempfile.TemporaryDirectory() as d, patch.object(g,'DIR',Path(d)), patch.object(g.subprocess,'run') as run:
   run.return_value.returncode=0
   g.load_tables('',g.set_elements({'blocklist':[{'range':['5.5.5.0','5.5.7.255']},{'prefix':{'addr':'6.6.6.0','len':24}}]*20000}))
   self.assertLess(sum(map(len,run.call_args[0][0])),1000)
   self.assertIn('5.5.5.0-5.5.7.255, 6.6.6.0/24',run.call_args[1]['input'])
 def test_revoked_flow_with_different_target_port_is_dropped(self):
  s=self.state(); s['rules'][0]['target_port']=7000; s['allows']=[]
  self.assertIn('ct status dnat meta l4proto tcp ct original proto-dst 25565 counter drop',g.render(s,self.TS))
 def test_active_sources(self):
  k=('8.8.8.8','udp',1)
  for before,after,active in ((5,9,True),(5,5,False),(5000,40,True),(5,0,False)):
   self.assertEqual(bool(g.active_sources({k:before},{k:after})),active)
  self.assertEqual(g.active_sources({},{k:5}),set())
 def test_parse_allow_pairs_with_spaces(self):
  self.assertEqual(g.parse_allow_pairs('My Game 8.8.8.8 until 99 (5s left)\nMC 8.8.4.4 until 9 (0s left)\n'),{('My Game','8.8.8.8'):99,('MC','8.8.4.4'):9})
 def test_http_client_ip(self):
  from email.message import Message
  h=Message(); h['X-Forwarded-For']='1.1.1.1, 2.2.2.2'; h['CF-Connecting-IP']='3.3.3.3'
  self.assertEqual(g.http_client_ip(h,'9.9.9.9',False),'9.9.9.9')
  self.assertEqual(g.http_client_ip(h,'9.9.9.9',True),'2.2.2.2')
  self.assertEqual(g.http_client_ip(h,'9.9.9.9',True,'CF-Connecting-IP'),'3.3.3.3')
  # The proxy's own address is never the visitor; nor is a line the visitor sent.
  self.assertEqual(g.http_client_ip(h,'9.9.9.9',True,'X-Real-IP'),'')
  h['X-Forwarded-For']='4.4.4.4'; self.assertEqual(g.http_client_ip(h,'9.9.9.9',True),'4.4.4.4')
  g.validate_discord({'client_ip_header':'X-Real-IP'})
  for bad in ('','X Real',5):
   with self.assertRaises(ValueError): g.validate_discord({'client_ip_header':bad})
 def test_stored_profile_name_beats_config_alias(self):
  s=self.state(); s['rules'][0]['profile']='mc'
  config=json.dumps({'profiles':{'Minecraft':{'preset':'minecraft-java','aliases':['mc']}}})
  _,captured,_,_=MainTests('test_unreserve').run_main(['off','--profile','mc'],s,inspect_value=live_for(s,self.TS),config_text=config)
  self.assertFalse(captured['s']['rules'][0]['enabled'])
 def test_renew_keeps_issue_time_and_never_creates(self):
  s=self.state(); s['allows'][0]['issued']=100; run=MainTests('test_unreserve').run_main
  _,captured,_,_=run(['allow','MC','8.8.8.8','--renew'],s,inspect_value=live_for(s,self.TS))
  self.assertEqual(captured['s']['allows'][0]['issued'],100)
  s['allows']=[]
  with self.assertRaisesRegex(ValueError,'No live allow'): run(['allow','MC','8.8.8.8','--renew'],s,inspect_value=live_for(s,self.TS))
 def test_stops_are_recorded_while_kernel_unavailable(self):
  for argv in (['unallow','MC','8.8.8.8'],['suspend']):
   with tempfile.TemporaryDirectory() as d:
    db=Path(d)/'rules.json'; db.write_text(json.dumps(self.state()))
    with patch.object(g,'DIR',Path(d)),patch.object(g,'DB',db),patch.object(g,'ts_ip',return_value=self.TS),\
         patch.object(g,'inspect',side_effect=RuntimeError('down')),patch.object(sys,'argv',['game-share']+argv):
     with self.assertRaisesRegex(RuntimeError,'was recorded'): g.main()
    self.assertEqual(json.loads(db.read_text())['allows'],[])


class ProfileRemovalTests(unittest.TestCase):
 state=DosbanRateTests.state
 def test_registered_port_is_closed_without_any_allow(self):
  rule='iifname != "lo" tcp dport 25565 counter drop'
  for mode in ('both','public','tailscale'):
   for enabled in (True,False):
    s=self.state(); s['allows']=[]; s['mode']=mode; s['rules'][0]['enabled']=enabled
    for guard in (True,False):
     r=g.render(s,'100.100.10.20',guard_only=guard)
     self.assertEqual(r.count(rule),2)  # ip and ip6
     self.assertNotIn('iifname != "tailscale0" ip saddr 8.8.8.8',r)
 def chain(self,text,family,name):
  return text.split(f'table {family} ')[1].split(f' chain {name} {{')[1].split('\n }')[0].splitlines()[2:]
 def test_ban_and_blocklist_cover_both_directions_without_any_allow(self):
  for allows in ([],self.state()['allows']):
   s=self.state(); s['allows']=allows; fwd=self.chain(g.render(s,'100.100.10.20'),'ip','forward')
   for name in ('ban','blocklist'):
    drops=[f'  iifname != "tailscale0" ip saddr @{name} counter drop',f'  oifname != "tailscale0" ip daddr @{name} counter drop']
    accept=min(i for i,l in enumerate(fwd) if l.endswith('accept'))
    for d in drops: self.assertLess(fwd.index(d),accept)
 def test_tailscale_accept_is_bound_to_the_tailscale_address(self):
  for l in self.chain(g.render(self.state(),'100.100.10.20'),'ip','forward'):
   if l.endswith('accept') and 'ifname "tailscale0"' in l: self.assertIn('ct original ip daddr 100.100.10.20',l)
 def test_replies_pass_before_port_drops(self):
  r=g.render(self.state(),'100.100.10.20'); reply='  ct direction reply counter accept'; drop=' tcp dport 25565 counter drop'
  for fam,name in (('ip','input'),('ip','forward'),('ip6','forward'),('ip6','input')):
   c=self.chain(r,fam,name)
   self.assertLess(c.index(reply),min(i for i,l in enumerate(c) if l.endswith(drop)),(fam,name))
 def test_ipv6_is_closed_the_same_way_in_every_mode(self):
  for mode in ('both','public','tailscale'):
   for guard in (True,False):
    s=self.state(); s['mode']=mode; r=g.render(s,'100.100.10.20',guard_only=guard)
    for fam in ('ip','ip6'):
     self.assertIn('  tcp dport 25565 counter drop',self.chain(r,fam,'forward'))
     self.assertIn('  iifname != "lo" tcp dport 25565 counter drop',self.chain(r,fam,'input'))
 def test_public_ipv6_is_dropped_entirely_except_in_tailscale_mode(self):
  rule='  iifname != { "tailscale0", "lo" } ip6 saddr != { fe80::/10, fc00::/7 } meta l4proto != ipv6-icmp counter drop'
  for mode,n in (('both',1),('public',1),('tailscale',0)):
   for guard in (True,False):
    s=self.state(); s['mode']=mode; r=g.render(s,'100.100.10.20',guard_only=guard)
    for name in ('input','forward'): self.assertEqual(self.chain(r,'ip6',name).count(rule),n)
  s=self.state(); s['rules']=[]; s['reserved']=[]; s['allows']=[]
  self.assertNotIn(rule,g.render(s,'100.100.10.20'))  # nothing registered: hands off
 def test_meters_forget_idle_addresses(self):
  # Without a timeout they fill up with every scanner that ever knocked.
  s=self.state(); s['dosban_ports']=None
  meters=[l for l in g.render(s,'100.100.10.20').splitlines() if ' meter ' in l]
  self.assertTrue(meters)
  for l in meters: self.assertRegex(l,r'meter \S+ \{ ip saddr timeout 60s limit rate over ')
 def test_meter_names_are_unique(self):
  s=self.state(); s['dosban_ports']=None
  names=[l.split(' meter ')[1].split()[0] for l in g.render(s,'100.100.10.20').splitlines() if ' meter ' in l]
  self.assertGreater(len(names),8); self.assertEqual(len(names),len(set(names)))
  for name in ('dosban',names[0]): self.assertIsNotNone(g.live_chains([{'set':{'family':'ip','table':g.TABLE,'name':name}}]))
  self.assertIsNone(g.live_chains([{'set':{'family':'ip','table':g.TABLE,'name':'dosban_other'}}]))
 def test_input_replies_pass_a_ban_but_not_the_blocklist(self):
  c=self.chain(g.render(self.state(),'100.100.10.20'),'ip','input')
  order=[next(i for i,l in enumerate(c) if x in l) for x in ('@blocklist','ct direction reply counter accept','@ban','tcp dport 25565')]
  self.assertEqual(order,sorted(order))
 def test_damaged_saved_sets_keep_what_is_usable(self):
  import tempfile
  with tempfile.TemporaryDirectory() as d,patch.object(g,'DIR',Path(d)):
   ok={'ip':'8.8.8.8','expires_at':None}
   (Path(d)/'ban-elements.json').write_text(json.dumps({'ban':[ok,5,None,['x'],{'ip':'bad'},{'ip':None},{'elem':None},{'ip':'8.8.4.4','expires_at':'soon'}],
     'blocklist':['5.5.5.0/24','5.5.6.0-5.5.7.1','x','1.2.3','1.2.3.4/33','999.1.1.1',{'prefix':5},7]}))
   got=g._load_persisted_set_elements(); self.assertEqual(got,{'ban':[ok],'blocklist':['5.5.5.0/24','5.5.6.0-5.5.7.1']})
   (Path(d)/'ban-history.json').write_text('{"history":{"8.8.8.8":3,"1.1.1.1":"x","bad":4,"1.0.0.1":NaN},"seen":{"8.8.8.8":null,"1.1.1.1":[1]},"manual":{"8.8.8.8":{"count":1,"until":2},"1.1.1.1":{"until":"x"}}}')
   self.assertEqual(g.load_ban_state(),{'history':{'8.8.8.8':3},'seen':{'8.8.8.8':None},'manual':{'8.8.8.8':{'count':1,'until':2}}})
 def test_global_target_and_loopback_are_never_banned(self):
  s=self.state(); s['allow_global_targets']=True; rev=g.fingerprint(s,'100.100.10.20'); s['rules'][0]['target']='8.8.4.4'; s['rules'][0]['enabled']=False
  for l in g.render(s,'100.100.10.20').splitlines():
   if 'add @ban' in l: self.assertIn('127.0.0.0/8, 8.8.4.4 }',l)
   if ('@ban counter' in l or '@blocklist counter' in l) and 'ifname != "' not in l: self.assertIn('iifname != { "tailscale0", "lo" }',l)
 def test_ban_of_ignored_address_is_lifted(self):
  with patch.object(g,'_load_persisted_set_elements',return_value={'ban':[{'ip':'8.8.8.8','expires_at':None},{'ip':'1.1.1.1','expires_at':None}]}),\
       patch.object(g,'load_ban_state',return_value={'history':{},'seen':{},'manual':{}}),patch.object(g,'unban_ip') as un:
   s=self.state(); g.lift_needless_bans(s); un.assert_not_called()
   s['ignore_ips']=['8.8.8.8','9.9.9.9']; g.lift_needless_bans(s); un.assert_called_once_with('8.8.8.8')
 def test_cut_out(self):
  self.assertEqual(g.cut_out(['8.8.8.0/24','9.9.9.9','1.1.1.0-1.1.2.5'],['8.8.8.8','9.9.9.9','1.1.1.0','1.1.2.5','8.8.8.255']),
                   ['8.8.8.0-8.8.8.7','8.8.8.9-8.8.8.254','1.1.1.1-1.1.2.4'])
  self.assertEqual(g.cut_out(['8.8.8.0/30'],['8.8.8.1','8.8.8.2']),['8.8.8.0','8.8.8.3'])
  self.assertEqual(g.cut_out(['8.8.8.0/24'],['8.8.9.1']),['8.8.8.0/24'])
  self.assertEqual(g.cut_out(['junk','a-b','8.8.8.8'],['8.8.8.8']),['junk','a-b'])
 def test_blocklist_exempt_survives_restore_and_update(self):
  import tempfile
  with tempfile.TemporaryDirectory() as d,patch.object(g,'DIR',Path(d)),patch.object(g,'nft_script',return_value='') as nft:
   live={'blocklist':[{'prefix':{'addr':'8.8.8.0','len':30}},'9.9.9.9']}
   g._persist_set_elements(live)
   self.assertTrue(g.blocklisted('8.8.8.1',{'rules':[]}))
   with patch.object(g,'dump_set_elements',return_value=live): g.exempt_from_blocklist('8.8.8.1')
   self.assertIn('{ 8.8.8.0, 8.8.8.2-8.8.8.3, 9.9.9.9 }',nft.call_args[0][0])
   self.assertFalse(g.blocklisted('8.8.8.1',{'rules':[]})); self.assertTrue(g.blocklisted('8.8.8.2',{'rules':[]}))
   g.load_tables('',g.set_elements({'blocklist':['8.8.8.1','9.9.9.9']})); self.assertIn('{ 9.9.9.9 }',nft.call_args[0][0])
   g.update_blocklist(uniq=['8.8.8.0/31']); self.assertIn('{ 8.8.8.0 }',nft.call_args[0][0])
   with self.assertRaises(ValueError): g.exempt_from_blocklist('8.8.8.2',remove=True)
   g.exempt_from_blocklist('8.8.8.1',remove=True); self.assertEqual(g.blocklist_exempt(),set())
   g.update_blocklist(uniq=['8.8.8.0/31']); self.assertIn('{ 8.8.8.0/31 }',nft.call_args[0][0])
   with patch.object(g,'dump_set_elements',return_value={}),patch.object(g,'inspect',return_value=[]):
    with self.assertRaisesRegex(RuntimeError,'run apply'): g.exempt_from_blocklist('8.8.8.1')
   for bad in ('["8.8.8.1"','{}'):
    (Path(d)/g.BLOCKLIST_EXEMPT_FILE).write_text(bad); self.assertEqual(g.blocklist_exempt(),set())
    with self.assertRaisesRegex(ValueError,'Cannot read'): g.exempt_from_blocklist('8.8.8.2')
    self.assertEqual((Path(d)/g.BLOCKLIST_EXEMPT_FILE).read_text(),bad)
 def test_lan_ban_exempt(self):
  s=self.state(); off=g.render(s,'100.100.10.20'); rev=g.fingerprint(s,'100.100.10.20')
  s['lan_ban_exempt']=False; self.assertEqual(g.render(s,'100.100.10.20'),off)
  s['lan_ban_exempt']=True; self.assertNotEqual(g.fingerprint(s,'100.100.10.20'),rev)
  text=g.render(s,'100.100.10.20')
  for chain in ('prerouting','input'):
   for l in self.chain(text,'ip',chain):
    if '@ban counter' in l or '@blocklist' in l: self.assertIn('ip saddr != { 10.0.0.0/8,',l)
  fwd=[l for l in self.chain(text,'ip','forward') if '@ban' in l or '@blocklist' in l]
  for l in fwd: self.assertRegex(l,r'(ip [sd]addr) @\w+ \1 != \{ 10\.0\.0\.0/8,')  # a listed LAN address
  self.assertEqual(len(fwd),8)  # the target server itself is not exempt
  self.assertEqual(sum('192.168.0.0-192.168.1.99, 192.168.1.101-192.168.255.255' in l for l in fwd),4)
  self.assertEqual(sum('ct state invalid,untracked' in l for l in fwd),4)
 def test_one_unauthorised_packet_does_not_ban(self):
  for l in g.render(self.state(),'100.100.10.20').splitlines():
   if 'add @ban' in l: self.assertRegex(l,r'limit rate over|ct count over')
 def test_lan_is_never_banned(self):
  s=self.state(); s['ignore_ips']=['192.168.1.5','8.8.4.4']
  for l in g.render(s,'100.100.10.20').splitlines():
   if 'add @ban' in l: self.assertIn('ip saddr != { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16, 0.0.0.0/8, 127.0.0.0/8, 8.8.4.4 }',l)
  with patch.object(g,'_load_persisted_set_elements',return_value={}),patch.object(g,'nft_script',return_value='') as nft:
   g.load_tables('',g.set_elements({'ban':[{'ip':'192.168.1.5','expires_at':None},{'elem':{'val':'10.0.0.9','timeout':9}},{'ip':'8.8.8.8','expires_at':None}]}))
  self.assertEqual(nft.call_args[0][0].count('8.8.8.8'),1); self.assertNotIn('192.168',nft.call_args[0][0]); self.assertNotIn('10.0.0.9',nft.call_args[0][0])
 def test_bans_only_judge_traffic_to_this_host(self):
  for l in g.render(self.state(),'100.100.10.20').splitlines():
   if 'add @ban' in l: self.assertIn('fib daddr type local',l)
 def test_rule_order_and_older_layout(self):
  s=self.state(); ts='100.100.10.20'; live=live_for(s,ts); self.assertTrue(g.matches(live,s,ts))
  fwd=[i for i,x in enumerate(live) if x.get('rule',{}).get('family')=='ip' and x['rule']['chain']=='forward']
  swapped=list(live); swapped[fwd[0]],swapped[fwd[-1]]=live[fwd[-1]],live[fwd[0]]
  self.assertFalse(g.matches(swapped,s,ts))
  # 6.34 had no IPv6 forwarding, and versions before only an input chain.
  for names in (('postrouting','output'),('postrouting','output','prerouting','forward')):
   old=[x for x in live if not any(x.get(k,{}).get('family')=='ip6' and x[k].get('name',x[k].get('chain')) in names for k in ('chain','rule'))]
   self.assertTrue(g.is_ours(old)); self.assertFalse(g.matches(old,s,ts))
 def test_del_and_boot_cleanup_end_allows(self):
  s=self.state(); g.mutate(s,argparse.Namespace(cmd='del',ids=['1'],profile=None)); self.assertEqual(s['allows'],[])
  self.assertIn('ct original proto-dst 25565 counter drop',g.render(s,'100.100.10.20'))
  s=self.state(); s['rules'][0]['expires']=1; g.apply_expiry(s,1000,boot=True)
  self.assertEqual((s['rules'],s['allows']),([],[]))
 def test_allows_kept_while_profile_has_rules(self):
  s=self.state(); s['next_id']=3; s['reserved'].append(['udp',1]); s['rules'].append(dict(s['rules'][0],id=2,proto='udp',port=1))
  g.mutate(s,argparse.Namespace(cmd='del',ids=['1'],profile=None)); self.assertEqual(len(s['allows']),1)


class PortConflictTests(unittest.TestCase):
 state=DosbanRateTests.state
 @staticmethod
 def dport(proto,right,op='=='): return {'match':{'op':op,'left':{'payload':{'protocol':proto,'field':'dport'}},'right':right}}
 XT={'xt':{'type':'target','name':'DNAT'}}
 def warn(self,*exprs,enabled=False):
  s=self.state(); s['rules'][0]['enabled']=enabled
  rules=[{'rule':{'family':'ip','table':'nat','chain':'DOCKER','handle':i,'expr':e}} for i,e in enumerate(exprs)]
  with patch.object(g,'run',side_effect=lambda a,*_: '' if a[0]=='ss' else json.dumps({'nftables':rules})):
   return g.external_warnings(s,'100.100.10.20')
 def test_overlap_reported_per_port_even_while_off(self):
  for expr in ([self.dport('tcp',25565),self.XT],[self.dport('tcp',{'range':[25000,26000]}),{'dnat':{'addr':'10.0.0.2'}}],
               [self.dport('tcp',{'set':[1,{'range':[25565,25566]}]}),{'redirect':{'port':1}}],[self.dport('th',25565),{'dnat':{}}]):
   w=self.warn(expr); self.assertEqual(len(w),1); self.assertIn('Port conflict: tcp/25565',w[0]); self.assertIn("'DOCKER'",w[0])
 def test_no_false_conflicts(self):
  loop={'match':{'op':'==','left':{'payload':{'protocol':'ip','field':'daddr'}},'right':'127.0.0.1'}}
  self.assertEqual(self.warn([self.dport('udp',25565),self.XT],[self.dport('tcp',80),self.XT],[loop,self.dport('tcp',25565),self.XT],enabled=True),[])
 def test_unreadable_ports_fall_back_to_manual_check(self):
  exprs=([{'xt':{'type':'match','name':'multiport'}},self.XT],[self.dport('tcp',53,'!='),self.XT],[{'dnat':{'addr':{'map':{}}}}])
  w=self.warn(*exprs,enabled=True); self.assertEqual(len(w),3); self.assertTrue(all('manual overlap check' in x for x in w))
 def test_boot_hook_warns(self):
  s=self.state()
  # run_main patches this too and unwinds first-in-first-out: restore it here.
  self.addCleanup(setattr,g,'external_warnings',g.external_warnings)
  noisy=patch.object(g,'external_warnings',return_value=['Port conflict: x','External NAT rule'])
  for argv,expected in ((['expire','--boot'],True),(['expire'],False)):
   err=MainTests('test_unreserve').run_main(argv,s,inspect_value=None,extra_patches=(noisy,))[1]['stderr']
   self.assertEqual('Port conflict: x' in err,expected); self.assertNotIn('External NAT',err)
 def test_profile_can_turn_the_warning_off(self):
  s=self.state(); off={'profiles':{'MC':{'preset':'p','warn_port_conflict':False}}}
  rules={'nftables':[{'rule':{'family':'ip','table':'nat','chain':'D','expr':[self.dport('tcp',25565),self.XT]}}]}
  warn=lambda cfg: g.external_warnings(s,'100.100.10.20',cfg)
  before=g.render(s,'100.100.10.20')
  with patch.object(g,'run',side_effect=lambda a,*_: '' if a[0]=='ss' else json.dumps(rules)):
   self.assertEqual(warn(off),[])
   self.assertEqual(len(warn({'profiles':{'MC':{'preset':'p'}}})),1)
   s['next_id']=3; s['rules'].append(dict(s['rules'][0],id=2,profile='Other',enabled=False))
   self.assertEqual(len(warn(off)),1)  # shared with a profile that still warns
  self.assertEqual(before,g.render(self.state(),'100.100.10.20'))
  for bad in ('no',0,None):
   with tempfile.TemporaryDirectory() as d, self.assertRaisesRegex(ValueError,'warn_port_conflict'):
    p=Path(d)/'c.json'; p.write_text(json.dumps({'profiles':{'MC':{'preset':'p','warn_port_conflict':bad}}})); g.read_config(p)


class PublicIpTests(unittest.TestCase):
 def test_daddr_must_belong_to_this_host(self):
  s=DosbanRateTests('test_default_200_burst_400').state(); run=MainTests('test_unreserve').run_main
  argv=['allow','MC','8.8.8.8','--daddr','9.9.9.9']; live=live_for(s,'100.100.10.20')
  with patch.object(g,'run',return_value='[{"dst":"9.9.9.9","gateway":"10.0.0.1"}]'), self.assertRaisesRegex(ValueError,'1:1 NAT'):
   run(argv,s,inspect_value=live)
  for out in ('[{"type":"local"}]','oops'):  # local, or cannot tell
   with patch.object(g,'run',return_value=out):
    self.assertEqual(run(argv,s,inspect_value=live)[1]['s']['allows'][0]['daddr'],'9.9.9.9')


class PardonTests(unittest.TestCase):
 IP='8.8.8.8'
 def setUp(self):
  d=tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
  for p in (patch.object(g,'DIR',Path(d.name)),patch.object(g.subprocess,'run')): p.start(); self.addCleanup(p.stop)
  g.BAN_HISTORY.clear(); self.addCleanup(g.BAN_HISTORY.clear)
 def auto(self,n):
  g.save_ban_state({'history':{self.IP:n},'seen':{self.IP:time.time()+99}})
  g._persist_set_elements({'ban':[{'ip':self.IP,'expires_at':int(time.time())+99}]})
 def saved(self): return g._load_persisted_set_elements().get('ban',[])
 def test_automatic_ban_is_lifted_and_forgotten(self):
  self.auto(2); self.assertTrue(g.pardon_ip(self.IP))
  self.assertEqual((g.load_ban_state()['history'],self.saved()),({},[]))
 def test_permanent_ban_stays(self):
  self.auto(3); self.assertFalse(g.pardon_ip(self.IP)); self.assertTrue(self.saved())
 def test_own_unallow_is_undone_by_a_new_link(self):
  with patch.object(g,'nft_script',return_value=''):
   for _ in range(4): g.BAN_HISTORY.clear(); g.ban_ip(self.IP); self.assertTrue(g.pardon_ip(self.IP))  # never adds up
  self.assertEqual(g.load_ban_state(),{'history':{},'seen':{},'manual':{}})
 def test_admin_allow_lifts_a_revoke_but_not_a_permanent_ban(self):
  with patch.object(g,'nft_script',return_value=''): g.ban_ip(self.IP,True)
  self.assertFalse(g.pardon_ip(self.IP)); self.assertTrue(g.pardon_ip(self.IP,by_admin=True)); self.assertTrue(g.pardon_ip(self.IP))
  self.auto(3); self.assertFalse(g.pardon_ip(self.IP,by_admin=True))
 def test_revoke_ban_stays_and_keeps_counting(self):
  with patch.object(g,'nft_script',return_value=''): g.ban_ip(self.IP,True)
  self.assertFalse(g.pardon_ip(self.IP))
  state=g.load_ban_state(); state['manual'][self.IP]['until']=1; state['history'][self.IP]=2; g.save_ban_state(state)
  self.assertTrue(g.pardon_ip(self.IP)); self.assertEqual(g.load_ban_state()['history'],{self.IP:1})
  g.unban_ip(self.IP); self.assertEqual(g.load_ban_state(),{'history':{},'seen':{},'manual':{}})


class BanEndsAllowTests(unittest.TestCase):
 TS='100.100.10.20'
 def state(self): return DosbanRateTests('test_default_200_burst_400').state()
 def live(self,s,ips): return live_for(s,self.TS)+[{'set':{'family':'ip','table':g.TABLE,'name':'allowed','elem':[{'elem':{'val':i,'timeout':9,'expires':5}} for i in ips]}}]
 def test_every_ban_rule_removes_the_allow_first(self):
  lines=[l for l in g.render(self.state(),self.TS).splitlines() if 'add @ban' in l]
  self.assertGreater(len(lines),2)
  for l in lines: self.assertLess(l.index('delete @allowed'),l.index('add @ban'))
 def test_kernel_removal_reaches_the_saved_state(self):
  s=self.state(); self.assertEqual(g.reconcile_allows(s,self.live(s,['8.8.8.8'])),[]); self.assertEqual(len(s['allows']),1)
  run=MainTests('test_unreserve').run_main
  for argv in (['sync-bans'],['expire'],['apply']):
   s=self.state(); captured=run(argv,s,inspect_value=self.live(s,[]))[1]
   self.assertEqual(captured['s']['allows'],[],argv)
  with self.assertRaisesRegex(ValueError,'No live allow'):
   s=self.state(); run(['allow','MC','8.8.8.8','--renew'],s,inspect_value=self.live(s,[]))
 def test_mismatched_table_proves_nothing(self):
  s=self.state(); live=self.live(s,[]); s['rules'][0]['target']='192.168.1.101'
  self.assertEqual(len(MainTests('test_unreserve').run_main(['apply'],s,inspect_value=live)[1]['s']['allows']),1)
 def test_wakeup_is_capped_only_while_someone_is_allowed(self):
  s=self.state(); now=int(time.time())
  self.assertLessEqual(g.next_wakeup(s),now+1801)
  s['allows']=[]; self.assertIsNone(g.next_wakeup(s))
  s['rules'][0]['expires']=now+9999; self.assertEqual(g.next_wakeup(s),now+9999)


class CompatModeTests(unittest.TestCase):
 TS='100.100.10.20'
 def check(self,s,reject):
  def run(argv,data=None):
   if reject(data): raise RuntimeError('unsupported')
   return ''
  err=io.StringIO()
  with patch.object(g,'run',side_effect=run),redirect_stderr(err): return g.checked_batch(s,self.TS,None),err.getvalue()
 def state(self): return DosbanRateTests('test_default_200_burst_400').state()
 def test_falls_back_and_recovers(self):
  s=self.state(); full=g.fingerprint(s,self.TS)
  data,err=self.check(s,lambda d:'delete @allowed' in d)
  self.assertNotIn('delete @allowed',data); self.assertIn('add @ban',data); self.assertIn('compatibility',err)
  self.assertTrue(s['ban_compat']); self.assertNotEqual(full,g.fingerprint(s,self.TS))
  self.assertIn(g.fingerprint(s,self.TS),data)
  data,err=self.check(s,lambda d:False)  # after an upgrade
  self.assertIn('delete @allowed',data); self.assertEqual(err,''); self.assertNotIn('ban_compat',s)
 def test_other_errors_are_not_hidden(self):
  s=self.state()
  with self.assertRaisesRegex(RuntimeError,'unsupported'): self.check(s,lambda d:True)
  self.assertNotIn('ban_compat',s)


class UnallowTests(unittest.TestCase):
 def run_it(self,*argv,**state):
  s=DosbanRateTests('test_default_200_burst_400').state(); s['allows'].append({'profile':'Other','ip':'8.8.8.8','expires':9999999999}); s.update(state)
  self.addCleanup(g.IGNORE_IPS.clear); g.IGNORE_IPS.clear()
  with patch.object(g,'ban_ip') as ban:
   captured=MainTests('test_unreserve').run_main(['unallow',*argv],s,inspect_value=live_for(s,'100.100.10.20'))[1]
  return [c.args[0] for c in ban.call_args_list],[a['profile'] for a in captured['s']['allows']]
 def test_ip_is_banned_like_on_discord(self):
  self.assertEqual(self.run_it('MC','8.8.8.8'),(['8.8.8.8'],[]))
  self.assertEqual(self.run_it('MC','8.8.8.8',ignore_ips=['8.8.8.8']),([],['Other']))
 def test_mistyped_arguments_are_reported(self):
  for argv in (['8.8.8.8'],['MC','8.8.8.08'],['MC','x']):
   with self.subTest(argv), self.assertRaises(ValueError): self.run_it(*argv)
  s=DosbanRateTests('test_default_200_burst_400').state()
  for argv in (['Typo','8.8.8.8'],['MC','8.8.4.4'],['Typo']):
   out=MainTests('test_unreserve').run_main(['unallow',*argv],copy.deepcopy(s),inspect_value=live_for(s,'100.100.10.20'))[1]
   self.assertIn('no such allow',out['stderr'])
 def test_no_ban_cases(self):
  self.assertEqual(self.run_it('MC','8.8.8.8','--no-ban'),([],['Other']))
  self.assertEqual(self.run_it('MC'),([],['Other']))
  self.assertEqual(self.run_it(),([],[]))
  self.assertEqual(self.run_it('MC','8.8.4.4')[0],[])  # had no allow
 def test_allow_lifts_the_ban(self):
  s=DosbanRateTests('test_default_200_burst_400').state()
  def run(pardoned,*extra):
   with patch.object(g,'pardon_ip',return_value=pardoned) as p:
    out=MainTests('test_unreserve').run_main(['allow','MC','8.8.8.8',*extra],copy.deepcopy(s),inspect_value=live_for(s,'100.100.10.20'))[1]
   return p.call_args,out
  call,out=run(True); self.assertTrue(call.kwargs['by_admin']); self.assertNotIn('still banned',out['stderr'])
  call,out=run(False,'--link'); self.assertFalse(call.kwargs['by_admin']); self.assertIn('still banned',out['stderr'])
  self.assertIsNone(run(True,'--renew')[0])
 def test_allow_survives_a_ban_from_this_very_second(self):
  s=DosbanRateTests('test_default_200_burst_400').state()
  def banned(state_dict=None,**_): state_dict['allows']=[]; return {'removed_allows':[]}
  with patch.object(g,'pardon_ip',return_value=True),patch.object(g,'sync_ban_history',banned):
   out=MainTests('test_unreserve').run_main(['allow','MC','8.8.8.8'],s,inspect_value=live_for(s,'100.100.10.20'))[1]
  self.assertEqual([a['ip'] for a in out['s']['allows']],['8.8.8.8'])


class RuleOrderTests(unittest.TestCase):
 def test_allow_then_ban_then_default_drop(self):
  s=DosbanRateTests('test_default_200_burst_400').state()
  pre=g.render(s,'100.100.10.20').split('chain prerouting')[1].split('chain postrouting')[0]
  order=[pre.index(x) for x in ('@ban counter drop','ct count over 50','ip saddr 8.8.8.8 tcp dport 25565 ip saddr @allowed counter dnat',
         'fib daddr type local tcp dport 25565 counter drop')]
  self.assertEqual(order,sorted(order))


class SetPersistenceTests(unittest.TestCase):
 def test_dump_keeps_saved_blocklist_when_kernel_set_is_empty(self):
  def fake(argv,**kw):
   elem=[{'elem':{'val':'8.8.8.8','timeout':3600,'expires':60}}] if argv[-1]=='ban' else []
   return subprocess.CompletedProcess(argv,0,json.dumps({'nftables':[{'set':{'name':argv[-1],'elem':elem}}]}),'')
  with tempfile.TemporaryDirectory() as d, patch.object(g,'DIR',Path(d)):
   g._persist_set_elements({'blocklist':['5.5.5.0/24']})
   with patch.object(g.subprocess,'run',fake): g.dump_set_elements()
   saved=g._load_persisted_set_elements()
  self.assertEqual(saved['blocklist'],['5.5.5.0/24']); self.assertEqual(saved['ban'][0]['ip'],'8.8.8.8')


class ProfileMoveTests(unittest.TestCase):
 def test_moving_the_last_rule_ends_the_allows_of_the_old_profile(self):
  s={'next_id':3,'reserved':[['tcp',1000],['tcp',1001]],'rules':[{'id':i,'name':'','proto':'tcp','port':999+i,'target':'192.168.1.2','target_port':1,'enabled':True,'profile':'A'} for i in (1,2)],
     'allows':[{'profile':'A','ip':'8.8.8.8','issued':1,'expires':int(time.time())+999}]}
  for ids,left in (('1',1),('1 2',0)):
   _,got,_,_=LeakFix631Tests.run_main(self,['profile','B',*ids.split()],copy.deepcopy(s),inspect_value=live_for(s,'100.100.10.20'))
   self.assertEqual(len(got['s']['allows']),left)


class PermanentListTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.d=Path(self.tmp.name)
  self.nft=[]
  for p in (patch.object(g,'DIR',self.d),patch.object(g,'BAN_HISTORY',{}),patch.object(g,'inspect',lambda:None),
            patch.object(g,'nft_script',lambda t,timeout=60:self.nft.append(t) or ''),
            patch.object(g.subprocess,'run',lambda *a,**k:subprocess.CompletedProcess(a,1,'',''))):
   p.start(); self.addCleanup(p.stop)
  self.s={'rules':[]}
 def test_cut_out_networks_matches_a_model(self):
  import random,ipaddress
  r=random.Random(5); ip=lambda n:str(ipaddress.IPv4Address(0x08080800+n))
  def members(parts): return {x for p in parts for x in range(g._bounds(p)[0],g._bounds(p)[1]+1)}
  def pick():
   k=r.choice('inr')
   if k=='i': return ip(r.randrange(64))
   if k=='n': b=r.randrange(27,33); return f'{ip(r.randrange(64)&-(1<<(32-b)))}/{b}'
   a,b=sorted(r.sample(range(64),2)); return f'{ip(a)}-{ip(b)}'
  for _ in range(3000):
   parts=[pick() for _ in range(r.randrange(4))]; holes=[pick() for _ in range(r.randrange(5))]
   self.assertEqual(members(g.cut_out(parts,holes)),members(parts)-members(holes),(parts,holes))
 def test_third_ban_is_written_down_and_outlives_the_history(self):
  with redirect_stderr(io.StringIO()):
   for _ in range(2): g.ban_ip('8.8.8.8')
   self.assertEqual(g.permanent_list(),{}); g.ban_ip('8.8.8.8'); self.assertEqual(g.permanent_list(),{'8.8.8.8':'ban'})
   (self.d/g.BAN_STATE_FILE).unlink(); g.BAN_HISTORY.clear()
   self.assertIn({'ip':'8.8.8.8','expires_at':None},g._load_persisted_set_elements()['ban'])
   self.assertFalse(g.pardon_ip('8.8.8.8',True))
   # Replies to this host must keep working: never in the blocklist set.
   self.assertEqual(g.with_permanent([],self.s),[])
   g.unban_ip('8.8.8.8'); self.assertEqual(g.permanent_list(),{}); self.assertFalse(g._load_persisted_set_elements().get('ban'))
 def test_older_permanent_bans_are_added(self):
  g.save_ban_state({'history':{'8.8.8.8':3,'8.8.4.4':1},'seen':{},'manual':{}}); g.sync_ban_history([])
  self.assertEqual(g.permanent_list(),{'8.8.8.8':'ban'})
 def test_block_and_remove(self):
  self.assertEqual(g.block_address('8.8.8.9',self.s),'8.8.8.9'); g.block_address('9.9.9.7/24',self.s)
  self.assertEqual(g.permanent_list(),{'8.8.8.9/32':'manual','9.9.9.0/24':'manual'})
  self.assertTrue(g.blocklisted('9.9.9.50',self.s)); g.block_address('9.9.9.0/24',self.s,True); self.assertFalse(g.blocklisted('9.9.9.50',self.s))
  self.assertTrue(g.blocklisted('8.8.8.9',self.s))
  for bad in ('192.168.1.1','0.0.0.0/0','8.0.0.0/7','100.64.0.1','127.0.0.1','x','2001:db8::1'):
   with self.assertRaises(ValueError,msg=bad): g.block_address(bad,self.s)
  with self.assertRaises(ValueError): g.block_address('9.9.9.0/24',self.s,True)
  self.assertIn('block 8.8.8.9 --remove',g.unblock_hint('8.8.8.9')); self.assertIn('blocklist-exempt',g.unblock_hint('9.9.9.9'))
  (self.d/g.BLOCKLIST_EXEMPT_FILE).write_text('["8.8.8.8"]')
  with self.assertRaises(ValueError): g.block_address('8.8.8.8',self.s)
 def test_remove_lifts_a_permanent_ban(self):
  g.save_ban_state({'history':{'8.8.8.8':3},'seen':{},'manual':{}}); g.sync_ban_history([])
  g.block_address('8.8.8.8',self.s,True); self.assertEqual(g.permanently_banned(),set())
 def test_damaged_file_is_neither_fatal_nor_overwritten(self):
  f=self.d/g.PERMANENT_FILE
  for bad in ('{','[]'):
   f.write_text(bad)
   with redirect_stderr(io.StringIO()):
    self.assertEqual(g.permanent_list(),{}); g.record_permanent(['8.8.8.8']); g.unban_ip('8.8.8.8')
    with self.assertRaises(ValueError): g.block_address('8.8.8.8',self.s)
   self.assertEqual(f.read_text(),bad)
  f.write_text('{"8.8.8.8":"ban","x":"ban","10.0.0.0/8":"manual","9.9.9.9/32":5}'); self.assertEqual(g.permanent_list(),{'8.8.8.8':'ban'})
 def test_crawlers(self):
  with patch.object(g,'crawler_nets',REAL_CRAWLER_NETS):
   shipped=g.crawler_nets({}); self.assertEqual(set(shipped),set(g.CRAWLER_FEEDS)); self.assertTrue(all(v['nets'] for v in shipped.values()))
   net=shipped['openai-gptbot']['nets'][0]; ip=net.split('/')[0]
   self.assertIn(net,g.with_permanent([],{'rules':[]}))
   self.assertEqual(g.with_permanent([net,'8.8.8.8'],{'rules':[],'block_crawlers':False}),['8.8.8.8'])
   # A newer download replaces its source only; an older or damaged one does not.
   mine=self.d/g.CRAWLER_FILE.name
   for fetched,used in ((10**11,True),(1,False)):
    mine.write_text(json.dumps({'sources':{'bing':{'fetched':fetched,'nets':['8.8.8.0/24','10.0.0.0/8','9.0.0.0/8']}}}))
    now=g.crawler_nets({}); self.assertEqual(now['bing']['nets']==['8.8.8.0/24'],used); self.assertEqual(now['apple'],shipped['apple'])
   mine.write_text('{')
   with redirect_stderr(io.StringIO()): self.assertEqual(g.crawler_nets({}),shipped)
 def test_failed_crawler_source_keeps_the_others(self):
  import urllib.request
  class R(io.BytesIO): pass
  def fake(req,timeout):
   self.assertNotIn('Python',req.get_header('User-agent'))
   if 'bing' in req.full_url: raise OSError('down')
   if 'apple' in req.full_url: return R(b'{"prefixes":[{"ipv4Prefix":"0.0.0.0/1"}]}')
   return R(b'{"prefixes":[{"ipv4Prefix":"8.8.8.0/24"},{"ipv6Prefix":"2001:db8::/32"}]}')
  with patch.object(urllib.request,'urlopen',fake),redirect_stderr(io.StringIO()) as err: got=g.fetch_crawlers()
  self.assertEqual(set(g.CRAWLER_FEEDS)-set(got),{'bing','apple'}); self.assertEqual(got['mistral']['nets'],['8.8.8.0/24']); self.assertEqual(err.getvalue().count('keeping'),2)


class BotHttpTests(unittest.TestCase):
 """run_bot with a stand-in discord module and the real HTTP endpoint."""
 longest_sleep=None
 def run_bot(self,body,allow_rc=0,allow_out='',answers=None,saved=None,top=None,**disc):
  # answers: op -> (returncode, stdout) of the helper; saved: state left by an earlier run.
  import asyncio,socket,types
  from unittest.mock import MagicMock
  with socket.socket() as sock: sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
  commands={}
  def command(name,**_):
   return lambda f: commands.setdefault(name,f)
  d=types.ModuleType('discord'); d.app_commands=types.SimpleNamespace(
   CommandTree=lambda c: types.SimpleNamespace(command=command,add_command=lambda x:None,error=lambda f: commands.setdefault('error',f),
    sync=getattr(getattr(self,'tree',None),'sync',None),copy_global_to=getattr(getattr(self,'tree',None),'copy_global_to',None)),
   Group=lambda **k: types.SimpleNamespace(command=command),describe=lambda **k:(lambda f:f))
  for n in ('VoiceChannel','Role','TextChannel','User','Object'): setattr(d,n,object)
  d.Intents=MagicMock(); d.MemberCacheFlags=MagicMock(); d.Status=types.SimpleNamespace(offline='offline'); d.Object=lambda id: ('guild',id)
  calls=[]
  def fake_run(argv,**kw):
   # The bot may start nothing but its helper.
   self.assertEqual(argv,['HELPER']); req=json.loads(kw['input']); calls.append(req)
   time.sleep(0.2 if req['op']=='allow' else 0)
   if req['op'] in (answers or {}):
    a=answers[req['op']]; rc,out=a(req) if callable(a) else a
    return types.SimpleNamespace(returncode=rc,stdout=out,stderr='')
   return types.SimpleNamespace(returncode=allow_rc if req['op']=='allow' else 0,stdout=allow_out if req['op']=='allow' else '',stderr='')
  def invoke(name,uid=7,guild=None,**kw):
   sent=[]
   async def send(text,**kw):
    sent.append(text)
    if '?token=' in text: self.assertTrue(kw['suppress_embeds'] and kw['ephemeral']); self.assertRegex(text,r'<http\S+>$')
   async def defer(**_): pass
   i=types.SimpleNamespace(user=types.SimpleNamespace(id=uid,roles=[]),channel_id=1,guild_id=guild,is_expired=lambda:True,
    response=types.SimpleNamespace(send_message=send,defer=defer,is_done=lambda:False),followup=types.SimpleNamespace(send=send))
   asyncio.run(commands[name](i,**kw)); return sent[-1]
  invoke.commands=commands
  with tempfile.TemporaryDirectory() as tmp:
   cfg=Path(tmp)/'config.json'
   cfg.write_text(json.dumps({'profiles':{'MC':{'preset':'p'}},'discord':dict(
    {'public_base_url':f'http://127.0.0.1:{port}','http_port':port,'token':'t','admin_user_ids':[7]},**disc),**(top or {})}))
   if saved is not None: (Path(tmp)/'bot-tokens.json').write_text(json.dumps(saved)); (Path(tmp)/'bot-tokens.json').chmod(0o600)
   client=MagicMock(); d.Client=lambda **k: client
   client.run.side_effect=lambda token: body(invoke,calls,cfg)
   # The endpoint and its watcher would outlive the test: end both with it.
   import http.server
   servers=[]; ended=[]
   class Server(http.server.ThreadingHTTPServer):
    def __init__(self,*a,**k): super().__init__(*a,**k); servers.append(self)
    def serve_forever(self): super().serve_forever(0.01)  # shutdown() waits for this
   class Clock:
    def __getattr__(self,name): return getattr(time,name)
    def sleep(self,s):
     until=time.monotonic()+(min(s,self.longest) if self.longest else s)
     while time.monotonic()<until and not ended: REAL_SLEEP(0.01)
     if ended: raise SystemExit
   clock=Clock(); clock.longest=self.longest_sleep; self.addCleanup(ended.append,1)
   with patch.object(g,'time',clock),patch.object(http.server,'ThreadingHTTPServer',Server),patch.dict(sys.modules,{'discord':d}),patch.object(g,'DIR',Path(tmp)/'root-only'),patch.object(g,'BOT_DIR',Path(tmp)),\
        patch.object(g,'helper_command',lambda: ['HELPER']),patch.object(g.subprocess,'run',fake_run):
    try: g.run_bot(cfg)
    finally:
     ended.append(1)
     for x in servers:
      if x.fileno()!=-1: x.shutdown(); x.server_close()
   self.assertFalse((Path(tmp)/'root-only').exists())  # never touches root's state
   self.assertEqual((Path(tmp)/'bot-tokens.json').stat().st_mode&0o777,0o600)
   client.run.assert_called_once()
 @staticmethod
 def get(url,ip='8.8.8.8'):
  import urllib.request,urllib.error
  # Like a visitor: open the page, press the button.
  try:
   with urllib.request.urlopen(urllib.request.Request(url,headers={'X-Forwarded-For':ip}),timeout=5) as r:
    if b'method="post"' not in r.read(): return r.status
   with urllib.request.urlopen(urllib.request.Request(url,data=b'',headers={'X-Forwarded-For':ip}),timeout=5) as r: return r.status
  except urllib.error.HTTPError as e: return e.code
 def test_link_redeemed_once_even_when_raced(self):
  from concurrent.futures import ThreadPoolExecutor
  def body(invoke,calls,cfg):
   url=invoke('allow',profile='MC').split(': ',1)[1].strip('<>')
   with ThreadPoolExecutor(4) as pool: codes=sorted(pool.map(self.get,[url]*4))
   self.assertEqual(codes,[200,403,403,403])
   self.assertEqual([c for c in calls if c['op']=='allow'],[{'op':'allow','profile':'MC','ip':'8.8.8.8'}])
   self.assertIn('1件',invoke('unallow')); self.assertIn({'op':'revoke','profile':'MC','ip':'8.8.8.8','own':True},calls)
  self.run_bot(body,trust_forwarded_for=True)
 def test_failed_redeem_keeps_link(self):
  def body(invoke,calls,cfg):
   url=invoke('allow',profile='MC').split(': ',1)[1].strip('<>')
   self.assertEqual([self.get(url),self.get(url)],[403,403])
   self.assertEqual(sum(c['op']=='allow' for c in calls),2)
  self.run_bot(body,allow_rc=1)
 def test_visitor_learns_about_a_remaining_ban(self):
  import urllib.request
  for out,text in (('OK: allow\n','ゲームに接続できます'),('OK: allow\n'+g.STILL_BANNED+'\n','BAN中')):
   def body(invoke,calls,cfg):
    url=invoke('allow',profile='MC').split(': ',1)[1].strip('<>')
    with urllib.request.urlopen(url,data=b'',timeout=5) as r: self.assertIn(text,r.read().decode())
   self.run_bot(body,allow_out=out)
 def test_ipv6_visitor_keeps_link(self):
  def body(invoke,calls,cfg):
   url=invoke('allow',profile='MC').split(': ',1)[1].strip('<>')
   self.assertEqual(self.get(url,'2001:db8::1'),400); self.assertEqual(calls,[])
   self.assertEqual(self.get(url,'::ffff:8.8.8.8'),200); self.assertEqual(calls[0]['ip'],'8.8.8.8')
  self.run_bot(body,trust_forwarded_for=True,ipv4_lookup=False)
 def test_rate_limit_is_per_visitor_behind_proxy(self):
  def body(invoke,calls,cfg):
   url=invoke('allow',profile='MC').split(': ',1)[1].strip('<>')
   self.assertEqual({self.get(url+'x','1.1.1.1') for _ in range(30)},{403})
   self.assertEqual(self.get(url,'1.1.1.1'),429)
   self.assertEqual(self.get(url,'8.8.8.8'),200)
  self.run_bot(body,trust_forwarded_for=True)
 @staticmethod
 def make_cert(d,name):
  subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','2','-subj','/CN='+name,
   '-keyout',str(d/(name+'.key')),'-out',str(d/(name+'.pem'))],check=True,capture_output=True)
  return (d/(name+'.pem')).read_bytes(),(d/(name+'.key')).read_bytes()
 @staticmethod
 def served(cfg):
  import socket,ssl
  port=json.loads(cfg.read_text())['discord']['http_port']
  ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT); ctx.check_hostname=False; ctx.verify_mode=ssl.CERT_NONE
  with socket.create_connection(('127.0.0.1',port),5) as c, ctx.wrap_socket(c) as t:
   return ssl.DER_cert_to_PEM_cert(t.getpeercert(True)).encode()
 @unittest.skipUnless(shutil.which('openssl'),'openssl not installed')
 def test_renewed_certificate_is_used_without_restart(self):
  with tempfile.TemporaryDirectory() as tmp:
   tmp=Path(tmp); (ac,ak),(bc,bk)=self.make_cert(tmp,'a'),self.make_cert(tmp,'b')
   cert,key=tmp/'live.pem',tmp/'live.key'; cert.write_bytes(ac); key.write_bytes(ak)
   def body(invoke,calls,cfg):
    invoke('allow',profile='MC'); self.assertEqual(self.served(cfg),ac)
    err=io.StringIO()
    with patch.object(sys,'stderr',err):
     key.write_bytes(bk); self.assertEqual(self.served(cfg),ac)   # copied halfway
     self.assertEqual(self.served(cfg),ac)
     self.assertEqual(err.getvalue().count('keeping the previous one'),1)
     cert.write_bytes(bc); self.assertEqual(self.served(cfg),bc)
     cert.unlink(); self.assertEqual(self.served(cfg),bc)
     # A passing failure (e.g. no free file descriptor) is not final.
     cert.write_bytes(ac); key.write_bytes(ak)
     with patch.object(g.CertLoader,'load',side_effect=OSError('busy')): self.assertEqual(self.served(cfg),bc)
     self.assertEqual(self.served(cfg),ac)
     # Plain HTTP on the TLS port leaves no traceback.
     import socket
     with socket.create_connection(('127.0.0.1',json.loads(cfg.read_text())['discord']['http_port']),5) as c:
      c.sendall(b'GET / HTTP/1.0\r\n\r\n')
      try: c.recv(99)
      except OSError: pass
     time.sleep(0.2); self.assertNotIn('Traceback',err.getvalue())
   self.run_bot(body,tls_cert=str(cert),tls_key=str(key))
 @unittest.skipUnless(shutil.which('openssl'),'openssl not installed')
 def test_bad_certificate_does_not_keep_the_port(self):
  with tempfile.TemporaryDirectory() as tmp:
   tmp=Path(tmp); c,k=self.make_cert(tmp,'a'); cert=tmp/'live.pem'
   def body(invoke,calls,cfg):
    with patch.object(sys,'stderr',io.StringIO()) as err:
     self.assertIn('開始できません',invoke('allow',profile='MC')); self.assertIn('tls_cert',err.getvalue())
    cert.write_bytes(c)
    self.assertIn('https://',invoke('allow',profile='MC')); self.assertEqual(self.served(cfg),c)
    # The link nobody received is gone.
    self.assertEqual(len(json.loads((cfg.parent/'bot-tokens.json').read_text())['tokens']),1)
   self.run_bot(body,tls_cert=str(cert),tls_key=str(tmp/'a.key'),public_base_url='https://games.example.com')
 def test_bad_certificate_at_startup_does_not_stop_renewals(self):
  import asyncio
  def body(invoke,calls,cfg):
   on_ready=next(c.args[0] for c in sys.modules['discord'].Client().event.call_args_list if c.args[0].__name__=='on_ready')
   async def start():
    await on_ready(); await asyncio.sleep(0.5)
   with patch.object(sys,'stderr',io.StringIO()) as err: asyncio.run(start())
   self.assertIn('web endpoint not started',err.getvalue()); self.assertIn('sync-bans',[c['op'] for c in calls])
  self.run_bot(body,webhook_secret='s'*16,tls_cert='/nonexistent.pem',tls_key='/nonexistent.key')
 def test_show_hides_secrets_and_removed_admin_is_revoked(self):
  def body(invoke,calls,cfg):
   shown=invoke('show'); self.assertNotIn('s'*16,shown); self.assertNotIn('"token"',shown)
   data=json.loads(cfg.read_text()); del data['discord']['admin_user_ids']; cfg.write_text(json.dumps(data))
   self.assertIn('管理者ではありません',invoke('show'))
  self.run_bot(body,webhook_secret='s'*16)
 def test_settings_are_saved_through_helper(self):
  def body(invoke,calls,cfg):
   before=cfg.read_text()
   self.assertEqual(invoke('ttl',value='30m'),'allow_ttl = 30m')
   self.assertEqual(calls,[{'op':'config-set','key':'allow_ttl','value':'30m'}])
   self.assertEqual(cfg.read_text(),before)
   self.assertIn('固定',invoke('token-ttl',seconds=60)); self.assertEqual(len(calls),1)
  self.run_bot(body,locked=['token_ttl'])
 def test_link_preview_neither_uses_nor_allows(self):
  import urllib.request
  def body(invoke,calls,cfg):
   url=invoke('allow',profile='MC').split(': ',1)[1].strip('<>')
   for _ in range(3):
    with urllib.request.urlopen(url,timeout=5) as r: self.assertEqual((r.status,r.headers['Cache-Control']),(200,'no-store')); self.assertNotIn(b'<script',r.read())
   self.assertEqual(calls,[]); self.assertEqual(self.get(url),200); self.assertEqual(self.get(url),403)
  self.run_bot(body)
 @staticmethod
 def raw(cfg,request):
  import socket
  with socket.create_connection(('127.0.0.1',json.loads(cfg.read_text())['discord']['http_port']),5) as c:
   c.sendall(request); out=b''
   try:
    while (d:=c.recv(4096)): out+=d
   except ConnectionResetError: pass
   return out
 def test_only_published_paths_get_an_answer(self):
  import urllib.request
  def body(invoke,calls,cfg):
   url=invoke('allow',profile='MC').split(': ',1)[1].strip('<>'); path='/'+url.split('/',3)[3]; seg=path.split('/')[1]
   for line in ('GET /','GET /robots.txt','GET /ai.txt','GET /favicon.ico','GET /webhook','POST /webhook','POST /','GET /'+'0'*32+path[33:],
                f'GET /{seg}',f'GET /{seg}/x/y','GET /.well-known/acme-challenge/x','HEAD '+path,'PUT '+path,'GARBAGE'):
    self.assertEqual(self.raw(cfg,(line+' HTTP/1.1\r\nHost: x\r\nContent-Length: 0\r\n\r\n').encode()),b'',line)
   # None of that counts against the visitor; an old link still explains itself.
   for _ in range(40): self.raw(cfg,b'GET / HTTP/1.0\r\n\r\n')
   self.assertIn(b' 403 ',self.raw(cfg,f'GET /{seg}/allow/old HTTP/1.0\r\n\r\n'.encode()))
   with urllib.request.urlopen(url,timeout=5) as r: self.assertIn('noindex',r.headers['X-Robots-Tag']); self.assertIn('noai',r.headers['X-Robots-Tag'])
   self.assertEqual(calls,[]); self.assertEqual(self.get(url),200)
  self.run_bot(body)
 def test_configured_paths_are_published(self):
  with tempfile.TemporaryDirectory() as tmp:
   (Path(tmp)/'abc').write_text('proof')
   def body(invoke,calls,cfg):
    invoke('allow',profile='MC')
    self.assertIn(b'proof',self.raw(cfg,b'GET /.well-known/acme-challenge/abc HTTP/1.0\r\n\r\n'))
    self.assertEqual(self.raw(cfg,b'GET /.well-known/acme-challenge/no HTTP/1.0\r\n\r\n'),b'')
    self.assertIn(b' 403 ',self.raw(cfg,b'POST /webhook HTTP/1.0\r\n\r\n'))
   self.run_bot(body,acme_challenge_dir=tmp,webhook_secret='s'*16)
 def test_only_the_named_header_tells_the_visitor(self):
  import urllib.request,urllib.error
  def body(invoke,calls,cfg):
   url=invoke('allow',profile='MC').split(': ',1)[1].strip('<>')
   def post(**h):
    try: return urllib.request.urlopen(urllib.request.Request(url,data=b'',headers={k.replace('_','-'):v for k,v in h.items()}),timeout=5).status
    except urllib.error.HTTPError as e: return e.code
   with patch.object(sys,'stderr',io.StringIO()) as err: self.assertEqual(post(X_Forwarded_For='1.1.1.1'),400)
   self.assertIn('X-Real-IP',err.getvalue()); self.assertEqual(calls,[])
   self.assertEqual(post(X_Forwarded_For='1.1.1.1',X_Real_IP='8.8.8.8'),200); self.assertEqual(calls[0]['ip'],'8.8.8.8')
  self.run_bot(body,trust_forwarded_for=True,client_ip_header='X-Real-IP')
 def test_ipv6_visitor_may_report_an_ipv4_address(self):
  import urllib.request,urllib.error
  def ask(url,ip,data=None):
   try:
    with urllib.request.urlopen(urllib.request.Request(url,data=data,headers={'X-Forwarded-For':ip}),timeout=5) as r: return r.status,r.read().decode()
   except urllib.error.HTTPError as e: return e.code,e.read().decode()
  def body(invoke,calls,cfg):
   link=lambda: invoke('allow',profile='MC').split(': ',1)[1].strip('<>')
   url=link(); v6='2001:db8::1'
   self.assertIn('1.1.1.1',ask(url,v6)[1]); self.assertNotIn('<script',ask(url,'8.8.8.8')[1])
   # Unusable reports leave the link alive; no header means no report.
   for bad in (b'',b'ip=',b'ip=x',b'ip=192.168.1.1',b'ip=127.0.0.1',b'ip=100.64.0.1',b'ip=224.0.0.1',b'ip=2001:db8::1',b'ip=9.9.9.9'+b'0'*300,b'\xff'):
    self.assertEqual(ask(url,v6,bad)[0],400,bad)
   with patch.object(sys,'stderr',io.StringIO()): self.assertEqual(ask(url,'',b'ip=9.9.9.9')[0],400)
   self.assertEqual(calls,[])
   self.assertEqual(ask(url,v6,b'ip=9.9.9.9')[0],200); self.assertEqual(calls[-1]['ip'],'9.9.9.9')
   self.assertEqual(ask(url,v6,b'ip=9.9.9.9')[0],403)
   # A visitor seen on IPv4 cannot name another address.
   self.assertEqual(ask(link(),'8.8.8.8',b'ip=9.9.9.9')[0],200); self.assertEqual(next(c for c in reversed(calls) if c['op']=='allow')['ip'],'8.8.8.8')
  self.run_bot(body,trust_forwarded_for=True)
  def off(invoke,calls,cfg):
   url=invoke('allow',profile='MC').split(': ',1)[1].strip('<>')
   self.assertEqual((ask(url,'2001:db8::1')[0],ask(url,'2001:db8::1',b'ip=9.9.9.9')[0]),(400,400)); self.assertEqual(calls,[])
  self.run_bot(off,trust_forwarded_for=True,ipv4_lookup=False)
  with self.assertRaises(ValueError): g.validate_discord({'ipv4_lookup':1})
 def test_ipv4_lookup_switch_only_affects_ipv6_visitors(self):
  import urllib.request,urllib.error
  def ask(url,headers,data=None):
   try:
    with urllib.request.urlopen(urllib.request.Request(url,data=data,headers=headers),timeout=5) as r: return r.status,r.read().decode()
   except urllib.error.HTTPError as e: return e.code,e.read().decode()
  for setting in ({},{'ipv4_lookup':True},{'ipv4_lookup':False}):
   on=setting.get('ipv4_lookup',True)
   for trust,header,seen in ((True,'8.8.8.8','8.8.8.8'),(True,'::ffff:8.8.8.8','8.8.8.8'),(True,'2001:db8::1',None),(False,'2001:db8::1','127.0.0.1')):
    def body(invoke,calls,cfg):
     url=invoke('allow',profile='MC').split(': ',1)[1].strip('<>'); h={'CF-Connecting-IP':header}
     code,page=ask(url,h); self.assertEqual((code,'<script' in page),(200,seen is None) if seen or on else (400,False))
     code,_=ask(url,h,b'ip=9.9.9.9')
     want=seen or ('9.9.9.9' if on else None)
     self.assertEqual(code,200 if want else 400); self.assertEqual([c['ip'] for c in calls if c['op']=='allow'],[want] if want else [])
    with self.subTest(setting=setting,trust=trust,header=header): self.run_bot(body,trust_forwarded_for=trust,client_ip_header='CF-Connecting-IP',**setting)
 @unittest.skipUnless(shutil.which('openssl'),'openssl not installed')
 def test_slow_tls_handshake_is_cut_off(self):
  import socket
  with tempfile.TemporaryDirectory() as tmp:
   self.make_cert(Path(tmp),'a')
   def body(invoke,calls,cfg):
    invoke('allow',profile='MC')
    for hello in (b'',b'\x16\x03\x01\x02'):  # says nothing; stops within the handshake
     with socket.create_connection(('127.0.0.1',json.loads(cfg.read_text())['discord']['http_port']),5) as c:
      c.sendall(hello); c.settimeout(5)
      try: self.assertEqual(c.recv(1),b'')
      except ConnectionResetError: pass
    self.served(cfg)
   with patch.object(g,'HTTP_REQUEST_SECONDS',0.3): self.run_bot(body,tls_cert=tmp+'/a.pem',tls_key=tmp+'/a.key')
 def test_slow_clients_cannot_occupy_the_endpoint(self):
  import socket
  def closed(c,within):
   c.settimeout(within)
   try: return c.recv(1)==b''
   except TimeoutError: return False
   except OSError: return True
  def body(invoke,calls,cfg):
   url=invoke('allow',profile='MC').split(': ',1)[1].strip('<>'); port=json.loads(cfg.read_text())['discord']['http_port']
   def start(n):
    out=[socket.create_connection(('127.0.0.1',port),5) for _ in range(n)]
    for c in out: c.sendall(b'GET / HTTP/1.1\r\n'); self.addCleanup(c.close)
    return out
   held=start(3); extra=start(1)[0]
   self.assertEqual(closed(extra,0.2),not proxy)             # over the limit per address; a proxy is one address
   if proxy: self.assertTrue(closed(start(2)[-1],0.2))       # but there is one for all
   end=time.monotonic()+5
   try:
    while time.monotonic()<end: held[0].sendall(b'X'); REAL_SLEEP(0.05)  # dripping does not buy time
    self.fail('still open')
   except OSError: pass
   self.assertTrue(closed(held[1],2)); REAL_SLEEP(0.1)
   self.assertEqual(self.get(url),200)                     # room again; and our own slow work is not cut off
  for proxy in (False,True):
   with self.subTest(proxy=proxy),patch.object(g,'HTTP_REQUEST_SECONDS',0.6),patch.object(g,'HTTP_MAX_PER_IP',3),patch.object(g,'HTTP_MAX_OPEN',5):
    self.run_bot(body,trust_forwarded_for=proxy,answers={'allow':lambda req:(REAL_SLEEP(1.2),(0,''))[1]})
 def test_dead_link_explains_itself(self):
  import urllib.request,urllib.error
  def body(invoke,calls,cfg):
   url=invoke('allow',profile='MC').split(': ',1)[1].strip('<>')
   for data in (None,b''):
    with self.assertRaises(urllib.error.HTTPError) as e: urllib.request.urlopen(url+'x',data=data,timeout=5)
    self.assertIn('/allow',e.exception.read().decode())
  self.run_bot(body)
 def test_revoke_voids_links_not_opened_yet(self):
  import types
  def body(invoke,calls,cfg):
   for name,kw in (('unallow',{}),('revoke',{'user':types.SimpleNamespace(id=7)})):
    url=invoke('allow',profile='MC').split(': ',1)[1].strip('<>'); other=invoke('allow',uid=8,profile='MC').split(': ',1)[1].strip('<>')
    invoke(name,**kw); self.assertEqual(self.get(url),403); self.assertEqual(self.get(other),200)
  self.run_bot(body)
 def test_own_unallow_spares_a_shared_address(self):
  def body(invoke,calls,cfg):
   for uid in (7,8): self.assertEqual(self.get(invoke('allow',uid=uid,profile='MC').split(': ',1)[1].strip('<>')),200)
   self.assertIn('1件',invoke('unallow',uid=7)); self.assertNotIn('revoke',[c['op'] for c in calls])
   self.assertIn('1件',invoke('unallow',uid=8)); self.assertIn('revoke',[c['op'] for c in calls])
  self.run_bot(body)
 def test_server_side_edits_wait_for_a_restart_by_default(self):
  def body(invoke,calls,cfg):
   data=json.loads(cfg.read_text()); d=data['discord']
   d.update(allowed_channel_ids=[2],reload_config=True); cfg.write_text(json.dumps(data)); self.assertIn('http',invoke('allow',profile='MC'))
   d.update(allowed_user_ids=[9]); cfg.write_text(json.dumps(data)); self.assertIn('許可ユーザー',invoke('allow',profile='MC'))
  self.run_bot(body)
  with self.assertRaises(ValueError): g.validate_discord({'reload_config':1})
 def test_grant_follows_the_real_expiry(self):
  import asyncio
  def body(invoke,calls,cfg):
   self.assertEqual(self.get(invoke('allow',profile='MC').split(': ',1)[1].strip('<>')),200)
   until=int(time.time())+6*3600
   on_ready=next(c.args[0] for c in sys.modules['discord'].Client().event.call_args_list if c.args[0].__name__=='on_ready')
   async def start(): await on_ready(); await asyncio.sleep(0.5)
   with patch.object(g,'parse_allow_pairs',return_value={('MC','8.8.8.8'):until}),patch.object(g,'parse_enabled_profiles',return_value={'MC'}),\
        patch.object(g,'active_sources',return_value=set()): asyncio.run(start())
   invoke('allow',profile='MC')  # saves
   self.assertEqual(json.loads((cfg.parent/'bot-tokens.json').read_text())['granted']['7:MC']['expires'],until)
  self.run_bot(body,trust_forwarded_for=True)
 def test_server_side_edits_apply_without_restart(self):
  def body(invoke,calls,cfg):
   data=json.loads(cfg.read_text()); d=data['discord']
   d.update(allowed_channel_ids=[2]); cfg.write_text(json.dumps(data)); self.assertIn('チャンネル',invoke('allow',profile='MC'))
   d.update(allowed_channel_ids=[],allowed_role_id=5); cfg.write_text(json.dumps(data)); self.assertIn('権限',invoke('allow',profile='MC'))
   d.update(allowed_role_id=None,allow_ttl='6h'); cfg.write_text(json.dumps(data))
   self.assertEqual(self.get(invoke('allow',profile='MC').split(': ',1)[1].strip('<>')),200)
   saved=json.loads((cfg.parent/'bot-tokens.json').read_text())['granted']['7:MC']
   self.assertEqual(saved['expires']-saved['issued'],6*3600)
  self.run_bot(body,reload_config=True)
 def test_other_guild_is_refused(self):
  def body(invoke,calls,cfg):
   self.assertIn('使えません',invoke('allow',guild=2,profile='MC')); self.assertIn('http',invoke('allow',guild=1,profile='MC'))
  self.run_bot(body,guild_id=1)
 def test_helper_failure_is_reported(self):
  def body(invoke,calls,cfg):
   with patch.object(g,'helper_command',side_effect=OSError('gone')),patch.object(sys,'stderr',io.StringIO()):
    self.assertIn('取得できません',invoke('profiles')); self.assertIn('gone',invoke('profile-on',profile='MC')); self.assertIn('gone',invoke('status'))
   with patch.object(sys,'stderr',io.StringIO()): self.assertIn('エラー',invoke('error',error=ValueError('x')))
  self.run_bot(body)
 def test_webhook_user_must_survive_saving(self):
  import urllib.request,urllib.error
  def body(invoke,calls,cfg):
   base=json.loads(cfg.read_text())['discord']['public_base_url']; invoke('allow',profile='MC')
   def post(user):
    req=urllib.request.Request(base+'/webhook',data=json.dumps({'user':user,'profile':'MC'}).encode(),headers={'X-Game-Share-Secret':'s'*16})
    try:
     with urllib.request.urlopen(req,timeout=5) as r: return r.status
    except urllib.error.HTTPError as e: return e.code
   self.assertEqual([post('a'),post('a:b'),post('')],[200,400,400])
   cfg.write_text('{')
   with patch.object(sys,'stderr',io.StringIO()): self.assertEqual(post('a'),503)
  self.run_bot(body,webhook_secret='s'*16)


class BotBehaviourTests(unittest.TestCase):
 """What friends, admins and strangers can make the bot do."""
 longest_sleep=None; run_bot=BotHttpTests.run_bot; get=staticmethod(BotHttpTests.get)
 @staticmethod
 def link(invoke,**kw): return invoke('allow',**{'profile':'MC',**kw}).split(': ',1)[1].strip('<>')
 @staticmethod
 def member(uid=7,status='offline',voice=None):
  import types
  return types.SimpleNamespace(id=uid,status=status,voice=voice)
 @staticmethod
 def guild(members,fail=False):
  import types
  asked=[]
  async def query_members(*,user_ids,limit,presences,cache):
   asked.append(user_ids); assert len(user_ids)<=limit==100 and presences and not cache
   if fail: raise TimeoutError
   return [m for m in members if m.id in user_ids]
  def get_channel(i):
   inside={m.id:1 for m in members if m.voice==i}; return types.SimpleNamespace(voice_states=inside) if inside else None
  return types.SimpleNamespace(query_members=query_members,get_channel=get_channel,asked=asked)
 def rounds(self,n,members=(),during=None,channel=None,ttl='1h',channels=None):
  """Run on_ready and n renewal rounds without the 5 minute pauses."""
  import asyncio,types
  client=sys.modules['discord'].Client()
  client.guilds=[self.guild(list(members))]; client.get_channel=channels or (lambda _: channel)
  on_ready=next(c.args[0] for c in client.event.call_args_list if c.args[0].__name__=='on_ready')
  async def go():
   real,done,seen,steps=asyncio.sleep,asyncio.Event(),[],[]
   async def pause(s):
    if s!=20: await real(s); return
    steps.append(1)
    if len(steps)%(g.renew_interval(ttl)/20): return
    seen.append(1)
    if len(seen)>=n: done.set(); await asyncio.Event().wait()
   with patch.object(asyncio,'sleep',pause):
    await on_ready(); await asyncio.wait_for(done.wait(),20)
    if during: await asyncio.to_thread(during); await real(0.05)
  asyncio.run(go())
 def renewal(self,members=(),counters=((),()),n=1,issued=60,left=600,live=True,profiles=(0,'MC: 1/1 saved ON\n'),allows_rc=0,**disc):
  """(renewed?, still granted?) for one player whose allow ends in `left` seconds."""
  now=int(time.time()); samples=list(counters); out=[]
  answers={'allows':(allows_rc,f'MC 8.8.8.8 until {now+left} ({left}s left)\n' if live else ''),'profiles':profiles,
           'counters':lambda req:(0,json.dumps(samples.pop(0) if samples else []))}
  def body(invoke,calls,cfg):
   self.rounds(n,members,ttl=disc.get('allow_ttl','1h')); invoke('allow',profile='MC')  # saves the state
   out.append(([c for c in calls if c['op']=='renew'],'7:MC' in json.loads((cfg.parent/'bot-tokens.json').read_text())['granted']))
  self.run_bot(body,answers=answers,saved={'tokens':{},'granted':{'7:MC':{'ip':'8.8.8.8','issued':now-issued,'expires':now+left}}},**disc)
  renews,kept=out[0]
  if renews: self.assertEqual(renews[0],{'op':'renew','profile':'MC','ip':'8.8.8.8'})
  return bool(renews),kept
 def test_message_with_the_link_is_replaced_by_the_outcome(self):
  # Only the requester sees either message, so the address may be named.
  import asyncio,types
  def person(uid=7,late=False,broken=False):
   log=[]
   async def send(text,**kw): self.assertTrue(kw['ephemeral']); log.append(text)
   async def defer(**_): pass
   async def delete():
    if broken: raise RuntimeError('gone')
    log.append('DELETED')
   return log,types.SimpleNamespace(user=types.SimpleNamespace(id=uid,roles=[]),channel_id=1,guild_id=None,is_expired=lambda:late,delete_original_response=delete,
    response=types.SimpleNamespace(send_message=send,defer=defer),followup=types.SimpleNamespace(send=send))
  def case(then,answers=None,**kw):
   log,i=person(**kw)
   def body(invoke,calls,cfg):
    async def go():
     await invoke.commands['allow'](i,profile='MC'); self.assertTrue(log[0].startswith('<@7> MC'))
     await then(log[0].split(': ',1)[1].strip('<>'),invoke,i); await asyncio.sleep(.4)
    asyncio.run(go())
   with patch.object(sys,'stderr',io.StringIO()): self.run_bot(body,answers=answers,trust_forwarded_for=True)
   return log[1:]
  async def press(url,invoke,i): return await asyncio.to_thread(self.get,url)
  async def twice(url,invoke,i): await press(url,invoke,i); await press(url,invoke,i)
  async def wait(url,invoke,i): await asyncio.sleep(1.3)
  async def revoke(url,invoke,i): await invoke.commands['unallow'](i)
  ok='<@7> 承認されました（MC） IP: 8.8.8.8\nDiscordがオフラインでゲームもしていない状態が1時間ほど続くか、承認から24時間ほどたつと切れます。切れたら、もう一度 /allow を実行してください'
  self.assertEqual([g.spoken(x) for x in ('90m','1d','90s')],['1時間30分','24時間','1分30秒'])
  self.assertEqual(case(twice),['DELETED',ok])
  self.assertEqual(case(press,broken=True),[ok])     # dismissed by hand
  self.assertEqual(case(press,late=True),[])         # Discord no longer takes changes
  self.assertIn('BAN',case(press,answers={'allow':(0,g.STILL_BANNED+'\n')})[1])
  replies=[(1,''),(0,'')]; self.assertEqual(case(twice,answers={'allow':lambda r:replies.pop(0)}),['DELETED',ok])  # failed, then worked
  with patch.object(g,'clamp_token_ttl',lambda v:1):
   gone=case(wait); self.assertEqual((len(gone),gone[0]),(2,'DELETED')); self.assertRegex(gone[1],'^<@7> 期限切れ')
   # Pressed in time, but approved only after the deadline: one outcome, not two.
   self.assertEqual(case(press,answers={'allow':lambda r:(REAL_SLEEP(1.2),(0,''))[1]}),['DELETED',ok])
   late=case(press,answers={'allow':lambda r:(REAL_SLEEP(1.2),(1,''))[1]}); self.assertEqual(len(late),2); self.assertIn('期限切れ',late[1])
  gone=case(revoke); self.assertIn('DELETED',gone); self.assertTrue(any('URLは取り消されました' in x for x in gone))
 def test_player_is_told_when_the_allow_has_ended(self):
  import types
  now=int(time.time())
  def told(left,live,known=None,n=1,fail=False,hidden=False,**disc):
   """What is posted for an allow the bot thinks ends in `left` seconds; live: seconds left at the helper, None: gone."""
   posts=[]
   def body(invoke,calls,cfg):
    client=sys.modules['discord'].Client()
    def channel(i):
     async def send(text):
      if fail: raise RuntimeError('Missing Permissions')
      posts.append((i,text))
     return types.SimpleNamespace(id=i,send=send) if not hidden else None
    self.rounds(n,during=lambda: REAL_SLEEP(.05),channels=channel)
   self.run_bot(body,saved={'tokens':{},'granted':{'7:MC':{'ip':'8.8.8.8','issued':now-90,'expires':now+left}}},
    answers={'allows':(0,'' if live is None else f'MC 8.8.8.8 until {now+live} (x)\n'),'profiles':(0,'MC: 1/1 saved ON\n')},**disc)
   return posts
  text='<@7> MC の許可が切れました。遊ぶときは、もう一度 /allow を実行してください'
  self.assertEqual(told(-5,None,expiry_channel_id=22,notify_channel_id=11),[(22,text)])
  self.assertEqual(told(-5,None,n=3,notify_channel_id=11),[(11,text)])   # once
  self.assertEqual(told(3,None,expiry_channel_id=22),[(22,text)])         # gone a moment before we expected
  self.assertEqual(told(-5,-5,expiry_channel_id=22),[(22,text)])          # not cleaned up yet
  self.assertEqual(told(-5,None),[])                                      # nowhere to tell it
  self.assertEqual(told(1800,None,expiry_channel_id=22),[])               # taken away by an admin
  self.assertEqual(told(-5,900,expiry_channel_id=22),[])                  # extended meanwhile
  with patch.object(sys,'stderr',io.StringIO()) as err: self.assertEqual(told(-5,None,hidden=True,expiry_channel_id=22),[])
  self.assertIn('cannot see the channel 22',err.getvalue())
  with patch.object(sys,'stderr',io.StringIO()) as err: told(-5,None,fail=True,expiry_channel_id=22)
  self.assertIn('Missing Permissions',err.getvalue())
 def test_end_of_an_allow_does_not_wait_for_the_next_round(self):
  import asyncio
  now=[1_000_000]; steps=[]; rounds=[]
  def body(invoke,calls,cfg):
   client=sys.modules['discord'].Client(); client.guilds=[]; client.get_channel=lambda _: None
   on_ready=next(c.args[0] for c in client.event.call_args_list if c.args[0].__name__=='on_ready')
   async def go():
    done=asyncio.Event()
    async def pause(s):
     steps.append(s); now[0]+=s
     if len(steps)==20: done.set(); await asyncio.Event().wait()
    with patch.object(asyncio,'sleep',pause),patch.object(g.time,'time',lambda: now[0],create=True):
     await on_ready(); await done.wait()
   asyncio.run(go())
  def allows(req): rounds.append(now[0]-1_000_000); return 0,f'MC 8.8.8.8 until {1_000_070} (x)\n' if now[0]<1_000_070 else ''
  self.run_bot(body,answers={'allows':allows,'profiles':(0,'MC: 1/1 saved ON\n')},saved={'tokens':{},'granted':{'7:MC':{'ip':'8.8.8.8','issued':999_990,'expires':1_000_070}}})
  self.assertEqual(rounds,[0,80])  # not 300
 def test_idle_rounds_ask_the_helper_for_nothing_but_the_bans(self):
  # Every call is a sudo run with its log lines, all day long.
  def body(invoke,calls,cfg):
   self.rounds(3); self.assertEqual([c['op'] for c in calls],['sync-bans']*3)
  self.run_bot(body)
 def test_allow_is_renewed_only_while_the_player_is_around(self):
  m=self.member; busy=[['8.8.8.8','tcp',25565,5]]; more=[['8.8.8.8','tcp',25565,9]]; other=[['9.9.9.9','tcp',25565,9]]
  for name,want,kw in (
    ('online',True,dict(members=[m(status='online')])),
    ('offline',False,dict(members=[m()])),
    ('someone else online',False,dict(members=[m(uid=8,status='online'),m()])),
    ('in the voice channel',True,dict(members=[m(voice=5)],voice_channel_ids=[5])),
    ('in another voice channel',False,dict(members=[m(voice=6)],voice_channel_ids=[5])),
    ('playing',True,dict(counters=(busy,more),n=2)),
    ('counter unchanged',False,dict(counters=(busy,busy),n=2)),
    ('someone else playing',False,dict(counters=(busy+[['9.9.9.9','tcp',25565,5]],busy+other),n=2))):
   with self.subTest(name): self.assertEqual(self.renewal(**kw),(want,True))
 def test_an_allow_outlives_a_missed_round(self):
  for ttl,want in (('1m',20),('5m',100),('10m',200),('15m',300),('1h',300),('1d',300),(None,300),('bad',300)): self.assertEqual(g.renew_interval(ttl),want)
  # The loop itself: with a short TTL the next look comes sooner.
  import asyncio
  for ttl,steps in (('1h',15),('1m',1)):
   now=int(time.time()); slept=[]
   def body(invoke,calls,cfg):
    client=sys.modules['discord'].Client(); client.guilds=[self.guild([self.member(status='online')])]; real=asyncio.sleep
    async def pause(s):
     if s!=20: await real(s); return
     slept.append(sum(c['op']=='renew' for c in calls))
     if slept[-1]==2: await asyncio.Event().wait()
    async def go():
     with patch.object(asyncio,'sleep',pause):
      await next(c.args[0] for c in client.event.call_args_list if c.args[0].__name__=='on_ready')()
      while slept.count(2)<1: await real(0.01)
    asyncio.run(go()); self.assertEqual(slept.count(1),steps)
   self.run_bot(body,allow_ttl=ttl,answers={'allows':(0,f'MC 8.8.8.8 until {now+600} (600s left)\n'),'profiles':(0,'MC: 1/1 saved ON\n')},saved={'tokens':{},'granted':{'7:MC':{'ip':'8.8.8.8','issued':now,'expires':now+600}}})
 def test_being_online_does_not_override_a_stop(self):
  on=dict(members=[self.member(status='online')])
  for name,want,kw in (
    ('maximum lifetime',(False,True),dict(issued=90000)),
    ('shorter lifetime from the config',(False,True),dict(issued=4000,max_allow_lifetime='1h')),
    ('profile is off',(False,True),dict(profiles=(0,'MC: 0/1 saved ON\n'))),
    ('profile state unknown',(False,True),dict(profiles=(1,''))),
    ('removed on the server',(False,False),dict(live=False)),
    ('expired',(False,False),dict(left=-5)),
    ('allows unreadable',(True,True),dict(live=False,allows_rc=1))):
   with self.subTest(name): self.assertEqual(self.renewal(**on,**kw),want)
 def test_only_allowed_players_are_looked_up(self):
  import asyncio
  m=self.member; around=lambda guilds,users,voice=(): asyncio.run(g.users_around(guilds,users,voice,'offline'))
  one=self.guild([m(7,'online'),m(8,'online',5),m(9,'idle',5)])
  self.assertEqual(around([one],{'7','9','webhook user'},[5,6]),({'7','9'},{'9'})); self.assertEqual(one.asked,[[7,9]])
  idle=self.guild([m(8,'online',5)]); self.assertEqual(around([idle],set(),[5]),(set(),set())); self.assertEqual(idle.asked,[])
  many=self.guild([m(250,'dnd')]); self.assertEqual(around([many],set(map(str,range(1,251))))[0],{'250'}); self.assertEqual([len(x) for x in many.asked],[100,100,50])
  with redirect_stderr(io.StringIO()) as err: self.assertEqual(around([self.guild([m(7,'online',5)],fail=True),one],{'7','9'},[5]),({'7','9'},{'7','9'}))
  self.assertIn('who is online',err.getvalue())
 def test_a_failing_round_does_not_end_renewals(self):
  now=int(time.time()); bad=[RuntimeError('boom')]
  def allows(req):
   if bad: raise bad.pop()
   return 0,f'MC 8.8.8.8 until {now+600} (600s left)\n'
  def body(invoke,calls,cfg):
   with patch.object(sys,'stderr',io.StringIO()) as err: self.rounds(2,[self.member(status='online')])
   self.assertIn('boom',err.getvalue()); self.assertIn('renew',[c['op'] for c in calls])
  self.run_bot(body,answers={'allows':allows,'profiles':(0,'MC: 1/1 saved ON\n')},saved={'tokens':{},'granted':{'7:MC':{'ip':'8.8.8.8','issued':now,'expires':now+600}}})
 def test_notification_tells_measured_from_reported_addresses(self):
  import types,urllib.request
  sent=[]
  async def send(text): sent.append(text)
  def body(invoke,calls,cfg):
   def visit():
    for ip,data in (('8.8.8.8',b''),('2001:db8::1',b'ip=9.9.9.9')):
     urllib.request.urlopen(urllib.request.Request(links.pop(0),data=data,headers={'X-Forwarded-For':ip}),timeout=5).close()
   links=[self.link(invoke),self.link(invoke,uid=8)]
   self.rounds(1,during=visit,channel=types.SimpleNamespace(send=send))
  self.run_bot(body,notify_channel_id=1,trust_forwarded_for=True)
  self.assertEqual(len(sent),2); self.assertIn('<@7> 8.8.8.8',sent[0]); self.assertNotIn('自己申告',sent[0]); self.assertIn('<@8> 9.9.9.9',sent[1]); self.assertIn('自己申告',sent[1])
 def test_new_address_replaces_the_old_one(self):
  def body(invoke,calls,cfg):
   for ip in ('8.8.8.8','9.9.9.9'): self.assertEqual(self.get(self.link(invoke),ip),200)
   self.assertEqual([(c['op'],c['ip']) for c in calls],[('allow','8.8.8.8'),('allow','9.9.9.9'),('unallow','8.8.8.8')])
  self.run_bot(body,trust_forwarded_for=True)
 def test_endpoint_listens_only_while_a_link_is_outstanding(self):
  import socket
  def is_open(cfg):
   try: socket.create_connection(('127.0.0.1',json.loads(cfg.read_text())['discord']['http_port']),1).close(); return True
   except OSError: return False
  def closes(cfg):
   for _ in range(200):
    if not is_open(cfg): return True
    REAL_SLEEP(0.02)
   return False
  self.longest_sleep=0.02
  def body(invoke,calls,cfg):
   self.assertFalse(is_open(cfg)); url=self.link(invoke); REAL_SLEEP(0.2); self.assertTrue(is_open(cfg))
   self.assertEqual(self.get(url),200); self.assertTrue(closes(cfg))
   self.assertEqual(self.get(self.link(invoke)),200)  # opens again
  self.run_bot(body)
  def hook(invoke,calls,cfg):
   self.assertEqual(self.get(self.link(invoke)),200); REAL_SLEEP(0.2); self.assertTrue(is_open(cfg))
  self.run_bot(hook,webhook_secret='s'*16)
 def test_forged_client_address_is_impossible_by_configuration(self):
  def body(invoke,calls,cfg):
   with patch.object(sys,'stderr',io.StringIO()) as err: self.assertIn('開始できません',invoke('allow',profile='MC'))
   self.assertIn('spoofing',err.getvalue())
  self.run_bot(body,trust_forwarded_for=True,http_bind='0.0.0.0')
 def test_webhook_follows_the_same_limits_as_the_command(self):
  import urllib.request,urllib.error
  def post(cfg,secret='s'*16,**req):
   port=json.loads(cfg.read_text())['discord']['http_port']
   try:
    with urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{port}/webhook',data=json.dumps(req).encode(),headers={'X-Game-Share-Secret':secret}),timeout=5) as r: return r.status,json.loads(r.read())
   except urllib.error.HTTPError as e: e.close(); return e.code,None
  def body(invoke,calls,cfg):
   self.link(invoke)
   self.assertEqual(post(cfg,'x'*16,user='7',profile='MC')[0],403)
   self.assertEqual(post(cfg,user='9',profile='MC')[0],403)      # not an allowed user
   self.assertEqual(post(cfg,user='7',profile='Hidden')[0],403)  # not offered through Discord
   for bad in ({'profile':'MC'},{'user':'a:b','profile':'MC'},{'user':'7','profile':5},{'user':'x'*81,'profile':'MC'},{'user':'7','profile':'M'*5000}):
    self.assertEqual(post(cfg,**bad)[0],400,bad)
   self.assertEqual(calls,[])
   code,answer=post(cfg,user='8',profile='mc2'); self.assertEqual((code,answer['profile']),(200,'MC'))
   self.assertEqual(self.get(answer['url']),200); self.assertEqual(calls[0]['profile'],'MC')
   self.assertEqual(post(cfg,user='8')[1]['profile'],'MC')       # remembers the last one
   self.assertEqual(post(cfg,user='8',profile='MC')[0],429)
   data=json.loads(cfg.read_text()); data['mode']='tailscale'; cfg.write_text(json.dumps(data)); self.assertEqual(post(cfg,user='7',profile='MC')[0],403)
  self.run_bot(body,webhook_secret='s'*16,allowed_user_ids=[7,8],profiles=['MC'],rate_limit={'max':2,'window_seconds':600},
   top={'profiles':{'MC':{'preset':'p','aliases':['mc2']},'Hidden':{'preset':'p'}}})
 def test_allow_command_refusals_issue_no_link(self):
  def body(invoke,calls,cfg):
   self.assertIn('指定してください',invoke('allow')); self.assertNotIn('http',invoke('allow',profile='Nope'))
   self.assertIn('http',invoke('allow',profile='MC')); self.assertIn('http',invoke('allow'))  # the last one again
   self.assertIn('制限中',invoke('allow')); self.assertIn('http',invoke('allow',uid=8,profile='MC'))
   data=json.loads(cfg.read_text()); data['mode']='tailscale'; cfg.write_text(json.dumps(data)); self.assertIn('tailscale',invoke('allow',uid=9,profile='MC'))
   self.assertEqual(len(json.loads((cfg.parent/'bot-tokens.json').read_text())['tokens']),3)
  self.run_bot(body,rate_limit={'max':2,'window_seconds':600})
 def test_every_other_command_is_for_admins(self):
  import inspect,types
  def body(invoke,calls,cfg):
   admin=set(invoke.commands)-{'allow','unallow','profiles','error'}; self.assertGreater(len(admin),10)
   for name in admin:
    need=[p.name for p in inspect.signature(invoke.commands[name]).parameters.values() if p.name!='interaction' and p.default is p.empty]
    self.assertIn('管理者ではありません',invoke(name,uid=8,**{k:types.SimpleNamespace(id=5,name='x') for k in need}),name)
   self.assertEqual(calls,[])
  self.run_bot(body)
 SETTINGS=(('voice-add',{'channel':5},'voice_channel_ids',[1,5]),('voice-remove',{'channel':1},'voice_channel_ids',[]),('ttl',{'value':'2h'},'allow_ttl','2h'),
  ('role',{'role':5},'allowed_role_id',5),('role',{'clear':True},'allowed_role_id',None),('notify-channel',{'channel':5},'notify_channel_id',5),('expiry-channel',{'channel':5},'expiry_channel_id',5),
  ('public-ip',{'ip':'9.9.9.9'},'public_ip','9.9.9.9'),('token-ttl',{'seconds':60},'token_ttl',60))
 @staticmethod
 def args(kw):
  import types
  return {k:types.SimpleNamespace(id=v,name='x') if k in ('channel','role') else v for k,v in kw.items()}
 def test_admin_settings(self):
  for name,kw,key,value in self.SETTINGS:
   def saved(invoke,calls,cfg):
    invoke(name,**self.args(kw)); self.assertEqual(calls,[{'op':'config-set','key':key,'value':value}])
    self.assertTrue(g.DISCORD_SETTABLE[key](value))  # the root side takes it too
    self.assertEqual(json.loads(invoke('show').split('\n',1)[1].rsplit('\n',1)[0])[key],value)
   def locked(invoke,calls,cfg): self.assertIn('固定',invoke(name,**self.args(kw))); self.assertEqual(calls,[])
   def failed(invoke,calls,cfg):
    before=invoke('show')
    with patch.object(sys,'stderr',io.StringIO()): self.assertIn('保存できません',invoke(name,**self.args(kw)))
    self.assertEqual(invoke('show'),before)
   with self.subTest(name):
    self.run_bot(saved,voice_channel_ids=[1]); self.run_bot(locked,voice_channel_ids=[1],locked=[key]); self.run_bot(locked,config_via_discord=False)
    self.run_bot(failed,voice_channel_ids=[1],answers={'config-set':(1,'')})
 def test_invalid_admin_settings_are_not_sent(self):
  def body(invoke,calls,cfg):
   for name,kw in (('ttl',{'value':'99d'}),('ttl',{'value':'x'}),('token-ttl',{'seconds':59}),('token-ttl',{'seconds':3601}),('public-ip',{'ip':'10.0.0.1'}),('public-ip',{'ip':'x'}),('profile-toggle',{'profile':'MC'})):
    invoke(name,**kw); self.assertEqual(calls,[],(name,kw))
  self.run_bot(body)
 def test_failed_revoke_is_reported_and_kept(self):
  import types
  now=int(time.time()); state={'tokens':{},'granted':{'7:MC':{'ip':'8.8.8.8','issued':now,'expires':now+600}}}
  def body(invoke,calls,cfg):
   with patch.object(sys,'stderr',io.StringIO()): self.assertIn('1件は失敗',invoke('revoke',user=types.SimpleNamespace(id=7)))
   self.assertIn('7:MC',json.loads((cfg.parent/'bot-tokens.json').read_text())['granted'])
  self.run_bot(body,saved=state,answers={'revoke':(1,'')})
 def test_profile_switches_accept_an_alias_and_report_failures(self):
  def body(invoke,calls,cfg):
   self.assertEqual((invoke('profile-on',profile='mc2'),invoke('profile-off',profile='mc2')),('ON','no such rule'))
   self.assertEqual(calls,[{'op':'on','profile':'MC'},{'op':'off','profile':'MC'}])
  self.run_bot(body,top={'profiles':{'MC':{'preset':'p','aliases':['mc2']}}},answers={'off':(1,'no such rule')})
 def test_profile_list_shows_where_to_connect(self):
  s=MainTests().state(); s['rules'][0]['profile']='My Game'; out=io.StringIO()
  with redirect_stdout(out): g.display(s,True)  # what the helper really prints
  def body(invoke,calls,cfg):
   text=invoke('profiles',uid=8); self.assertIn('My Game: 9.9.9.9:25565 (tcp) ON',text); self.assertIn('mg -> My Game',text)
   self.assertNotIn('192.168.',text)  # friends need not see the LAN
  self.run_bot(body,public_ip='9.9.9.9',top={'profiles':{'My Game':{'preset':'p','aliases':['mg']}}},answers={'list':(0,out.getvalue())})
 def test_commands_are_registered_where_configured(self):
  import asyncio
  from unittest.mock import AsyncMock,MagicMock
  for guild in (None,5):
   def body(invoke,calls,cfg):
    asyncio.run(sys.modules['discord'].Client().setup_hook())
    self.assertEqual([c.kwargs for c in tree.sync.await_args_list],[{'guild':('guild',5)}] if guild else [{}]); self.assertEqual(tree.copy_global_to.called,bool(guild))
   tree=MagicMock(sync=AsyncMock())
   self.tree=tree; self.run_bot(body,**({'guild_id':guild} if guild else {}))


class OperatorSafetyTests(unittest.TestCase):
 """Stopping always works, damage is refused, and nothing is changed by looking."""
 TS='100.100.10.20'
 def state(self): return MainTests().state()
 def broken_kernel(self,argv,s):
  with tempfile.TemporaryDirectory() as d:
   db=Path(d)/'rules.json'; db.write_text(json.dumps(s)); out=io.StringIO()
   with patch.object(g,'DIR',Path(d)),patch.object(g,'DB',db),patch.object(g,'ts_ip',return_value=self.TS),patch.object(time,'sleep'),patch.object(g,'schedule_expiry',return_value=True) as armed,\
        patch.object(g,'inspect',side_effect=RuntimeError('down')),patch.object(sys,'argv',['game-share']+argv),redirect_stdout(out),redirect_stderr(io.StringIO()):
    error=None
    try: rc=g.main()
    except (RuntimeError,ValueError) as e: rc,error=None,str(e)
   return rc,error,json.loads(db.read_text()),out.getvalue(),armed.called
 def test_stop_is_recorded_when_the_kernel_cannot_be_read(self):
  for argv in (['off','1'],['off','--profile','MC']):
   _,error,saved,_,_=self.broken_kernel(argv,self.state()); self.assertIn('was recorded',error); self.assertFalse(saved['rules'][0]['enabled'])
  _,error,saved,_,_=self.broken_kernel(['del','1','--yes'],self.state()); self.assertIn('was recorded',error); self.assertEqual((saved['rules'],saved['reserved']),([],[['tcp',25565]]))
  _,error,saved,_,_=self.broken_kernel(['unreserve','tcp','22','--yes'],dict(self.state(),reserved=[['tcp',25565],['tcp',22]])); self.assertIn('was recorded',error); self.assertEqual(saved['reserved'],[['tcp',25565]])
 def test_expiry_is_recorded_when_the_kernel_cannot_be_read(self):
  s=self.state(); s['rules'][0]['expires']=1
  _,_,saved,_,armed=self.broken_kernel(['expire'],s); self.assertFalse(saved['rules'][0]['enabled']); self.assertTrue(armed)
 def test_starting_is_refused_when_the_kernel_cannot_be_read(self):
  s=self.state(); s['rules'][0]['enabled']=False
  _,error,saved,_,_=self.broken_kernel(['on','1'],s); self.assertEqual(error,'down'); self.assertFalse(saved['rules'][0]['enabled'])
 def test_list_still_shows_the_saved_state(self):
  rc,error,_,out,_=self.broken_kernel(['list'],self.state()); self.assertIsNone(error); self.assertIn('25565',out); self.assertIn('unavailable',out)
 def test_starting_is_refused_while_the_kernel_differs(self):
  s=self.state(); s['rules'][0]['enabled']=False; other=self.state()
  with self.assertRaisesRegex(RuntimeError,'mismatch'): MainTests().run_main(['on','1'],s,inspect_value=live_for(other,self.TS))
 def test_preview_changes_nothing(self):
  s=self.state(); s['rules'][0]['expires']=1
  _,captured,saved,_=MainTests().run_main(['preview'],s,inspect_value=live_for(s,self.TS)); self.assertNotIn('s',captured); self.assertEqual(saved,s); self.assertIn('pending TTL',captured['stderr'])
 def test_switch_leaves_one_profile_on(self):
  s=self.state(); s['next_id']=3; s['rules'].append(dict(s['rules'][0],id=2,port=8211,target_port=8211,profile='PW',enabled=False)); s['reserved'].append(['tcp',8211])
  _,captured,_,_=MainTests().run_main(['switch','PW','--yes'],s,inspect_value=live_for(s,self.TS)); self.assertEqual({r['profile']:r['enabled'] for r in captured['s']['rules']},{'MC':False,'PW':True})
  with self.assertRaisesRegex(ValueError,'Unknown profile'): MainTests().run_main(['switch','Nope','--yes'],s,inspect_value=live_for(s,self.TS))
 def test_a_port_in_use_cannot_be_released(self):
  s=self.state()
  with self.assertRaisesRegex(ValueError,'still uses'): MainTests().run_main(['unreserve','tcp','25565','--yes'],s,inspect_value=live_for(s,self.TS))
 def test_damaged_state_is_refused(self):
  good=self.state(); good.update(last_expire=5,last_ts=self.TS,allow_global_targets=False,allows=[{'profile':'MC','ip':'8.8.8.8','expires':9,'daddr':'9.9.9.9'}]); g.validate(copy.deepcopy(good))
  bad=[('next_id',0),('next_id','2'),('rules',{}),('reserved',None),('last_expire',-1),('last_ts','x'),('last_ts','8.8.8.8'),('allow_global_targets',1),('allows',{})]
  for key,value in bad:
   with self.subTest((key,value)), self.assertRaises(ValueError): g.validate(dict(copy.deepcopy(good),**{key:value}))
  for part,values in (('allows',[('profile',''),('profile','x'*81),('ip','x'),('ip','10.0.0.1'),('ip','008.8.8.8'),('expires','9'),('expires',-1),('daddr','x'),('daddr','10.0.0.1')]),
    ('rules',[('id',0),('id',2),('id','1'),('proto','icmp'),('enabled',1),('name','a\nb'),('port',0),('port',65536),('port','25565'),('target_port',0),('target','8.8.8.8'),('target','127.0.0.1'),('target','192.168.1.1; drop'),('expires',-1),('profile','a\nb'),('profile',5)]),
    ('reserved',[(0,'icmp'),(1,0),(1,'25565')])):
   for key,value in values:
    s=copy.deepcopy(good); s[part][0][key]=value
    with self.subTest((part,key,value)), self.assertRaises(ValueError): g.validate(s)
  for part,item in (('allows',{}),('allows','x'),('rules',{}),('rules',None),('reserved',['tcp']),('reserved','tcp')):
   s=copy.deepcopy(good); s[part].append(item)
   with self.subTest((part,item)), self.assertRaises(ValueError): g.validate(s)
  s=copy.deepcopy(good); s['rules'].append(copy.deepcopy(s['rules'][0])); self.assertRaises(ValueError,g.validate,s)
  s=copy.deepcopy(good); s['reserved']=[]; self.assertRaises(ValueError,g.validate,s)
 def test_oversized_blocklists_are_refused(self):
  class R(io.BytesIO): pass
  def fetch(data):
   with patch.object(g,'open_feed',lambda url,t: R(data)): return g.fetch_blocklist(['u'])
  self.assertEqual(fetch(b'8.8.8.8\n8.8.8.8\n'),['8.8.8.8/32'])
  with patch.object(g,'BLOCKLIST_MAX_FEED_BYTES',7), self.assertRaisesRegex(ValueError,'too large'): fetch(b'8.8.8.8\n')
  with patch.object(g,'BLOCKLIST_MAX_FEED_BYTES',8): self.assertEqual(fetch(b'8.8.8.8\n'),['8.8.8.8/32'])
  with patch.object(g,'BLOCKLIST_MAX_ENTRIES',1), self.assertRaisesRegex(ValueError,'too many'): fetch(b'8.8.8.8\n9.9.9.9\n')
  with self.assertRaisesRegex(ValueError,'no entries'): fetch(b'<html>')
 def test_rate_limit_forgets_idle_visitors_only(self):
  seen={str(i):[0] for i in range(10001)}; seen['busy']=[950]*5
  self.assertTrue(g.rate_limited(seen,'busy',5,600,now=1000)); self.assertEqual(set(seen),{'busy'}); self.assertFalse(g.rate_limited(seen,'busy',5,600,now=1551))
 def test_unusable_routes_are_refused(self):
  s=self.state(); lan={'dev':'eth0','prefsrc':'192.168.1.2'}
  def check(route,forward='1\n'):
   real=Path.read_text
   with patch.object(g,'run',lambda a: json.dumps([route])),patch.object(Path,'read_text',lambda p,**k: forward if str(p).endswith('ip_forward') else real(p,**k)): g.check_routes(s)
  check(lan)
  for route,text in ((dict(lan,type='local'),'this Pi itself'),(dict(lan,gateway='192.168.1.1'),'directly'),({'dev':'lo','prefsrc':'x'},'directly'),({'dev':g.TS_IF,'prefsrc':'x'},'directly'),(dict(lan,type='unreachable'),'directly'),({'dev':'eth0'},'source address')):
   with self.subTest(text), self.assertRaisesRegex(RuntimeError,text): check(route)
  with self.assertRaisesRegex(RuntimeError,'forwarding is disabled'): check(lan,'0\n')
  s['rules'][0]['enabled']=False; check(dict(lan,type='local'),'0\n')
 def test_doctor_names_the_problem(self):
  def doctor(s,live='ok',forward='1',boot=True,shot=True,config='{}',routes=None):
   def run(cmd,data=None):
    if cmd[0]=='sysctl': return 'net.ipv4.ip_forward = '+forward
    if cmd[1]=='status' and forward=='ts': raise RuntimeError('stopped')
    return self.TS
   with tempfile.TemporaryDirectory() as d:
    cfg=Path(d)/'c.json'; cfg.write_text(config); out=io.StringIO(); none=Path(d)/'none'
    # Files of this user are reported as "not root-owned": out of scope here.
    with patch.object(g,'DIR',none),patch.object(g,'DB',none/'db'),patch.object(g,'run',run),patch.object(g,'ts_ip',return_value=self.TS),patch.object(g,'save'),patch.object(g,'oneshot_present',return_value=shot),\
         patch.object(g,'inspect',return_value=live_for(s,self.TS) if live=='ok' else live),patch.object(g,'boot_hook_enabled',return_value=boot),patch.object(g,'schedule_expiry',return_value=shot),\
         patch.object(g,'external_warnings',return_value=[]),patch.object(g,'check_routes',side_effect=routes),redirect_stdout(out): rc=g.doctor(s,cfg)
    last=[l for l in out.getvalue().splitlines() if l.startswith('Doctor: ')][-1].replace('config permissions','').replace('PROBLEMS: ; ','PROBLEMS: ')
    return last.removeprefix('Doctor: ').removeprefix('PROBLEMS: ').strip()
  s=self.state(); self.assertIn(doctor(s),('OK',''))
  timed=self.state(); timed['rules'][0]['expires']=int(time.time())+600; late=self.state(); late['rules'][0]['expires']=1
  for text,args in (('forwarding is disabled',dict(s=s,forward='0')),('Tailscale status',dict(s=s,forward='ts')),('mismatch',dict(s=s,live=None)),('foreign',dict(s=s,live=[{'table':{'family':'ip','name':g.TABLE}}])),
    ('boot hook',dict(s=timed,boot=False)),('no one-shot',dict(s=timed,shot=False)),('expired rules',dict(s=late)),('config/catalog',dict(s=s,config='{"nope":1}')),('no route',dict(s=s,routes=RuntimeError('no route')))):
   with self.subTest(text): self.assertIn(text,doctor(**args))
 def test_bot_only_reads_the_config_its_helper_reads(self):
  with patch.object(g.os,'geteuid',lambda:1000),patch.object(sys,'argv',['game-share','--config',__file__,'bot']),patch.object(g,'run_bot') as bot:
   with self.assertRaises(ValueError): g.main()
   bot.assert_not_called()
 def test_helper_is_the_only_command_run_as_root(self):
  for have,tool in (({'sudo','doas'},'sudo'),({'doas'},'doas')):
   with patch.object(g,'cmd_exists',lambda n: n in have),patch.object(g,'cmd_path',lambda n: n): self.assertEqual(g.helper_command()[0::3],[tool,'bot-helper']); self.assertEqual(g.helper_command()[1],'-n')


class DiscordSetupTests(unittest.TestCase):
 """Names in, IDs written; Discord itself is a stand-in."""
 S,S2=100000000000000001,100000000000000002
 def setUp(self):
  d=tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup); self.d=Path(d.name); self.cfg=self.d/'config.json'
  self.config(allowed_user_ids=[5]); self.env=self.d/'bot.env'; self.env.write_text('# x\nDISCORD_TOKEN="abc.d-e_f"\n'); self.env.chmod(0o600)
  self.guilds=[{'id':str(self.S),'name':'Home'}]; self.flags=1<<13; self.tokens=[]; self.asked=[]
  user=lambda i,name,nick=None,glob=None,**k: {'nick':nick,'user':{'id':str(200000000000000000+i),'username':name,'global_name':glob,**k}}
  self.members=[user(1,'alice','Ali'),user(2,'alicia',glob='Alicia A'),user(3,'alibot',bot=True),user(4,'evil','a\x1b[31mx'),user(5,'mallory','bob')]
  ch=lambda i,name,type,parent=None: {'id':str(300000000000000000+i),'name':name,'type':type,'parent_id':parent,'position':i}
  self.channels=[ch(1,'Lobby',4),ch(2,'general',0,'300000000000000001'),ch(3,'games',0),ch(4,'Voice',2),ch(5,'general',0),ch(6,'forum',15)]
  self.roles=[{'id':str(self.S),'name':'@everyone'},{'id':'400000000000000001','name':'Friends'},{'id':'400000000000000002','name':'SomeBot','managed':True}]
 def config(self,**disc):
  self.cfg.write_text(json.dumps({'profiles':{},'preset_file':'mine.json','discord':{'public_base_url':'https://x.example','webhook_secret':'keep-me-secret-000',**disc}})); self.cfg.chmod(0o640)
 def api(self,token,source=''):
  self.tokens.append(token); self.source=source
  def get(path,**q):
   self.asked.append(path)
   if path=='/applications/@me': return {'id':'9','flags':self.flags}
   if path=='/users/@me/guilds': return self.guilds.pop(0) if isinstance(self.guilds[0],list) else self.guilds
   if path.endswith('/channels'): return self.channels
   if path.endswith('/roles'): return self.roles
   if path.endswith('/members/search'):
    n=q['query'].casefold(); return [m for m in self.members if any((x or '').casefold().startswith(n) for x in (m['user']['username'],m['nick']))]
   raise AssertionError(path)
  return get
 def go(self,*argv,answers=(),tty=True,password='new.tok-en'):
  answers=list(answers); out=io.StringIO(); err=io.StringIO(); self.prompts=[]
  def answer(prompt):
   self.prompts.append(prompt)
   if not answers: raise EOFError
   return answers.pop(0)
  with patch.object(g,'DIR',self.d/'state'),patch.object(g,'discord_api',self.api),patch.object(g,'TOKEN_FILES',[self.env,self.d/'conf.d']),patch('builtins.input',answer),patch('getpass.getpass',lambda p:password),\
       patch.dict(g.os.environ),patch.object(sys.stdin,'isatty',return_value=tty),patch.object(sys,'argv',['game-share','--config',str(self.cfg),'discord-setup',*argv]):
   g.os.environ.pop('DISCORD_TOKEN',None)
   with redirect_stdout(out),redirect_stderr(err),patch.object(out,'isatty',return_value=tty): self.rc=g.main_once()
  self.assertEqual(answers,[]); self.err=err.getvalue(); return out.getvalue()
 def disc(self): return json.loads(self.cfg.read_text())['discord']
 def test_guided_choice_is_written(self):
  out=self.go(answers=['ali','1','','ali','2','','1','2,3','1','2','-','y','y'])
  d=self.disc(); self.assertEqual(self.tokens,['abc.d-e_f'])
  self.assertEqual((d['admin_user_ids'],d['allowed_user_ids'],d['allowed_role_id'],d['guild_id']),([200000000000000001],[5,200000000000000002],400000000000000001,self.S))
  self.assertEqual((d['allowed_channel_ids'],d['notify_channel_id'],d['expiry_channel_id']),([300000000000000005,300000000000000002],300000000000000003,300000000000000005))
  self.assertNotIn('voice_channel_ids',d)  # "none" where nothing was set is no change
  self.assertEqual((d['webhook_secret'],json.loads(self.cfg.read_text())['preset_file'],self.cfg.stat().st_mode&0o777),('keep-me-secret-000','mine.json',0o640))
  self.assertIn('Ali (@alice)',out); self.assertIn('Lobby / #general',out); self.assertIn('"admin_user_ids": [200000000000000001]',out)
  for hidden in ('alibot','SomeBot','@everyone','forum','keep-me','abc.d-e_f'): self.assertNotIn(hidden,out)
 def test_nothing_is_written_without_a_yes(self):
  before=self.cfg.read_text()
  out=self.go(answers=['','','','','','','','n']); self.assertIn('Nothing to change',out)
  self.go(answers=['','','','1','','','','n','n']); self.assertEqual(self.rc,1)
  with self.assertRaisesRegex(RuntimeError,'nothing was changed'): self.go(answers=['','','','1'])  # Ctrl-D half way
  self.assertEqual(self.cfg.read_text(),before)
 def test_choices_can_be_kept_cleared_and_retyped(self):
  self.config(allowed_role_id=400000000000000001,allowed_channel_ids=[300000000000000003],allowed_user_ids=[5])
  out=self.go(answers=['','-','ali','1','','-','x','9','1 2','','','','n','y'])
  self.assertIn('answer with the numbers',out); self.assertIn('1* @Friends',out); d=self.disc()
  self.assertEqual((d['allowed_user_ids'],d['allowed_role_id'],len(d['allowed_channel_ids']),d.get('guild_id')),([200000000000000001],None,2,None))
 def test_names_as_options(self):
  self.go('--user','@Alice','--user','alicia','--notify','#games','--voice','voice','--role','friends','--admin','200000000000000009',tty=False)
  d=self.disc(); self.assertEqual(d['allowed_user_ids'],[5,200000000000000001,200000000000000002]); self.assertEqual(d['admin_user_ids'],[200000000000000009])
  self.assertEqual((d['notify_channel_id'],d['voice_channel_ids'],d['allowed_role_id']),(300000000000000003,[300000000000000004],400000000000000001))
  self.assertIn('Nothing to change',self.go('--user','alice')); self.assertIn('alice: Ali (@alice)',self.go('--user','alice'))
  self.members.append({'nick':'alice','user':{'id':'200000000000000066','username':'imitator','global_name':None}})  # a nickname gains nothing
  self.go('--admin','alice'); self.assertEqual(self.disc()['admin_user_ids'],[200000000000000009,200000000000000001])
  before=self.cfg.read_text()
  for argv,why in ((['--channel','general'],'Several.*use the ID'),(['--user','al'],'No member.*Similar'),(['--admin','Ali'],'No member with the username.*@alice'),(['--admin','bob'],'No member.*bob.*@mallory'),(['--user','zed'],'not display names'),(['--role','nobody'],'No role'),(['--server','Elsewhere','--role','friends'],'No server'),(['--server',str(self.S2),'--role','friends'],'not in that server')):
   with self.subTest(argv=argv),self.assertRaisesRegex(ValueError,'(?s)'+why): self.go(*argv)
  self.assertEqual(self.cfg.read_text(),before)
 def test_plain_ids_need_no_token(self):
  self.env.unlink(); self.go('--admin','200000000000000001','--server',str(self.S),tty=False)
  self.assertEqual((self.tokens,self.disc()['admin_user_ids'],self.disc()['guild_id']),([],[200000000000000001],self.S))
  with self.assertRaisesRegex(ValueError,'No bot token'): self.go('--admin','alice',tty=False)
  with self.assertRaisesRegex(ValueError,'terminal'): self.go(tty=False)
 def test_typed_token_is_kept_in_the_private_file(self):
  self.env.write_text('# DISCORD_TOKEN=commented'); out=self.go('--list')
  self.assertEqual(self.env.read_text(),'# DISCORD_TOKEN=commented\nDISCORD_TOKEN=new.tok-en\n'); self.assertEqual(self.env.stat().st_mode&0o777,0o600); self.assertNotIn('new.tok-en',out)
  self.go('--list'); self.assertEqual(self.tokens,['new.tok-en']*2); self.assertEqual(self.source,f' in {self.env}')
  self.env.unlink(); (self.d/'conf.d').touch(); self.go('--list'); self.assertEqual((self.d/'conf.d').read_text(),'export DISCORD_TOKEN=new.tok-en\n')
  (self.d/'conf.d').unlink(); self.go('--list'); self.assertIn('not saved',self.err)
 def test_first_entry_of_a_list_shuts_the_others_out(self):
  self.config(); self.assertIn('from now on only the users',self.go('--user','alice')); self.assertNotIn('NOTE',self.go('--user','alicia'))
  self.assertIn('from now on only the channels',self.go('--channel','games'))
  self.assertIn('works for everyone',self.go(answers=['','-','','','','','','','n','n']))
 def test_unseen_and_too_many_choices_are_pointed_out(self):
  self.config(notify_channel_id=300000000000000099); self.members=[{'nick':None,'user':{'id':str(200000000000000100+i),'username':f'u{i}'}} for i in range(41)]
  out=self.go(answers=['u','u40','1','','','','','','','','n','n']); self.assertIn('41 found',out); self.assertIn('not visible to the bot (a new choice replaces it): 300000000000000099',out)
 def test_list_shows_ids_and_changes_nothing(self):
  before=self.cfg.read_text(); out=self.go('--list',tty=False)
  for x in ('Home','300000000000000003  #games','400000000000000001  @Friends','300000000000000004  Voice'): self.assertIn(x,out)
  self.assertEqual(self.cfg.read_text(),before)
 def test_first_steps_are_explained(self):
  self.flags=0; self.guilds=[[],[{'id':str(self.S),'name':'Home'}]]
  out=self.go(answers=['','','','','','','','','n']); self.assertIn('Presence Intent',self.err); self.assertIn('client_id=9&',out)
  self.guilds=[[]]
  with self.assertRaisesRegex(RuntimeError,'no server'): self.go('--list')
 def test_several_servers(self):
  self.guilds=[{'id':str(self.S),'name':'Home'},{'id':str(self.S2),'name':'Work'}]
  with self.assertRaisesRegex(ValueError,'(?s)add --server.*Work'): self.go('--role','friends')
  self.go('--server','work','--role','friends'); self.assertEqual(self.disc()['guild_id'],self.S2); self.assertIn(f'/guilds/{self.S2}/roles',self.asked)
  self.asked.clear(); self.go(answers=['','2','','','','','','','']); self.assertIn(f'/guilds/{self.S2}/roles',self.asked)
 def test_names_cannot_control_the_terminal(self):
  out=self.go(answers=['evil','1','','','','','','','','n','n']); self.assertIn('a?[31mx',out); self.assertNotIn('\x1b',out)
 def test_requests_to_discord(self):
  import http.client,urllib.error,email.message
  def head(**k):
   m=email.message.Message(); [m.__setitem__(a.replace('_','-'),b) for a,b in k.items()]; return m
  replies=[]; seen=[]
  def urlopen(req,timeout):
   seen.append(req); x=replies.pop(0)
   if isinstance(x,Exception): raise x
   return io.BytesIO(x)
  err=lambda code,**k: urllib.error.HTTPError('u',code,'',head(**k),io.BytesIO())
  with patch('urllib.request.urlopen',urlopen),patch.object(g.time,'sleep') as sleep:
   replies[:]=[err(429,Retry_After='2.5'),b'{"a":1}']; self.assertEqual(g.discord_api('t.k')('/x',query='あ&b'),{'a':1}); sleep.assert_called_once_with(2.5)
   self.assertEqual((seen[1].full_url,seen[1].get_header('Authorization')),('https://discord.com/api/v10/x?query=%E3%81%82%26b','Bot t.k')); self.assertTrue(seen[1].get_header('User-agent').startswith('DiscordBot ('))
   replies[:]=[err(401)]
   with self.assertRaisesRegex(RuntimeError,'token in /some/file'): g.discord_api('t.k',' in /some/file')('/x')
   for reply,why in ((http.client.IncompleteRead(b''),'Cannot reach'),(err(401),'token'),(err(403),'403'),(err(429,Retry_After='900'),'429'),(OSError('down'),'Cannot reach'),(b'<html>','Cannot reach')):
    replies[:]=[reply]
    with self.assertRaisesRegex(RuntimeError,why) as e: g.discord_api('t.k')('/x')
    self.assertNotIn('t.k',str(e.exception))
  with self.assertRaises(ValueError): g.discord_api('a\nb')
 def test_guide_inside_discord(self):
  import types
  thing=lambda i: types.SimpleNamespace(id=i)
  def body(invoke,calls,cfg):
   self.assertIn('discord-setup --admin 8',invoke('setup',uid=8))
   text=invoke('setup'); self.assertIn('✅ 管理者: <@7>',text); self.assertIn('⬜ /allow を使える人: 全員',text); self.assertIn('/gs-config voice-add',text); self.assertLess(len(text),2000)
   text=invoke('setup',user=thing(12),channel=thing(34)); self.assertIn('discord-setup --user 12 --channel 34',text)
   snippet=text.split('```json\n')[1].split('\n```')[0]; self.assertEqual(json.loads('{'+snippet+'}'),{'allowed_user_ids':[12],'allowed_channel_ids':[34]})
   self.assertIn('登録した人だけ',text); self.assertIn('登録したチャンネルだけ',text)
   self.assertEqual(calls,[])  # shown, never written from here
  BotHttpTests.run_bot(self,body)
  def locked(invoke,calls,cfg): self.assertNotIn('/gs-config voice-add',invoke('setup'))
  BotHttpTests.run_bot(self,locked,locked=['voice_channel_ids'])
 longest_sleep=None

class TuiTests(unittest.TestCase):
 """Keys pressed -> the CLI command that runs."""
 def press(self,keys,rules,h=24,w=100):
  import curses
  ran=[]; shown=[]
  class Win:
   def keypad(self,_): pass
   def getmaxyx(self): return h,w
   def erase(self): shown.clear()
   def addnstr(self,y,x,text,n,style): assert 0<=y<h and n<w; shown.append(text[:n])
   def refresh(self): pass
   def getch(self): return next(keys)
  keys=iter([ord(k) if isinstance(k,str) else k for k in keys]+[ord('q')]*2)  # the first one may only cancel a question
  def run(argv,**kw): ran.append(argv[2:]); return subprocess.CompletedProcess(argv,0,'OK: done\n','WARNING: careful\n')
  s={'next_id':9,'rules':rules,'reserved':[[r['proto'],r['port']] for r in rules]}
  with patch.object(curses,'wrapper',lambda f: f(Win())),patch.object(sys.stdin,'isatty',return_value=True),patch.object(sys.stdout,'isatty',return_value=True,create=True),\
       patch.object(g,'load',lambda: copy.deepcopy(s)),patch.object(g,'ts_ip',side_effect=RuntimeError('down')),patch.object(g.subprocess,'run',run): g.tui(Path('c.json'))
  return ran,list(shown)
 def rule(self,i,profile,enabled,**kw): return dict({'id':i,'name':'n','proto':'tcp','port':1000+i,'target':'192.168.1.9','target_port':1,'enabled':enabled,'profile':profile},**kw)
 def test_keys(self):
  import curses
  A,B,T=self.rule(1,'A',False),self.rule(2,'B',True),self.rule(3,'C',True,expires=9999999999); rows=[A,B,T]; down=curses.KEY_DOWN
  for keys,want in ((' ',[['on','1']]),([down,' '],[['off','2']]),('p',[['on','--profile','A']]),([down,'p'],[['off','--profile','B']]),
    ('dy',[['del','1','--yes']]),('dn',[]),('dq',[]),('xy',[['switch','A','--yes']]),('xn',[]),('ay',[['suspend']]),('an',[]),
    # A running time limit would be lost: ask first.
    ([down,down,' '],[]),([down,down,' ','y'],[['off','3']]),([down,down,'p','y'],[['off','--profile','C']]),
    ([down]*9+['d','y'],[['del','3','--yes']]),([curses.KEY_UP,'d','y'],[['del','1','--yes']])):
   with self.subTest(keys): self.assertEqual(self.press(list(keys),rows)[0],want)
 def test_screen(self):
  _,shown=self.press(' ',[self.rule(1,'A',False)]); text='\n'.join(shown)
  self.assertIn('Kernel unavailable: down',text); self.assertLess(text.index('WARNING: careful'),text.index('OK: done'))
  self.assertEqual(self.press('d x',[])[0],[]); self.press(' ',[self.rule(i,'A',False) for i in range(1,40)],h=3,w=2)
 def test_needs_a_terminal(self):
  with patch.object(sys.stdin,'isatty',return_value=False), self.assertRaisesRegex(RuntimeError,'terminal'): g.tui(Path('c.json'))


class BotHelperTests(unittest.TestCase):
 """Root side: whatever a compromised bot sends, the config decides."""
 def call(self,req,disc=None,state=None,**top):
  calls=[]
  def fake(argv,**kw):
   calls.append(argv[1:] if argv[0]=='SELF' else argv)
   return subprocess.CompletedProcess(argv,0,'','')
  with tempfile.TemporaryDirectory() as d:
   d=Path(d); cfg=d/'config.json'
   cfg.write_text(json.dumps(dict({'preset_file':'x.json','profiles':{'MC':{'preset':'p'},'Other':{'preset':'p'}},
    'discord':dict({'profiles':['MC'],'allow_ttl':'30m','public_ip':'9.9.9.9'},**(disc or {}))},**top)))
   cfg.chmod(0o640)
   (d/'rules.json').write_text(json.dumps(state or {'next_id':1,'rules':[],'reserved':[]}))
   g.BAN_HISTORY.clear(); g.IGNORE_IPS.clear()
   try:
    with patch.object(g,'DIR',d),patch.object(g,'DB',d/'rules.json'),patch.object(g,'self_command',lambda:['SELF']),\
         patch.object(g.subprocess,'run',fake):
     rc=g.bot_helper(cfg,(req if isinstance(req,str) else json.dumps(req)).encode())
   finally: g.BAN_HISTORY.clear(); g.IGNORE_IPS.clear()
   self.mode=cfg.stat().st_mode&0o777
   return rc,calls,json.loads(cfg.read_text())
 def allowed(self,issued):
  return {'next_id':1,'rules':[],'reserved':[],'allows':[{'profile':'MC','ip':'8.8.8.8','issued':issued,'expires':9999999999}]}
 def test_allow_policy_comes_from_config(self):
  _,calls,_=self.call({'op':'allow','profile':'MC','ip':'8.8.8.8','ttl':'30d','daddr':'1.1.1.1'})
  self.assertEqual(calls[0],['allow','MC','8.8.8.8','--ttl','30m','--daddr','9.9.9.9','--link']); self.assertEqual(len(calls),1)
 def test_rejects_everything_else(self):
  for req in ('','[]','{','null','['*4000,{'op':'suspend'},{'op':['on']},{'op':'del','profile':'MC'},{'op':'allow','profile':'Other','ip':'8.8.8.8'},
              {'op':'allow','profile':'MC','ip':'--renew'},{'op':'allow','profile':'MC'},{'op':'on','profile':'--help'},{'op':'off','profile':['MC']},
              {'op':'renew','profile':'MC','ip':'8.8.8.8'},{'op':'config-set','key':'admin_user_ids','value':[1]},
              {'op':'config-set','key':'webhook_secret','value':'x'*16},{'op':'config-set','key':['a'],'value':1},
              {'op':'config-set','key':'allow_ttl','value':'99d'},{'op':'config-set','key':'public_ip','value':'10.0.0.1'},
              {'op':'config-set','key':'voice_channel_ids','value':['x']},{'op':'config-set','key':'token_ttl','value':True}):
   with self.subTest(req), self.assertRaises(ValueError): self.call(req)
  for disc in ({'locked':['allow_ttl']},{'config_via_discord':False}):
   with self.assertRaisesRegex(ValueError,'locked'): self.call({'op':'config-set','key':'allow_ttl','value':'1h'},disc)
  with self.assertRaises(ValueError): self.call({'op':'allow','profile':'MC','ip':'8.8.8.8'},mode='tailscale')
 def test_renewal_lifetime_enforced(self):
  now=int(time.time()); req={'op':'renew','profile':'MC','ip':'8.8.8.8'}
  self.assertEqual(self.call(req,state=self.allowed(now-60))[1][0][-1],'--renew')
  with self.assertRaisesRegex(ValueError,'lifetime'): self.call(req,state=self.allowed(now-90000))
 def test_revoke_bans_only_current_allow_holders(self):
  req={'op':'revoke','profile':'MC','ip':'8.8.8.8'}
  self.assertEqual(self.call(req)[1],[])
  _,calls,_=self.call(req,state=self.allowed(1))
  self.assertEqual(calls,[['unallow','MC','8.8.8.8','--revoke']])
  self.assertEqual(self.call(dict(req,own=True),state=self.allowed(1))[1],[['unallow','MC','8.8.8.8','--no-ban']])
  self.assertEqual(self.call(dict(req,op='unallow'))[1],[['unallow','MC','8.8.8.8','--no-ban']])
 def test_config_set_preserves_file(self):
  _,_,saved=self.call({'op':'config-set','key':'allow_ttl','value':'2h'})
  self.assertEqual(saved['discord']['allow_ttl'],'2h'); self.assertEqual(saved['preset_file'],'x.json'); self.assertEqual(self.mode,0o640)
 def test_bot_refuses_root_and_helper_requires_it(self):
  with patch.object(sys,'argv',['game-share','bot']), self.assertRaisesRegex(RuntimeError,'must not run as root'): g.main()
  with patch.object(sys,'argv',['game-share','bot-helper']),patch.object(g.os,'geteuid',lambda:1000), self.assertRaisesRegex(RuntimeError,'sudo'): g.main()


if __name__=='__main__': unittest.main()
