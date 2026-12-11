"""Import owner-authorized observed history to a separate archive. Never replays live fills."""
import argparse,hashlib,json,sqlite3,time
from pathlib import Path
import app

def recover(source,database,provenance):
    if not provenance.strip() or len(provenance)>300:raise ValueError('Supply bounded source provenance')
    if not Path(database).is_file():raise ValueError('Existing live database required')
    raw=Path(source).read_bytes(); rows=[]
    for line in raw.splitlines():
        if not line.strip():continue
        p=json.loads(line);t=p.get('time')
        if isinstance(t,bool) or not isinstance(t,(int,float)):raise ValueError('Invalid historical time')
        if t+60>time.time():raise ValueError('Historical candle is not complete')
        rows.append(app.validate(p,t+60))
    if not rows:raise ValueError('No candles')
    if any(b['time']<=a['time'] for a,b in zip(rows,rows[1:])):raise ValueError('History must be unique and ordered')
    if len({b['symbol'] for b in rows})!=1:raise ValueError('Mixed symbols')
    digest=hashlib.sha256(raw).hexdigest()
    db=sqlite3.connect(database)
    try:
        live=db.execute('select symbol from candles limit 1').fetchone()
        if live and live[0]!=rows[0]['symbol']:raise ValueError('Instrument mismatch')
        with db:
            db.execute('CREATE TABLE IF NOT EXISTS recovered_candles(time INTEGER PRIMARY KEY,payload TEXT,source_hash TEXT,provenance TEXT,imported_at REAL)')
            for b in rows:
                existing=db.execute('select symbol,open,high,low,close,volume from candles where time=?',(b['time'],)).fetchone()
                if existing and tuple(b[k] for k in ('symbol','open','high','low','close','volume'))!=existing:raise ValueError('History conflicts with original live candle')
                old=db.execute('select payload from recovered_candles where time=?',(b['time'],)).fetchone()
                canonical=json.dumps({k:v for k,v in b.items() if k!='received_at'},sort_keys=True)
                if old and old[0]!=canonical:raise ValueError('History conflicts with recovery archive')
                db.execute('INSERT OR IGNORE INTO recovered_candles VALUES(?,?,?,?,?)',(b['time'],canonical,digest,provenance,time.time()))
        return {'source_hash':digest,'validated_rows':len(rows),'live_decisions_changed':False,'status':'ARCHIVED FOR RECONCILIATION — NOT LIVE'}
    finally:db.close()
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('source');p.add_argument('--database',required=True);p.add_argument('--provenance',required=True);a=p.parse_args()
    print(json.dumps(recover(a.source,a.database,a.provenance)))
