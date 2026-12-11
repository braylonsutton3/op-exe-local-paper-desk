import json,tempfile,unittest
from pathlib import Path
import operations,recover,app
from test_app import tape,payload
class OperationalTests(unittest.TestCase):
 def test_fresh_stale_and_clock(self):
  b=tape();t=b[-1]['time']+60
  self.assertEqual(operations.health(b,t)['status'],'FRESH')
  self.assertEqual(operations.health(b,t+91)['status'],'STALE')
  self.assertEqual(operations.health(b,t-1)['status'],'CLOCK ANOMALY')
 def test_gaps_and_level_no_lookahead(self):
  b=tape(30)
  self.assertEqual(len(operations.context(b[:29])['levels']),1)
  self.assertEqual(len(operations.context(b)['levels']),3)
  missing=b[:10]+b[11:]
  self.assertEqual(operations.gaps(missing)[0]['missing_minutes'],1)
  self.assertEqual(len(operations.context(missing)['levels']),1)
 def test_incomplete_higher_timeframe_not_regime(self):
  r=operations.context(tape(80));self.assertEqual(r['timeframes']['5']['status'],'UNVERIFIED');self.assertEqual(r['iv_gamma']['status'],'UNVERIFIED')
 def test_recovery_atomic_idempotent_isolated(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);db=p/'live.db';s=app.Store(db);bars=tape(3)
   s.ingest(bars[0],bars[0]['time']+60);s.ingest(bars[2],bars[2]['time']+60)
   before=[tuple(r) for r in s.db.execute('select * from decisions')]
   f=p/'history.jsonl';f.write_text('\n'.join(json.dumps(payload(b)) for b in bars))
   self.assertFalse(recover.recover(f,db,'SYNTHETIC TEST')['live_decisions_changed']);recover.recover(f,db,'SYNTHETIC TEST')
   self.assertEqual(s.db.execute('select count(*) from recovered_candles').fetchone()[0],3)
   self.assertEqual(len(s.bars()),2);self.assertEqual(before,[tuple(r) for r in s.db.execute('select * from decisions')])
   bad=[dict(b) for b in bars];bad[-1]['close']+=.25;f.write_text('\n'.join(json.dumps(payload(b)) for b in bad))
   with self.assertRaises(ValueError):recover.recover(f,db,'SYNTHETIC TEST')
   self.assertEqual(s.db.execute('select count(*) from recovered_candles').fetchone()[0],3);s.db.close()
if __name__=='__main__':unittest.main()
