# Verification status at source release

Inspected against the local deployment on December 11, 2026.

| Check | Observed status |
| --- | --- |
| Dashboard at 127.0.0.1:8877 | Responding |
| J10 service behind the dashboard | Responding |
| Candle freshness | Stale; newest stored candle was October 30, 2026 |
| Current TradingView alert and delivery | Not verified |
| Webhook route | Temporary; account setup and durable routing pending |
| J10 prior-session warmup | 2 observed sessions; 14 required |
| J10 opening-volume warmup | 0 complete windows; 20 required |
| J10 paper journal | No recorded paper trades |
| Broker order integration | None |

This is a point-in-time inspection. The local data store and the user's currently running processes are not included in this repository. No unit tests were run while preparing this source package.
