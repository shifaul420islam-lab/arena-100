# New official R1g ranking run

R1g is the one-time, unseeded ranking stage that creates the seed order for the
ARENA 50 knockout bracket. It is not a knockout match and does not require an
older seed file.

## Run

Use GitHub Actions → **ARENA 50 official R1g ranking run** → Run workflow.
Select the `arena50-engine` branch and tick the explicit confirmation input.
The run requires the repository Actions secret `ONEINCH_API_KEY`.

The workflow first performs a live preflight. It will stop without starting the
60-minute clock if no bot passes the current executable-spread gate. It never
widens strategy spread limits or fabricates trades.

If preflight passes, all 50 canonical bots receive fresh $100 paper accounts.
The round runs for 60 minutes with 20-second live observations, 0.5% buy and
sell fees, zero modeled slippage, and the existing participation requirements.
No exchange orders are sent. A bot with no valid signal remains on HOLD and
may forfeit at settlement; trades are never forced.

## Ranking and audit

A completed R1g exports:
- `R1g.json`: all 50 settlement results and audit-ledger evidence.
- `R1g-trades.json` and `R1g-ledger.jsonl`: trade and event records.
- `r1g-seeds.json`: ranks derived from that actual settlement.

Ranking order: qualified bots first; then higher net round P&L; more completed
round trips; higher cumulative buys; higher dollar-minutes; canonical bot ID
ascending as the final deterministic tie-break. At least one bot must qualify or the run produces no official seed file. The seed importer revalidates
all 50 unique canonical IDs and ranks 1–50.

The workflow uploads its reports as a GitHub Actions artifact. An incomplete
or interrupted run does not create accepted seeds. Knockout startup remains
blocked until the completed report and seed artifact are reviewed and validated.

This workflow is paper-only and has no exchange order-placement code.
