# ARENA 100

Independent 100-bot crypto spot-trading tournament research platform.

## Current status — Stage 1 foundation

This repository currently contains the tournament rules, round accounting models,
qualification checks, bracket seeding, scoring, and unit tests. The Stage 1
foundation does not yet connect to DexScreener, run strategies, simulate market
fills, or provide a dashboard.

## Tournament rules

- 100 original strategy-bot slots.
- Seven official rounds: R1g, R2a, R3a, R4a, R5a, R6a, R7b.
- R1g is the only source of canonical seeding. Exactly 73 qualifiers are accepted;
  seeds 1–64 enter the knockout bracket.
- Six knockout rounds reduce 64 entrants to one champion.
- Each bot receives a fresh $1,000 paper bankroll for every 60-minute round.
  Round P&L is added without compounding.
- Participation requires at least $100 cumulative buys AND 1,000 dollar-minutes
  of exposure.
- A non-qualifying bot forfeits. Otherwise, higher round P&L wins; ties go to
  the better (lower-numbered) seed.
- From R5a onward, a winner must both qualify and finish profitable.
- Knockout observations are intended to refresh every 20 seconds.
- Buy and sell fees are each 0.5%; configurable network fees are additional.
- Simulated slippage is zero. Observed prices may gap beyond stop/target levels.
- Eight random controls, one BUZZ-DIP rule control, and a cash reference are
  outside the winner pool.

## Market universe and safety

The intended market source is DexScreener across all supported chains. Discovery,
pair eligibility, liquidity/age filters, price observation, and execution
simulation are future stages. This foundation does not claim that all chains
have been queried yet.

Paper-only: no wallets, private keys, exchange credentials, or real orders.

## Run tests

```bash
python -m unittest discover -s tests -v
```

## Roadmap

1. Tournament rules and accounting foundation.
2. Define 100 distinct original strategy specifications.
3. DexScreener discovery across supported chains with explicit market filters.
4. Deterministic paper execution using timestamped observations.
5. Tournament orchestration, ledger reconciliation, and audit reporting.
6. Web dashboard, charts, profiles, and rankings.

All reported performance must come from recorded observations and executed
paper-simulation events. Never fabricate qualifiers, seeds, trades, prices,
returns, or audit results.
