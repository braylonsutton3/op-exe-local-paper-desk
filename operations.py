"""Read-only operational evidence; no trading-rule changes or fabricated candles."""
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
ET=ZoneInfo('America/New_York')

def gaps(bars):
    return [{'after':a['time'],'before':b['time'],'missing_minutes':(b['time']-a['time'])//60-1,
             'classification':'UNCLASSIFIED — may include session closure'}
            for a,b in zip(bars,bars[1:]) if b['time']-a['time']>60]

def health(bars,now=None):
    now=time.time() if now is None else now
    age=now-bars[-1]['time']-60 if bars else None
    local=datetime.fromtimestamp(now,timezone.utc).astimezone(ET)
    minute=local.hour*60+local.minute
    scheduled=(local.weekday()==5 or local.weekday()==4 and minute>=1020 or local.weekday()==6 and minute<1080 or 1020<=minute<1080)
    return {'status':'NO DATA' if age is None else 'CLOCK ANOMALY' if age<0 else 'FRESH' if age<=90 else 'STALE',
            'age_seconds':round(age,1) if age is not None else None,
            'last_bar_open':bars[-1]['time'] if bars else None,
            'last_receipt':bars[-1]['received_at'] if bars else None,
            'scheduled_break_hint':scheduled,'calendar_verified':False,
            'note':'Weekly/maintenance schedule hint only; holidays and early closes unverified. Freshness always measured.',
            'gaps':gaps(bars),'candle_count':len(bars),
            'routing':{'mode':'EXISTING QUICK TUNNEL — UNMANAGED','persistent':False,
                       'action':'Keep existing process running. Stable owner-controlled hostname needed; a new Quick Tunnel requires updating the alert.'}}

def context(bars):
    """Descriptive context and levels from observed bars, with completeness gates."""
    import engine
    if not bars:return {'timeframes':{},'levels':[],'iv_gamma':{'status':'UNVERIFIED','reason':'No current verified options feed or validated MNQ mapping'}}
    day=datetime.fromtimestamp(bars[-1]['time'],ET).date()
    rth=[b for b in bars if datetime.fromtimestamp(b['time'],ET).date()==day and 570<=datetime.fromtimestamp(b['time'],ET).hour*60+datetime.fromtimestamp(b['time'],ET).minute<960]
    levels=[]
    opening=[b for b in rth if datetime.fromtimestamp(b['time'],ET).hour*60+datetime.fromtimestamp(b['time'],ET).minute<600]
    if rth and datetime.fromtimestamp(rth[0]['time'],ET).strftime('%H:%M')=='09:30':
        levels.append({'name':'09:30 open','price':rth[0]['open'],'source':'observed 1m'})
    if len(opening)==30 and all(b['time']-a['time']==60 for a,b in zip(opening,opening[1:])):
        levels.extend([{'name':'Opening range high','price':max(b['high'] for b in opening),'source':'30 complete 1m'}, {'name':'Opening range low','price':min(b['low'] for b in opening),'source':'30 complete 1m'}])
    frames={}
    for m in (1,5,15):
        seq=bars if m==1 else engine.aggregate(bars,m)
        tail=seq[-20:]
        complete=len(tail)==20 and all(b['time']-a['time']==m*60 for a,b in zip(tail,tail[1:]))
        sma=sum(b['close'] for b in tail)/20 if complete else None
        frames[str(m)]={'bars':len(seq),'sma20':sma,'status':'UNVERIFIED' if sma is None else 'ABOVE SMA20' if seq[-1]['close']>sma else 'BELOW / AT SMA20','as_of_close':seq[-1]['time']+m*60 if seq else None,'meaning':'Descriptive context; no frozen setup qualification'}
    return {'timeframes':frames,'levels':levels,'iv_gamma':{'status':'UNVERIFIED','reason':'No current verified options feed or validated MNQ mapping'}}


def monitor(store,stop,logger):
    """Persist state transitions; dashboard freshness does not depend on this thread."""
    previous=None
    backed_up_day=None
    while not stop.is_set():
        try:
            with store.lock,store.db:
                current=health(store.bars(100000))
                today=datetime.now(ET).date().isoformat()
                if backed_up_day!=today:
                    import os,sqlite3
                    from pathlib import Path
                    folder=Path(store.path).parent/'backups';folder.mkdir(mode=0o700,exist_ok=True);os.chmod(folder,0o700)
                    target=folder/(today+'.sqlite3')
                    with sqlite3.connect(target) as copy:store.db.backup(copy)
                    os.chmod(target,0o600)
                    backed_up_day=today
                    # Backups are retained; no automatic deletion of owner history.

                key=(current['status'],current['scheduled_break_hint'])
                if key!=previous:
                    store.event('health_transition',{'status':current['status'],'scheduled_break_hint':current['scheduled_break_hint'],'last_bar_open':current['last_bar_open']})
                    previous=key
        except Exception:logger.exception('health monitor failed')
        stop.wait(15)
