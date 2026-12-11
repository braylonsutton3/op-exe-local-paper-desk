#!/usr/bin/env python3
"""OP.EXE frozen-spec research implementation. Python 3, pandas, numpy. No live interfaces."""
import argparse, json, hashlib, shutil, time
from pathlib import Path
from dataclasses import dataclass, asdict
from collections import deque
import numpy as np
import pandas as pd

@dataclass
class Config:
    radius:int=2
    zone:float=1.0
    timeout:int=15
    slip:int=1
    fee:float=1.24
    close_labels:bool=True

class Structure:
    def __init__(self,r=2):
        self.r=r; self.bars=deque(maxlen=max(50,2*r+1)); self.h=[]; self.l=[]; self.bias=0; self.choch=None; self.events={}; self.zones=[]; self.day=None; self.seq=0
    def levels(self):
        v=[]
        if self.h:v.append(('swing_high',self.h[-1][1],self.h[-1][1],self.h[-1][0]))
        if self.l:v.append(('swing_low',self.l[-1][1],self.l[-1][1],self.l[-1][0]))
        if self.choch:v.append(('choch',self.choch[1],self.choch[1],self.choch[0]))
        v.extend(('sr_'+z['kind'],z['p']-z['w'],z['p']+z['w'],z['id']) for z in self.zones if z['n']>=2)
        return v
    def update(self,b,t,zone=1):
        self.seq+=1
        if self.day!=t.date():self.zones=[];self.day=t.date()
        self.bars.append((t,*b)); new=[]
        a=list(self.bars); r=self.r
        if len(a)>=2*r+1:
            w=a[-(2*r+1):]; p=w[r]
            for kind,col,arr,cmp in [('high',2,self.h,max),('low',3,self.l,min)]:
                vals=[x[col] for x in w]
                if vals[r]==cmp(vals) and vals.count(vals[r])==1:
                    ident=str(p[0]);arr.append((ident,vals[r]));arr[:]=arr[-2:];new.append((kind,ident,vals[r]))
                    if p[0].date()==t.date():
                        matches=[z for z in self.zones if z['kind']==kind and abs(z['p']-vals[r])<=zone and self.seq-z['last']>=3]
                        if matches: z=matches[0];z['n']+=1;z['last']=self.seq
                        else:self.zones.append(dict(kind=kind,p=vals[r],w=zone,n=1,last=self.seq,id=ident))
        if new and len(self.h)==2 and len(self.l)==2:
            if self.h[1][1]>self.h[0][1] and self.l[1][1]>self.l[0][1]: self.bias=1
            elif self.h[1][1]<self.h[0][1] and self.l[1][1]<self.l[0][1]:self.bias=-1
        return new

def load(path,cfg,end=None):
    d=pd.read_csv(path);raw=pd.to_datetime(d.pop('timestamp ET'),format='%m/%d/%Y %H:%M'); localized=raw.dt.tz_localize('America/New_York',ambiguous='NaT',nonexistent='NaT');valid=localized.notna();d=d.loc[valid].copy();d.index=pd.DatetimeIndex(localized[valid]);
    if cfg.close_labels:d.index-=pd.Timedelta(minutes=1)
    d=d[['open','high','low','close','volume']].astype(float)
    if end:d=d[d.index<pd.Timestamp(end,tz='America/New_York')]
    assert d.index.is_unique and d.index.is_monotonic_increasing
    assert ((d.high>=d[['open','close','low']].max(axis=1))&(d.low<=d[['open','close','high']].min(axis=1))).all()
    return d,dict(raw_rows=len(raw),ambiguous_or_nonexistent_rows=int((~valid).sum()),rows=len(d),first=str(d.index.min()),last=str(d.index.max()),sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest())

def prepare(d):
    idx=d.index; minute=idx.hour*60+idx.minute
    sess=np.where((minute>=570)&(minute<960),'NY',np.where((minute>=1080)&(minute<1320),'Asia',''))
    keys=np.array([str(t.date())+'_'+s if s else '' for t,s in zip(idx,sess)])
    cover=[]; good=set()
    for k,g in d.assign(key=keys).query("key != ''").groupby('key',sort=False):
        s=k.split('_')[1]; want=390 if s=='NY' else 240
        full=len(g)==want and (g.index[-1]-g.index[0]).total_seconds()==(want-1)*60
        cover.append(dict(session_id=k,session=s,year=g.index[0].year,rows=len(g),expected=want,complete=full,first=str(g.index[0]),last=str(g.index[-1])))
        if full:good.add(k)
    active=np.array([k in good for k in keys]); n=len(d)
    # Completed aggregate maps keyed by index of last constituent minute; incomplete groups omitted.
    aggregates={}
    for freq in [5,15]:
        group=idx.floor(f'{freq}min'); x=d.assign(i=np.arange(n)).groupby(group,sort=False).agg(open=('open','first'),high=('high','max'),low=('low','min'),close=('close','last'),volume=('volume','sum'),i=('i','last'),count=('i','size'))
        x=x[x['count']==freq];aggregates[freq]={int(row[5]):tuple(row[:5]) for row in x.itertuples(index=False,name=None)}
    return sess,keys,active,pd.DataFrame(cover),aggregates

def candidates(d,cfg):
    sess,keys,active,coverage,agg=prepare(d);a=d.to_numpy();ts=list(d.index);n=len(d)
    st=Structure(cfg.radius);s15=Structure(cfg.radius);pending=[];out=[];audit=[];last5=None;last15=None;prev5=None; sweep={}; atm={}; sid=''; sh=sl=None;op=None;orr=[];orhi=orlo=None;vol=pv=0.;prev_vwap=None
    priorities={'swing_high':0,'swing_low':0,'choch':1,'session_open':2,'or_high':3,'or_low':3,'session_high':4,'session_low':4,'sr_high':5,'sr_low':5,'atm_shift':6}
    for i in range(n):
        t=ts[i];o,h,l,c,v=a[i];cont=i>0 and (t-ts[i-1]).total_seconds()==60
        if not cont:
            st=Structure(cfg.radius);s15=Structure(cfg.radius);pending=[];prev5=None;last5=last15=None;sweep={};atm={}
        if keys[i]!=sid:
            sid=keys[i];pending=[];sweep={};atm={};sh=sl=None;op=o if active[i] else None;orr=[];orhi=orlo=None;vol=pv=0.;prev_vwap=None
        session=sess[i]; endminute=960 if session=='NY' else 1320
        if active[i]:
            pv+=(h+l+c)/3*v;vol+=v;vwap=pv/vol if vol else c
            # Process previously completed breakouts, never current 5m bar's rejection.
            rem=[]
            for p in pending:
                age=(t-p['known']).total_seconds()/60
                if age>=cfg.timeout:
                    audit.append(dict(candidate_id=p['id'],time=str(t),reason='retest_timeout',source=p['source']));continue
                if p['family']=='original' and p['direction']!=st.bias:
                    audit.append(dict(candidate_id=p['id'],time=str(t),reason='bias_changed',source=p['source']));continue
                if p['source']=='swing_high' and (not st.h or p['level_id']!=st.h[-1][0]) or p['source']=='swing_low' and (not st.l or p['level_id']!=st.l[-1][0]):
                    audit.append(dict(candidate_id=p['id'],time=str(t),reason='swing_superseded',source=p['source']));continue
                z=p['direction'];boundary=p['hi'] if z==1 else p['lo']
                p['path_low']=min(p['path_low'],l);p['path_high']=max(p['path_high'],h)
                rejection=(l<=boundary and min(o,c)>=boundary and c>boundary and c>o) if z==1 else (h>=boundary and max(o,c)<=boundary and c<boundary and c<o)
                if rejection:
                    if i+1>=n or keys[i+1]!=sid or (ts[i+1]-t).total_seconds()!=60:
                        audit.append(dict(candidate_id=p['id'],time=str(t),reason='no_next_session_open',source=p['source']));continue
                    b=list(st.bars);sma=np.mean([x[4] for x in b[-20:]]) if len(b)>=20 else np.nan; sma0=np.mean([x[4] for x in b[-21:-1]]) if len(b)>=21 else np.nan
                    conf=[int(s15.bias==z),int(np.isfinite(sma0) and z*(sma-sma0)>0),int(prev_vwap is not None and z*(vwap-prev_vwap)>0),int(np.isfinite(sma) and z*(c-sma)>0 and z*(c-vwap)>0)]
                    opp=[]
                    if z==1 and st.h:opp.append(st.h[-1][1])
                    if z==-1 and st.l:opp.append(st.l[-1][1])
                    for zz in st.zones:
                        if zz['n']>=2 and zz['kind']==('high' if z==1 else 'low'):opp.append(zz['p']-zz['w'] if z==1 else zz['p']+zz['w'])
                    out.append({**p,'entry_i':i+1,'rejection_i':i,'rejection_time':str(t+pd.Timedelta(minutes=1)),'confluence':sum(conf),'context15':conf[0],'sma_slope':conf[1],'vwap_slope':conf[2],'price_both':conf[3],'opponents':opp,'atm_confirmed':z in atm and 0<=(t+pd.Timedelta(minutes=1)-atm[z]).total_seconds()<=1800})
                else:rem.append(p)
            pending=rem;prev_vwap=vwap
        # Read 15m state only after this minute completes. No future aggregates.
        if i in agg[15]:
            if last15 is not None and (t-last15).total_seconds()!=900:s15=Structure(cfg.radius)
            s15.update(agg[15][i],t+pd.Timedelta(minutes=1),cfg.zone);last15=t
        if i not in agg[5]:continue
        b=agg[5][i];bo,bh,bl,bc,bv=b;known=t+pd.Timedelta(minutes=1)
        if last5 is not None and (t-last5).total_seconds()!=300:
            st=Structure(cfg.radius);prev5=None;pending=[];sweep={};atm={}
        # Pivots confirming NOW are usable at this close; take existing bias before structural break.
        st.update(b,known,cfg.zone);bias=st.bias;levels=st.levels();struct_break={}
        if prev5 is not None:
            if st.h and prev5<=st.h[-1][1]<bc and bl<=st.h[-1][1]<=bh:struct_break[1]=st.h[-1][1]
            if st.l and prev5>=st.l[-1][1]>bc and bl<=st.l[-1][1]<=bh:struct_break[-1]=st.l[-1][1]
        kind_by_dir={z:('CHoCH' if bias==-z else 'BOS' if bias==z else 'neutral') for z in struct_break}
        # ATM shift uses a prior sweep (never same bar), pre-existing pivot break and displacement.
        atm_events=[]
        if active[i]:
            for z,price in struct_break.items():
                sw=sweep.get(z)
                if sw and 0<(known-sw['known']).total_seconds()<=1800 and z*(bc-bo)>0 and abs(bc-bo)>=.5*(bh-bl):
                    atm[z]=known;atm_events.append((z,price,sw));sweep.pop(z,None)
        for z,price in struct_break.items():
            prot=st.l[-1][1] if z==1 and st.l else st.h[-1][1] if z==-1 and st.h else None
            st.events[z]=dict(price=price,protected=prot,time=str(known))
            if kind_by_dir[z]=='CHoCH':st.bias=z;st.choch=(str(known),price)
        if active[i]:
            if sh is not None:levels.extend([('session_high',sh,sh,sid),('session_low',sl,sl,sid)])
            if op is not None:levels.append(('session_open',op,op,sid))
            if orhi is not None:levels.extend([('or_high',orhi,orhi,sid),('or_low',orlo,orlo,sid)])
            def add(z,lo,hi,source,lid,family,typ,astop=None):
                event=st.events.get(z,{})
                ident=f'{known.isoformat()}|{family}|{source}|{lo}|{hi}|{z}'
                pending.append(dict(id=ident,candidate_id=ident,direction=z,lo=float(lo),hi=float(hi),source=source,level_id=lid,family=family,type=typ,known=known,breakout_time=str(known),breakout_i=i,session=session,session_id=sid,priority=priorities[source],breakout_stop=bl if z==1 else bh,broken_stop=(event.get('price')-z*.25 if 'price' in event else None),protected_stop=(event['protected']-z*.25 if event.get('protected') is not None else None),atm_stop=astop,path_low=float('inf'),path_high=-float('inf')))
            if prev5 is not None:
                for source,lo,hi,lid in levels:
                    for z in [1,-1]:
                        crossed=(prev5<=hi and bc>hi) if z==1 else (prev5>=lo and bc<lo)
                        if not crossed or not bl<=lo<=hi<=bh:continue
                        typ=kind_by_dir.get(z,'BOS' if bias==z else 'neutral')
                        if typ=='neutral' or not (bias==z or kind_by_dir.get(z)=='CHoCH'):continue
                        add(z,lo,hi,source,lid,'original',typ)
            for z,price,sw in atm_events:add(z,price,price,'atm_shift',str(known),'atm',kind_by_dir[z],sw['extreme']-z*.25)
            # Sweep is recorded after shift processing.
            if st.l and bl<=st.l[-1][1]-.25 and bc>st.l[-1][1]:sweep[1]=dict(known=known,extreme=bl)
            if st.h and bh>=st.h[-1][1]+.25 and bc<st.h[-1][1]:sweep[-1]=dict(known=known,extreme=bh)
            sh=bh if sh is None else max(sh,bh);sl=bl if sl is None else min(sl,bl)
            start=570 if session=='NY' else 1080
            if known.hour*60+known.minute<=start+30:orr.append(b)
            if known.hour*60+known.minute==start+30 and len(orr)==6:orhi=max(x[1] for x in orr);orlo=min(x[2] for x in orr)
        # A rejection on a 5m boundary must also respect state newly known at that close.
        # Refresh only this minute's candidates; their breakout/stop snapshots remain fixed.
        refreshed=[]
        while out and out[-1]['entry_i']==i+1:refreshed.append(out.pop())
        for p in reversed(refreshed):
            z=p['direction']
            superseded=(p['source']=='swing_high' and (not st.h or p['level_id']!=st.h[-1][0])) or (p['source']=='swing_low' and (not st.l or p['level_id']!=st.l[-1][0]))
            if p['family']=='original' and (z!=st.bias or superseded):
                audit.append(dict(candidate_id=p['id'],time=str(known),reason='state_changed_at_rejection_close',source=p['source']));continue
            opp=[]
            if z==1 and st.h:opp.append(st.h[-1][1])
            if z==-1 and st.l:opp.append(st.l[-1][1])
            for zz in st.zones:
                if zz['n']>=2 and zz['kind']==('high' if z==1 else 'low'):opp.append(zz['p']-zz['w'] if z==1 else zz['p']+zz['w'])
            p['opponents']=opp
            p['atm_confirmed']=z in atm and 0<=(known-atm[z]).total_seconds()<=1800
            out.append(p)
        prev5=bc;last5=t
    out.sort(key=lambda x:(x['entry_i'],x['known'],x['priority'],x['lo'],x['direction']))
    return out,pd.DataFrame(audit),coverage

def split(y):return 'development' if y<=2023 else 'validation' if y==2024 else 'holdout'

def replay(d,cc,cfg,name,mode='combined',stop='breakout',filter_='original',independent=False):
    a=d.to_numpy();ts=list(d.index);ledger=[];rejected=[];occupied=-1;seen=set()
    for p in cc:
        family=p['family'];z=p['direction'];i=p['entry_i']
        eligible=(family=='original' if filter_ in ['original','confirmed','quality'] else family=='atm' if filter_=='atm' else True)
        if not eligible or mode!='combined' and p['type']!=mode:continue
        def reject(reason):rejected.append(dict(strategy=name,candidate_id=p['id'],time=str(ts[i]),session=p['session'],year=ts[i].year,reason=reason))
        if filter_=='confirmed' and not p['atm_confirmed']:reject('no_atm_confirmation');continue
        if filter_=='quality' and p['confluence']<2:reject('confluence_below_2');continue
        dup=(i,z,p['lo'],p['hi'])
        if dup in seen:reject('duplicate_entry_level');continue
        if not independent and i<=occupied:reject('position_occupied');continue
        s=p['atm_stop'] if family=='atm' else p[stop+'_stop']
        if s is None or not np.isfinite(s):reject('no_structural_stop');continue
        entry=a[i,0]+z*cfg.slip*.25;dist=z*(entry-s)
        if dist<=0:reject('nonpositive_stop');continue
        if z==1 and p['path_low']<=s or z==-1 and p['path_high']>=s:reject('stop_invalidated_before_entry');continue
        risk=2*dist+cfg.slip*.5+cfg.fee
        if (stop=='breakout' or family=='atm') and risk>75+1e-9:reject('risk_above_75');continue
        target=entry+z*(np.ceil((2*dist)/.25-1e-9)*.25)
        if any(0<z*(q-entry)<=z*(target-entry) for q in p['opponents']):reject('opposing_structure_blocks_2R');continue
        seen.add(dup);exit_i=i;reason=None;collision=False;refexit=None
        # Full-session admission means no missing minute through planned flatten.
        for j in range(i,len(d)):
            o,h,l,c,v=a[j];m=ts[j].hour*60+ts[j].minute
            hitstop=l<=s if z==1 else h>=s
            hittarget=h>=target+.25 if z==1 else l<=target-.25
            if hitstop:
                refexit=min(s,o) if z==1 else max(s,o);exitprice=refexit-z*cfg.slip*.25;reason='stop';collision=hittarget;break
            if hittarget:refexit=exitprice=target;reason='target';break
            if m==(959 if p['session']=='NY' else 1319):refexit=c;exitprice=c-z*cfg.slip*.25;reason='session_close';break
        else:raise AssertionError('missing session flatten')
        exit_i=j;occupied=j
        gross=z*(exitprice-entry)*2;slippage=cfg.slip*.5+(cfg.slip*.5 if reason!='target' else 0)
        ledger.append(dict(strategy=name,candidate_id=p['id'],family=family,type=p['type'],source=p['source'],session=p['session'],session_id=p['session_id'],year=ts[i].year,split=split(ts[i].year),direction=z,breakout_time=p['breakout_time'],rejection_time=p['rejection_time'],entry_time=str(ts[i]),exit_bar_time=str(ts[j]),exit_known_by=str(ts[j]+pd.Timedelta(minutes=1)),entry_i=i,exit_i=j,entry=entry,stop=s,target=target,exit=exitprice,exit_reason=reason,collision=collision,price_risk=2*dist,estimated_stop_loss=risk,gross=gross,commission=cfg.fee,slippage_cost=slippage,total_cost=cfg.fee+slippage,net=gross-cfg.fee,net_R=(gross-cfg.fee)/(2*dist),confluence=p['confluence'],context15=p['context15'],sma_slope=p['sma_slope'],vwap_slope=p['vwap_slope'],price_both=p['price_both'],atm_confirmed=p['atm_confirmed'],stop_method=stop if family=='original' else 'sweep'))
    return pd.DataFrame(ledger),pd.DataFrame(rejected)

def stats(g):
    p=g.net.to_numpy();equity=np.r_[0,np.cumsum(p)];dd=np.maximum.accumulate(equity)-equity;loss=-p[p<0].sum();r=g.price_risk
    return dict(trades=len(g),win_rate=float((p>0).mean()),profit_factor=float(p[p>0].sum()/loss) if loss else None,gross=float(g.gross.sum()),net=float(p.sum()),expectancy=float(p.mean()),max_drawdown=float(dd.max()),mean_R=float(g.net_R.mean()),median_R=float(g.net_R.median()),worst_trade=float(p.min()),mean_risk=float(r.mean()),median_risk=float(r.median()),p95_risk=float(r.quantile(.95)),maximum_risk=float(r.max()),commission=float(g.commission.sum()),slippage=float(g.slippage_cost.sum()),total_cost=float(g.total_cost.sum()),collision_count=int(g.collision.sum()))

def tables(led,out):
    for filename,cols in [('performance',['strategy']),('by_split_session',['strategy','split','session']),('by_year_session',['strategy','year','session']),('by_type',['strategy','type']),('by_source',['strategy','source']),('confluence',['strategy','confluence'])]:
        rows=[]
        for key,g in led.groupby(cols,sort=False):
            if not isinstance(key,tuple):key=(key,)
            rows.append(dict(zip(cols,key))|stats(g))
        pd.DataFrame(rows).to_csv(out/(filename+'.csv'),index=False)

def write_json(path,obj):path.write_text(json.dumps(obj,indent=2,default=str,allow_nan=False))

def main():
    ap=argparse.ArgumentParser();ap.add_argument('csv');ap.add_argument('--out',default='results');ap.add_argument('--sensitivities',action='store_true');args=ap.parse_args();out=Path(args.out);out.mkdir(parents=True,exist_ok=True);cfg=Config();start=time.time()
    d,meta=load(args.csv,cfg);cc,ca,coverage=candidates(d,cfg);coverage.to_csv(out/'session_coverage.csv',index=False);ca.to_csv(out/'setup_expiry_cancellations.csv',index=False)
    print('candidates',len(cc),'coverage',coverage.groupby(['session','complete']).size().to_dict(),flush=True)
    def cleanp(p):return {k:v for k,v in p.items() if k not in ['known']}
    with (out/'candidates.jsonl').open('w') as f:
        for p in cc:f.write(json.dumps(cleanp(p),default=str)+'\n')
    runs=[];rejects=[];definitions=[]
    def run(name,mode='combined',stop='breakout',fil='original'):
        l,r=replay(d,[p for p in cc if d.index[p['entry_i']].year<=2024],cfg,name,mode,stop,fil);runs.append(l);rejects.append(r);definitions.append(dict(strategy=name,mode=mode,stop=stop,filter=fil));print('pre-holdout',name,len(l),round(l.net.sum(),2) if len(l) else 0,flush=True);return l
    for mode in ['BOS','CHoCH','combined']:run('original_'+mode,mode)
    run('ICT_ATM',fil='atm');run('ATM_confirmed',fil='confirmed')
    # Selection uses ONLY development/validation summaries. Holdout trade arrays never accessed here.
    union=run('hybrid_union_candidate',fil='union');quality=run('hybrid_quality_candidate',fil='quality')
    selection=[]
    for l in runs:
        if not len(l) or l.iloc[0].strategy not in ['original_combined','ATM_confirmed','hybrid_union_candidate','hybrid_quality_candidate']:continue
        dev=l[l.split=='development'];val=l[l.split=='validation'];daily=dev.groupby('session_id').net.sum()
        # Include zero-trade eligible days in daily ranking.
        days=coverage[(coverage.complete)&(coverage.year<=2023)].session_id
        daily=daily.reindex(days,fill_value=0)
        score=float(daily.mean()/daily.std()) if len(daily)>1 and daily.std()>0 else -1e9
        selection.append(dict(candidate=l.iloc[0].strategy,development_trades=len(dev),validation_trades=len(val),development_net=float(dev.net.sum()),validation_net=float(val.net.sum()),development_daily_score=score,eligible=bool(len(dev)>=30 and len(val)>=10 and dev.net.sum()>0 and val.net.sum()>0)))
    eligible=[x for x in selection if x['eligible']];pool=eligible or selection;chosen=max(pool,key=lambda x:x['development_daily_score'])['candidate'] if pool else None
    if chosen:
        base=next(x for x in runs if len(x) and x.iloc[0].strategy==chosen).copy();base['strategy']='hybrid_frozen';runs.append(base)
    write_json(out/'hybrid_selection.json',dict(candidates=selection,chosen=chosen,independently_validated=bool(eligible),holdout_used_for_selection=False))
    # Hybrid selection is now frozen on disk BEFORE any 2025 fill replay.
    runs=[];rejects=[]
    for definition in definitions:
        l,r=replay(d,cc,cfg,definition['strategy'],definition['mode'],definition['stop'],definition['filter']);runs.append(l);rejects.append(r)
    if chosen:
        frozen=next(x for x in runs if len(x) and x.iloc[0].strategy==chosen).copy();frozen['strategy']='hybrid_frozen';runs.append(frozen)
    def run_final(name,mode,stop):
        l,r=replay(d,cc,cfg,name,mode,stop);runs.append(l);rejects.append(r);definitions.append(dict(strategy=name,mode=mode,stop=stop,filter='original'))
    for stop in ['broken','protected']:
        for mode in ['BOS','CHoCH','combined']:run_final(stop+'_'+mode,mode,stop)
    led=pd.concat(runs,ignore_index=True);rej=pd.concat(rejects,ignore_index=True);led.to_csv(out/'trade_ledger.csv',index=False);rej.to_csv(out/'rejections.csv',index=False);tables(led,out)
    rej.groupby(['strategy','year','session','reason']).size().rename('count').to_csv(out/'rejection_counts.csv')
    # Matched candidate exits evaluated independently, avoiding path-dependent portfolio selection confound.
    matched=[]
    for stp in ['breakout','broken','protected']:
        l,r=replay(d,cc,cfg,'matched_'+stp,stop=stp,independent=True)
        if len(l):matched.append(l)
    ml=pd.concat(matched,ignore_index=True);ml.to_csv(out/'matched_candidate_ledger.csv',index=False)
    mr=[]
    for exp in ['broken','protected']:
        b=ml[ml.strategy=='matched_breakout'];e=ml[ml.strategy=='matched_'+exp];j=b.merge(e,on='candidate_id',suffixes=('_baseline','_structural'))
        j.to_csv(out/f'matched_{exp}_pairs.csv',index=False)
        mr.append(dict(comparison=exp,matched=len(j),baseline_eligible=len(b),structural_eligible=len(e),baseline_only=len(set(b.candidate_id)-set(e.candidate_id)),structural_only=len(set(e.candidate_id)-set(b.candidate_id)),baseline_net=float(j.net_baseline.sum()),structural_net=float(j.net_structural.sum()),baseline_mean_risk=float(j.price_risk_baseline.mean()) if len(j) else None,structural_mean_risk=float(j.price_risk_structural.mean()) if len(j) else None))
    pd.DataFrame(mr).to_csv(out/'matched_stop_comparison.csv',index=False)
    # Causality: regenerate truncated tape; only compare candidates with fully observable entry.
    cut=pd.Timestamp('2023-04-01',tz='America/New_York');prefix=d[d.index<cut];pc,_,_=candidates(prefix,cfg)
    full={p['id']+'|'+str(p['entry_i']):json.dumps(cleanp(p),sort_keys=True,default=str) for p in cc if p['entry_i']<len(prefix)-1}
    pre={p['id']+'|'+str(p['entry_i']):json.dumps(cleanp(p),sort_keys=True,default=str) for p in pc if p['entry_i']<len(prefix)-1}
    # Exclude last date because admission of an incomplete last session is intentionally conservative.
    boundary=str(prefix.index[-1].date());full={k:v for k,v in full.items() if not k.startswith(boundary)};pre={k:v for k,v in pre.items() if not k.startswith(boundary)}
    checks=dict(prefix_candidates_identical=full==pre,prefix_count=len(pre),entry_after_rejection=bool((pd.to_datetime(led.entry_time,utc=True)>=pd.to_datetime(led.rejection_time,utc=True)).all()),pnl_reconciles=bool(np.allclose(led.net,led.gross-led.commission)),targets_at_least_2R=bool((2*abs(led.target-led.entry)>=2*led.price_risk-1e-8).all()),baseline_cap=bool((led[led.stop_method.isin(['breakout','sweep'])].estimated_stop_loss<=75+1e-8).all()))
    overlap=[]
    for name,g in led.groupby('strategy'):
        g=g.sort_values('entry_i');overlap.append(bool((g.entry_i.to_numpy()[1:]>g.exit_i.to_numpy()[:-1]).all()))
    checks['no_overlapping_positions']=all(overlap);checks['session_entries_exits']=bool(all(0<=(pd.Timestamp(r.exit_bar_time)-pd.Timestamp(r.entry_time)).total_seconds() and pd.Timestamp(r.entry_time).date()==pd.Timestamp(r.exit_bar_time).date() and ((570<=pd.Timestamp(r.entry_time).hour*60+pd.Timestamp(r.entry_time).minute<=pd.Timestamp(r.exit_bar_time).hour*60+pd.Timestamp(r.exit_bar_time).minute<960) if r.session=='NY' else (1080<=pd.Timestamp(r.entry_time).hour*60+pd.Timestamp(r.entry_time).minute<=pd.Timestamp(r.exit_bar_time).hour*60+pd.Timestamp(r.exit_bar_time).minute<1320)) for r in led.itertuples()))
    write_json(out/'validation_checks.json',checks);assert all(v for k,v in checks.items() if k!='prefix_count'),checks
    if args.sensitivities:
        sens=[]
        changes=[('base',{}),('pivot_radius_1',{'radius':1}),('pivot_radius_3',{'radius':3}),('zone_halfpoint',{'zone':.5}),('zone_two_points',{'zone':2.}),('timeout_5',{'timeout':5}),('timeout_30',{'timeout':30}),('slippage_2ticks',{'slip':2}),('commission_double',{'fee':2.48}),('open_labels',{'close_labels':False})]
        for name,ch in changes:
            scfg=Config(**(asdict(cfg)|ch));sd,_=load(args.csv,scfg,end='2024-01-01');scc,_,_=candidates(sd,scfg)
            for sm in ['breakout','broken','protected']:
                l,_=replay(sd,scc,scfg,name,stop=sm)
                if len(l):sens.append(dict(sensitivity=name,stop=sm,**stats(l)))
            print('sensitivity',name,flush=True)
        pd.DataFrame(sens).to_csv(out/'development_sensitivity.csv',index=False)
    meta.update(config=asdict(cfg),candidate_count=len(cc),elapsed_seconds=time.time()-start,python=__import__('sys').version,pandas=pd.__version__,numpy=np.__version__,strategy_definitions=definitions)
    write_json(out/'run_manifest.json',meta)
    print('DONE',round(time.time()-start,1),'seconds',flush=True)

if __name__=='__main__':main()
