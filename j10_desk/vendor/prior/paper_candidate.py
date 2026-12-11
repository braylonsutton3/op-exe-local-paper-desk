"""Independent incremental implementation of MR-20261029-R2-B05-PERSONAL.
No broker, network, pandas, saved signal dates, or production writes.
"""
import math
from datetime import datetime
from zoneinfo import ZoneInfo
ET=ZoneInfo('America/New_York')
VERSION='MR-20261029-R2-B05-PERSONAL'
class Engine:
 def __init__(self,slip=.25,fee=1.30):
  self.slip=slip;self.fee=fee;self.prev=None;self.atr=None;self.n=0;self.daily_atr=None;self.daily_count=0;self.prior_close=None;self.volumes=[];self.day=None;self.rth=[];self.used=set();self.net=0.;self.pending=None;self.position=None;self.trades=[];self.events=[];self.decision={'signal':'WAIT','reason':'History warmup'};self.contiguous=False;self.daily=None
 def finish_day(self):
  if self.daily:
   h,l,c=self.daily;tr=h-l if self.prior_close is None else max(h-l,abs(h-self.prior_close),abs(l-self.prior_close))
   self.daily_atr=tr if self.daily_atr is None else self.daily_atr+(tr-self.daily_atr)/14
   self.prior_close=c;self.daily_count+=1
 def bracket(self,q,o):
  s=q['side'];entry=o+s*self.slip;stop=entry-s*q['distance'] if 'distance' in q else q['stop']
  stop=(math.floor(stop*4) if s==1 else math.ceil(stop*4))/4;risk=s*(entry-stop)
  target=q.get('target',entry+s*q.get('rr',2)*risk);target=(math.ceil(target*4) if s==1 else math.floor(target*4))/4
  if not (1<=risk<=50 and s*(target-entry)>=2*risk-1e-8 and -200<self.net<200 and 2*risk+self.fee+2*self.slip<=200+self.net):return None
  return dict(sleeve=q['sleeve'],side=s,entry=entry,stop=stop,initial_stop=stop,target=target,risk=risk,contracts=1,version=VERSION,cost_risk_dollars=round(2*risk+self.fee+2*self.slip,2),reward_risk=round(s*(target-entry)/risk,4),management='Fixed stop and target; stop first; 15:55 ET flatten; no breakeven or trailing')
 def push(self,b,allow_entries=True,fresh=True):
  """One observed completed bar. time is aware UTC bar-open epoch seconds.
  Next-open fills are hypothetical and become knowable only after its close.
  """
  self.events=[];t=b['time'];dt=datetime.fromtimestamp(t,ET);day=dt.date().isoformat();m=dt.hour*60+dt.minute
  if self.prev is not None and t<=self.prev['time']:raise ValueError('Non-increasing tape')
  gap=self.prev is not None and t-self.prev['time']!=60
  if self.position and gap:
   self.position['unresolved']=True;self.events.append({'kind':'UNRESOLVED_FEED_GAP','time':t})
  if gap:self.pending=None
  if day!=self.day:
   self.finish_day();self.day=day;self.daily=None;self.rth=[];self.used=set();self.net=0.;self.pending=None;self.contiguous=False
  tr=b['high']-b['low'] if self.prev is None else max(b['high']-b['low'],abs(b['high']-self.prev['close']),abs(b['low']-self.prev['close']))
  self.atr=tr if self.atr is None else self.atr+(tr-self.atr)/28;self.n+=1
  isrth=570<=m<960
  if isrth:
   if not self.rth:self.contiguous=m==570
   else:self.contiguous=self.contiguous and t-self.rth[-1]['time']==60
   self.daily=[b['high'],b['low'],b['close']] if self.daily is None else [max(self.daily[0],b['high']),min(self.daily[1],b['low']),b['close']]
   pv=(self.rth[-1]['pv'] if self.rth else 0)+(b['high']+b['low']+b['close'])/3*b['volume'];vol=(self.rth[-1]['cumvol'] if self.rth else 0)+b['volume']
   row={**b,'pv':pv,'cumvol':vol,'vwap':pv/vol if vol else None};self.rth.append(row)
  self.decision={'version':VERSION,'signal':'WAIT','reason':'No qualifying completed setup','time':t,'mode':'PAPER ONLY','model':'next-open known after close'}
  exited=False
  if self.pending:
   q=self.pending;self.pending=None
   if not gap and t==q['signal_time']+60 and fresh and allow_entries and not self.position:
    p=self.bracket(q,b['open'])
    if p:
     p.update(entry_time=t,signal_time=q['signal_time'],session=day,year=dt.year);self.position=p;self.used.add(p['sleeve']);self.events.append({'kind':'PAPER_FILL','position':dict(p)})
  if self.position:
   p=self.position;s=p['side'];raw=None;reason=None
   if not p.get('unresolved'):
    if (b['low']<=p['stop'] if s==1 else b['high']>=p['stop']):raw=min(b['open'],p['stop']) if s==1 else max(b['open'],p['stop']);reason='STOP'
    elif (b['high']>=p['target'] if s==1 else b['low']<=p['target']):raw=p['target'];reason='TARGET'
    elif isrth and m+1>=955:raw=b['close'];reason='SESSION'
    if reason:
     px=raw-s*self.slip;p.update(exit=px,exit_time=t,pnl=round((px-p['entry'])*s*2-self.fee,8),reason=reason);self.trades.append(dict(p));self.net+=p['pnl'];self.position=None;exited=True;self.events.append({'kind':'PAPER_EXIT','trade':dict(p)})
   self.decision['reason']='Position unresolved after feed gap' if p.get('unresolved') else 'Position managed with fixed stop/target'
  # Opening denominator excludes today; append its completed volume once only.
  if isrth and m==599 and self.contiguous and len(self.rth)==30:
   self.opening_ratio=sum(x['volume'] for x in self.rth)/self.median(self.volumes[-20:]) if len(self.volumes)>=20 and self.median(self.volumes[-20:])>0 else None
   self.volumes.append(sum(x['volume'] for x in self.rth))
  if isrth and not self.position and not exited:
   reason=None
   if not fresh:reason='Stale feed: no new paper entries'
   elif not allow_entries:reason='Entry session excluded by replay protocol'
   elif not self.contiguous:reason='Incomplete observed RTH prefix'
   elif self.n<28 or self.daily_count<14:reason='Indicator warmup: 28 minute bars and 14 observed RTH sessions required'
   elif dt.weekday()>=5:reason='Weekday RTH only'
   elif not -200<self.net<200:reason='Session realized net entry gate'
   if reason:self.decision['reason']=reason
   elif len(self.rth)>=3 and m+1<955:
    a=self.rth;c=b['close'];cs=[];da=self.daily_atr;pc=self.prior_close
    if dt.weekday() in (0,3) and 573<=m+1<=580 and 'gap' not in self.used and pc is not None:
     g=a[0]['open']-pc;s=-1 if g>0 else 1 if g<0 else 0
     untouched=max(x['high'] for x in a)<pc if s==1 else min(x['low'] for x in a)>pc
     if .5<=abs(g)/da<=1.5 and s*(c-a[-2]['close'])>0 and s*(a[-2]['close']-a[-3]['close'])>0 and untouched:cs.append(dict(sleeve='gap',side=s,distance=25,target=pc))
    if len(a)>=30:
     move=a[29]['close']-a[0]['open'];s=1 if move>0 else -1 if move<0 else 0;ratio=getattr(self,'opening_ratio',None)
     morning=a[-1]['vwap'] is not None and bool(s) and ratio is not None and ratio>=1.2 and abs(move)>=.3*da
     if morning and m==599 and 'opening' not in self.used and s*(c-a[-1]['vwap'])>0:cs.append(dict(sleeve='opening',side=s,stop=min(x['low'] for x in a[:30])-.25 if s==1 else max(x['high'] for x in a[:30])+.25))
     if morning and 600<=m+1<=870 and 'vwap' not in self.used:
      prev=a[-2]
      if prev['vwap'] is not None and prev['low']<=prev['vwap']<=prev['high'] and s*(prev['close']-prev['vwap'])>0 and s*(c-prev['close'])>0 and s*(c-a[-1]['vwap'])>0:cs.append(dict(sleeve='vwap',side=s,distance=2*self.atr,rr=2.5))
     if morning and m==899 and 'late' not in self.used and s*(c-a[-1]['vwap'])>0:cs.append(dict(sleeve='late',side=s,distance=.15*da,rr=2))
    if cs:
     q=cs[0];q.update(signal_time=t);self.pending=q
     self.decision.update(signal='LONG' if q['side']==1 else 'SHORT',sleeve=q['sleeve'],reason='Qualified setup; next consecutive observed open modeled, risk rechecked',setup=q,indicative=self.bracket(q,c))
     self.events.append({'kind':'SETUP_ALERT','decision':dict(self.decision)})
  self.prev=dict(b)
  return self.decision
 @staticmethod
 def median(xs):
  v=sorted(xs);n=len(v);return (v[(n-1)//2]+v[n//2])/2
