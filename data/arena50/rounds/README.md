# ARENA 50 round report storage

This folder is the persistent, official report store for knockout rounds R2a–R7b.

A completed round export must include all three files:

- `R2a.json` — report bundle with all 50 bot summaries and embedded ledger events
- `R2a-trades.json` — the exported trade tape
- `R2a-ledger.jsonl` — the complete hash-chained ledger

Replace `R2a` with the actual official round ID. The publishing workflow refuses a report unless its embedded ledger and matching JSONL ledger both verify and agree, the report contains exactly 50 unique bot IDs, and the IDs match the dashboard catalog.

Never add fabricated or hand-edited results. Only export reports from a fully settled `Arena50RoundSession`. Each round is an independent $100 paper account; cumulative tournament P&L is the sum of separate round P&Ls, not compounded equity.

The workflow commits the resulting dashboard snapshot and deploys the Pages site. Empty storage leaves the dashboard in NOT_STARTED state.
