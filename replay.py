"""Import owner-authorized JSONL candles to a NEW isolated replay ledger."""
import argparse
import json
from pathlib import Path
import app

def replay(source, destination, engine_version=None):
    destination=Path(destination).resolve()
    if destination.exists():
        raise ValueError('Replay destination must be new; existing app data is never reused')
    # Validate the complete input before making a store or processing paper decisions.
    bars=[]
    with open(source) as stream:
        for line in stream:
            if line.strip():
                raw=json.loads(line)
                bars.append(app.validate(raw, now=raw['time']+60))
    if not bars: raise ValueError('No candles')
    if any(b['time']<=a['time'] or a['symbol']!=b['symbol'] for a,b in zip(bars,bars[1:])):
        raise ValueError('Replay must be ordered, unique and single instrument')
    destination.mkdir(parents=True,mode=0o700)
    store=app.Store(destination/'op.sqlite3')
    try:
        with store.db:
            store.setmeta('dataset_kind','replay')
            if engine_version is not None:
                if engine_version not in ('OP-PAPER-1.0','OP-PERSONAL-1'):raise ValueError('Unknown engine version')
                store.setmeta('active_engine',engine_version)
            store.setmeta('source_file',Path(source).name)
        for b in bars: store.ingest(b,now=b['time']+60)
        return {'mode':'REPLAY ONLY','candles':len(bars),'five_minute':len(app.engine.aggregate(bars,5)),
                'fifteen_minute':len(app.engine.aggregate(bars,15))}
    finally: store.db.close()

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('jsonl'); parser.add_argument('--new-data-dir',required=True)
    parser.add_argument('--engine',choices=['OP-PAPER-1.0','OP-PERSONAL-1'],default='OP-PAPER-1.0')
    args=parser.parse_args()
    print(json.dumps(replay(args.jsonl,args.new_data_dir,args.engine)))
