#!/usr/bin/env python3
"""Finite event-based research. No broker/network/production dependency."""
import json, hashlib, math, argparse, pickle, sys, time
from pathlib import Path
from collections import deque
import numpy as np
import pandas as pd
from structure_reference import Structure, Config, load, prepare
from prior.paper_candidate import Engine
P=Path(__file__).resolve().parent

def writejson(path,x):path.write_text(json.dumps(x,indent=2,default=lambda v:v.item() if isinstance(v,np.generic) else str(v),allow_nan=False))
def metric(rows):
 p=np.array([r['pnl'] for r in rows]);e=np.r_[0,p.cumsum()];loss=-p[p<0].sum()
 return dict(trades=len(p),win_rate=float((p>0).mean()*100) if len(p) else None,net=float(p.sum()),pf=float(p[p>0].sum()/loss) if loss else None,expectancy=float(p.mean()) if len(p) else None,max_dd=float((np.maximum.accumulate(e)-e).max()),worst=float(p.min()) if len(p) else None)
def bias(s):
 if len(s.h)<2 or len(s.l)<2:return 0
 return 1 if s.h[-1][1]>s.h[-2][1] and s.l[-1][1]>s.l[-2][1] else -1 if s.h[-1][1]<s.h[-2][1] and s.l[-1][1]<s.l[-2][1] else 0
class SignalEngine(Engine):
 def bracket(self,q,o):return None # collect EVERY raw prior opportunity; unified replay owns occupancy/budget.

def order(q):
 return (q['i'],0 if q['family']=='prior' else 1,q['known_i'],0 if q['source'].startswith('swing') else 1 if q['source'].startswith('or_') else 2 if q['source']=='open' else 3,q['source'])

def generate(d,radius=2,causal_prefix=False):
 sess,keys,active,coverage,agg=prepare(d);a=d.to_numpy();ts=d.index;N=len(a);epochs=ts.as_unit('ns').asi8//10**9
 weekday=np.array(ts.dayofweek);active &= np.where(sess=='NY',weekday<5,~np.isin(weekday,[4,5]))
 if causal_prefix:
  active=np.zeros(N,dtype=bool)
  for key,g in d.assign(key=keys,idx=np.arange(N)).query("key != ''").groupby('key',sort=False):
   ix=g['idx'].to_numpy();startminute=570 if key.endswith('_NY') else 1080
   if g.index[0].hour*60+g.index[0].minute!=startminute:continue
   if key.endswith('_NY') and g.index[0].dayofweek>=5 or key.endswith('_Asia') and g.index[0].dayofweek in [4,5]:continue
   for pos,k in enumerate(ix):
    if pos and epochs[k]-epochs[ix[pos-1]]!=60:break
    active[k]=True
 s5=Structure(radius);s15=Structure(radius);rows=[];prior=[];eng=SignalEngine();prevny=None;sid='';start=end=0;pending=[];fvgs=[];prev5=[];vol=pv=0.;vwap0=np.nan;closes=deque(maxlen=21);trq=deque(maxlen=20);prevclose=None;atr=None
 f=np.full((N,11),np.nan); # sma1,sma1prev,trend5,trend15,sma5,slope5,vwap,atr,eff5,volratio,fvg
 for i,(o,h,l,c,v) in enumerate(a):
  if i%100000==0:print('minute',i,flush=True)
  t=ts[i];cont=i>0 and epochs[i]-epochs[i-1]==60
  if not cont:s5=Structure(radius);s15=Structure(radius);closes.clear();prev5=[];fvgs=[];pending=[]
  tr=h-l if prevclose is None else max(h-l,abs(h-prevclose),abs(l-prevclose));atr=tr if atr is None else atr+(tr-atr)/28;prevclose=c
  smap=np.mean(list(closes)[-20:]) if len(closes)>=20 else np.nan;closes.append(c);sma=np.mean(list(closes)[-20:]) if len(closes)>=20 else np.nan
  # Indicators based solely on aggregates completed by this minute close.
  if i in agg[5]:
   b=agg[5][i];s5.update(b,t+pd.Timedelta(minutes=1));prev5.append(b);prev5=prev5[-21:]
   if len(prev5)>=3:
    if b[2]>prev5[-3][1]:fvgs.append([1,prev5[-3][1],b[2],i,False])
    if b[1]<prev5[-3][2]:fvgs.append([-1,b[1],prev5[-3][2],i,False])
  if i in agg[15]:s15.update(agg[15][i],t+pd.Timedelta(minutes=1))
  for g in fvgs:
   if not g[4] and (c<g[1] if g[0]==1 else c>g[2]):g[0]*=-1;g[4]=True
  fvgs=[g for g in fvgs if i-g[3]<=60]
  z5=bias(s5);z15=bias(s15);b5=list(s5.bars);sm5=np.mean([b[4] for b in b5[-20:]]) if len(b5)>=20 else np.nan;sm50=np.mean([b[4] for b in b5[-21:-1]]) if len(b5)>=21 else np.nan
  eff=abs(b5[-1][4]-b5[-10][4])/sum(abs(b5[k][4]-b5[k-1][4]) for k in range(len(b5)-9,len(b5))) if len(b5)>=10 and sum(abs(b5[k][4]-b5[k-1][4]) for k in range(len(b5)-9,len(b5))) else 0
  if keys[i]!=sid:
   sid=keys[i];pending=[];vol=pv=0.;vwap0=np.nan
   if active[i]:start=i;end=i+(390 if sess[i]=='NY' else 240)-1;op=o;orh=orl=None
  vw=np.nan
  if active[i]:
   pv+=(h+l+c)/3*v;vol+=v;vw=pv/vol
   if i-start==29:orh=float(a[start:i+1,1].max());orl=float(a[start:i+1,2].min())
  vr=v/np.mean(trq) if len(trq)==20 and np.mean(trq)>0 else np.nan;trq.append(v)
  f[i]=[sma,smap,z5,z15,sm5,sm5-sm50,vw,atr,eff,vr,int(any(g[0]==z5 for g in fvgs))]
  # Prior generator is unchanged except bracket disabled: state uses only completed bars.
  b=dict(time=int(epochs[i]),open=o,high=h,low=l,close=c,volume=v);eng.push(b,allow_entries=bool(active[i] and sess[i]=='NY'))
  if eng.pending and i+1<N and cont:
   q=eng.pending.copy();q.update(i=i+1,signal_i=i,end=end,family='prior',source=q['sleeve'],session='NY',day=str(t.date()),known_i=i)
   prior.append(q)
  if not active[i]:continue
  if i==end and sess[i]=='NY':prevny=(float(a[start:end+1,1].max()),float(a[start:end+1,2].min()),c)
  if i-start<30 or i>=end:vwap0=vw;continue
  levels=[]
  if s5.h:levels.append(('swing_high',s5.h[-1][1]))
  if s5.l:levels.append(('swing_low',s5.l[-1][1]))
  levels.extend([('or_high',orh),('or_low',orl),('open',op)])
  if prevny:levels.extend(zip(['prior_ny_high','prior_ny_low','prior_ny_close'],prevny))
  # Retests cannot share breakout candle. Current structure must still agree.
  remain=[]
  for q in pending:
   z=q['side'];lev=q['level'];stop=q['stop'];q['path_trend']=q.get('path_trend',True) and z5==z
   if i-q['known_i']>30 or (l<=stop if z==1 else h>=stop) or z*(c-lev)<0:continue
   reject=(l<=lev and min(o,c)>=lev and c>o and c>lev) if z==1 else (h>=lev and max(o,c)<=lev and c<o and c<lev)
   if reject:
    q={**q,'i':i+1,'signal_i':i,'delay':i-q['known_i'],'trend_ok':z==z5 and q['path_trend'],'ctx':int(z15==z),'sma_ok':int(z*(sm5-sm50)>0 and z*(c-sm5)>0),'vw_ok':int(z*(c-vw)>0 and np.isfinite(vwap0) and z*(vw-vwap0)>0),'fvg_ok':int(any(g[0]==z for g in fvgs)),'trigger':h+.25 if z==1 else l-.25,'rejection_low':l,'rejection_high':h}
    q['quality']=q['ctx']+q['sma_ok']+q['vw_ok']+q['fvg_ok'];rows.append(q)
   else:remain.append(q)
  pending=remain
  # Opening-range-only family has no trend gate; other candidates retain a strict structure flag.
  for source,lev in levels:
   if lev is None:continue
   for z in [1,-1]:
    if not (z*(a[i-1,3]-lev)<=0 and z*(c-lev)>0 and l<=lev<=h):continue
    stop=(s5.l[-1][1]-.25 if z==1 and s5.l else s5.h[-1][1]+.25 if z==-1 and s5.h else None)
    if stop is None or z*(c-stop)<=0:continue
    marked=sorted(set(float(x[1]) for x in levels));ext=s5.h[-1][1] if z==1 and s5.h else s5.l[-1][1] if z==-1 and s5.l else None
    pending.append(dict(known_i=i,i=i+1,side=z,stop=stop,level=lev,source=source,family='discretionary',session=sess[i],day=str(t.date()),end=end,levels=marked,extreme=ext,break_trend=z5==z))
  # Independent momentum: previous20 minute channel; completed breakout + volume>1.5 median-like mean.
  if i-start>=30:
   for z,lev in [(1,float(a[i-20:i,1].max())),(-1,float(a[i-20:i,2].min()))]:
    if z*(c-lev)>0 and vr>=1.5:
     rows.append(dict(i=i+1,signal_i=i,known_i=i,side=z,stop=c-z*2*atr,family='donchian',source='channel20',session=sess[i],day=str(t.date()),end=end,levels=[],extreme=None))
   sd=float(np.std(a[i-19:i+1,3]));dev=(c-vw)/sd if sd else 0
   z=-1 if dev>=2 else 1 if dev<=-2 else 0
   if z and z*(c-o)>0:
    rows.append(dict(i=i+1,signal_i=i,known_i=i,side=z,stop=c-z*2*atr,family='reversion',source='vwap_2sd',session=sess[i],day=str(t.date()),end=end,levels=[],extreme=None,vwap_target=vw))
  vwap0=vw
  if i==end and sess[i]=='NY':prevny=(float(a[start:end+1,1].max()),float(a[start:end+1,2].min()),c)
 # Above early continue on final minute would skip prevny: separately attach point-in-time NY via second pass below is avoided by update before continue fix.
 return sorted(rows+prior,key=order),f,coverage,active

def configs():
 base=dict(id='D00',family='discretionary',cap='day',management='extend',sma_exit=True,filter='none',rr=2.,risk=None,timeout=15,trigger=False,session='both',contracts=1)
 out=[base]
 changes=[('all',{'cap':'all'}),('session',{'cap':'session'}),('fixed2R',{'management':'fixed'}),('noSMA',{'sma_exit':False}),('BE1R',{'management':'be'}),('trail1R',{'management':'trail'}),('3R',{'management':'fixed','rr':3.}),('context15',{'filter':'ctx'}),('SMA5',{'filter':'sma_ok'}),('VWAP',{'filter':'vw_ok'}),('quality2',{'filter':'quality'}),('FVG',{'filter':'fvg_ok'}),('OR',{'filter':'OR'}),('NY',{'session':'NY'}),('Asia',{'session':'Asia'}),('risk20',{'risk':20}),('risk50',{'risk':50}),('timeout5',{'timeout':5}),('timeout30',{'timeout':30}),('trigger',{'trigger':True}),('partial2MNQ',{'contracts':2})]
 for k,(n,x) in enumerate(changes,1):out.append({**base,**x,'id':f'D{k:02}','label':n})
 for cap in ['day','all']:
  for mg in ['fixed','be','trail']:
   for gate in ['quality','ctx']:
    out.append({**base,'id':f'D{len(out):02}','cap':cap,'management':mg,'filter':gate})
 out.extend([{**base,'id':'D34','window':True},{**base,'id':'D35','window':True,'cap':'all'}])
 out.append({**base,'id':'P00','family':'prior','cap':'all','sma_exit':False,'management':'fixed'})
 out.append({**base,'id':'C00','family':'union','cap':'all'})
 out.append({**base,'id':'C01','family':'confluence','cap':'all','filter':'quality'})
 for fam in ['orb','donchian','reversion']:
  for cap in ['day','all']:
   for rr in [1.5,2.,3.]:out.append({**base,'id':f'B{len(out):02}','family':fam,'cap':cap,'rr':rr,'management':'fixed','sma_exit':False})
 return out

def allowed(q,c):
 fam=q['family'];cf=c['family']
 if cf=='prior':return fam=='prior'
 if cf in ['union','confluence'] and fam=='prior':return True
 if cf in ['discretionary','union','confluence']:
  if fam!='discretionary' or not q.get('break_trend') or not q.get('trend_ok') or q['delay']>c['timeout']:return False
 elif cf=='orb':
  if fam!='discretionary' or not q['source'].startswith('or_') or q['delay']>c['timeout']:return False
 elif fam!=cf:return False
 if c['session']!='both' and q['session']!=c['session']:return False
 gate=c['filter']
 if gate=='quality' and q.get('quality',0)<2:return False
 if gate=='OR' and not q['source'].startswith('or_'):return False
 if gate not in ['quality','OR','none'] and not q.get(gate):return False
 return True

def simulate(q,c,a,f,slip=.25,fee=1.30,net=0):
 i=q['i'];z=q['side'];prior=q['family']=='prior';contracts=c['contracts'] if not prior else 1
 o=a[i,0];entry=o+z*slip
 if not prior and c['trigger']:
  tr=q.get('trigger');
  if tr is None or (a[i,1]<tr if z==1 else a[i,2]>tr):return None
  entry=(max(o,tr) if z==1 else min(o,tr))+z*slip
 s=entry-z*q['distance'] if prior and 'distance' in q else q['stop'];s=math.floor(s*4)/4 if z==1 else math.ceil(s*4)/4
 risk=z*(entry-s)
 if risk<=0 or (c['risk'] is not None and not prior and risk>c['risk']):return None
 if prior:
  if not (1<=risk<=50 and -200<net<200 and 2*risk+fee+2*slip<=200+net):return None
  target=q.get('target',entry+z*q.get('rr',2)*risk)
 else:target=q.get('vwap_target',entry+z*c['rr']*risk)
 target=math.ceil(target*4)/4 if z==1 else math.floor(target*4)/4
 if z*(target-entry)<=0 or prior and z*(target-entry)<2*risk-1e-8:return None
 tp2=tp3=None
 if not prior and c['management']=='extend':
  ex=q.get('extreme');beyond=sorted([z*(x-entry) for x in q['levels'] if z*(x-target)>.001])
  if ex is not None and beyond and z*(ex-entry)>beyond[0]+.001:tp2=entry+z*beyond[0];tp3=ex
 initial_stop=s;stage=0;pendingexit=False;remaining=contracts;gross=0.;fills=[];collision=False;mae=0.;peak=0.
 for j in range(i,q['end']+1):
  o,h,l,close,v=a[j];mae=min(mae,z*((l if z==1 else h)-entry)*2*contracts);peak=max(peak,z*((h if z==1 else l)-entry)*2*contracts)
  if pendingexit:
   px=o-z*slip;reason='sma_exit';qty=remaining;fills.append((j,px,qty,reason));gross+=qty*z*(px-entry)*2;remaining=0;break
  hs=l<=s if z==1 else h>=s;ht=(h>=target if z==1 else l<=target) if prior else (h>=target+.25 if z==1 else l<=target-.25)
  if hs:
   px=(min(o,s) if z==1 else max(o,s))-z*slip;reason='stop';collision|=ht;fills.append((j,px,remaining,reason));gross+=remaining*z*(px-entry)*2;remaining=0;break
  if ht:
   if prior:
    px=target-z*slip;reason='target';fills.append((j,px,remaining,reason));gross+=remaining*z*(px-entry)*2;remaining=0;break
   if c['management']=='extend' and tp2 is not None and stage==0:
    stage=1;s=entry;target=tp2
   elif c['management']=='extend' and stage==1:
    stage=2;s=tp2-z*.25;target=tp3
    if remaining>1:
     qty=contracts//2;fills.append((j,tp2,qty,'partial_tp2'));gross+=qty*z*(tp2-entry)*2;remaining-=qty
   else:
    px=target;reason='target';fills.append((j,px,remaining,reason));gross+=remaining*z*(px-entry)*2;remaining=0;break
  # Completed-bar management changes activate next bar, never retrospectively.
  if not prior and c['management'] in ['be','trail'] and z*(close-entry)>=risk:
   ns=entry if c['management']=='be' else close-z*risk;s=max(s,ns) if z==1 else min(s,ns)
  if (prior and j>=q['end']-5) or j==q['end']:
   px=close-z*slip;reason='session';fills.append((j,px,remaining,reason));gross+=remaining*z*(px-entry)*2;remaining=0;break
  if not prior and c['sma_exit'] and j>0 and np.isfinite(f[j,0]) and np.isfinite(f[j,1]):
   pendingexit=z*(f[j,0]-f[j,1])<0 and z*(a[j-1,3]-f[j,1])>=0 and z*(close-f[j,0])<0
 assert remaining==0
 return dict(entry_i=i,exit_i=j,signal_i=q['signal_i'],known_i=q['known_i'],day=q['day'],session=q['session'],family=q['family'],source=q['source'],side=z,entry=entry,initial_stop=initial_stop,initial_target=(q.get('target',entry+z*q.get('rr',2)*risk) if prior else q.get('vwap_target',entry+z*c['rr']*risk)),risk=risk,contracts=contracts,exit=px,pnl=round(gross-fee*contracts,8),gross=gross,fees=fee*contracts,reason=reason,collision=collision,extension_available=tp2 is not None,mae=mae,mfe=peak,ctx=q.get('ctx'),sma_ok=q.get('sma_ok'),vw_ok=q.get('vw_ok'),fvg_ok=q.get('fvg_ok'),fills=json.dumps(fills))

def replay(qq,c,d,f,slip=.25,fee=1.30):
 a=d.to_numpy();rows=[];occupied=-1;days=set();sessions=set();used=set();daily={};seen=set()
 for q in qq:
  if not allowed(q,c):continue
  if c.get('window') and (d.index[q['i']].hour*60+d.index[q['i']].minute)>=(720 if q['session']=='NY' else 1230):continue
  i=q['i'];day=q['day'];sid=(day,q['session']);pr=q['family']=='prior'
  if i<=occupied or (pr and q['signal_i']<=occupied) or (not pr and c['cap']=='day' and day in days) or (not pr and c['cap']=='session' and sid in sessions):continue
  key=(i,q['side'],q.get('level',q['source']))
  if key in seen or pr and (day,q['source']) in used:continue
  r=simulate(q,c,a,f,slip,fee,daily.get(day,0))
  if r is None:continue
  seen.add(key);rows.append(r);occupied=r['exit_i'];days.add(day);sessions.add(sid);daily[day]=daily.get(day,0)+r['pnl']
  if pr:used.add((day,q['source']))
 return rows

def select(allrows,cs,ids):
 scores=[]
 for c in cs:
  if c['id'] not in ids:continue
  r=allrows[c['id']];dev=[x for x in r if x['year']<=2023];val=[x for x in r if x['year']==2024]
  daily={}
  for x in dev:daily[x['day']]=daily.get(x['day'],0)+x['pnl']
  v=np.array([daily.get(dt,0) for dt in DEV_DAYS]);score=float(v.mean()/v.std()) if v.std() else -1e9
  gate=len(dev)>=30 and len(val)>=15 and metric(dev)['net']>0 and metric(val)['net']>0
  scores.append(dict(id=c['id'],score=score,gate=gate,dev=metric(dev),validation=metric(val)))
 good=[s for s in scores if s['gate']];winner=max(good or scores,key=lambda x:x['score'])
 return dict(selected=winner['id'],qualified=bool(good),scores=scores)

def main():
 global DEV_DAYS
 ap=argparse.ArgumentParser();ap.add_argument('--cache',action='store_true');args=ap.parse_args();cfg=Config();d,audit=load(P/'data.csv',cfg);cs=configs();writejson(P/'configurations.json',cs);writejson(P/'input_audit.json',audit)
 cache=P/'features.pkl'
 if args.cache and cache.exists():qq,f,coverage,active=pickle.loads(cache.read_bytes())
 else:
  print('Generating causal candidates',flush=True);qq,f,coverage,active=generate(d);cache.write_bytes(pickle.dumps((qq,f,coverage,active)))
 qq.sort(key=order)
 coverage.to_csv(P/'session_coverage.csv',index=False);writejson(P/'candidate_counts.json',{fam:sum(q['family']==fam for q in qq) for fam in set(q['family'] for q in qq)})
 dates=np.array([str(t.date()) for t in d.index]);years=np.array(d.index.year);DEV_DAYS=sorted(set(dates[active&(years<=2023)]));out={}
 # Run ONLY development/validation before writing the selection lock.
 pre=[q for q in qq if d.index[q['i']].year<=2024]
 for c in cs:
  r=replay(pre,c,d,f)
  for x in r:x['year']=int(d.index[x['entry_i']].year)
  out[c['id']]=r
  print(c['id'],len(r),round(metric(r)['net'],2),flush=True)
 discrete=[c['id'] for c in cs if c['family']=='discretionary' and c['contracts']==1]
 ds=select(out,cs,discrete);bs=select(out,cs,[c['id'] for c in cs if c['contracts']==1]);combined=select(out,cs,['C00','C01'])
 lock=dict(discretionary=ds,overall=bs,combined=combined,protocol_hash=hashlib.sha256((P/'PROTOCOL.md').read_bytes()).hexdigest(),note='2025 not replayed by this script before lock; history previously exposed.')
 writejson(P/'selection_lock.json',lock);print('LOCK',ds['selected'],bs['selected'],combined['selected'],flush=True)
 # Audit the full family without choosing a replacement after evaluation.
 ledgers=[];summ=[]
 for c in cs:
  r=replay(qq,c,d,f)
  for x in r:
   x['year']=int(d.index[x['entry_i']].year);x['strategy']=c['id'];x['entry_time']=str(d.index[x['entry_i']]);x['exit_time']=str(d.index[x['exit_i']])
  out[c['id']]=r;ledgers+=r
  for period in ['all',2022,2023,2024,2025]:summ.append(dict(strategy=c['id'],period=period,**metric(r if period=='all' else [x for x in r if x['year']==period])))
 pd.DataFrame(ledgers).to_csv(P/'trades.csv',index=False);pd.DataFrame(summ).to_csv(P/'metrics.csv',index=False)
 cats={'1_baseline':'D00','2_combined':combined['selected'],'3_optimized_discretionary':ds['selected'],'4_overall':bs['selected']};writejson(P/'categories.json',cats)
 verify(d,qq,f,coverage,active,out,cs,cats)
 robustness(d,qq,f,out,cs,cats,dates,active)
 print('COMPLETE',cats,flush=True)

def verify(d,qq,f,coverage,active,out,cs,cats):
 checks={};ref=pd.read_csv(P/'prior/independent-stream-trades.csv');r=out['P00']
 checks['prior_count_matches']=len(r)==len(ref)
 checks['prior_net_matches']=abs(metric(r)['net']-ref.pnl.sum())<1e-6
 checks['prior_entries_match']=len(r)==len(ref) and all(int(d.index[x['entry_i']].timestamp())==int(y) for x,y in zip(r,ref.entry_time))
 checks['prior_exits_match']=len(r)==len(ref) and all(abs(x['pnl']-y)<1e-6 for x,y in zip(r,ref.pnl))
 for c in cs:
  rr=out[c['id']];checks[c['id']+'_nonoverlap']=all(x['exit_i']<y['entry_i'] for x,y in zip(rr,rr[1:]));checks[c['id']+'_accounting']=all(abs(x['pnl']-(x['gross']-x['fees']))<1e-6 for x in rr)
  checks[c['id']+'_timing']=all(x['entry_i']>x['signal_i']>=x['known_i'] for x in rr)
 checks['baseline_one_per_day']=len({x['day'] for x in out['D00']})==len(out['D00'])
 # Independent truncated prefix: compare all generated candidate fields and feature arrays,
 # exclude incomplete final session only, so retrospective completeness screens are held equal.
 cut=pd.Timestamp('2023-07-01',tz='America/New_York');dp=d[d.index<cut];qp,fp,cp,ap=generate(dp)
 whole=[q for q in qq if q['i']<len(dp)];checks['candidate_prefix_identical']=pickle.dumps(qp)==pickle.dumps(whole)
 checks['feature_prefix_identical']=bool(np.allclose(fp,f[:len(dp)],equal_nan=True))
 # Ledger rules entry/session alignment and exact fee/size.
 checks['session_boundaries']=all(d.index[x['entry_i']].date()==d.index[x['exit_i']].date() and x['fees']==1.30*x['contracts'] for rr in out.values() for x in rr)
 writejson(P/'verification.json',checks)
 if not all(checks.values()):print('CHECK FAILURES',[k for k,v in checks.items() if not v],flush=True)
 # Save signal/feature data for audit without a huge duplicated pickle in final deliverable.
 selected=set(cats.values())|{'P00','D01','D02'}
 ss=[];evidence=[]
 for k in selected:
  for session in ['NY','Asia']:
   rr=[x for x in out[k] if x['session']==session]
   for year in ['all',2022,2023,2024,2025]:ss.append(dict(strategy=k,session=session,year=year,**metric(rr if year=='all' else [x for x in rr if x['year']==year])))
  for feature in ['ctx','sma_ok','vw_ok','fvg_ok']:
   for value in [0,1]:evidence.append(dict(strategy=k,feature=feature,value=value,**metric([x for x in out[k] if x.get(feature)==value])))
 pd.DataFrame(ss).to_csv(P/'by_year_session.csv',index=False);pd.DataFrame(evidence).to_csv(P/'supporting_evidence.csv',index=False)
 writejson(P/'selected_rules.json',{k:next(c for c in cs if c['id']==v) for k,v in cats.items()})

def robustness(d,qq,f,out,cs,cats,dates,active):
 stresses=[]
 for ident in set(cats.values())|{'P00','D00'}:
  c=next(c for c in cs if c['id']==ident)
  for name,slip,fee in [('base',.25,1.30),('slip_0.5',.5,1.30),('slip_1.0',1.,1.30),('double_fee',.25,2.60)]:
   rr=replay(qq,c,d,f,slip,fee)
   for period in ['all',2023,2024,2025]:stresses.append(dict(strategy=ident,case=name,period=period,**metric(rr if period=='all' else [x for x in rr if d.index[x['entry_i']].year==period])))
 pd.DataFrame(stresses).to_csv(P/'cost_stress.csv',index=False)
 # 20-calendar-observed-date moving block bootstrap. Common resamples preserve strategy covariance.
 days=sorted(set(dates[active]));matrix=np.zeros((len(days),len(cs)));daymap={x:i for i,x in enumerate(days)}
 for k,c in enumerate(cs):
  for x in out[c['id']]:matrix[daymap[x['day']],k]+=x['pnl']
 np.savez_compressed(P/'daily_family.npz',returns=matrix,days=days,strategies=[c['id'] for c in cs])
 rng=np.random.default_rng(30102026);boot=[];R=3000;block=20
 for label,mask in [('development_validation',np.array([int(x[:4])<=2024 for x in days])),('2025_reused_evaluation',np.array([x.startswith('2025') for x in days])),('all',np.ones(len(days),bool))]:
  m=matrix[mask];n=len(m);centered=m-m.mean(axis=0);sd=m.std(axis=0,ddof=1);sd=np.where(sd>0,sd,1);observed=m.sum(axis=0)/(sd*np.sqrt(n));vals=[];maxvals=[]
  for b in range(R):
   starts=rng.integers(0,n,size=math.ceil(n/block));ix=((starts[:,None]+np.arange(block))%n).ravel()[:n];sample=m[ix].sum(axis=0);null=centered[ix].sum(axis=0)/(sd*np.sqrt(n));vals.append(sample);maxvals.append(null.max())
  vals=np.array(vals);maxvals=np.array(maxvals)
  for ident in set(cats.values())|{'P00','D00'}:
   k=next(i for i,c in enumerate(cs) if c['id']==ident);v=m[:,k];p=vals[:,k]
   boot.append(dict(strategy=ident,period=label,net=float(v.sum()),lower95=float(np.quantile(p,.025)),upper95=float(np.quantile(p,.975)),family_adjusted_p=float((1+(maxvals>=observed[k]).sum())/(R+1)),remove_best3=float(v.sum()-np.sort(v)[-3:].sum()),blocks=block,replications=R))
 pd.DataFrame(boot).to_csv(P/'uncertainty.csv',index=False)

if __name__=='__main__':main()
