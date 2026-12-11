"""Approved OP-PERSONAL-1. Causal closed-bar paper logic; no broker or AI APIs."""
import json,math,time,statistics
from datetime import datetime,timedelta,date
from zoneinfo import ZoneInfo
import engine,intelligence
ET=ZoneInfo('America/New_York');VERSION='OP-PERSONAL-1'
IDS=['gap','opening_drive','expansion','vwap','sma20','late','break_retest']
NAMES={s['id']:s['name'] for s in intelligence.registry()}
# Conservative no-entry guard over CME-published 2026 holiday schedule ranges.
# These ranges are NOT assertions that every date is closed. Special hours need separate verification.
SPECIAL_2026=[('01-01','01-02'),('01-18','01-20'),('02-15','02-17'),('04-02','04-04'),('05-24','05-26'),('06-18','06-19'),('07-03','07-05'),('09-06','09-08'),('11-26','11-28'),('12-24','12-26'),('12-31','12-31')]

def local(t):return datetime.fromtimestamp(t,ET)
def minute(t):d=local(t);return d.hour*60+d.minute
def calendar(t):
 d=local(t)
 if d.year!=2026:return False,'Calendar year not reviewed'
 if any(a<=d.strftime('%m-%d')<=b for a,b in SPECIAL_2026):return False,'CME holiday schedule range; exact special hours unverified — entries withheld'
 return True,'Regular weekly schedule with conservative 2026 holiday guard; emergency closures unverified'

def session(t):
 d=local(t);m=minute(t)
 if m>=1080:return 'ASIA:'+d.date().isoformat(),d.weekday() in (6,0,1,2,3) and m>=1080
 if m<120:return 'ASIA:'+(d.date()-timedelta(days=1)).isoformat(),d.weekday() in (0,1,2,3,4) and m<=90
 return 'NY:'+d.date().isoformat(),d.weekday()<5 and 573<=m<=900

def complete(seq,n,step=60):return len(seq)==n and all(b['time']-a['time']==step for a,b in zip(seq,seq[1:]))

def inputs(bars):
 """Observed complete RTH only; today's incomplete day never enters prior ATR."""
 if not bars:return {}
 today=local(bars[-1]['time']).date();days={}
 for b in bars:
  d=local(b['time']);m=d.hour*60+d.minute
  if 570<=m<960:days.setdefault(d.date(),[]).append(b)
 rth=days.get(today,[]);opening=[b for b in rth if minute(b['time'])<600]
 rth_ok=bool(rth) and minute(rth[0]['time'])==570 and complete(rth,len(rth))
 vwaps={};pv=vol=0
 if rth_ok:
  for b in rth:
   pv+=(b['high']+b['low']+b['close'])/3*b['volume'];vol+=b['volume'];vwaps[b['time']]=pv/vol if vol else None
 previous=sorted(d for d in days if d<today)
 # Refuse holes among weekday history. Holiday sessions need observed, version-correct data too.
 expected=[];d=today-timedelta(days=1)
 while len(expected)<21:
  if d.weekday()<5:expected.append(d)
  d-=timedelta(days=1)
 full={d:seq for d,seq in days.items() if complete(seq,390) and minute(seq[0]['time'])==570}
 atr=None
 if all(d in full for d in expected[:15]):
  seq=[full[d] for d in reversed(expected[:15])];trs=[]
  for a,b in zip(seq,seq[1:]):
   hi=max(x['high'] for x in b);lo=min(x['low'] for x in b);pc=a[-1]['close'];trs.append(max(hi-lo,abs(hi-pc),abs(lo-pc)))
  atr=sum(trs)/14
  # Extend Wilder smoothing from the oldest complete contiguous available history.
  run=[];d=today-timedelta(days=1)
  for _ in range(260):
   if d.weekday()<5:
    if d not in full:break
    run.append(d)
   d-=timedelta(days=1)
  if len(run)>15:
   daily=[full[d] for d in reversed(run)];tr=[]
   for a,b in zip(daily,daily[1:]):
    hi=max(x['high'] for x in b);lo=min(x['low'] for x in b);pc=a[-1]['close'];tr.append(max(hi-lo,abs(hi-pc),abs(lo-pc)))
   atr=sum(tr[:14])/14
   for value in tr[14:]:atr+=(value-atr)/14
 op_ok=complete(opening,30) and minute(opening[0]['time'])==570
 totals=[]
 for d in expected[:20]:
  seq=[b for b in days.get(d,[]) if minute(b['time'])<600]
  if not complete(seq,30) or minute(seq[0]['time'])!=570:break
  totals.append(sum(b['volume'] for b in seq))
 med=statistics.median(totals) if len(totals)==20 else None
 ratio=sum(b['volume'] for b in opening)/med if op_ok and med and med>0 else None
 prior=days.get(expected[0],[]);pc=next((b['close'] for b in prior if minute(b['time'])==959),None)
 return {'rth':rth,'rth_complete':rth_ok,'vwaps':vwaps,'vwap':vwaps.get(bars[-1]['time']), 'opening':opening,'opening_complete':op_ok,'opening_ratio':ratio,'prior_atr':atr,'prior_close':pc,'rth_open':rth[0]['open'] if rth and minute(rth[0]['time'])==570 else None,'morning_move':opening[-1]['close']-opening[0]['open'] if op_ok else None,'prior_high':max(x['high'] for x in full[expected[0]]) if expected[0] in full else None,'prior_low':min(x['low'] for x in full[expected[0]]) if expected[0] in full else None,'history_note':'Prior weekday holes block ATR/opening ratios; special sessions require reviewed historical coverage'}

def check(name,value,observed=None):return {'rule':name,'status':'UNVERIFIED' if value is None else 'PASS' if value else 'FAIL','observed':observed}
def sideof(v):return 1 if v>0 else -1 if v<0 else 0

def evaluate(bars,now=None,levels=(),used=(),seen=()):
 now=time.time() if now is None else now
 result={'version':VERSION,'signal':'WAIT','reason':'Awaiting completed candles','checks':[],'sleeves':[],'candidates':[],'inputs':{},'conflicts':[]}
 if not bars:
  result['sleeves']=[{'id':i,'name':NAMES[i],'checks':[check('Observed completed candles available',None)],'qualification':'WAIT / UNVERIFIED','reason':'No observed candles','execution_enabled':True} for i in IDS]
  return result
 b=bars[-1];close_time=b['time']+60;levels=[l for l in levels if l.get('created',0)<=close_time];key,window=session(close_time);m=minute(close_time);allowed,calnote=calendar(close_time)
 f=inputs(bars);five=intelligence.contiguous_tail(engine.aggregate(bars,5),300);ctx=intelligence.classify(bars,now)
 all_pivots=intelligence.pivots(five)
 regime_ok=ctx['status']=='CURRENT' and ctx['regime']!='RANGE / CHOP'
 structure=ctx.get('structure');sma=ctx.get('sma20');slope=ctx.get('sma20_slope');vwap=f.get('vwap');move=f.get('morning_move');direction=sideof(move or 0)
 common=[check('Fresh completed 1m candle',0<=now-close_time<=90),check('Continuous last 3 minutes',complete(bars[-3:],3)),check('Reviewed weekly/calendar policy',allowed,calnote),check('Allowed session entry time',window,key)]
 result['derived_levels']=[{'name':name,'price':f[field]} for name,field in [('Prior RTH close','prior_close'),('Prior complete RTH high','prior_high'),('Prior complete RTH low','prior_low'),('09:30 open','rth_open')] if f.get(field) is not None]
 if f.get('opening_complete'):
  result['derived_levels'] += [{'name':'Opening range high','price':max(x['high'] for x in f['opening'])},{'name':'Opening range low','price':min(x['low'] for x in f['opening'])}]
 result['reversal_watch']=reaction_watch(five,all_pivots)
 fifteen=intelligence.contiguous_tail(engine.aggregate(bars,15),900)
 result['fifteen_context']={'status':'UNVERIFIED','veto':False}
 if len(fifteen)>=20:
  fma=sum(x['close'] for x in fifteen[-20:])/20;above=fifteen[-1]['close']>fma
  result['fifteen_context']={'status':'ABOVE SMA20' if above else 'BELOW / AT SMA20','as_of':fifteen[-1]['time']+900,'veto':False}
 result.update(session=key,checks=common,inputs={k:v for k,v in f.items() if k not in ('rth','opening','vwaps')},context=ctx,as_of=close_time)
 if key.startswith('ASIA:') and m>=1080:window=m<=1439 # 18:00 to 23:59; 00:00 to 01:30 handled above
 def build(sleeve,checks,sign=0,stop=None,target=None,distance=None,setup_time=None):
  sk=f'{key}:{sleeve}:{setup_time or b["time"]}'
  checks=list(common)+list(checks)+[check('One entry per sleeve/session',sleeve not in used),check('New setup not skipped/expired',sk not in seen)]
  row={'id':sleeve,'name':NAMES[sleeve],'checks':checks,'qualification':'NOT QUALIFIED' if any(c['status']=='FAIL' for c in checks) else 'WAIT / UNVERIFIED' if any(c['status']=='UNVERIFIED' for c in checks) else 'QUALIFIED','execution_enabled':True}
  row['reason']='; '.join(c['rule'] for c in checks if c['status']!='PASS') or 'All sleeve gates passed';result['sleeves'].append(row)
  if sign and all(c['status']=='PASS' for c in checks) and all(c['status']=='PASS' for c in common):
   candidate={'version':VERSION,'sleeve':sleeve,'signal':'LONG' if sign==1 else 'SHORT','sign':sign,'signal_time':b['time'],'session':key,'setup_id':sk,'structural_stop':stop,'fixed_distance':distance,'fixed_target':target,'reference':b['close'],'setup_time':setup_time or b['time'],'reason':NAMES[sleeve]+' qualified; next minute modeled open only'}
   quote,why=fill_plan(candidate,b['close'],levels,all_pivots)
   if quote:result['candidates'].append({**candidate,**quote})
   else:row.update(qualification='NOT QUALIFIED',reason=why);row['checks'].append(check(why,False))
 isny=key.startswith('NY:');is_asia=not isny
 def nywindow(start,end):return check('NY entry window',isny and start<=m<=end)
 def morning(threshold):
  return [check('Prior RTH ATR14 available',True if f.get('prior_atr') is not None else None),check('Complete opening move >=0.30 prior ATR',None if move is None or f.get('prior_atr') is None else abs(move)>=.30*f['prior_atr'],move),check('Complete opening-volume ratio >= '+str(threshold),None if f.get('opening_ratio') is None else f['opening_ratio']>=threshold,f.get('opening_ratio'))]
 def aligned(sign):return None if vwap is None or not sign else b['close']>vwap if sign==1 else b['close']<vwap
 def trend(sign):return [check('Current non-chop 5m context',regime_ok),check('Confirmed 5m swing structure matches',structure==('HH / HL' if sign==1 else 'LH / LL') if structure not in (None,'UNCONFIRMED') and sign else None)]
 # Gap does not require future opening-window volume.
 pc=f.get('prior_close');ro=f.get('rth_open');atr=f.get('prior_atr');gap=None if pc is None or ro is None else ro-pc;gs=-sideof(gap or 0)
 last=bars[-3:];progress=None if len(last)<3 or not gs else all((y['close']-x['close'])*gs>0 for x,y in zip(last,last[1:]))
 not_crossed=None if pc is None else all(x['high']<pc for x in f['rth']) if gs==1 else all(x['low']>pc for x in f['rth']) if gs==-1 else False
 build('gap',[nywindow(573,580),check('Monday or Thursday',local(close_time).weekday() in (0,3)),check('Opening gap / ATR in [0.50,1.50]',None if gap is None or not atr else .50<=abs(gap)/atr<=1.50),check('Two consecutive directional 1m closes',progress),check('Prior-close target not crossed',not_crossed)],gs,target=pc,distance=25)
 op=f.get('opening',[])
 build('opening_drive',[nywindow(600,600),*morning(1.10),check('Morning direction agrees with complete RTH VWAP',aligned(direction))],direction,stop=(min(x['low'] for x in op)-.25 if direction==1 else max(x['high'] for x in op)+.25) if f.get('opening_complete') and direction else None)
 # Reversal only at a completed 5m boundary; no replay of an older signal.
 red=five[-1] if five else None;green=five[-2] if len(five)>=2 else None
 rev=five[-22:] if len(five)>=22 else [];span=green['high']-green['low'] if green else 0;avg=sum(x['high']-x['low'] for x in rev[:-2])/20 if len(rev)==22 else None
 build('expansion',[nywindow(610,880),check('New complete 5m close',bool(red) and red['time']+300==close_time),check('22 consecutive complete 5m bars',len(rev)==22),check('Green expansion candle',None if not green else green['close']>green['open']),check('Expansion range >=1.75 prior20 mean',None if avg is None else span>=1.75*avg),check('Green body >=60% range',None if not green else span>0 and green['close']-green['open']>=.6*span),check('Immediate red below green midpoint',None if not green or not red else red['close']<red['open'] and red['close']<(green['high']+green['low'])/2),check('Red close below complete RTH VWAP',None if vwap is None or not red else red['close']<vwap)],-1,stop=green['high']+.25 if green else None,setup_time=red['time'] if red else None)
 pair=bars[-2:];a=pair[0] if len(pair)==2 else None;av=f.get('vwaps',{}).get(a['time']) if a else None
 touch=None if av is None or not a or not direction else a['low']<=av<=a['high'] and (a['close']-av)*direction>0
 progression=None if vwap is None or not a or not direction else (b['close']-a['close'])*direction>0 and (b['close']-vwap)*direction>0
 build('vwap',[nywindow(605,870),*morning(1.20),*trend(direction),check('1m VWAP touch and directional reclaim',touch),check('Next 1m directional progression',progression)],direction,stop=(min(x['low'] for x in pair)-.25 if direction==1 else max(x['high'] for x in pair)+.25) if a and direction else None,setup_time=a['time'] if a else None)
 build('late',[nywindow(900,900),*morning(1.20),check('Morning direction agrees with complete RTH VWAP',aligned(direction)),check('Latest 5m close and SMA20 slope aligned',None if sma is None or slope is None or not red or not direction else (red['close']-sma)*direction>0 and slope*direction>0)],direction,stop=(red['low']-.25 if direction==1 else red['high']+.25) if red and direction else None)
 # Structural and SMA setups are discovered only from bars preceding the current confirmation candle.
 sign=1 if structure=='HH / HL' else -1 if structure=='LH / LL' else 0
 br=find_retest(five,b,levels,sign,bars)
 result['watch_plans']=[]
 if br and sign:
  trigger=br['threshold'];risk=(trigger-br['stop'])*sign
  result['watch_plans'].append({'sleeve':'break_retest','side':'LONG' if sign==1 else 'SHORT','trigger_close_through':trigger,'structural_stop':br['stop'],'illustrative_2R':engine.tick(trigger+sign*2*risk),'status':'WAIT FOR CONFIRMATION' if not br['confirm'] else 'CONFIRMATION OBSERVED','context_status':ctx['status'],'meaning':'Conditional watch plan; next-open fill, risk and all gates still require revalidation'})
 build('break_retest',[check('NY 10:00–15:00 or Asia 18:00–01:30',window and (is_asia or 600<=m<=900)),*trend(sign),check('Causal break then retest within 3 completed 5m bars',br is not None),check('Subsequent first 1m close through retest extreme',bool(br) and br['confirm'])],sign,stop=br['stop'] if br else None,setup_time=br['time'] if br else None)
 sm=find_sma_retest(five,b,sign)
 build('sma20',[nywindow(630,870),*trend(sign),check('5m close/SMA20 slope aligned',None if sma is None or slope is None or not red or not sign else (red['close']-sma)*sign>0 and slope*sign>0),check('Impulse then SMA20 retest within 3 bars',sm is not None),check('Next 1m close through retest extreme',bool(sm) and sm['confirm'])],sign,stop=sm['stop'] if sm else None,setup_time=sm['time'] if sm else None)
 result['candidates'].sort(key=lambda x:IDS.index(x['sleeve']))
 if result['candidates']:
  selected=result['candidates'][0];result.update(selected,checks=common,conflicts=[c['sleeve'] for c in result['candidates'][1:]],risk_dollars=selected['risk_dollars'],stop_distance=selected['initial_risk'],stop=selected['stop'],target=selected['target'])
 else:result['reason']='; '.join(c['rule'] for c in common if c['status']!='PASS') or 'No complete approved setup; inspect sleeve checks'
 return result

def find_retest(five,b,levels,sign,bars=()):
 if not sign or len(five)<6:return None
 # Retest must finish before the 1m trigger starts, never use its own constituent candle as trigger.
 for ri in range(len(five)-1,max(0,len(five)-5),-1):
  ret=five[ri]
  if ret['time']+300>b['time']:continue
  threshold=ret['high'] if sign==1 else ret['low']
  for bi in range(ri-1,max(-1,ri-4),-1):
   if bi<1:continue
   br=five[bi];prior=five[bi-1];known=intelligence.pivots(five[:bi])
   prices=[p['price'] for p in known if p['kind']==('HIGH' if sign==1 else 'LOW') and p['confirmed_at']<=br['time']]
   prices += [l['price'] for l in levels if l.get('created',0)<=br['time']]
   for level in prices:
    crossed=(prior['close']-level)*sign<=0 and (br['close']-level)*sign>0
    touched=ret['low']-.25<=level<=ret['high']+.25 and (ret['close']-level)*sign>0
    if crossed and touched:
     between=[x for x in five[ri+1:] if x['time']+300<=b['time']]
     # Entry confirmation cannot be chased after an earlier completed 5m close already crossed.
     first=not any((x['close']-threshold)*sign>0 for x in between) and not any(ret['time']+300<=x['time']<b['time'] and (x['close']-threshold)*sign>0 for x in bars)
     return {'time':ret['time'],'confirm':first and (b['close']-threshold)*sign>0,'threshold':threshold,'stop':br['low']-.25 if sign==1 else br['high']+.25,'break_time':br['time']}
 return None

def find_sma_retest(five,b,sign):
 if not sign or len(five)<24:return None
 # The SMA sleeve requires the next one-minute candle after retest close exactly.
 for ri in range(len(five)-1,max(19,len(five)-4),-1):
  ret=five[ri]
  if ret['time']+300!=b['time']:continue
  sma=sum(x['close'] for x in five[ri-19:ri+1])/20
  if not (ret['low']<=sma<=ret['high'] and (ret['close']-sma)*sign>0):continue
  for bi in range(ri-1,max(19,ri-4),-1):
   impulse=five[bi];prior=five[bi-20:bi];avg=sum(x['high']-x['low'] for x in prior)/20
   if impulse['high']-impulse['low']>=1.5*avg and (impulse['close']-impulse['open'])*sign>0:
    return {'time':ret['time'],'confirm':(b['close']-(ret['high'] if sign==1 else ret['low']))*sign>0,'stop':ret['low']-.25 if sign==1 else ret['high']+.25}
 return None

def fill_plan(candidate,raw_open,levels=(),pivots=()):
 sign=candidate['sign'];entry=engine.tick(raw_open+sign*engine.SLIP)
 stop=engine.tick(entry-sign*candidate['fixed_distance']) if candidate.get('fixed_distance') else candidate.get('structural_stop')
 if stop is None:return None,'Missing structural stop'
 risk=(entry-stop)*sign
 if not 1<=risk<=50:return None,'Initial structural stop must be 1–50 points'
 target=candidate.get('fixed_target') or engine.tick(entry+sign*2*risk)
 if (target-entry)*sign<2*risk:return None,'Target provides less than 2R'
 obstacles=[p['price'] for p in pivots if p['kind']==('HIGH' if sign==1 else 'LOW')]+[l['price'] for l in levels]
 opposing=[v for v in obstacles if (v-entry)*sign>0]
 if opposing and min((v-entry)*sign for v in opposing)<2*risk:return None,'Known opposing level leaves less than 2R room'
 return {'entry':entry,'stop':stop,'target':target,'initial_risk':risk,'risk_dollars':round(risk*2+engine.FEE+engine.SLIP*2,2),'obstacle_context':'KNOWN LEVELS CHECKED; map may be incomplete' if opposing else 'NO KNOWN OPPOSING LEVEL; obstacle map incomplete'},None

def exit_position(pos,b):
 # Barrier semantics are shared, but Asia must not inherit NY's 15:55 close.
 long=pos['side']=='LONG';sign=1 if long else -1
 if b['low']<=pos['stop'] if long else b['high']>=pos['stop']:
  raw=min(b['open'],pos['stop']) if long else max(b['open'],pos['stop'])
  return engine.tick(raw-sign*engine.SLIP),'STOP'
 if b['high']>=pos['target'] if long else b['low']<=pos['target']:return engine.tick(pos['target']-sign*engine.SLIP),'TARGET'
 key=pos.get('session') or intelligence.session_key(pos['entry_time']);m=minute(b['time']+60)
 if key.startswith('NY:') and (m>=955 or local(b['time']).date().isoformat()!=key[3:]):return engine.tick(b['close']-sign*engine.SLIP),'NY_SESSION_EXIT'
 if key.startswith('ASIA:'):
  datekey=key[5:];day=local(b['time']+60).date().isoformat()
  if day>datekey and m>=120:return engine.tick(b['close']-sign*engine.SLIP),'ASIA_SESSION_EXIT'
 return None

def management(pos,b,bars):
 sign=1 if pos['side']=='LONG' else -1;r=pos.get('initial_risk');stop=pos['stop']
 if not r:return stop,'UNCHANGED'
 achieved=(b['close']-pos['entry'])*sign/r
 armed=achieved>=1.5 or 'TRAIL' in (pos.get('management') or '')
 if achieved>=1 or armed:stop=max(stop,pos['entry']) if sign==1 else min(stop,pos['entry'])
 if armed:
  seq=intelligence.contiguous_tail(engine.aggregate(bars,5),300)
  eligible=[p for p in intelligence.pivots(seq) if p['kind']==('LOW' if sign==1 else 'HIGH') and p['confirmed_at']>=pos['entry_time']+60 and p['confirmed_at']<=b['time']+60]
  if eligible:
   trail=eligible[-1]['price']-sign*.25
   if (b['close']-trail)*sign>0:stop=max(stop,trail) if sign==1 else min(stop,trail)
 return engine.tick(stop),'TRAIL' if stop!=pos['stop'] and (stop-pos['entry'])*sign>0 else 'MOVE STOP TO BE' if stop!=pos['stop'] else 'TRAIL ARMED' if armed else 'HOLD'


def migrate(db):
 columns={r[1] for r in db.execute('PRAGMA table_info(positions)')}
 for name,kind in [('version',"TEXT DEFAULT 'OP-PAPER-1.0'"),('sleeve','TEXT'),('session','TEXT'),('initial_risk','REAL'),('initial_stop','REAL'),('setup_id','TEXT'),('management','TEXT')]:
  if name not in columns:db.execute('ALTER TABLE positions ADD COLUMN '+name+' '+kind)
 db.execute('CREATE TABLE IF NOT EXISTS personal_setups(setup_id TEXT PRIMARY KEY,session TEXT,sleeve TEXT,status TEXT,payload TEXT)')

def context_bars(store,limit=50000):
 live=store.bars(limit)
 exists=store.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='recovered_candles'").fetchone()
 if not exists or not live:return live,0
 merged={b['time']:b for b in live};count=0;symbol=live[-1]['symbol'];last=live[-1]['time']
 for row in store.db.execute('SELECT payload FROM recovered_candles WHERE time<? ORDER BY time DESC LIMIT ?',(last,limit)):
  b=json.loads(row[0])
  if b['symbol']==symbol and b['time'] not in merged:
   merged[b['time']]={**b,'received_at':b['time']+60};count+=1
 return sorted(merged.values(),key=lambda b:b['time'])[-limit:],count

def decision(store,bars,now):
 timestamp=bars[-1]['time']+60 if bars else now;key,_=session(timestamp)
 used=[r[0] for r in store.db.execute('SELECT DISTINCT sleeve FROM positions WHERE version=? AND session=?',(VERSION,key))]
 seen=[r[0] for r in store.db.execute('SELECT setup_id FROM personal_setups WHERE session=?',(key,))]
 levels=[dict(r) for r in store.db.execute('SELECT * FROM chart_levels')]
 r=evaluate(bars,now,levels,used,seen)
 risk=store.risk(timestamp);r['risk_policy']='PERSONAL-PAPER-1'
 pos=store.db.execute('SELECT * FROM positions WHERE exit IS NULL').fetchone()
 if store.meta('paper_paused'):r.update(signal='WAIT',reason='Owner paused new paper entries')
 elif pos:r.update(signal='WAIT',reason='Unresolved feed gap' if pos['reason']=='UNRESOLVED_FEED_GAP' else 'Paper position open')
 elif not risk['entry_allowed']:r.update(signal='WAIT',reason=risk['reason'])
 elif r.get('risk_dollars',0)>risk['remaining_loss_budget']:r.update(signal='WAIT',reason='Planned stop exceeds remaining session loss budget')
 return r

def process(store,b,now,gap):
 bars,recovered=context_bars(store);db=store.db;levels=[dict(r) for r in db.execute('SELECT * FROM chart_levels') if r['created']<=b['time']]
 def publish(kind,detail):
  eid=store.event(kind,detail)
  if kind in ('paper_fill','paper_exit','paper_management'):
   db.execute('INSERT INTO notifications(event_id,channel,status,detail) VALUES(?,?,?,?)',(eid,'dashboard','delivered','Available in local paper journal'))
  return eid
 position=db.execute('SELECT * FROM positions WHERE exit IS NULL').fetchone()
 if gap and position:db.execute("UPDATE positions SET reason='UNRESOLVED_FEED_GAP' WHERE id=?",(position['id'],))
 pending=store.meta('personal_pending')
 if pending and not position:
  valid=not gap and b['time']==pending['signal_time']+60 and 0<=now-b['time']-60<=90 and not store.meta('paper_paused') and store.risk(b['time'])['entry_allowed']
  plan,why=fill_plan(pending,b['open'],levels,intelligence.pivots(intelligence.contiguous_tail(engine.aggregate(bars[:-1],5),300))) if valid else (None,'Pending expired, paused, risk blocked or feed gap')
  if plan and plan['risk_dollars']<=store.risk(b['time'])['remaining_loss_budget']:
   key=pending['session'];same,_=session(b['time'])
   if same==key:
    db.execute('INSERT INTO positions(side,entry,stop,target,entry_time,version,sleeve,session,initial_risk,initial_stop,setup_id,management) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(pending['signal'],plan['entry'],plan['stop'],plan['target'],b['time'],VERSION,pending['sleeve'],key,plan['initial_risk'],plan['stop'],pending['setup_id'],'HOLD'))
    db.execute("UPDATE personal_setups SET status='FILLED' WHERE setup_id=?",(pending['setup_id'],))
    publish('paper_fill',{'version':VERSION,'session':key,'sleeve':pending['sleeve'],**plan,'mode':'modeled next open known after close'})
   else:why='Session changed before fill'
  else:why=why or 'Fill risk exceeds session budget'
  if why:
   db.execute("UPDATE personal_setups SET status='EXPIRED' WHERE setup_id=?",(pending['setup_id'],));publish('pending_cancelled',{'setup_id':pending['setup_id'],'reason':why})
  store.setmeta('personal_pending',None)
 position=db.execute('SELECT * FROM positions WHERE exit IS NULL').fetchone()
 if position and position['reason']!='UNRESOLVED_FEED_GAP':
  p=dict(position);out=exit_position(p,b) if p.get('version')==VERSION else engine.exit_price(p,b)
  if out:
   px,reason=out;sign=1 if p['side']=='LONG' else -1;pnl=round((px-p['entry'])*sign*2-engine.FEE,2)
   db.execute('UPDATE positions SET exit=?,exit_time=?,pnl=?,reason=? WHERE id=?',(px,b['time']+60,pnl,reason,p['id']))
   publish('paper_exit',{'version':p.get('version'),'session':p.get('session'),'sleeve':p.get('sleeve'),'exit':px,'pnl':pnl,'reason':reason})
  elif p.get('version')==VERSION:
   stop,action=management(p,b,bars)
   if stop!=p['stop'] or action=='TRAIL ARMED' and p.get('management')!=action:
    db.execute('UPDATE positions SET stop=?,management=? WHERE id=?',(stop,action,p['id']))
    publish('paper_management',{'session':p['session'],'sleeve':p['sleeve'],'action':action,'old_stop':p['stop'],'new_stop':stop,'effective_from':b['time']+60})
 result=decision(store,bars,now);result['recovered_context_bars']=recovered
 if result['signal']!='WAIT':
  for c in result['candidates']:
   status='QUEUED' if c['setup_id']==result['setup_id'] else 'PRIORITY_SKIPPED'
   db.execute('INSERT OR IGNORE INTO personal_setups VALUES(?,?,?,?,?)',(c['setup_id'],c['session'],c['sleeve'],status,json.dumps(c)))
  store.setmeta('personal_pending',result)
  publish('personal_setup_priority',{'selected':result['sleeve'],'conflicts':result['conflicts'],'session':result['session']})
 return result


def simulate(bars,start_index=0,levels=()):
 """Same Store/engine transitions in an isolated temporary ledger; warmup stays flat."""
 import tempfile
 from pathlib import Path
 from app import Store
 with tempfile.TemporaryDirectory(prefix='op-personal-replay-') as directory:
  store=Store(Path(directory)/'replay.sqlite3')
  try:
   with store.db:
    store.setmeta('active_engine',VERSION);store.setmeta('dataset_kind','replay')
    for level in levels:store.db.execute('INSERT INTO chart_levels(label,price,created) VALUES(?,?,?)',(level.get('label','REPLAY level'),level['price'],level.get('created',0)))
    for b in bars[:start_index]:store.db.execute('INSERT INTO candles VALUES(?,?,?,?,?,?,?,?)',tuple(b[k] for k in ('time','symbol','open','high','low','close','volume','received_at')))
   for b in bars[start_index:]:store.ingest(b,b['time']+60)
   positions=[dict(r) for r in store.db.execute('SELECT * FROM positions ORDER BY id')];closed=[p for p in positions if p['exit'] is not None]
   reasons={}
   for row in store.db.execute('SELECT payload FROM decisions'):
    decision=json.loads(row[0]);reason=decision['reason'];reasons[reason]=reasons.get(reason,0)+1
   return {'version':VERSION,'engine_source_hash':__import__('hashlib').sha256(Path(__file__).read_bytes()).hexdigest(),'trades':len(closed),'net':round(sum(p['pnl'] for p in closed),2),'wins':sum(p['pnl']>0 for p in closed),'open_positions':[p for p in positions if p['exit'] is None],'tape':closed[-100:],'decision_reasons':reasons,'start_index':start_index,'scope':'Isolated exact-engine replay; not a fresh holdout or live fill proof','promoted':False}
  finally:store.db.close()


def reaction_watch(five,pivots):
 if len(five)<2:return []
 previous,current=five[-2:];out=[]
 for p in pivots:
  if p['confirmed_at']>previous['time']:continue
  level=p['price']
  if p['kind']=='HIGH' and previous['close']>level and current['close']<level:
   out.append({'kind':'FAILED BULLISH BREAKOUT','level':level,'as_of':current['time']+300,'meaning':'Observed close back below a previously confirmed high; reaction watch, not a proven reversal'})
  if p['kind']=='LOW' and previous['close']<level and current['close']>level:
   out.append({'kind':'FAILED BEARISH BREAKOUT','level':level,'as_of':current['time']+300,'meaning':'Observed close back above a previously confirmed low; reaction watch, not a proven reversal'})
 def structure(seq):
  highs=[p for p in seq if p['kind']=='HIGH'];lows=[p for p in seq if p['kind']=='LOW']
  if len(highs)<2 or len(lows)<2:return 'UNCONFIRMED'
  return 'HH / HL' if highs[-1]['price']>highs[-2]['price'] and lows[-1]['price']>lows[-2]['price'] else 'LH / LL' if highs[-1]['price']<highs[-2]['price'] and lows[-1]['price']<lows[-2]['price'] else 'MIXED SWINGS'
 before=structure([p for p in pivots if p['confirmed_at']<=previous['time']+300]);after=structure(pivots)
 if before!=after and 'UNCONFIRMED' not in (before,after):out.append({'kind':'CONFIRMED STRUCTURE CHANGE','as_of':current['time']+300,'meaning':before+' → '+after+'; delayed confirmation, not a forecast'})
 return out[-6:]
