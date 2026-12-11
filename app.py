"""Local-only dashboard plus separately gated TradingView receiver. No broker code."""
import argparse
import operations
import intelligence
import personal
import collections
import hashlib
import hmac
import http.client
import json
import logging
from logging.handlers import RotatingFileHandler
import math
import os
from pathlib import Path
import queue
import re
import secrets
import signal
import smtplib
import sqlite3
import ssl
import threading
import time
from datetime import datetime, timezone
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
import engine
import review

ROOT=Path(__file__).resolve().parent

def encode(obj):
    return json.dumps(obj,allow_nan=False,separators=(',',':')).encode()

def validate(payload, now=None):
    now=time.time() if now is None else now
    if not isinstance(payload,dict): raise ValueError('JSON object required')
    if payload.get('schema')!='op.candle.v1': raise ValueError('schema must be op.candle.v1')
    symbol=payload.get('symbol')
    if not isinstance(symbol,str) or not re.fullmatch(r'CME_MINI:MNQ(?:1!|[HMUZ]\d{4})',symbol):
        raise ValueError('Only CME_MINI:MNQ1! or a dated MNQ contract is accepted')
    if payload.get('interval')!='1' or payload.get('closed') is not True:
        raise ValueError('Only closed one-minute candles accepted')
    t=payload.get('time')
    if isinstance(t,bool) or not isinstance(t,(int,float)) or not math.isfinite(t) or t%60:
        raise ValueError('time must be UTC bar-open epoch seconds aligned to a minute')
    if t+60>now+3: raise ValueError('Forming or future candle')
    if now-(t+60)>90: raise ValueError('Candle is stale; historical data must use the separate replay store')
    out={'symbol':symbol,'time':int(t)}
    for k in ('open','high','low','close','volume'):
        v=payload.get(k)
        if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v): raise ValueError(k+' must be finite numeric')
        if v<0 or (k!='volume' and v==0): raise ValueError(k+' invalid')
        if k!='volume' and abs(v*4-round(v*4))>1e-5: raise ValueError('Prices must be on the MNQ .25 tick')
        out[k]=float(v)
    if not out['low']<=min(out['open'],out['close'])<=max(out['open'],out['close'])<=out['high']:
        raise ValueError('Invalid OHLC range')
    out['received_at']=now
    return out

class Store:
    def __init__(self,path):
        self.path=str(path)
        self.lock=threading.RLock()
        self.cv=threading.Condition()
        self.revision=0
        self.db=sqlite3.connect(self.path,check_same_thread=False)
        self.db.row_factory=sqlite3.Row
        self.db.executescript('''PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS chart_levels(id INTEGER PRIMARY KEY,label TEXT NOT NULL,price REAL NOT NULL,created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS candles(time INTEGER PRIMARY KEY,symbol TEXT NOT NULL,open REAL,high REAL,low REAL,close REAL,volume REAL,received_at REAL);
        CREATE TABLE IF NOT EXISTS decisions(time INTEGER PRIMARY KEY,payload TEXT);
        CREATE TABLE IF NOT EXISTS positions(id INTEGER PRIMARY KEY,side TEXT,entry REAL,stop REAL,target REAL,entry_time INTEGER,exit REAL,exit_time INTEGER,pnl REAL,reason TEXT);
        CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,created REAL,kind TEXT,detail TEXT);
        CREATE TABLE IF NOT EXISTS notifications(id INTEGER PRIMARY KEY,event_id INTEGER,channel TEXT,status TEXT,detail TEXT);
        CREATE TABLE IF NOT EXISTS research(id INTEGER PRIMARY KEY,created REAL,source_hash TEXT,result TEXT);
        ''')
        personal.migrate(self.db)
        self.db.commit()
    def event(self,kind,detail):
        c=self.db.execute('INSERT INTO events(created,kind,detail) VALUES(?,?,?)',(time.time(),kind,json.dumps(detail)))
        return c.lastrowid
    def bars(self,limit=600):
        return [dict(r) for r in self.db.execute('SELECT * FROM (SELECT * FROM candles ORDER BY time DESC LIMIT ?) ORDER BY time',(limit,))]
    def meta(self,k):
        r=self.db.execute('SELECT value FROM meta WHERE key=?',(k,)).fetchone()
        return json.loads(r[0]) if r else None
    def setmeta(self,k,v):
        self.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(k,json.dumps(v)))
    def risk(self,timestamp):
        return intelligence.risk_state([dict(r) for r in self.db.execute('SELECT * FROM positions')],timestamp)
    def ingest(self,b,now=None):
        now=time.time() if now is None else now
        with self.lock, self.db:
            old=self.db.execute('SELECT * FROM candles WHERE time=?',(b['time'],)).fetchone()
            if old:
                if all(old[k]==b[k] for k in ('symbol','open','high','low','close','volume')):
                    return {'status':'duplicate','revision':self.revision}
                raise ValueError('Conflicting duplicate candle; original preserved')
            last=self.db.execute('SELECT time,symbol FROM candles ORDER BY time DESC LIMIT 1').fetchone()
            if last and last['symbol']!=b['symbol']: raise ValueError('Instrument switch rejected; use a separate data directory for contract/roll changes')
            if last and b['time']<=last['time']: raise ValueError('Out-of-order candle rejected')
            gap=bool(last and b['time']-last['time']!=60)
            if gap: self.event('feed_gap',{'after':last['time'],'next':b['time']})
            self.db.execute('INSERT INTO candles VALUES(?,?,?,?,?,?,?,?)',tuple(b[k] for k in ('time','symbol','open','high','low','close','volume','received_at')))
            if self.meta('active_engine')==personal.VERSION:
                decision=personal.process(self,b,now,gap)
                if decision['signal']!='WAIT':
                    eid=self.event('signal',decision)
                    self.db.execute('INSERT INTO notifications(event_id,channel,status,detail) VALUES(?,?,?,?)',(eid,'dashboard','delivered','Available in local streaming journal; modeled paper only'))
                    if os.getenv('OP_SMTP_HOST') and os.getenv('OP_ALERT_TO'):
                        self.db.execute('INSERT INTO notifications(event_id,channel,status,detail) VALUES(?,?,?,?)',(eid,'email','queued',''))
            else:
                pending=self.meta('pending')
                pos=self.db.execute('SELECT * FROM positions WHERE exit IS NULL').fetchone()
                # A minute-only feed cannot support fills across a missing interval.
                if gap and pos:
                    self.db.execute("UPDATE positions SET reason='UNRESOLVED_FEED_GAP' WHERE id=?",(pos['id'],))
                if pending and not pos:
                    if not gap and b['time']==pending['signal_time']+60 and now-(b['time']+60)<=90 and not self.meta('paper_paused') and self.risk(b['time'])['entry_allowed'] and pending['stop_distance']*2+engine.FEE+2*engine.SLIP*2<=self.risk(b['time'])['remaining_loss_budget']:
                        sign=1 if pending['signal']=='LONG' else -1
                        entry=engine.tick(b['open']+sign*engine.SLIP)
                        d=pending['stop_distance']
                        self.db.execute('INSERT INTO positions(side,entry,stop,target,entry_time) VALUES(?,?,?,?,?)',
                            (pending['signal'],entry,engine.tick(entry-sign*d),engine.tick(entry+sign*2*d),b['time']))
                        self.event('paper_fill',{'side':pending['signal'],'entry':entry,'mode':'hypothetical','bar_open_known_after_close':True})
                    self.setmeta('pending',None)
                pos=self.db.execute('SELECT * FROM positions WHERE exit IS NULL').fetchone()
                if pos and pos['reason']!='UNRESOLVED_FEED_GAP':
                    out=engine.exit_price(dict(pos),b)
                    if out:
                        px,why=out
                        sign=1 if pos['side']=='LONG' else -1
                        pnl=round((px-pos['entry'])*sign*2-engine.FEE,2)
                        self.db.execute('UPDATE positions SET exit=?,exit_time=?,pnl=?,reason=? WHERE id=?',(px,b['time']+60,pnl,why,pos['id']))
                        self.event('paper_exit',{'pnl':pnl,'reason':why})
                bars=self.bars()
                decision=engine.decide(bars,now)
                risk=self.risk(b['time']+60)
                decision['risk_policy']='PERSONAL-PAPER-1'
                if self.meta('paper_paused'):
                    decision.update(signal='WAIT',reason='Paper entries paused by owner')
                elif not risk['entry_allowed']:
                    decision.update(signal='WAIT',reason=risk['reason'])
                elif decision.get('risk_dollars',0)>risk['remaining_loss_budget']:
                    decision.update(signal='WAIT',reason='Planned stop risk exceeds remaining session loss budget')
                pos=self.db.execute('SELECT * FROM positions WHERE exit IS NULL').fetchone()
                if pos:
                    decision.update(signal='WAIT',reason='Paper position open' if pos['reason']!='UNRESOLVED_FEED_GAP' else 'Feed gap: paper position unresolved; review journal')
                elif decision['signal']!='WAIT':
                    self.setmeta('pending',decision)
                    eid=self.event('signal',decision)
                    self.db.execute('INSERT INTO notifications(event_id,channel,status,detail) VALUES(?,?,?,?)',(eid,'dashboard','delivered','Available in local streaming journal'))
                    if os.getenv('OP_SMTP_HOST') and os.getenv('OP_ALERT_TO'):
                        self.db.execute('INSERT INTO notifications(event_id,channel,status,detail) VALUES(?,?,?,?)',(eid,'email','queued',''))
            self.db.execute('INSERT INTO decisions VALUES(?,?)',(b['time'],json.dumps(decision)))
        with self.cv:
            self.revision+=1
            self.cv.notify_all()
        return {'status':'accepted','revision':self.revision,'signal':decision['signal']}
    def snapshot(self):
        with self.lock:
            bars=self.bars()
            latest=bars[-1] if bars else None
            age=time.time()-(latest['time']+60) if latest else None
            personal_active=self.meta('active_engine')==personal.VERSION
            context_bars,recovered=personal.context_bars(self) if personal_active else (bars,0)
            decision=personal.decision(self,context_bars,time.time()) if personal_active else engine.decide(bars)
            risk=self.risk(time.time())
            if self.meta('paper_paused'):decision.update(signal='WAIT',reason='Paper entries paused by owner')
            elif not risk['entry_allowed']:decision.update(signal='WAIT',reason=risk['reason'])
            elif decision.get('risk_dollars',0)>risk['remaining_loss_budget']:decision.update(signal='WAIT',reason='Planned stop risk exceeds remaining session loss budget')
            pos=self.db.execute('SELECT * FROM positions WHERE exit IS NULL').fetchone()
            if pos: decision.update(signal='WAIT',reason='Paper position open' if pos['reason']!='UNRESOLVED_FEED_GAP' else 'Unresolved feed gap — inspect journal')
            trades=[dict(x) for x in self.db.execute('SELECT * FROM positions ORDER BY id DESC LIMIT 100')]
            closed=[x for x in trades if x['exit'] is not None]
            net=self.db.execute('SELECT COALESCE(SUM(pnl),0) FROM positions WHERE exit IS NOT NULL').fetchone()[0]
            events=[dict(x) for x in self.db.execute('SELECT * FROM events ORDER BY id DESC LIMIT 50')]
            notes=[dict(x) for x in self.db.execute('SELECT * FROM notifications ORDER BY id DESC LIMIT 30')]
            research=self.db.execute('SELECT * FROM research ORDER BY id DESC LIMIT 1').fetchone()
            latency=sorted(max(0,b['received_at']-(b['time']+60))*1000 for b in bars[-100:])
            mark=None
            if pos and latest and pos['reason']!='UNRESOLVED_FEED_GAP':
                mark=round((latest['close']-pos['entry'])*(1 if pos['side']=='LONG' else -1)*2-engine.FEE-2*engine.SLIP,2)
            return {'mode':'SYNTHETIC QA · PAPER ONLY' if self.meta('dataset_kind')=='synthetic' else 'REPLAY · PAPER ONLY' if self.meta('dataset_kind')=='replay' else 'PAPER ONLY','revision':self.revision,'server_time':time.time(),'bars':bars,
                'analysis':{**review.context(bars),'ai':{'status':'NOT USED — RULE-BASED ENGINE','assessment':None}} if personal_active else review.context(bars),
                'operations':operations.health(self.bars(100000)),
                'market_context':operations.context(bars),
                'intelligence':intelligence.classify(bars),
                'strategy_library':decision.get('sleeves',intelligence.registry()),
                'active_engine':self.meta('active_engine') or engine.VERSION,
                'session_results':[dict(r) for r in self.db.execute("SELECT session,COUNT(*) AS fills,COALESCE(SUM(pnl),0) AS closed_net FROM positions WHERE version='OP-PERSONAL-1' GROUP BY session ORDER BY session DESC LIMIT 20")],
                'history_context':{'recovered_bars_used':recovered,'scope':'Future context only; original live fills unchanged'},
                'personal_risk':risk,'paper_paused':bool(self.meta('paper_paused')),
                'chart_levels':[dict(x) for x in self.db.execute('SELECT * FROM chart_levels ORDER BY id')],
                'aggregates':{str(m):engine.aggregate(bars,m) for m in (5,15)},
                'features':engine.features(bars),'decision':decision,'position':dict(pos) if pos else None,
                'pending':self.meta('personal_pending') if personal_active else self.meta('pending'),'trades':trades,'closed_net':round(net,2),'unrealized':mark,
                'events':events,'notifications':notes,'research':dict(research) if research else None,
                'receiver':{'last_rejection':next(({'created':e['created'],**json.loads(e['detail'])} for e in events if e['kind']=='feed_rejected'),None)},
                'feed':{'status':'REPLAY · NOT LIVE' if self.meta('dataset_kind')=='replay' else 'AWAITING AUTHORIZED FEED' if not latest else ('FRESH RECEIPT · TV ROUTE OBSERVED' if self.meta('feed_observation') else 'FRESH RECEIPT · SOURCE UNVERIFIED') if age<=90 else 'STALE',
                        'age_seconds':round(age,1) if age is not None else None,'symbol':latest['symbol'] if latest else None,
                        'receipt_p95_ms':round(latency[min(len(latency)-1,int(len(latency)*.95))],1) if latency else None},
                'frozen':{'signal':'WAIT','reason':'Exact frozen entries/exits remain unresolved. See preserved reference. Independent OP-PAPER results do not inherit frozen performance.'},
                'email_configured':bool(os.getenv('OP_SMTP_HOST') and os.getenv('OP_ALERT_TO')),
                'verification':{'webhook_received':bool(bars),'tradingview_origin':self.meta('feed_observation') or 'unverified; requires alert-log and chart comparison',
                    'entitlement':'unverified','external_alerts':'not verified','broker_execution':'absent'}}
    def research(self):
        with self.lock:
            bars=self.bars(2000)
            active=self.meta('active_engine')==personal.VERSION
            levels=[dict(r) for r in self.db.execute('SELECT * FROM chart_levels')]
        digest=hashlib.sha256(encode(bars)).hexdigest()
        if len(bars)<180:
            result={'status':'WAIT','reason':'Need at least 180 live candles; no synthetic results substituted','n':len(bars)}
        else:
            cut=int(len(bars)*.7)
            # Parameters registered in advance, never selected/promoted automatically.
            result={'status':'MEASURED · RESEARCH ONLY','n':len(bars),'split':cut,'scope':'Legacy OP-PAPER-1.0 comparison only, not OP-PERSONAL-1. 70% chronological development, 30% later evaluation; forward sample too small to establish an edge',
                'baseline':{'breakout':20,'development':engine.simulate(bars[:cut],20),'evaluation':engine.simulate(bars,20,cut)},
                'challenger':{'breakout':30,'development':engine.simulate(bars[:cut],30),'evaluation':engine.simulate(bars,30,cut)},'promoted':False}
        if active and len(bars)>=180:
            cut=int(len(bars)*.7)
            result['personal']={'development':personal.simulate(bars[:cut],levels=levels),'evaluation':personal.simulate(bars,cut,levels)}
        with self.lock,self.db:
            self.db.execute('INSERT INTO research(created,source_hash,result) VALUES(?,?,?)',(time.time(),digest,json.dumps(result)))
            self.event('research',{'source_hash':digest,'status':result['status'],'promoted':False})
        with self.cv:
            self.revision+=1; self.cv.notify_all()
        return result

class Handler(BaseHTTPRequestHandler):
    protocol_version='HTTP/1.1'
    def handle(self):
        try:
            super().handle()
        except (ConnectionResetError, BrokenPipeError, TimeoutError):
            self.close_connection=True
    def log_message(self,fmt,*args):
        # Never log the bearer webhook URL or request body.
        self.server.logger.info('request method=%s status=%s',self.command,args[1] if len(args)>1 else 'unknown')
    def reply(self,status,data,ctype='application/json'):
        body=encode(data) if ctype=='application/json' else data
        self.send_response(status)
        self.send_header('Content-Type',ctype)
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers(); self.wfile.write(body)
    def local_ok(self):
        host=self.headers.get('Host','')
        return host in (f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}')
    def proxy_strategy(self,path,payload=None):
        # Fixed loopback upstream only. No user-supplied URL, redirects or proxy env.
        if path not in ('/api/desk','/api/state','/api/control','/rulebook'):
            return self.reply(404,{'error':'not found'})
        conn=None
        try:
            conn=http.client.HTTPConnection('127.0.0.1',8880,timeout=3)
            body=encode(payload) if payload is not None else None
            headers={'X-OP-Local':'1','Content-Type':'application/json'} if body is not None else {}
            conn.request('POST' if body is not None else 'GET',path,body=body,headers=headers)
            response=conn.getresponse();data=response.read(1000001)
            if len(data)>1000000 or response.status not in (200,400,403,404,422,503):
                raise ValueError('Unexpected local strategy response')
            kind='text/plain; charset=utf-8' if path=='/rulebook' else 'application/json'
            return self.reply(response.status,data,kind) if kind!='application/json' else self.reply(response.status,json.loads(data))
        except (OSError,ValueError,http.client.HTTPException):
            return self.reply(503,{'error':'Strategy service is recovering; no new entry instruction is available'})
        finally:
            if conn is not None:conn.close()
    def do_GET(self):
        path=urlparse(self.path).path
        if self.server.receiver:
            return self.reply(404,{'error':'not found'})
        if not self.local_ok(): return self.reply(403,{'error':'local host required'})
        if path=='/api/state': return self.reply(200,self.server.store.snapshot())
        if path=='/api/events':
            self.send_response(200); self.send_header('Content-Type','text/event-stream'); self.send_header('Cache-Control','no-cache'); self.send_header('Connection','close'); self.end_headers()
            rev=-1
            try:
                for _ in range(360):
                    with self.server.store.cv:
                        if rev==self.server.store.revision: self.server.store.cv.wait(5)
                        rev=self.server.store.revision
                    self.wfile.write(b'data: '+encode({'revision':rev})+b'\n\n'); self.wfile.flush()
            except (BrokenPipeError,ConnectionResetError,TimeoutError): pass
            self.close_connection=True
            return
        if path.startswith('/api/strategy/'):
            route=path[len('/api/strategy'):]
            if route not in ('/api/desk','/api/state','/rulebook'):return self.reply(404,{'error':'not found'})
            return self.proxy_strategy(route)
        if path=='/' and parse_qs(urlparse(self.path).query).get('view')==['personal']:path='/personal'
        files={'/':'index.html','/personal':'personal-workspace.html','/app.js':'app.js','/style.css':'style.css','/desk.js':'desk.js','/desk.css':'desk.css'}
        if path in files:
            ext=files[path].split('.')[-1]
            return self.reply(200,(ROOT/'static'/files[path]).read_bytes(),{'html':'text/html; charset=utf-8','js':'application/javascript','css':'text/css'}[ext])
        if path=='/reference': return self.reply(200,(ROOT/'references'/'PUBLIC-NOTES.txt').read_bytes(),'text/plain; charset=utf-8')
        return self.reply(404,{'error':'not found'})
    def do_POST(self):
        path=urlparse(self.path).path
        if self.server.receiver:
            expected='/webhook/'+self.server.token
            if not hmac.compare_digest(path,expected): return self.reply(404,{'error':'not found'})
            if self.headers.get('Origin'): return self.reply(403,{'error':'browser origins not accepted'})
        else:
            if not self.local_ok(): return self.reply(403,{'error':'local host required'})
            origin=self.headers.get('Origin')
            if origin and origin not in (f'http://127.0.0.1:{self.server.server_port}',f'http://localhost:{self.server.server_port}'):
                return self.reply(403,{'error':'same origin required'})
            if path not in ('/api/research','/api/levels','/api/discretion','/api/strategy/api/control'): return self.reply(404,{'error':'not found'})
            if self.headers.get('X-OP-Local')!='1': return self.reply(403,{'error':'local header required'})
        try:
            length=int(self.headers.get('Content-Length','0'))
            if length<=0 or length>16384: raise ValueError('Request length must be 1–16384 bytes')
            self.connection.settimeout(2)
            payload=json.loads(self.rfile.read(length),parse_constant=lambda x: (_ for _ in ()).throw(ValueError('Non-finite JSON')))
            if self.server.receiver:
                b=validate(payload)
                started=time.perf_counter()
                result=self.server.store.ingest(b)
                result['processing_ms']=round((time.perf_counter()-started)*1000,2)
            elif path=='/api/strategy/api/control':
                if not isinstance(payload,dict):raise ValueError('Control requires a JSON object')
                return self.proxy_strategy('/api/control',payload)
            elif path=='/api/discretion':
                action=payload.get('action');note=payload.get('note','')
                if not isinstance(note,str) or len(note)>1000:raise ValueError('Note must be at most 1000 characters')
                if action not in ('pause','resume','skip','note','close'):raise ValueError('Unknown discretion action')
                with self.server.store.lock,self.server.store.db:
                    store=self.server.store
                    if action in ('pause','resume'):
                        store.setmeta('paper_paused',action=='pause')
                        if action=='pause':store.setmeta('pending',None);store.setmeta('personal_pending',None)
                    elif action=='skip':
                        pending=store.meta('personal_pending')
                        if pending:store.db.execute("UPDATE personal_setups SET status='OWNER_SKIPPED' WHERE setup_id=?",(pending['setup_id'],))
                        store.setmeta('pending',None);store.setmeta('personal_pending',None)
                    elif action=='close':
                        bars=store.bars(1);pos=store.db.execute('SELECT * FROM positions WHERE exit IS NULL').fetchone()
                        if not pos:raise ValueError('No open paper position')
                        if pos['reason']=='UNRESOLVED_FEED_GAP':raise ValueError('Unresolved gap requires observed history reconciliation')
                        if not bars or not 0<=time.time()-bars[-1]['time']-60<=90:raise ValueError('Fresh candle required for modeled paper exit')
                        sign=1 if pos['side']=='LONG' else -1;px=engine.tick(bars[-1]['close']-sign*engine.SLIP)
                        pnl=round((px-pos['entry'])*sign*2-engine.FEE,2)
                        store.db.execute("UPDATE positions SET exit=?,exit_time=?,pnl=?,reason='OWNER_PAPER_EXIT' WHERE id=?",(px,bars[-1]['time']+60,pnl,pos['id']))
                        store.setmeta('pending',None);store.setmeta('personal_pending',None)
                    store.event('discretion',{'action':action,'note':note,'scope':'paper only; not a frozen rule amendment'})
                result={'status':'recorded','action':action}
            elif path=='/api/levels':
                with self.server.store.lock,self.server.store.db:
                    if payload.get('action')=='delete':
                        ident=payload.get('id')
                        if isinstance(ident,bool) or not isinstance(ident,int):raise ValueError('Invalid level id')
                        self.server.store.db.execute('DELETE FROM chart_levels WHERE id=?',(ident,))
                    elif payload.get('action')=='add':
                        label=payload.get('label');price=payload.get('price')
                        if not isinstance(label,str) or not 1<=len(label.strip())<=60:raise ValueError('Level label must be 1–60 characters')
                        if isinstance(price,bool) or not isinstance(price,(int,float)) or not math.isfinite(price) or price<=0 or abs(price*4-round(price*4))>1e-5:raise ValueError('Level price must be positive on .25 tick')
                        if self.server.store.db.execute('SELECT COUNT(*) FROM chart_levels').fetchone()[0]>=100:raise ValueError('Maximum 100 manual levels')
                        self.server.store.db.execute('INSERT INTO chart_levels(label,price,created) VALUES(?,?,?)',(label.strip(),price,time.time()))
                    else:raise ValueError('Unknown level action')
                result={'status':'saved','scope':'visual annotation only; trading rules unchanged'}
            else: result=self.server.store.research()
            return self.reply(200,result)
        except (ValueError,TypeError,KeyError,json.JSONDecodeError) as e:
            if self.server.receiver:
                # Store only a fixed diagnostic category, never payloads or bearer URLs.
                reason='Malformed JSON' if isinstance(e,json.JSONDecodeError) else str(e)
                if self.server.token in reason or '/webhook/' in reason: reason='Invalid candle payload'
                with self.server.store.lock,self.server.store.db:
                    self.server.store.event('feed_rejected',{'reason':reason})
                self.server.logger.warning('candle rejected: %s',reason)
            return self.reply(422,{'error':str(e)})
        except TimeoutError: return self.reply(408,{'error':'request timeout'})
        except Exception:
            self.server.logger.exception('request failed')
            return self.reply(500,{'error':'internal error; inspect local log'})

class Server(ThreadingHTTPServer):
    daemon_threads=True
    allow_reuse_address=True
    request_queue_size=32
    def __init__(self,address,store,token,logger,receiver=False):
        self.store,self.token,self.logger,self.receiver=store,token,logger,receiver
        super().__init__(address,Handler)

def email_worker(store,stop,logger):
    while not stop.wait(2):
        with store.lock:
            r=store.db.execute("SELECT n.id,e.detail FROM notifications n JOIN events e ON n.event_id=e.id WHERE n.channel='email' AND n.status='queued' LIMIT 1").fetchone()
        if not r: continue
        try:
            m=EmailMessage(); m['Subject']='op.EXE · paper signal'; m['From']=os.environ['OP_ALERT_FROM']; m['To']=os.environ['OP_ALERT_TO']
            m.set_content('Hypothetical paper signal. No order placed.\n'+r['detail'])
            with smtplib.SMTP_SSL(os.environ['OP_SMTP_HOST'],int(os.getenv('OP_SMTP_PORT','465')),timeout=10,context=ssl.create_default_context()) as client:
                client.login(os.environ['OP_SMTP_USER'],os.environ['OP_SMTP_PASSWORD']); client.send_message(m)
            status,detail='provider_accepted','SMTP accepted; device receipt unverified'
        except Exception as e:
            status,detail='failed',type(e).__name__+'; inspect SMTP settings; no automatic resend'
            logger.warning('email delivery failed: %s',type(e).__name__)
        with store.lock,store.db: store.db.execute('UPDATE notifications SET status=?,detail=? WHERE id=?',(status,detail,r['id']))

def main():
    p=argparse.ArgumentParser(); p.add_argument('--port',type=int,default=8877); p.add_argument('--receiver-port',type=int,default=8878); p.add_argument('--data-dir',default=str(ROOT/'data'))
    a=p.parse_args(); data=Path(a.data_dir); data.mkdir(parents=True,exist_ok=True); os.chmod(data,0o700)
    tokenfile=data/'webhook-token'
    if not tokenfile.exists():
        fd=os.open(tokenfile,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
        with os.fdopen(fd,'w') as f: f.write(secrets.token_urlsafe(32))
    token=tokenfile.read_text().strip()
    logger=logging.getLogger('op'); logger.setLevel(logging.INFO)
    h=RotatingFileHandler(data/'app.log',maxBytes=2000000,backupCount=3); h.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s')); logger.addHandler(h)
    store=Store(data/'op.sqlite3'); stop=threading.Event()
    ui=Server(('127.0.0.1',a.port),store,token,logger)
    receiver=Server(('127.0.0.1',a.receiver_port),store,token,logger,True)
    threading.Thread(target=receiver.serve_forever,daemon=True).start()
    threading.Thread(target=email_worker,args=(store,stop,logger),daemon=True).start()
    threading.Thread(target=operations.monitor,args=(store,stop,logger),daemon=True).start()
    def research_loop():
        while not stop.wait(900):
            try: store.research()
            except Exception: logger.exception('research failed')
    threading.Thread(target=research_loop,daemon=True).start()
    print(f'op.EXE PAPER ONLY · http://127.0.0.1:{a.port}\nWebhook receiver bound locally on {a.receiver_port}; secret URL stored locally. No broker execution.',flush=True)
    try: ui.serve_forever()
    except KeyboardInterrupt: pass
    finally: stop.set(); receiver.shutdown(); ui.server_close(); receiver.server_close()

if __name__=='__main__': main()
