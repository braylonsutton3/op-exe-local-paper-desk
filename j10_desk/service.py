"""Local J10 desk; read-only candle source, separate paper journal, page lease."""
import argparse,copy,json,logging,math,os,signal,sqlite3,threading,time
from contextlib import closing
from pathlib import Path
from datetime import datetime
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlparse
from runtime import Manager,candidates,VERSION,ET,SLIP,FEE
ROOT=Path(__file__).resolve().parent

class Shadow:
 def __init__(self,source,journal):
  self.source=Path(source).resolve();self.journal=Path(journal).resolve()
  if self.source==self.journal:raise ValueError('Separate J10 journal required')
  self.lock=threading.RLock();self.engine=Manager();self.last=0;self.bootstrapped=False;self.error=None;self.last_poll=None;self.last_backup=None;self.stop=threading.Event();self.paused=False;self.lease=0.;self.warm={};self.needs_refresh=True
  self.journal.parent.mkdir(parents=True,exist_ok=True);self.db=sqlite3.connect(self.journal,check_same_thread=False,timeout=3)
  self.db.executescript('PRAGMA journal_mode=WAL;CREATE TABLE IF NOT EXISTS checkpoint(id INTEGER PRIMARY KEY,state TEXT);CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,time INTEGER,kind TEXT,payload TEXT);')
  if self.db.execute('pragma quick_check').fetchone()[0]!='ok':raise RuntimeError('J10 journal integrity failure')
  row=self.db.execute('select state from checkpoint where id=1').fetchone()
  if row:
   s=json.loads(row[0]);self.engine.__dict__.update(s['manager']);self.last=s['last'];self.bootstrapped=s['bootstrapped'];self.paused=s['paused'];self.warm=s.get('warm',{})
  # Leases deliberately require a new page heartbeat after process restart.
 def event(self,kind,payload,stamp):self.db.execute('insert into events(time,kind,payload) values(?,?,?)',(stamp,kind,json.dumps(payload,allow_nan=False)))
 def save(self):self.db.execute('insert or replace into checkpoint values(1,?)',(json.dumps(dict(manager=self.engine.__dict__,last=self.last,bootstrapped=self.bootstrapped,paused=self.paused,warm=self.warm),allow_nan=False),))
 def poll(self,now=None):
  actual_clock=now is None
  now=time.time() if now is None else now
  # Compute expensive indicator history outside the UI/control lock. Single poll worker; controls remain responsive.
  with closing(sqlite3.connect(self.source.as_uri()+'?mode=ro',uri=True,timeout=2)) as src:
   src.row_factory=sqlite3.Row
   bars=[dict(x) for x in src.execute('select time,symbol,open,high,low,close,volume from candles order by time')]
  computed=candidates(bars) if bars and (bars[-1]['time']>self.last or not self.bootstrapped or self.needs_refresh) else None
  with self.lock:
   before=copy.deepcopy((self.engine.__dict__,self.last,self.bootstrapped,self.warm))
   try:
    if self.last and (not bars or bars[-1]['time']<self.last):raise RuntimeError('Source behind checkpoint; entries blocked')
    new=[b for b in bars if b['time']>self.last]
    if len({b['symbol'] for b in bars})>1:raise RuntimeError('Mixed symbols; separate contract history required')
    for b in new:
     if b['time']%60 or b['time']+60>now+3:raise ValueError('Forming or invalid source minute')
     if any(not math.isfinite(b[k]) or b[k]<=0 or abs(b[k]*4-round(b[k]*4))>1e-6 for k in ['open','high','low','close']):raise ValueError('Invalid source prices')
     if not math.isfinite(b['volume']) or b['volume']<0 or not b['low']<=min(b['open'],b['close'])<=max(b['open'],b['close'])<=b['high']:raise ValueError('Invalid source OHLCV')
    now=time.time() if actual_clock else now
    allow=self.bootstrapped and not self.paused and now<self.lease
    with self.db:
     for b in new:
      fresh=0<=now-b['time']-60<=90;exited=self.engine.push(b,allow_entries=allow,fresh=fresh)
      for ev in self.engine.events:self.event(ev['kind'],ev,b['time'])
      self.last=b['time']
     if new or not self.bootstrapped or self.needs_refresh:
      qs,self.warm=computed if computed is not None else ([],{})
      if new and allow and 0<=now-self.last-60<=90:
       self.engine.events=[];self.engine.queue(qs,True,exited)
       for ev in self.engine.events:self.event(ev['kind'],ev,self.last)
      self.bootstrapped=True;self.save()
    self.needs_refresh=False;self.error=None;self.last_poll=now;return len(new)
   except Exception:
    self.engine.__dict__,self.last,self.bootstrapped,self.warm=before;raise
 def control(self,action,now=None):
  now=time.time() if now is None else now
  if action not in ['heartbeat','close','pause','resume','skip']:raise ValueError('Unknown paper control')
  with self.lock,self.db:
   if action=='heartbeat':self.lease=now+75
   elif action=='close':self.lease=0.;self.engine.pending=[]
   elif action=='pause':self.paused=True;self.engine.pending=[]
   elif action=='resume':self.paused=False;self.lease=now+75
   else:self.engine.pending=[]
   if action not in ['heartbeat','close']:self.event('OWNER_'+action.upper(),{'scope':'J10 paper journal'},int(now))
   self.save()
  return dict(ok=True,paused=self.paused,lease_active=now<self.lease)
 def backup(self,now=None):
  now=time.time() if now is None else now
  if self.last_backup and now-self.last_backup<86400:return
  with self.lock:
   folder=self.journal.parent/'backups';folder.mkdir(mode=0o700,exist_ok=True);name=folder/('j10-'+datetime.fromtimestamp(now,ET).strftime('%Y-%m-%d')+'.sqlite3')
   if not name.exists():
    with closing(sqlite3.connect(name)) as target:self.db.backup(target)
   with closing(sqlite3.connect(name.as_uri()+'?mode=ro',uri=True)) as target:
    if target.execute('pragma quick_check').fetchone()[0]!='ok':raise RuntimeError('J10 backup integrity failure')
   self.last_backup=now
 def state(self,now=None,chart=False):
  now=time.time() if now is None else now
  with self.lock:
   e=self.engine;age=now-self.last-60 if self.last else None;fresh=age is not None and 0<=age<=90;lease=now<self.lease;blocked=self.paused or not lease or not fresh or bool(self.error)
   p=dict(e.position) if e.position else None;q=dict(e.pending[0]) if e.pending else None;preview=e.bracket(q,self.last_close()) if q else None
   if p:p.update(side_label='LONG' if p['side']==1 else 'SHORT',unrealized_net=(p['side']*(self.last_close()-p['entry'])*2-FEE-2*SLIP) if fresh and not p.get('unresolved') else None)
   if self.error:phase,title,reason='ERROR','Strategy service recovering',self.error
   elif p and p.get('unresolved'):phase,title,reason='UNRESOLVED','Paper outcome unknown','Missing minutes crossed an open trade. No exit invented; new entries blocked.'
   elif p:phase,title,reason='OPEN',p['side_label']+' · '+p['sleeve'],'Original J10 management; current stop and target shown.'
   elif not fresh:phase,title,reason='STALE','Waiting for fresh candles','New entries blocked. Automatic retry is active.'
   elif self.paused or not lease:phase,title,reason='PAUSED','New entries paused','Owner pause active.' if self.paused else 'Open OP.exe to renew its presence lease.'
   elif q:phase,title,reason='PENDING','J10 setup queued','Next consecutive observed open; risk and occupancy rechecked.'
   elif not self.warm.get('current_prefix_eligible'):phase,title,reason='WARMUP','Incomplete session prefix','Need the current session from its opening minute without gaps.'
   else:phase,title,reason='WATCH','Watching J10 rules','No fully qualifying completed setup; prior sleeves may still need daily/opening-volume history.'
   levels=[]
   if p or preview:
    plan=p or preview
    for label,key in [('Entry','entry'),('Stop / invalidation','stop'),('Current target','target')]:levels.append(dict(label=label,kind=key,price=plan[key]))
   checks=[dict(label='Fresh completed candles',ok=fresh,detail='No data' if age is None else str(round(age))+' seconds since close'),dict(label='OP.exe page present',ok=lease,detail='Lease renews every20seconds; expires after75seconds'),dict(label='Current session prefix',ok=self.warm.get('current_prefix_eligible',False),detail='Requires opening minute and no gaps; no future completeness assumption'),dict(label='J10 execution',ok=True,detail='Original696acceptedtradeexecutionparityverified; causal live eligibility remains separately versioned')]
   checks.extend([dict(label='Prior sleeves: observed RTH warmup',ok=self.warm.get('observed_prior_RTH_sessions',0)>=14,detail=str(self.warm.get('observed_prior_RTH_sessions',0))+' observed prior sessions; need14. Discretionary has separate readiness.'),dict(label='Prior trend sleeves: opening-volume history',ok=self.warm.get('prior_opening_volume_windows',0)>=20,detail=str(self.warm.get('prior_opening_volume_windows',0))+' prior complete opening windows; need20. Gap sleeve has separate rules.')])
   day=datetime.fromtimestamp(now,ET).date().isoformat();view=dict(phase=phase,title=title,reason=reason,position=p,pending=q,preview=preview,preview_active=bool(q and not blocked and not p),checks=checks,levels=levels,watches=[],session_net=e.net.get(day,0.))
   decision=dict(e.decision)
   if blocked or p:decision.update(signal='WAIT',reason=reason)
   out=dict(version=VERSION,mode='PAPER ONLY · NO BROKER',server_time=now,feed='FRESH' if fresh else 'STALE',age_seconds=age,decision=decision,pending=q,position=p,net=round(sum(x['pnl'] for x in e.trades),2),trades=e.trades[-100:],events=[dict(id=x[0],time=x[1],kind=x[2],payload=json.loads(x[3])) for x in self.db.execute('select * from events order by id desc limit60'.replace('limit60','limit 60'))],warmup=self.warm,error=self.error,view=view,paused=self.paused or not lease,last_poll=self.last_poll,last_backup=self.last_backup,scheduled_break_hint=False,managed_service=os.getenv('OP_DESK_MANAGED')=='1',idle_sleep_protected=False,lease_active=lease,limitations=['Paper only; no broker endpoint.','Original full-session backtest conditioning differs from causal observed-prefix eligibility.','TradingView tab presence cannot be inferred from server-side alerts.','Stable public route requires one-time account setup.'])
   if chart:
    with closing(sqlite3.connect(self.source.as_uri()+'?mode=ro',uri=True)) as source:
     source.row_factory=sqlite3.Row;out['bars']=list(reversed([dict(x) for x in source.execute('select time,open,high,low,close,volume from candles where time<=? order by time desc limit 1200',(self.last,))]))
    out['gaps']=[dict(after=a['time'],before=b['time'],missing_minutes=(b['time']-a['time'])//60-1) for a,b in zip(out['bars'],out['bars'][1:]) if b['time']-a['time']!=60]
   return out
 def last_close(self):
  with closing(sqlite3.connect(self.source.as_uri()+'?mode=ro',uri=True)) as source:
   row=source.execute('select close from candles where time=?',(self.last,)).fetchone();return row[0] if row else 0.
 def loop(self):
  while not self.stop.is_set():
   try:self.poll();self.backup()
   except Exception as ex:self.error=type(ex).__name__+': '+str(ex);logging.getLogger('j10').warning('%s',type(ex).__name__)
   self.stop.wait(2)

# Reuse the previously tested local-only HTTP host/origin and control-header boundary.

class Server(ThreadingHTTPServer):
 daemon_threads=True
 allow_reuse_address=True

def serve(shadow,port):
 class Handler(BaseHTTPRequestHandler):
  def log_message(self,*args):pass
  def allowed(self):
   allowed={f'http://127.0.0.1:{self.server.server_port}',f'http://localhost:{self.server.server_port}','http://127.0.0.1:8877','http://localhost:8877'}
   return self.headers.get('Host') in (f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}') and (not self.headers.get('Origin') or self.headers['Origin'] in allowed)
  def reply(self,status,body,kind='application/json'):
   data=body if isinstance(body,bytes) else json.dumps(body,allow_nan=False).encode()
   self.send_response(status);self.send_header('Content-Type',kind);self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff')
   origin=self.headers.get('Origin')
   if origin and self.allowed():self.send_header('Access-Control-Allow-Origin',origin);self.send_header('Vary','Origin')
   self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
  def do_OPTIONS(self):
   if not self.allowed():return self.reply(403,{'error':'Local origin required'})
   self.send_response(204);self.send_header('Access-Control-Allow-Origin',self.headers.get('Origin',f'http://127.0.0.1:{self.server.server_port}'));self.send_header('Access-Control-Allow-Methods','GET, POST, OPTIONS');self.send_header('Access-Control-Allow-Headers','Content-Type, X-OP-Local');self.send_header('Content-Length','0');self.end_headers()
  def do_GET(self):
   if not self.allowed():return self.reply(403,{'error':'Local host and origin required'})
   path=urlparse(self.path).path
   files={'/':('desk.html','text/html; charset=utf-8'),'/desk.js':('desk.js','application/javascript'),'/desk.css':('desk.css','text/css'),'/rulebook':('IMPLEMENTATION-NOTES.md','text/plain; charset=utf-8')}
   try:
    if path in files:
     name,kind=files[path];return self.reply(200,(ROOT/name).read_bytes(),kind)
    if path in ('/api/state','/api/desk'):return self.reply(200,shadow.state(chart=path=='/api/desk'))
    return self.reply(404,{'error':'Not found'})
   except Exception:
    logging.getLogger('paper-desk').exception('Local desk request failed');return self.reply(503,{'error':'Paper service is recovering. No new trade instruction is available.'})
  def do_POST(self):
   if not self.allowed() or self.headers.get('X-OP-Local')!='1':return self.reply(403,{'error':'Local control header and origin required'})
   if urlparse(self.path).path!='/api/control':return self.reply(404,{'error':'Not found'})
   try:
    n=int(self.headers.get('Content-Length','0'))
    if not 0<n<=1024:raise ValueError('Invalid request size')
    self.connection.settimeout(2);data=json.loads(self.rfile.read(n));self.reply(200,shadow.control(data.get('action')))
   except (ValueError,TypeError) as e:self.reply(422,{'error':str(e)})
   except Exception:self.reply(503,{'error':'Control not committed; journal preserved'})
 return Server(('127.0.0.1',port),Handler)

if __name__=='__main__':
 parser=argparse.ArgumentParser();parser.add_argument('--source',required=True);parser.add_argument('--journal',required=True);parser.add_argument('--port',type=int,default=8880);args=parser.parse_args()
 s=Shadow(args.source,args.journal);server=serve(s,args.port)
 def stop(*unused):s.stop.set();threading.Thread(target=server.shutdown,daemon=True).start()
 signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
 threading.Thread(target=s.loop,daemon=True).start()
 try:server.serve_forever(poll_interval=.3)
 finally:s.stop.set();server.server_close()
