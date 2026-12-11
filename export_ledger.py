"""Read-only bounded export. Explicit fields only; no tokens, URLs, request bodies or SMTP settings."""
import argparse,hashlib,json,sqlite3
from pathlib import Path
import operations

def export(database):
 c=sqlite3.connect('file:'+str(Path(database).resolve())+'?mode=ro',uri=True);c.row_factory=sqlite3.Row
 try:
  bars=[dict(r) for r in c.execute('SELECT * FROM candles ORDER BY time')]
  health=operations.health(bars)
  research=[dict(r) for r in c.execute('SELECT id,created,source_hash,result FROM research ORDER BY id DESC LIMIT 20')]
  events=[]
  for r in c.execute("SELECT id,created,kind,detail FROM events WHERE kind IN ('health_transition','feed_gap','paper_fill','paper_exit','paper_management','engine_activation','research') ORDER BY id DESC LIMIT 100"):
   d=json.loads(r['detail']);safe={k:d[k] for k in ('status','scheduled_break_hint','last_bar_open','after','next','side','entry','pnl','reason','source_hash','promoted','version','session','sleeve','stop','target','action','old_stop','new_stop','effective_from','rulebook_sha256') if k in d}
   events.append({'key':'event:'+str(r['id']),'created':r['created'],'kind':r['kind'],'detail':safe})
  active=c.execute("SELECT value FROM meta WHERE key='active_engine'").fetchone()
  return {'active_engine':json.loads(active[0]) if active else 'OP-PAPER-1.0','schema':'op.ledger.v1','mode':'PAPER ONLY','health':health,'events':events,'research':research,'snapshot_hash':hashlib.sha256(json.dumps(bars,sort_keys=True).encode()).hexdigest()}
 finally:c.close()
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--database',required=True);a=p.parse_args();print(json.dumps(export(a.database),indent=2))
