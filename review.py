"""Educational evidence only. Never creates or changes frozen orders."""
import engine

def grade(checks):
    counts = {k: sum(c['status'] == k for c in checks) for k in ('PASS','FAIL','UNVERIFIED','NOT APPLICABLE')}
    verified = counts['PASS'] + counts['FAIL']
    applicable = verified + counts['UNVERIFIED']
    return {'score': round(100 * counts['PASS'] / verified, 1) if verified else None,
            'coverage': round(100 * verified / applicable, 1) if applicable else None,
            'counts': counts, 'status': 'PROVISIONAL / INCOMPLETE',
            'qualification': 'NOT QUALIFIED' if counts['FAIL'] else 'WAIT / UNVERIFIED',
            'meaning': 'Educational adherence; no probability or frozen rule completeness claim'}

def context(bars):
    checks = []
    five = engine.aggregate(bars, 5)
    if len(five) >= 22 and all(b['time']-a['time']==300 for a,b in zip(five[-22:],five[-21:])):
        prior, green, red = five[-22:-2], five[-2], five[-1]
        span = green['high']-green['low']
        average = sum(b['high']-b['low'] for b in prior)/20
        facts = [('Green expansion candle', green['close']>green['open']),
                 ('Range >= 1.75 times prior 20 complete 5m ranges', span>=1.75*average),
                 ('Green body >= 60% of range', span>0 and (green['close']-green['open'])>=.60*span),
                 ('Immediate red close below green midpoint', red['close']<red['open'] and red['close']<(green['high']+green['low'])/2)]
        checks = [{'rule':n,'status':'PASS' if ok else 'FAIL'} for n,ok in facts]
    else:
        checks = [{'rule':'22 consecutive complete 5m candles','status':'UNVERIFIED'}]
    checks += [{'rule':n,'status':'UNVERIFIED'} for n in ('Version-correct RTH VWAP and entry window','Midpoint versus 60% threshold conflict','Exact frozen stop, target and portfolio rules')]
    return {'reversal': {'name':'Expansion Reversal recovered fragments', 'checks':checks, 'grade':grade(checks),
                         'signal':grade(checks)['qualification'],'execution_enabled':False},
            'ai': {'status':'NOT CONNECTED','assessment':None},
            'structure': {'status':'OBSERVED CONTEXT ONLY',
                          'prior_20_high':max(b['high'] for b in bars[-21:-1]) if len(bars)>=21 else None,
                          'prior_20_low':min(b['low'] for b in bars[-21:-1]) if len(bars)>=21 else None}}
