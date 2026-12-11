# op.EXE — local MNQ paper desk

A local-first market-observation and paper-research prototype for MNQ. The project combines a browser dashboard, a Python candle receiver, a causal J10 paper service, and SQLite journals. It is designed to make data freshness, missing bars, strategy readiness, and modeled trade events visible.

**Current status:** the app and services run locally, but the observed feed is stale and external delivery is not currently verified. This is a research prototype, not a live trading system.

## What is implemented

- A responsive browser desk for observed MNQ candles, chart context, readiness checks, recent events, and a paper-trade journal.
- A local Python HTTP receiver that validates completed one-minute candle payloads, rejects stale, out-of-order, conflicting, malformed, or off-tick data, and records observed feed gaps.
- A TradingView Pine bridge source and an inbound webhook contract. Prior project records document a short candle-receipt check; at the time of packaging, the local feed was stale and the temporary external route was not confirmed active. The TradingView alert, current entitlement, and current external delivery have not been verified.
- A separate J10 service that reads the observed-candle database, applies causal eligibility and readiness gates, and writes its own paper journal.
- Modeled paper trade management, local SQLite persistence, health reporting, and a JSONL replay utility for separately labeled, owner-authorized data.
- A prototype with no paid API integration in the application. The dashboard and receiver use Python's standard library; the J10 research service also uses NumPy and pandas. The interface uses browser-native HTML, CSS, and JavaScript. Market data, a stable public endpoint, internet access, or provider permissions may still carry costs.

## Current readiness snapshot

Inspection of the local deployment on December 11, 2026 showed:

- The most recent stored MNQ candle was from October 30, 2026; the feed was stale by roughly 42 days.
- The paper journal contained no observed paper trades.
- J10 had 2 of 14 required prior RTH sessions and 0 of 20 required opening-volume windows.
- The external webhook route was marked temporary and pending account setup.

Therefore, fresh live delivery and sufficient history are outstanding prerequisites. Historical data alone is not the only open item: the current endpoint/feed path must also be re-established and verified. These figures describe the inspected local deployment, not a guarantee about a later run.

## Paper-only execution

No broker integration or order endpoint is included. Setups use completed candles; the paper service only models an entry at the next eligible observed candle open after that candle has closed and arrived. Modeled prices are not real executions and are not guaranteed achievable. A missing candle can block entries or leave a position unresolved; the system does not invent bars or silently repair a gap.

The strategy code is experimental. Warmup gates, observed-prefix rules, replay assumptions, costs, session handling, and data provenance all affect results. No included evidence establishes profitability, and prior historical result summaries are not bundled or independently reproduced in this repository.

## Architecture

The main dashboard runs on port 8877, the candle receiver on 8878, and the separate J10 paper service on 8880. The dashboard proxies a limited set of local J10 routes. J10 reads the observed-candle database in read-only mode and writes to a separate journal.

The dashboard and receiver bind to loopback by default. A remote webhook provider cannot send directly to localhost; a separately configured HTTPS relay or an authorized reachable endpoint is needed. This repository does not include a tunnel credential, webhook token, account setup, or provider configuration.

## Run locally

Requirements: Python 3.11 or newer. The main dashboard uses Python's standard library; the J10 research engine also requires NumPy and pandas, listed in requirements.txt. The interface uses browser-native HTML, CSS, and JavaScript.

1. Clone the repository and open a terminal in its root.
2. Install the J10 research dependencies:

       python3 -m pip install -r requirements.txt

3. Start the dashboard and candle receiver:

       python3 app.py --port 8877 --receiver-port 8878

4. In a second terminal, start J10 with separate local journals:

       python3 j10_desk/service.py --source /absolute/path/to/repository/data/op.sqlite3 --journal /absolute/path/to/repository/data/j10-paper.sqlite3 --port 8880

   Replace the example path with the cloned repository's absolute path.

5. Open http://127.0.0.1:8877.

On first start, the receiver creates a random secret under data/webhook-token. Keep it private. Do not commit the data directory or expose the dashboard or paper journals to the internet. Fresh clones start with empty, separate local journals; the inspected Mac's data has not been included.

### Candle bridge

tradingview-feed.pine documents the bridge payload. The receiver accepts only the op.candle.v1 schema, closed one-minute MNQ candles, and valid tick-aligned OHLCV. The bridge source does not contain a secret endpoint. A reachable HTTPS relay and provider account/data permissions must be configured separately. Confirm current provider terms and market-data entitlements before use in automated analysis. This repository does not assert a currently active TradingView alert or live feed.

## Data and privacy

This release excludes local databases, webhook tokens, logs, backups, screenshots, personal workspace contents, owner-specific frozen strategy documents, and account configuration. .gitignore blocks the common runtime files. No API keys or personal trade ledger are required to run the local UI and paper services.

Optional email notification variables are read only if an operator configures them in the process environment; no SMTP credentials or email configuration are included.

## Limitations and next work

- Restore an appropriately authorized, fresh candle source and verify consecutive receipts against the provider's chart and alert log.
- Establish stable external routing and test delivery after restart; the current local deployment uses a temporary route.
- Supply licensed historical MNQ data and a documented, reproducible replay dataset. The local JSONL replay utility supports separate replay ledgers but does not source data.
- Meet J10's session and opening-volume warmup requirements using complete observed history.
- Validate the causal live rules on clean, out-of-sample data with documented roll, session, cost, and gap assumptions.
- Review the lightweight loopback server before any internet-facing deployment. It is not a hardened multi-user service.
- Confirm a cloned fresh install end-to-end before treating it as a deployable release.

## Repository map

- app.py, engine.py, personal.py, intelligence.py, operations.py, review.py — local dashboard backend, paper logic, feed validation, and context.
- j10_desk/ — isolated J10 paper engine, service, and interface. Private rulebook and owner notes are excluded.
- static/ — browser interface assets.
- tradingview-feed.pine — candle-bridge source.
- replay.py, recover.py, export_ledger.py — isolated local data utilities.
- test_*.py — existing test suite sources.

## Safety and use

For research and software demonstration only. No financial advice, broker execution, or assurance of positive results. Review every feed, data license, modeled assumption, and strategy rule before use. Use paper mode only.
