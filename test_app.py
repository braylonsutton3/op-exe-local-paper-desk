import copy
import json
import logging
import tempfile
import threading
import time
import unittest
from datetime import datetime,timezone
from urllib.error import HTTPError
from urllib.request import Request,urlopen
from pathlib import Path
import app
import engine
import review
import replay

# Explicit synthetic fixtures, never loaded in the production data directory.
def tape(n=80,side=1):
    start=int(datetime(2026,10,27,13,30,tzinfo=timezone.utc).timestamp())
    out=[]
    for i in range(n):
        px=20000+side*i
        out.append({'symbol':'CME_MINI:MNQ1!','time':start+i*60,'open':px,'high':px+.5,'low':px-.5,'close':px+.25*side,'volume':100.,'received_at':start+(i+1)*60})
    return out

def payload(b):
    return {'schema':'op.candle.v1','interval':'1','closed':True,**{k:v for k,v in b.items() if k!='received_at'}}

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=app.Store(Path(self.tmp.name)/'test.sqlite3')
    def tearDown(self):
        self.store.db.close();self.tmp.cleanup()
    def test_complete_aggregation_and_missing_minutes(self):
        bars=tape(30)
        for minutes in (5,15):
            result=engine.aggregate(bars,minutes)
            self.assertEqual(len(result),30//minutes)
            self.assertEqual(result[0]['open'],bars[0]['open'])
            self.assertEqual(result[0]['close'],bars[minutes-1]['close'])
            self.assertEqual(result[0]['volume'],100*minutes)
            self.assertEqual(result[0]['high'],max(b['high'] for b in bars[:minutes]))
            self.assertEqual(len(engine.aggregate(bars[1:],minutes)),30//minutes-1)
            self.assertEqual(len(engine.aggregate(bars[:2]+bars[3:],minutes)),30//minutes-1)
        self.assertEqual(engine.aggregate(bars[:4],5),[])

    def test_educational_score_unknowns_and_hard_failure(self):
        g=review.grade([{'status':x} for x in ['PASS','PASS','FAIL','UNVERIFIED','NOT APPLICABLE']])
        self.assertEqual(g['score'],66.7)
        self.assertEqual(g['coverage'],75)
        self.assertEqual(g['qualification'],'NOT QUALIFIED')
        self.assertIsNone(review.grade([{'status':'UNVERIFIED'}])['score'])
        self.assertEqual(review.context([])['reversal']['signal'],'WAIT / UNVERIFIED')

    def test_replay_isolation_and_aggregation(self):
        source=Path(self.tmp.name)/'fixture.jsonl'
        source.write_text(''.join(json.dumps(payload(b))+'\n' for b in tape(30)))
        destination=Path(self.tmp.name)/'replay'
        result=replay.replay(source,destination)
        self.assertEqual(result['five_minute'],6)
        store=app.Store(destination/'op.sqlite3')
        try:self.assertEqual(store.snapshot()['mode'],'REPLAY · PAPER ONLY')
        finally:store.db.close()
        self.assertEqual(self.store.bars(),[])
        with self.assertRaises(ValueError):replay.replay(source,destination)

    def test_research_gap_matches_live_unresolved_behavior(self):
        bars=tape(62)
        bars[-1]['time']+=60
        result=engine.simulate(bars)
        self.assertIsNotNone(result['open_position'])
        self.assertEqual(result['open_position']['reason'],'UNRESOLVED_FEED_GAP')
        self.assertEqual(result['trades'],0)

    def test_validation(self):
        b=tape()[-1];p=payload(b);now=b['time']+60
        self.assertEqual(app.validate(p,now)['close'],b['close'])
        for k,v in [('symbol','CME_MINI:NQ1!'),('closed',False),('interval','5'),('open',True),('volume',float('nan')),('time',b['time']+1),('low',b['high']+1)]:
            with self.subTest(k=k),self.assertRaises(ValueError):app.validate({**p,k:v},now)
        with self.assertRaises(ValueError):app.validate(p,now+91)
        with self.assertRaises(ValueError):app.validate(p,now-10)
    def test_long_short_and_stale(self):
        for side,want in [(1,'LONG'),(-1,'SHORT')]:
            bars=tape(side=side);d=engine.decide(bars,bars[-1]['time']+60)
            self.assertEqual(d['signal'],want)
            self.assertEqual(engine.decide(bars,bars[-1]['time']+151)['signal'],'WAIT')
    def test_gap_and_outside_session(self):
        bars=tape();bars[-2]['time']-=60
        self.assertEqual(engine.decide(bars,bars[-1]['time']+60)['signal'],'WAIT')
        bars=tape();delta=9*3600
        for b in bars:b['time']+=delta
        self.assertEqual(engine.decide(bars,bars[-1]['time']+60)['signal'],'WAIT')
    def test_duplicate_conflict_order_and_contract(self):
        b=tape()[0];self.store.ingest(b,b['time']+60)
        self.assertEqual(self.store.ingest(b)['status'],'duplicate')
        with self.assertRaises(ValueError):self.store.ingest({**b,'close':b['close']+.25})
        with self.assertRaises(ValueError):self.store.ingest({**b,'time':b['time']-60})
        with self.assertRaises(ValueError):self.store.ingest({**b,'time':b['time']+60,'symbol':'CME_MINI:MNQZ2026'})
        self.assertEqual(len(self.store.bars()),1)
    def test_full_paper_path_restart_and_research(self):
        bars=tape(200)
        for b in bars:self.store.ingest(b,b['time']+60)
        trades=list(self.store.db.execute('SELECT * FROM positions WHERE exit IS NOT NULL'))
        self.assertTrue(trades)
        self.assertTrue(all(r['pnl'] is not None for r in trades))
        self.assertTrue(self.store.db.execute("SELECT 1 FROM notifications WHERE status='delivered'").fetchone())
        r=self.store.research();self.assertFalse(r['promoted']);self.assertIn('evaluation',r['challenger']);self.assertGreater(r['baseline']['evaluation']['trades'],0)
        count=len(self.store.bars());self.store.db.close();self.store=app.Store(Path(self.tmp.name)/'test.sqlite3');self.assertEqual(len(self.store.bars()),count)
    def test_stop_first_gap_and_costs(self):
        p={'side':'LONG','entry':100,'stop':95,'target':110}
        b={'open':100,'low':90,'high':120,'close':100,'time':tape()[0]['time']}
        self.assertEqual(engine.exit_price(p,b),(94.75,'STOP'))
        self.assertEqual(engine.exit_price(p,{**b,'open':93}),(92.75,'STOP'))
        p={'side':'SHORT','entry':100,'stop':105,'target':90}
        self.assertEqual(engine.exit_price(p,b),(105.25,'STOP'))
    def test_unresolved_gap_does_not_invent_exit(self):
        bars=tape(61)
        for b in bars:self.store.ingest(b,b['time']+60)
        self.assertTrue(self.store.db.execute('SELECT 1 FROM positions WHERE exit IS NULL').fetchone())
        b={**bars[-1],'time':bars[-1]['time']+120,'low':1,'high':50000}
        self.store.ingest(b,b['time']+60)
        pos=self.store.db.execute('SELECT * FROM positions WHERE exit IS NULL').fetchone()
        self.assertEqual(pos['reason'],'UNRESOLVED_FEED_GAP')
    def test_research_wait(self):
        self.assertEqual(self.store.research()['status'],'WAIT')
    def test_partial_session_cannot_pass_vwap(self):
        bars=tape()[10:]
        d=engine.decide(bars,bars[-1]['time']+60)
        self.assertEqual(d['signal'],'WAIT')
        self.assertIn('Complete RTH',d['reason'])
    def test_pending_expires_on_gap(self):
        bars=tape(60)
        for b in bars:self.store.ingest(b,b['time']+60)
        self.assertIsNotNone(self.store.meta('pending'))
        b={**bars[-1],'time':bars[-1]['time']+120}
        self.store.ingest(b,b['time']+60)
        self.assertIsNone(self.store.meta('pending'))
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM positions').fetchone()[0],0)
    def test_concurrent_duplicate_is_one_candle(self):
        from concurrent.futures import ThreadPoolExecutor
        b=tape()[0]
        with ThreadPoolExecutor(max_workers=8) as pool:
            results=list(pool.map(lambda _:self.store.ingest(b,b['time']+60),range(8)))
        self.assertEqual(sum(x['status']=='accepted' for x in results),1)
        self.assertEqual(len(self.store.bars()),1)
    def test_evaluation_does_not_carry_development_positions(self):
        bars=tape(160)
        result=engine.simulate(bars,20,112)
        self.assertGreater(result['trades'],0)
        self.assertTrue(all(t['entry_time']>bars[112]['time'] for t in result['tape']))
    def test_http_and_sse(self):
        receiver=app.Server(('127.0.0.1',0),self.store,'test-secret',logging.getLogger('test'),True)
        ui=app.Server(('127.0.0.1',0),self.store,'test-secret',logging.getLogger('test'))
        for s in (receiver,ui):threading.Thread(target=s.serve_forever,daemon=True).start()
        try:
            root=f'http://127.0.0.1:{ui.server_port}';web=f'http://127.0.0.1:{receiver.server_port}'
            self.assertEqual(json.load(urlopen(root+'/api/state'))['mode'],'PAPER ONLY')
            for path in ('/','/style.css','/app.js','/reference'):self.assertEqual(urlopen(root+path).status,200)
            for url in (web+'/',web+'/api/state',web+'/webhook/wrong'):
                with self.assertRaises(HTTPError) as caught:urlopen(Request(url,data=b'{}'))
                caught.exception.close()
            now=time.time();b=tape()[0];b['time']=int(now//60)*60-60
            p=payload(b)
            req=Request(web+'/webhook/test-secret',data=app.encode(p),headers={'Content-Type':'application/json'})
            r=json.load(urlopen(req));self.assertEqual(r['status'],'accepted');self.assertLess(r['processing_ms'],3000)
            self.assertEqual(json.load(urlopen(req))['status'],'duplicate')
            with self.assertRaises(HTTPError) as caught:
                urlopen(Request(web+'/webhook/test-secret',data=app.encode({**p,'interval':'5'})))
            self.assertEqual(caught.exception.code,422);caught.exception.close()
            snapshot=json.load(urlopen(root+'/api/state'))
            self.assertEqual(len(snapshot['bars']),1)
            self.assertEqual(snapshot['receiver']['last_rejection']['reason'],'Only closed one-minute candles accepted')
            self.assertNotIn('test-secret',json.dumps(snapshot['receiver']))
            with self.assertRaises(HTTPError) as caught:urlopen(Request(root+'/api/research',data=b'{}'))
            caught.exception.close()
            with self.assertRaises(HTTPError) as caught:urlopen(Request(root+'/api/research',data=b'{}',headers={'X-OP-Local':'1','Origin':'https://evil.invalid'}))
            caught.exception.close()
            self.assertEqual(json.load(urlopen(Request(root+'/api/research',data=b'{}',headers={'X-OP-Local':'1'})))['status'],'WAIT')
            def owner(value):
                return json.load(urlopen(Request(root+'/api/discretion',data=app.encode(value),headers={'X-OP-Local':'1'})))
            owner({'action':'pause','note':'SYNTHETIC HTTP TEST'})
            self.assertTrue(json.load(urlopen(root+'/api/state'))['paper_paused'])
            self.assertIsNone(self.store.meta('pending'))
            owner({'action':'note','note':'SYNTHETIC bias journal'})
            owner({'action':'resume'})
            self.assertFalse(json.load(urlopen(root+'/api/state'))['paper_paused'])
            with self.assertRaises(HTTPError) as caught:owner({'action':'close'})
            self.assertEqual(caught.exception.code,422);caught.exception.close()
            def level(value):
                return json.load(urlopen(Request(root+'/api/levels',data=app.encode(value),headers={'X-OP-Local':'1'})))
            level({'action':'add','label':'SYNTHETIC resistance','price':20000.25})
            snapshot=json.load(urlopen(root+'/api/state'));self.assertEqual(snapshot['chart_levels'][0]['price'],20000.25)
            self.assertEqual(snapshot['operations']['candle_count'],1)
            for bad in (True, -1, 20000.1):
                with self.assertRaises(HTTPError) as caught:level({'action':'add','label':'test','price':bad})
                caught.exception.close()
            level({'action':'delete','id':snapshot['chart_levels'][0]['id']})
            self.assertEqual(json.load(urlopen(root+'/api/state'))['chart_levels'],[])
            with urlopen(root+'/api/events',timeout=3) as sse:self.assertTrue(sse.readline().startswith(b'data:'))
        finally:
            for s in (receiver,ui):s.shutdown();s.server_close()

if __name__=='__main__':unittest.main(verbosity=2)
