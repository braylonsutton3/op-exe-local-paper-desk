"""Independent OP Paper v1; never imports or modifies frozen strategy rules."""
import math
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo('America/New_York')
VERSION = 'OP-PAPER-1.0'
FEE = 1.30
SLIP = .25
POINT_VALUE = 2.0

def tick(x):
    return round(round(x * 4) / 4, 2)

def features(bars):
    if not bars:
        return {}
    ema20 = ema50 = bars[0]['close']
    atr = None
    pv = vol = 0
    day = None
    values = []
    for i, b in enumerate(bars):
        local = datetime.fromtimestamp(b['time'], timezone.utc).astimezone(ET)
        session = local.date().isoformat()
        if session != day:
            day, pv, vol = session, 0, 0
        # RTH VWAP only. ETH is deliberately not substituted.
        if 570 <= local.hour * 60 + local.minute < 960:
            pv += (b['high'] + b['low'] + b['close']) / 3 * b['volume']
            vol += b['volume']
        ema20 += 2/21 * (b['close'] - ema20)
        ema50 += 2/51 * (b['close'] - ema50)
        prev = bars[i-1]['close'] if i else b['close']
        tr = max(b['high']-b['low'], abs(b['high']-prev), abs(b['low']-prev))
        atr = tr if atr is None else atr + (tr - atr) / 14
        values.append({'time': b['time'], 'ema20': ema20, 'ema50': ema50,
                       'vwap': pv/vol if vol else None, 'atr': atr})
    return {'latest': values[-1], 'series': values}

def decide(bars, now=None, breakout=20):
    now = now if now is not None else datetime.now(timezone.utc).timestamp()
    result = {'version': VERSION, 'signal': 'WAIT', 'reason': 'Need 60 contiguous completed one-minute bars', 'checks': []}
    if len(bars) < 60:
        return result
    recent = bars[-60:]
    f = features(bars)['latest']
    b = bars[-1]
    local = datetime.fromtimestamp(b['time'] + 60, timezone.utc).astimezone(ET)
    minute = local.hour*60+local.minute
    side = 'LONG' if b['close'] > f['ema20'] > f['ema50'] else 'SHORT' if b['close'] < f['ema20'] < f['ema50'] else 'WAIT'
    prev = bars[-breakout-1:-1]
    vwap = f['vwap']
    volume_base = sum(x['volume'] for x in bars[-21:-1]) / 20
    rth = [x for x in bars if datetime.fromtimestamp(x['time'], timezone.utc).astimezone(ET).date() == local.date() and 570 <= datetime.fromtimestamp(x['time'], timezone.utc).astimezone(ET).hour*60 + datetime.fromtimestamp(x['time'], timezone.utc).astimezone(ET).minute < 960]
    session_complete = bool(rth) and datetime.fromtimestamp(rth[0]['time'], timezone.utc).astimezone(ET).hour*60 + datetime.fromtimestamp(rth[0]['time'], timezone.utc).astimezone(ET).minute == 570 and all(y['time']-x['time']==60 for x,y in zip(rth,rth[1:]))
    checks = [
        ('Feed freshness', 0 <= now-(b['time']+60) <= 90),
        ('No missing minute in last 60 bars', all(y['time']-x['time']==60 for x,y in zip(recent,recent[1:]))),
        ('Weekday RTH 10:00–15:30 ET', local.weekday()<5 and 600 <= minute <= 930),
        ('EMA20 / EMA50 trend aligned', side != 'WAIT'),
        ('Complete RTH tape from 09:30 for VWAP', session_complete),
        ('RTH VWAP agrees', vwap is not None and (b['close']>vwap if side=='LONG' else b['close']<vwap if side=='SHORT' else False)),
        (f'Close breaks prior {breakout}-bar extreme', b['close']>max(x['high'] for x in prev) if side=='LONG' else b['close']<min(x['low'] for x in prev) if side=='SHORT' else False),
        ('Volume ≥ prior 20-bar mean', b['volume']>0 and volume_base>0 and b['volume']>=volume_base),
        ('ATR stop between 1 and 50 points', 1 <= math.ceil(f['atr']*1.5*4)/4 <= 50),
    ]
    distance = math.ceil(f['atr']*1.5*4)/4
    result.update(checks=[{'rule': n, 'status': 'PASS' if p else 'FAIL'} for n,p in checks],
                  features=f, direction=side, reference=b['close'], stop_distance=distance)
    failed=[n for n,p in checks if not p]
    if failed:
        result['reason']='; '.join(failed)
        return result
    sign=1 if side=='LONG' else -1
    result.update(signal=side, reason='All independent paper gates passed; next received minute open only',
                  stop=tick(b['close']-sign*distance), target=tick(b['close']+sign*2*distance),
                  risk_dollars=round(distance*POINT_VALUE+FEE+2*SLIP*POINT_VALUE,2),
                  reward_risk=2, signal_time=b['time'])
    return result

def exit_price(position, b):
    """Stop first if both barriers touch. Adverse stop gaps; no favorable target gaps."""
    long=position['side']=='LONG'
    stop,target=position['stop'],position['target']
    if (b['low']<=stop if long else b['high']>=stop):
        raw=min(b['open'],stop) if long else max(b['open'],stop)
        return tick(raw-SLIP if long else raw+SLIP), 'STOP'
    if (b['high']>=target if long else b['low']<=target):
        return tick(target-SLIP if long else target+SLIP), 'TARGET'
    local=datetime.fromtimestamp(b['time']+60, timezone.utc).astimezone(ET)
    if local.hour*60+local.minute>=955:
        return tick(b['close']-SLIP if long else b['close']+SLIP), 'SESSION_EXIT'
    return None

def simulate(bars, breakout=20, start_index=0):
    position=None
    pending=None
    trades=[]
    for i,b in enumerate(bars):
        if i < start_index:
            continue
        gap = i > 0 and b['time'] - bars[i-1]['time'] != 60
        if gap:
            pending = None
            if position:
                position['reason'] = 'UNRESOLVED_FEED_GAP'
        if pending and not position:
            if b['time']==pending['signal_time']+60:
                sign=1 if pending['signal']=='LONG' else -1
                entry=tick(b['open']+sign*SLIP)
                d=pending['stop_distance']
                position={'side':pending['signal'],'entry':entry,'stop':tick(entry-sign*d),
                          'target':tick(entry+sign*2*d),'entry_time':b['time']}
            pending=None
        if position and position.get('reason') != 'UNRESOLVED_FEED_GAP':
            out=exit_price(position,b)
            if out:
                px,reason=out
                sign=1 if position['side']=='LONG' else -1
                trades.append({**position,'exit':px,'exit_time':b['time']+60,'reason':reason,
                               'pnl':round((px-position['entry'])*sign*POINT_VALUE-FEE,2)})
                position=None
        if not position:
            d=decide(bars[max(0,i-499):i+1], b['time']+60, breakout)
            if d['signal']!='WAIT':
                pending=d
    wins=sum(t['pnl']>0 for t in trades)
    net=round(sum(t['pnl'] for t in trades),2)
    return {'trades':len(trades),'net':net,'wins':wins,'win_rate':round(wins/len(trades)*100,1) if trades else None,
            'open_position':position,'tape':trades[-100:]}


def aggregate(bars, minutes):
    """UTC-aligned complete buckets only; never fill missing minutes."""
    if minutes not in (5, 15):
        raise ValueError('Supported intervals: 5, 15')
    groups = {}
    for b in bars:
        groups.setdefault(b['time'] // (minutes * 60) * (minutes * 60), []).append(b)
    result = []
    for start, group in sorted(groups.items()):
        group = sorted(group, key=lambda b: b['time'])
        if [b['time'] for b in group] != list(range(start, start + minutes * 60, 60)):
            continue
        if len({b['symbol'] for b in group}) != 1:
            continue
        result.append({'time': start, 'symbol': group[0]['symbol'],
                       'open': group[0]['open'], 'high': max(b['high'] for b in group),
                       'low': min(b['low'] for b in group), 'close': group[-1]['close'],
                       'volume': sum(b['volume'] for b in group),
                       'received_at': max(b['received_at'] for b in group)})
    return result
