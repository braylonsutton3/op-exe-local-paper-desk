# Implementation notes

## Services and data flow

The main Python service on port 8877 serves the local dashboard, validates requests to the separate candle receiver on port 8878, persists observed bars and status in SQLite, and proxies allowlisted J10 routes to the loopback-only service on port 8880. J10 reads the source ledger in read-only mode and stores its checkpoints and paper events in a separate journal.

The receiver creates a high-entropy URL token in the local data directory on first run. This source package contains no deployment token. Keep the dashboard and both SQLite stores local. The receiver is not a general-purpose public API.

## Candle and execution semantics

The receiver accepts op.candle.v1 completed one-minute MNQ bars and checks timestamps, symbol, OHLC consistency, finite values, tick alignment, freshness, ordering, and duplicate integrity. Gaps are recorded rather than filled.

The J10 service derives eligibility only from observed history available at decision time. It blocks on stale data, an invalid or incomplete session prefix, missing warmup, owner pause, and other explicit readiness conditions. A paper setup is modeled at a later observed candle open. That is not an exchange fill and does not model all real execution effects.

## Research boundaries

The source release does not include personal strategy documents, account-specific trade history, raw market datasets, or archived backtest outputs. Historical replay summaries from prior local UI versions are not independently reproducible from this repository. Treat validation as incomplete until licensed data, exact assumptions, and an untouched evaluation period are available.
