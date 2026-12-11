"""J10 paper-only execution and point-in-time observed-prefix candidate adapter."""
import contextlib,hashlib,inspect,json,math,sys
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'vendor'))
import research as r
import numpy as np
import pandas as pd
ET=ZoneInfo('America/New_York');VERSION='J10-PAPER-CAUSAL-1';SLIP=.25;FEE=1.30
CONFIG=json.loads((ROOT/'J10.json').read_text())

def observed_prepare(d):
 sess,keys,active,coverage,ag=r.prepare(d)
 if len(d):
  key=keys[-1];ix=np.flatnonzero(keys==key) if key else []
  if len(ix):
   group=d.iloc[ix];start=570 if sess[-1]=='NY' else 1080;t=group.index[0]
   if t.hour*60+t.minute==start and all(np.diff(group.index.as_unit('ns').asi8)==60_000_000_000):active[ix]=True
 return sess,keys,active,coverage,ag

# Exact generator source, with separately documented causal eligibility adapter and latest closed-bar prior setup.
ns=dict(r.__dict__);ns['prepare']=observed_prepare
src=inspect.getsource(r.generate).replace('i+1<N and cont','cont')
src=src.replace('return sorted(rows+prior,key=order),f,coverage,active','return sorted(rows+prior,key=order),f,coverage,active,eng')
exec(compile(src,'J10_observed_prefix_generator','exec'),ns)


def candidates(bars):
 if not bars:return [],{}
 d=pd.DataFrame(bars);d.index=pd.to_datetime(d.pop('time'),unit='s',utc=True).dt.tz_convert('America/New_York');d=d[['open','high','low','close','volume']].astype(float)
 with contextlib.redirect_stdout(contextlib.nullcontext() if False else __import__('io').StringIO()):qq,f,coverage,active,eng=ns['generate'](d)
 # Reproduce latest opposite confirmed5m stop at rejection, including touch invalidation.
 _,_,_,_,ag=r.prepare(d);st=r.Structure(2);ids=[];states=[];last=None;hk=lk=-1
 for i,b in ag[5].items():
  t=d.index[i]
  if last is None or (t-last).total_seconds()!=300:st=r.Structure(2);hk=lk=-1
  ph=st.h[-1][0] if st.h else None;pl=st.l[-1][0] if st.l else None;st.update(b,t+pd.Timedelta(minutes=1))
  if st.h and st.h[-1][0]!=ph:hk=i
  if st.l and st.l[-1][0]!=pl:lk=i
  ids.append(i);states.append((st.h[-1][1] if st.h else np.nan,st.l[-1][1] if st.l else np.nan,hk,lk));last=t
 # Import only the pure chop feature/decision definitions, not its research runner.
 from collections import deque
 chop_ns=dict(r.__dict__)
 import ast
 tree=ast.parse((ROOT/'chop_pure.py').read_text());exec(compile(tree,str(ROOT/'chop_pure.py'),'exec'),chop_ns)
 w=deque(maxlen=21);cids=[];cv=[];last=None;prev=False
 for i,b in ag[5].items():
  t=d.index[i]
  if last is None or (t-last).total_seconds()!=300:w.clear();prev=False
  w.append(b);v=chop_ns['describe'](w,prev);cids.append(i);cv.append(v);prev=bool(v[9]) if len(w)>=6 else False;last=t
 out=[];c={**CONFIG['parent'],'family':'union'};a=d.to_numpy();now=len(d)-1
 for q in qq:
  if q['signal_i']!=now:continue
  q=dict(q);z=q['side'];k=q['signal_i'];pr=q['family']=='prior'
  if not pr:
   idx=np.searchsorted(ids,k,side='right')-1
   if idx<0:continue
   state=states[idx];price=state[1 if z==1 else 0];confirmed=state[3 if z==1 else 2]
   if not np.isfinite(price):continue
   stop=price-z*.25;begin=max(q['known_i'],confirmed)
   if (a[begin:k+1,2].min()<=stop if z==1 else a[begin:k+1,1].max()>=stop):continue
   q['stop']=float(stop)
   ci=np.searchsorted(cids,q['known_i']-1,side='right')-1
   if ci<0 or not chop_ns['decision'](q,c,cv[ci],a)[0]:continue
  if not r.allowed(q,c):continue
  q.update(signal_time=bars[k]['time'],known_time=bars[q['known_i']]['time'],sleeve=q['source'] if pr else 'discretionary',entry_time=bars[k]['time']+60)
  out.append(q)
 out.sort(key=r.order)
 today_window=bool(eng.rth and eng.contiguous and len(eng.rth)>=30)
 warm=dict(observed_prior_RTH_sessions=eng.daily_count,required_prior_RTH_sessions=14,prior_opening_volume_windows=max(0,len(eng.volumes)-int(today_window)),required_opening_volume_windows=20,observed_bars=len(d),complete_RTH_sessions=int(coverage[(coverage.session=='NY')&coverage.complete].shape[0]) if len(coverage) else 0,current_prefix_eligible=bool(active[-1]),quality_flags=dict(context15=int(f[-1,3]),sma5=bool(np.isfinite(f[-1,4])),vwap=bool(np.isfinite(f[-1,6]))),timestamp=bars[-1]['time'])
 # Only JSON-safe data cross the checkpoint boundary.
 clean=json.loads(json.dumps(out,default=lambda v:v.item() if isinstance(v,np.generic) else str(v)))
 return clean,warm

class Manager:
 def __init__(self):self.position=None;self.pending=[];self.last=None;self.net={};self.disc_used=[];self.prior_used=[];self.trades=[];self.events=[];self.decision={'signal':'WAIT','reason':'Waiting for observed history','version':VERSION}
 def bracket(self,q,o):
  z=q['side'];pr=q['family']=='prior';entry=o+z*SLIP;stop=entry-z*q['distance'] if pr and 'distance' in q else q['stop'];stop=(math.floor(stop*4) if z==1 else math.ceil(stop*4))/4;risk=z*(entry-stop);net=self.net.get(q['day'],0.)
  if risk<=0 or (not pr and risk>99):return None
  if pr and (not 1<=risk<=50 or not -200<net<200 or 2*risk+FEE+2*SLIP>200+net):return None
  target=q.get('target',entry+z*q.get('rr',2)*risk) if pr else entry+z*2*risk;target=(math.ceil(target*4) if z==1 else math.floor(target*4))/4
  if z*(target-entry)<=0 or pr and z*(target-entry)<2*risk-1e-8:return None
  tp2=tp3=None
  if not pr:
   beyond=sorted(z*(x-entry) for x in q['levels'] if z*(x-target)>.001);ex=q.get('extreme')
   if ex is not None and beyond and z*(ex-entry)>beyond[0]+.001:tp2=entry+z*beyond[0];tp3=ex
  return dict(side=z,sleeve=q['sleeve'],family=q['family'],entry=entry,stop=stop,initial_stop=stop,target=target,initial_target=target,tp1=target,tp2=tp2,tp3=tp3,stage=0,risk=risk,contracts=1,signal_time=q['signal_time'],entry_time=q['entry_time'],day=q['day'],session=q['session'],version=VERSION,management='Fixed bracket' if pr else 'J10 structural step management',cost_risk_dollars=2*risk+FEE+2*SLIP,reward_risk=z*(target-entry)/risk)
 def push(self,b,allow_entries=False,fresh=False):
  self.events=[];stamp=b['time'];dt=datetime.fromtimestamp(stamp,ET);gap=self.last is not None and stamp-self.last!=60
  if self.last is not None and stamp<=self.last:raise ValueError('Non-increasing tape')
  if gap:
   self.pending=[]
   if self.position:self.position['unresolved']=True;self.events.append({'kind':'UNRESOLVED_FEED_GAP','time':stamp})
  # Resolve previous completed signal at next observed open; decision becomes knowable after this candle closes.
  for q in self.pending:
   if self.position or gap or not fresh or not allow_entries or stamp!=q['entry_time']:continue
   pr=q['family']=='prior';sid=q['day']+'_'+q['session'];used=q['day']+'_'+q['source']
   if pr and used in self.prior_used or not pr and sid in self.disc_used:continue
   p=self.bracket(q,b['open'])
   if p:
    self.position=p
    if pr:self.prior_used.append(used)
    else:self.disc_used.append(sid)
    self.events.append({'kind':'PAPER_FILL','position':dict(p)})
  self.pending=[];exited=False
  if self.position and not self.position.get('unresolved'):
   p=self.position;z=p['side'];pr=p['family']=='prior';stop=p['stop'];target=p['target'];hs=b['low']<=stop if z==1 else b['high']>=stop;ht=(b['high']>=target if z==1 else b['low']<=target) if pr else (b['high']>=target+.25 if z==1 else b['low']<=target-.25);px=None;why=None
   if hs:px=(min(b['open'],stop) if z==1 else max(b['open'],stop))-z*SLIP;why='STOP'
   elif ht:
    if not pr and p['tp2'] is not None and p['stage']==0:p.update(stage=1,stop=p['entry'],target=p['tp2']);self.events.append({'kind':'TP1_BE','time':stamp})
    elif not pr and p['stage']==1:p.update(stage=2,stop=p['tp2']-z*.25,target=p['tp3']);self.events.append({'kind':'TP2_TRAIL','time':stamp})
    else:px=target-z*SLIP if pr else target;why='TARGET'
   minute=dt.hour*60+dt.minute
   if px is None and ((pr and minute>=954) or (not pr and minute>=959)):px=b['close']-z*SLIP;why='SESSION'
   if px is not None:
    p.update(exit=px,exit_time=stamp,pnl=round(z*(px-p['entry'])*2-FEE,8),reason=why);self.trades.append(dict(p));self.net[p['day']]=self.net.get(p['day'],0.)+p['pnl'];self.position=None;exited=True;self.events.append({'kind':'PAPER_EXIT','trade':dict(p)})
  self.last=stamp;self.decision={'signal':'WAIT','reason':'Position unresolved after missing tape' if self.position and self.position.get('unresolved') else 'Managing open paper position' if self.position else 'No qualified next-open setup','version':VERSION}
  return exited
 def queue(self,qs,allow_entries,exited=False):
  if not allow_entries or self.position:return
  out=[]
  for q in qs:
   pr=q['family']=='prior';sid=q['day']+'_'+q['session'];used=q['day']+'_'+q['source']
   if pr and (used in self.prior_used or exited) or not pr and sid in self.disc_used:continue
   out.append(q)
  self.pending=out
  if out:
   q=out[0];self.decision.update(signal='LONG' if q['side']==1 else 'SHORT',sleeve=q['sleeve'],reason='J10 setup; next consecutive observed open, risk rechecked',setup=q);self.events.append({'kind':'SETUP_ALERT','decision':dict(self.decision)})
