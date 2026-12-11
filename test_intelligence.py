import unittest
import intelligence
from test_app import tape
class IntelligenceTests(unittest.TestCase):
 def test_direction_and_staleness(self):
  for side,want in [(1,'UPTREND'),(-1,'DOWNTREND')]:
   bars=tape(120,side);r=intelligence.classify(bars,bars[-1]['time']+60)
   self.assertEqual(r['regime'],want);self.assertEqual(r['status'],'CURRENT')
   self.assertEqual(intelligence.classify(bars,bars[-1]['time']+600)['status'],'STALE / HISTORICAL')
 def test_gap_resets_context(self):
  b=tape(150);b[-1]['time']+=60
  self.assertNotEqual(intelligence.classify(b,b[-1]['time']+60)['status'],'CURRENT')
 def test_pivot_confirmed_only_after_two_right_bars(self):
  bars=[{'time':i*300,'high':v+1,'low':v-1} for i,v in enumerate([1,2,5,2,1])]
  self.assertEqual(intelligence.pivots(bars[:4]),[])
  p=intelligence.pivots(bars);self.assertEqual(p[0]['confirmed_at'],1500);self.assertEqual(p[0]['price'],6)
 def test_caps_and_independent_sessions(self):
  b=tape(1)[0];ts=b['time'];trade={'exit':1,'exit_time':ts,'pnl':200}
  self.assertFalse(intelligence.risk_state([trade],ts)['entry_allowed'])
  self.assertTrue(intelligence.risk_state([trade],ts+10*3600)['entry_allowed'])
  self.assertFalse(intelligence.risk_state([{'exit':1,'exit_time':ts,'pnl':-200}],ts)['entry_allowed'])
 def test_store_risk_blocks_new_pending_after_limit(self):
  import tempfile,app
  from pathlib import Path
  with tempfile.TemporaryDirectory() as d:
   s=app.Store(Path(d)/'test.db');bars=tape(65)
   ts=bars[0]['time']
   with s.db:s.db.execute('INSERT INTO positions(side,entry,stop,target,entry_time,exit,exit_time,pnl,reason) VALUES(?,?,?,?,?,?,?,?,?)',('LONG',1,1,1,ts,1,ts,200,'SYNTHETIC TEST'))
   for b in bars:s.ingest(b,b['time']+60)
   self.assertIsNone(s.meta('pending'));self.assertEqual(s.db.execute('select count(*) from positions').fetchone()[0],1)
   s.db.close()
 def test_registry_never_claims_missing_rules_executable(self):
  self.assertEqual(len(intelligence.registry()),7)
  self.assertTrue(all(not s['execution_enabled'] for s in intelligence.registry()))
if __name__=='__main__':unittest.main()
