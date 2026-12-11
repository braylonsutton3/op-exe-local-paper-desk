"""OP-CONTEXT-1: explicit causal measurements, no LLM or probability claims."""
import time
import engine
from datetime import datetime
from zoneinfo import ZoneInfo
ET=ZoneInfo('America/New_York')
VERSION='OP-CONTEXT-1'

def contiguous_tail(bars,seconds):
 if not bars:return []
 start=len(bars)-1
 while start>0 and bars[start]['time']-bars[start-1]['time']==seconds:start-=1
 return bars[start:]

def pivots(bars,width=2):
 out=[]
 for i in range(width,len(bars)-width):
  window=bars[i-width:i+width+1];b=bars[i]
  if all(b['high']>x['high'] for j,x in enumerate(window) if j!=width):out.append({'kind':'HIGH','price':b['high'],'time':b['time'],'confirmed_at':bars[i+width]['time']+300})
  if all(b['low']<x['low'] for j,x in enumerate(window) if j!=width):out.append({'kind':'LOW','price':b['low'],'time':b['time'],'confirmed_at':bars[i+width]['time']+300})
 return out

def classify(bars,now=None):
 now=time.time() if now is None else now
 five=contiguous_tail(engine.aggregate(bars,5),300)
 r={'version':VERSION,'status':'UNVERIFIED','regime':'INSUFFICIENT DATA','execution_enabled':False,'as_of':five[-1]['time']+300 if five else None,'reasons':[],'pivots':[],'levels':[]}
 if len(five)<20:r['reasons']=['Need 20 consecutive complete 5m candles'];return r
 tail=five[-20:];closes=[b['close'] for b in tail];travel=sum(abs(b-a) for a,b in zip(closes,closes[1:]));eff=abs(closes[-1]-closes[0])/travel if travel else 0
 sma=sum(closes)/20;prior_sma=sum(b['close'] for b in five[-21:-1])/20 if len(five)>=21 else None
 recent=sum(b['high']-b['low'] for b in tail[-5:])/5;baseline=sum(b['high']-b['low'] for b in tail[:-5])/15;ratio=recent/baseline if baseline else None
 structure=pivots(five[-100:]);highs=[p for p in structure if p['kind']=='HIGH'];lows=[p for p in structure if p['kind']=='LOW']
 swing='UNCONFIRMED'
 if len(highs)>=2 and len(lows)>=2:
  swing='HH / HL' if highs[-1]['price']>highs[-2]['price'] and lows[-1]['price']>lows[-2]['price'] else 'LH / LL' if highs[-1]['price']<highs[-2]['price'] and lows[-1]['price']<lows[-2]['price'] else 'MIXED SWINGS'
 trend='UPTREND' if eff>=.35 and closes[-1]>closes[0] and closes[-1]>sma else 'DOWNTREND' if eff>=.35 and closes[-1]<closes[0] and closes[-1]<sma else 'RANGE / CHOP' if eff<=.20 else 'TRANSITION / MIXED'
 volatility='EXPANDING' if ratio is not None and ratio>=1.5 else 'COMPRESSED' if ratio is not None and ratio<=2/3 else 'NORMAL' if ratio is not None else 'UNVERIFIED'
 age=now-r['as_of'];fresh=0<=age<=330 and bool(bars) and r['as_of']==((bars[-1]['time']+60)//300)*300 and 0<=now-bars[-1]['time']-60<=90
 levels=[{'name':'Confirmed 5m swing '+p['kind'].lower(),'price':p['price'],'confirmed_at':p['confirmed_at']} for p in ([highs[-1]] if highs else [])+([lows[-1]] if lows else [])]
 r.update(status='CURRENT' if fresh else 'STALE / HISTORICAL',regime=trend,volatility=volatility,structure=swing,efficiency=round(eff,4),range_ratio=round(ratio,4) if ratio is not None else None,sma20=sma,sma20_slope=None if prior_sma is None else sma-prior_sma,pivots=structure[-12:],levels=levels,reasons=[f'20-bar directional efficiency {eff:.3f}; trend threshold 0.35, range threshold 0.20',f'Last 5 mean ranges / preceding 15: {ratio:.3f}' if ratio is not None else 'Range ratio unavailable','Swings require two completed candles on each side; confirmed only after the right-hand candles close','Engineering definitions for a new context module; not a calibrated forecast or recovered frozen gate'])
 return r

SLEEVES=[
 ('gap','Gap reversal','V3 recovered fragment',['Prior 15:59 close and prior RTH ATR14','Monday/Thursday; gap/ATR 0.50–1.50','Two 1m closes toward prior close; 09:33–09:40 entry'],['Binding to historical Causal V2 version','Complete entry/target-crossing conventions']),
 ('opening_drive','Opening Drive','V3 recovered fragment',['09:59 minus 09:30 move / prior ATR >=0.30','Opening volume / prior 20-session median >=1.10','VWAP agreement; 10:00 entry'],['Exact stop and exit rules']),
 ('vwap','VWAP Multi','Recovered description',['Morning move / prior ATR >=0.30','Opening-volume ratio >=1.20','VWAP touch, reclaim and directional progression'],['Historical ratio denominator','Touch tolerance and progression count','Stop, target, cutoff, expiry and re-entry']),
 ('expansion','Expansion Reversal','Recovered short example',['Green 5m range >=1.75 prior 20 average','Green body >=60%; immediate red close below midpoint and VWAP','Next 5m open; recovered 10:10–14:40 window'],['Midpoint versus ambiguous 60% variant','Exact stop, target and portfolio interaction']),
 ('sma20','SMA20 Impulse Pullback','Sleeve identity recovered',[],['Exact qualification, trigger, stop, target and timing']),
 ('late','Late Momentum','Recovered description',['14:59 check / 15:00 entry','Morning move / prior ATR >=0.30; opening ratio >=1.20','Morning direction and VWAP agreement; recovered 2R target'],['Exact stop and continuation gates','Historical ratio denominator']),
 ('break_retest','Structural break and retest','Separate discretionary research',['5m structure; completed break and retest; next candle confirmation','Structural invalidation and room to target'],['Precise level selection, retest tolerance and stop conventions'])]

def registry():
 return [{'id':i,'name':n,'source_version':v,'recovered_checks':c,'unresolved':u,'qualification':'WAIT / RULEBOOK APPROVAL NEEDED','execution_enabled':False} for i,n,v,c,u in SLEEVES]

def session_key(timestamp):
 from datetime import timedelta
 d=datetime.fromtimestamp(timestamp,ET);m=d.hour*60+d.minute
 if m>=1080:return 'ASIA:'+d.date().isoformat()
 if m<120:return 'ASIA:'+(d.date()-timedelta(days=1)).isoformat()
 return 'NY:'+d.date().isoformat()

def risk_state(trades,timestamp):
 key=session_key(timestamp)
 net=round(sum(t['pnl'] for t in trades if t.get('pnl') is not None and (t.get('session') or session_key(t['exit_time']))==key),2)
 opened=[t for t in trades if t.get('exit') is None]
 return {'session':key,'contracts':1,'max_positions':1,'closed_net':net,'loss_limit':200,'profit_stop':200,'remaining_loss_budget':max(0,round(200+net,2)),'entry_allowed':not opened and -200<net<200,'reason':'Open position' if opened else 'Session loss limit reached' if net<=-200 else 'Session profit stop reached' if net>=200 else 'Within confirmed session limits','asia_execution':'Separate journal; strategy/window proposal awaiting approval'}
