import unittest,tempfile,json,sqlite3
from pathlib import Path
from datetime import datetime,timedelta
from unittest.mock import patch
import app,personal,engine,intelligence
from test_app import tape

def stamp(day='2026-10-28',clock='10:00'):
 return int(datetime.fromisoformat(day+'T'+clock).replace(tzinfo=personal.ET).timestamp())

def expand(seq):
 bars=[]
 for f in seq:
  for i in range(5):
   c=f['close'];bars.append({'symbol':'CME_MINI:MNQ1!','time':f['time']+60*i,'open':f['open'] if i==0 else c,'high':f['high'] if i==0 else c+.25,'low':f['low'] if i==0 else c-.25,'close':c,'volume':100,'received_at':f['time']+(i+1)*60})
 return bars

def structural_fixture():
 start=stamp(clock='09:30');five=[]
 for i in range(30):
  c=100+3*i+(8 if i%5==2 else -8 if i%5==0 else 0)
  five.append({'time':start+i*300,'open':c-.5,'high':c+1,'low':c-1,'close':c})
 five += [{'time':start+30*300,'open':198,'high':203,'low':197,'close':202},{'time':start+31*300,'open':201,'high':201.5,'low':199.75,'close':201}]
 bars=expand(five);t=start+32*300
 bars.append({'symbol':'CME_MINI:MNQ1!','time':t,'open':201,'high':202.5,'low':200.75,'close':202,'volume':100,'received_at':t+60})
 return bars,[{'label':'SYNTHETIC key level','price':200,'created':start-60}]

class PersonalTests(unittest.TestCase):
 def test_structural_real_generator_and_no_chasing(self):
  bars,levels=structural_fixture();r=personal.evaluate(bars,bars[-1]['time']+60,levels)
  self.assertEqual(r['signal'],'LONG',[(x['id'],x['reason']) for x in r['sleeves']]);self.assertEqual(r['sleeve'],'break_retest')
  self.assertEqual(r['structural_stop'],196.75)
  later={**bars[-1],'time':bars[-1]['time']+60,'close':202.25};again=personal.evaluate(bars+[later],later['time']+60,levels)
  self.assertEqual(next(x for x in again['sleeves'] if x['id']=='break_retest')['qualification'],'NOT QUALIFIED')
 def test_costs_room_and_fill_revalidation(self):
  c={'sign':1,'structural_stop':95,'fixed_distance':None,'fixed_target':None}
  plan,why=personal.fill_plan(c,100)
  self.assertEqual(plan['entry'],100.25);self.assertEqual(plan['target'],110.75);self.assertEqual(plan['risk_dollars'],12.3)
  self.assertIsNone(personal.fill_plan(c,100,[{'price':105}])[0])
  self.assertIsNone(personal.fill_plan(c,160)[0])
 def test_no_retroactive_be_and_short_symmetry(self):
  for sign in (1,-1):
   p={'side':'LONG' if sign==1 else 'SHORT','entry':100,'stop':100-sign*5,'target':100+sign*10,'initial_risk':5,'entry_time':stamp(),'session':'NY:2026-10-28'}
   b={'time':stamp(),'open':100,'high':106,'low':94,'close':100+sign*5}
   self.assertEqual(personal.exit_position(p,b)[1],'STOP')
   stop,action=personal.management(p,b,[]);self.assertEqual(stop,100);self.assertEqual(action,'MOVE STOP TO BE')
   # Management is a separate end-of-bar step; same candle's earlier low cannot stop at the new level.
 def test_stop_target_tie_and_adverse_gap(self):
  p={'side':'LONG','entry':100,'stop':95,'target':110,'session':'NY:2026-10-28'}
  self.assertEqual(personal.exit_position(p,{'time':stamp(),'open':93,'high':111,'low':90,'close':100}),(92.75,'STOP'))
 def test_asia_clock_midnight_and_ny_exit(self):
  self.assertEqual(personal.session(stamp(clock='00:30'))[0],'ASIA:2026-10-27')
  p={'side':'LONG','entry':100,'stop':90,'target':120,'session':'ASIA:2026-10-27'}
  def b(clock):return {'time':stamp(clock=clock),'open':100,'low':99,'high':101,'close':100}
  self.assertIsNone(personal.exit_position(p,b('01:58')))
  self.assertEqual(personal.exit_position(p,b('01:59'))[1],'ASIA_SESSION_EXIT')
  p['session']='NY:2026-10-28';self.assertEqual(personal.exit_position(p,b('15:54'))[1],'NY_SESSION_EXIT')
 def test_missing_data_and_holiday_block(self):
  bars,levels=structural_fixture();r=personal.evaluate(bars,bars[-1]['time']+151,levels)
  self.assertEqual(r['signal'],'WAIT')
  od=next(x for x in r['sleeves'] if x['id']=='opening_drive')
  self.assertEqual(next(c for c in od['checks'] if c['rule']=='Prior RTH ATR14 available')['status'],'UNVERIFIED')
  self.assertFalse(personal.calendar(stamp('2026-11-26'))[0]);self.assertFalse(personal.calendar(stamp('2027-01-04'))[0])
  self.assertIsNone(personal.inputs(tape(100))['prior_atr']);self.assertIsNone(personal.inputs(tape(100))['opening_ratio'])
 def test_end_to_end_store_fill_management_restart_gap(self):
  with tempfile.TemporaryDirectory() as d:
   db=Path(d)/'test.db';s=app.Store(db)
   with s.db:s.setmeta('active_engine',personal.VERSION)
   bars,levels=structural_fixture()
   with s.db:s.db.execute('INSERT INTO chart_levels(label,price,created) VALUES(?,?,?)',('SYNTHETIC level',200,levels[0]['created']))
   for b in bars:s.ingest(b,b['time']+60)
   self.assertIsNotNone(s.meta('personal_pending'))
   last=bars[-1];fill={**last,'time':last['time']+60,'open':202.25,'high':203,'low':202,'close':202.5}
   s.ingest(fill,fill['time']+60);p=s.db.execute('select * from positions where exit is null').fetchone()
   self.assertEqual(p['sleeve'],'break_retest');self.assertEqual(p['version'],personal.VERSION)
   s.db.close();s=app.Store(db);self.assertEqual(s.meta('active_engine'),personal.VERSION)
   gap={**fill,'time':fill['time']+120,'low':1,'high':500};s.ingest(gap,gap['time']+60)
   p=s.db.execute('select * from positions where exit is null').fetchone();self.assertEqual(p['reason'],'UNRESOLVED_FEED_GAP');self.assertIsNone(p['pnl']);s.db.close()
 def test_once_per_session(self):
  bars,levels=structural_fixture();r=personal.evaluate(bars,bars[-1]['time']+60,levels,used=['break_retest'])
  self.assertNotEqual(r['signal'],'LONG')
if __name__=='__main__':unittest.main()

class SleeveBoundaryTests(unittest.TestCase):
 """Isolate each generator's gates from shared inputs, which have separate full-tape tests."""
 def bars(self,clock,day='2026-10-28',n=120,price=201):
  t=stamp(day,clock)-60*(n-1)
  return [{'symbol':'CME_MINI:MNQ1!','time':t+i*60,'open':price-.25,'high':price+1,'low':price-1,'close':price,'volume':100,'received_at':t+(i+1)*60} for i in range(n)]
 def features(self,bars,**extra):
  op=[{**b,'open':195,'low':195,'high':205,'close':205} for b in bars[-30:]]
  return {'rth':bars,'rth_complete':True,'opening':op,'opening_complete':True,'prior_atr':10,'prior_close':260,'rth_open':200,'morning_move':10,'opening_ratio':1.5,'vwap':190,'vwaps':{b['time']:190 for b in bars},**extra}
 def run_sleeve(self,bars,features,sleeve,context=None):
  ctx={'status':'CURRENT','regime':'UPTREND','structure':'HH / HL','sma20':190,'sma20_slope':1,'pivots':[],**(context or {})}
  with patch('personal.inputs',return_value=features),patch('personal.intelligence.classify',return_value=ctx):
   r=personal.evaluate(bars,bars[-1]['time']+60)
  return r,next(x for x in r['sleeves'] if x['id']==sleeve)
 def test_gap_monday_target_and_no_future_volume_gate(self):
  b=self.bars('09:33','2026-10-26',price=201)
  for x,v in zip(b[-3:],[199,200,201]):x.update(close=v,high=v+1,low=v-1)
  f=self.features(b,prior_atr=50,opening_ratio=None,morning_move=None)
  r,row=self.run_sleeve(b,f,'gap');self.assertEqual(row['qualification'],'QUALIFIED',row);self.assertEqual(r['sleeve'],'gap')
  f['prior_close']=240;r,row=self.run_sleeve(b,f,'gap');self.assertEqual(row['qualification'],'NOT QUALIFIED')
 def test_opening_drive_exact_boundary_and_missing_ratio(self):
  b=self.bars('09:59');f=self.features(b)
  r,row=self.run_sleeve(b,f,'opening_drive');self.assertEqual(row['qualification'],'QUALIFIED',row)
  f['opening_ratio']=None;r,row=self.run_sleeve(b,f,'opening_drive');self.assertEqual(row['qualification'],'WAIT / UNVERIFIED')
 def test_vwap_reclaim_and_progression(self):
  b=self.bars('10:09',price=202);b[-2].update(low=199,high=202,close=201);f=self.features(b,vwap=200,vwaps={x['time']:200 for x in b})
  r,row=self.run_sleeve(b,f,'vwap');self.assertEqual(row['qualification'],'QUALIFIED',row)
  b[-1]['close']=201;r,row=self.run_sleeve(b,f,'vwap');self.assertEqual(row['qualification'],'NOT QUALIFIED')
 def test_expansion_midpoint_and_countertrend(self):
  end=stamp(clock='10:10');seq=[]
  for i in range(22):
   seq.append({'time':end-(22-i)*300,'open':204,'high':205,'low':203,'close':204})
  seq[-2].update(open=200,high=210,low=200,close=209);seq[-1].update(open=208,high=208.5,low=203,close=204)
  b=expand(seq);f=self.features(b,vwap=206)
  r,row=self.run_sleeve(b,f,'expansion');self.assertEqual(row['qualification'],'QUALIFIED',row)
  b[-1]['close']=205.25;r,row=self.run_sleeve(b,f,'expansion');self.assertEqual(row['qualification'],'NOT QUALIFIED')
 def test_late_exact_entry_and_sma_conflict(self):
  b=self.bars('14:59');f=self.features(b)
  r,row=self.run_sleeve(b,f,'late');self.assertEqual(row['qualification'],'QUALIFIED',row)
  r,row=self.run_sleeve(b,f,'late',{'sma20_slope':-1});self.assertEqual(row['qualification'],'NOT QUALIFIED')
 def test_sma_impulse_retest_then_next_minute(self):
  start=stamp(clock='09:30');seq=[{'time':start+i*300,'open':100+i-.5,'high':101+i,'low':99+i,'close':100+i} for i in range(26)]
  seq[-2].update(high=140,low=110);seq[-1].update(low=113,high=126)
  b=expand(seq);t=start+26*300;b.append({'symbol':'CME_MINI:MNQ1!','time':t,'open':126,'high':128,'low':125.75,'close':127,'volume':100,'received_at':t+60})
  f=self.features(b);r,row=self.run_sleeve(b,f,'sma20',{'sma20':115,'sma20_slope':1});self.assertEqual(row['qualification'],'QUALIFIED',row)
  b[-1]['close']=125.75;r,row=self.run_sleeve(b,f,'sma20',{'sma20':115});self.assertEqual(row['qualification'],'NOT QUALIFIED')

class HistoryAndManagementTests(unittest.TestCase):
 def test_complete_prior_history_today_excluded_and_holes_block(self):
  today=datetime(2026,10,28).date();dates=[];d=today
  while len(dates)<21:
   if d.weekday()<5:dates.append(d)
   d-=timedelta(days=1)
  bars=[]
  for day in reversed(dates):
   t=stamp(day.isoformat(),'09:30')
   for i in range(390):bars.append({'symbol':'CME_MINI:MNQ1!','time':t+i*60,'open':100,'close':100,'high':500 if day==today else 101,'low':1 if day==today else 99,'volume':200 if day==today else 100,'received_at':t+(i+1)*60})
  f=personal.inputs(bars);self.assertEqual(f['prior_atr'],2);self.assertEqual(f['opening_ratio'],2)
  missing=stamp(dates[1].isoformat(),'09:30');f=personal.inputs([b for b in bars if b['time']!=missing]);self.assertIsNone(f['prior_atr']);self.assertIsNone(f['opening_ratio'])
 def test_future_manual_level_not_available_at_break(self):
  b,l=structural_fixture();l[0]['created']=b[-1]['time']+60
  r=personal.evaluate(b,b[-1]['time']+60,l);self.assertEqual(r['signal'],'WAIT')
 def test_trailing_stays_armed_on_pullback_and_cannot_widen(self):
  t=stamp();p={'side':'LONG','entry':100,'stop':100,'initial_risk':5,'entry_time':t,'management':'TRAIL ARMED'};b={'time':t+600,'close':106}
  piv=[{'kind':'LOW','price':105,'time':t+300,'confirmed_at':t+660}]
  with patch('personal.intelligence.pivots',return_value=piv):stop,action=personal.management(p,b,[])
  self.assertEqual(stop,104.75);self.assertEqual(action,'TRAIL')
  p['stop']=105.5
  with patch('personal.intelligence.pivots',return_value=piv):stop,action=personal.management(p,b,[])
  self.assertEqual(stop,105.5)
 def test_asia_exit_pnl_stays_in_entry_session(self):
  t=stamp(clock='01:59')+60
  p={'exit':101,'exit_time':t,'pnl':200,'session':'ASIA:2026-10-27'}
  self.assertFalse(intelligence.risk_state([p],stamp(clock='01:30'))['entry_allowed'])
  self.assertTrue(intelligence.risk_state([p],stamp(clock='10:00'))['entry_allowed'])
 def test_isolated_replay_same_engine_and_warmup_flat(self):
  bars,levels=structural_fixture();last=bars[-1];bars.append({**last,'time':last['time']+60,'open':202,'high':215,'low':202,'close':214})
  r=personal.simulate(bars,levels=levels);self.assertEqual(r['version'],personal.VERSION);self.assertEqual(r['trades'],1);self.assertEqual(r['tape'][0]['reason'],'TARGET')
  r=personal.simulate(bars,len(bars)-1,levels=levels);self.assertEqual(r['trades'],0);self.assertEqual(r['open_positions'],[])

class ReversalEvidenceTests(unittest.TestCase):
 def test_failed_breakout_uses_only_previously_confirmed_level(self):
  five=[{'time':300,'close':101},{'time':600,'close':99}]
  p={'kind':'HIGH','price':100,'confirmed_at':300}
  self.assertEqual(personal.reaction_watch(five,[p])[0]['kind'],'FAILED BULLISH BREAKOUT')
  self.assertEqual(personal.reaction_watch(five,[{**p,'confirmed_at':600}]),[])
