# Public implementation notes

This repository contains a local, paper-only MNQ strategy service. This source package does not include the owner's frozen strategy documents, private journals, or historical trade records.

The running service consumes observed completed one-minute candles, tracks feed gaps and readiness, and records modeled paper setups, fills, and exits in a separate SQLite journal. It has no broker order interface. Its current live readiness depends on fresh candles, an eligible session prefix, and sleeve-specific history thresholds.

Historical replay results referenced in prior project notes are not packaged here and were not independently reproduced during this source-release preparation. Treat validation as incomplete.
