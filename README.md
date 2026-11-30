# ARENA 100

Independent 100-bot crypto spot-trading tournament research platform.

## Stage 1 — Tournament foundation
The repository contains tournament rules, round accounting, qualification,
bracket seeding, scoring, persistence, reporting, and audit-status representation.

## Stage 2 — 100 original strategies
The strategy catalog contains exactly 100 distinct bot specifications:
10 families × 10 independently parameterized variants.

Families:
1. Trend following
2. Momentum
3. Breakout
4. Mean reversion
5. Volume expansion
6. Volatility regime
7. Multi-timeframe alignment
8. Regime adaptive
9. Price action / VWAP structure
10. Hybrid composite

Each bot has its own entry and exit description, thresholds, risk budget,
maximum position allocation, ATR stop multiplier, reward/risk target, maximum
holding time, and trade-count cap. The Python evaluator accepts a normalized
market-feature snapshot and returns BUY/HOLD plus explicit reasons and risk
distances. Exit checks return named exit reasons.

These are original ARENA 100 strategies, not claims about private Rubicon bot
prompts or undisclosed competitor logic. They have not yet been backtested or
ranked. No win rate or profitability is asserted.

## Tournament rules
- 100 bot slots; official rounds R1g, R2a, R3a, R4a, R5a, R6a, R7b.
- Only R1g supplies seeding; 73 accepted qualifiers, seeds 1–64 enter knockout.
- Six knockout rounds reduce 64 entrants to one champion.
- Fresh $1,000 paper bankroll for every bot in every 60-minute round.
- Participation requires at least $100 cumulative buys AND 1,000 dollar-minutes.
- A non-qualifier forfeits; otherwise higher round P&L wins; ties go to better seed.
- From R5a onward, a standing winner must qualify and be profitable.
- Intended knockout market observations every 20 seconds.
- 0.5% buy fee and 0.5% sell fee, plus configurable network fees.
- Zero simulated slippage; observed prices may gap beyond stop/target levels.
- Eight random controls, one BUZZ-DIP rule control, and a cash reference remain
  outside the winner pool.

## Market universe and execution status
The intended market universe is all DexScreener-supported chains. Live discovery,
pair eligibility, market filters, timestamped observation ingestion, paper fills,
and round orchestration are not implemented yet. Strategy evaluation is not a
live-data connection or execution engine.

## Safety
Paper-only. No wallets, private keys, exchange credentials, or real orders.

## Tests
```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```
