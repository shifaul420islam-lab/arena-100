# ARENA 100

Independent 100-bot crypto spot-trading tournament research platform.

### Hybrid live-market data (selected)

The selected market universe is **Binance Spot + DexScreener discovery**.
Binance is the primary public live-data source for exchange-listed spot pairs:
public exchange metadata, best bid/ask, and completed OHLCV candles are
available without an API key. The adapter uses only the unauthenticated
`data-api.binance.vision` REST endpoints and never calls account, order,
withdrawal, or signed endpoints.

Run a read-only Binance smoke check:
```bash
PYTHONPATH=src python -m arena100.binance_market_data --symbol BTCUSDT --interval 15m
```

GitHub Actions also provides a manual check at **Actions → ARENA 100 -
Binance public market-data smoke test → Run workflow**:
https://github.com/shifaul420islam-lab/arena-100/actions/workflows/binance-market-smoke.yml
No API key or repository secret is required. The check prints the current
best bid/ask, calculated spread, and latest completed candle. REST
`bookTicker` has no exchange event timestamp, so the adapter records local
receive time; freshness means recent receipt, not a guarantee of exchange-side
event age. For lower-latency continuous updates, a later stage can use
Binance's public Spot WebSocket market streams.

DexScreener remains the cross-chain discovery layer. Its discovered tokens
and pools are kept separate from Binance-listed assets. A matching ticker
symbol is **not** proof that two tokens are the same asset. A DEX market must
have its own verified executable quote and supported candle feed before it
can enter paper execution. Unsupported DEX pairs remain discovery-only.
Neither provider is treated as an exhaustive listing of every global market.

The hybrid collector is available as `arena100.hybrid_market.HybridMarketUniverse`.
It returns Binance stable-quote Spot symbols and DexScreener discovery
observations separately. The paper engine and R1g are not started by this
collector or by the smoke-test workflow.

### Optional 1inch DEX quote adapter


A read-only 1inch Classic Swap v6.1 adapter requests two aggregated route
quotes for each USDC token pair: USDC-to-token for the ask, then the exact
acquired token amount back to USDC for the bid. It computes the spread from
those effective route prices. It does not sign or submit transactions.

**Important market-identity limit:** 1inch returns an aggregated route, not
a guarantee that a particular DexScreener pool supplied the quoted liquidity.
The adapter identifies a quote by chain + base-token address + quote-token
address. It must not be treated as a pool-specific quote or used to promote a
particular DEX pool into the executable universe. Pool-specific execution
needs a provider that binds the quote to that exact pool, or an independent
pool-level quote mechanism.

The adapter currently supports only the EVM chain IDs explicitly listed in
`src/arena100/oneinch_quotes.py` and USDC-quoted pairs. Other chains and quote
assets are excluded, not silently mapped. The free 1inch developer tier
requires an API key and is rate-limited; configure it as the GitHub Actions
secret `ONEINCH_API_KEY` before any live quote test. Never commit the key.
The free tier and chain coverage are provider limits, not a claim that
DexScreener's full all-chain universe is executable.

To enable the live quote smoke test:

1. Create a free 1inch developer account and application, then copy its API key.
2. In this GitHub repository open **Settings → Secrets and variables → Actions → New repository secret**.
3. Add the secret name `ONEINCH_API_KEY` and paste the key as its value. Never put the key in source code or chat.
4. Open **Actions → ARENA 100 - 1inch quote smoke test → Run workflow**.
5. Enter a supported chain, a token contract address and symbol, that chain's USDC contract address, and a market label.

The workflow requests two read-only aggregated route quotes and reports bid,
ask, and spread. It does not claim a specific DexScreener pool was used and
does not place a trade. A successful smoke test is a prerequisite only; the full R1g
market universe, candle freshness, and one-hour runner still need integration.

### Executable quote safety

Market snapshots now fail closed when spread is missing. The quote-validation
contract requires a provider to return a two-sided executable bid/ask quote
for the exact pool, token pair, and requested USD notional. Quotes must be
fresh; stale, future-dated, inverted, mismatched, or incorrectly sized quotes
are rejected. A pool fee, reserve balance, or last traded price is not a
substitute for an executable quote.

The 1inch adapter is implemented and unit-tested with mocked API responses.
A live, read-only smoke test succeeded on 2026-11-30 for Ethereum WETH/USDC
at $100 notional, validating two aggregated route quotes and their effective
spread. This confirms API connectivity and quote parsing only; it does not
verify liquidity from a particular DexScreener pool or authorize DEX paper
execution. R1g remains blocked until the full market/candle pipeline and
one-hour runner are connected and verified. No zero-spread assumption or
synthetic tournament result is permitted.

## Stage 1 — Tournament foundation
Tournament rules, round accounting, qualification, bracket seeding, scoring,
persistence, reporting, and audit-status representation.

## Stage 2 — 100 original strategies
Exactly 100 distinct bot specifications: 10 families × 10 independently
parameterized variants. Families are trend, momentum, breakout, mean reversion,
volume expansion, volatility regime, multi-timeframe, regime adaptive, price
action/VWAP, and hybrid composite.

Each bot has separate entry/exit descriptions, thresholds, risk budget, maximum
position allocation, ATR stop multiplier, reward/risk target, holding time, and
trade-count cap. These strategies are original ARENA logic, not copied private
competitor prompts. They have not been backtested or ranked; no win rate or
profitability is asserted.

## Stage 3 — DexScreener market discovery
The read-only collector uses the public DexScreener API:
- latest token profiles and latest boosted-token feeds as *discovery inputs only*;
- pair search using common quote-asset queries (USDC, USDT, WETH, SOL, BNB, ETH);
- bounded token-pairs expansion for up to 30 discovered profile/boost tokens per cycle;
- dynamic chain-ID collection (no hardcoded chain allowlist);
- stable-quote, valid-price, minimum-liquidity, minimum-24h-volume,
  minimum-1h-transactions, and minimum-pool-age filters;
- timestamped normalized pair observations and rejection counts in JSONL.

DexScreener documents 300 requests/minute for pair/search endpoints and 60/minute
for profile/boost endpoints. The client paces calls below those published limits.
API reference: https://docs.dexscreener.com/api/reference

**Coverage limitation:** DexScreener does not document a global all-chains/all-pairs
enumeration endpoint. This implementation discovers chains and pairs surfaced by
the public feeds and query seeds; it must not be represented as a guaranteed,
exhaustive snapshot of every supported chain or pool. Promotion feeds never
confer a trading advantage and are not signals.

**Data limitation:** DexScreener pair responses provide spot price, liquidity,
volume, transaction counts, and price-change summaries, not the OHLCV candle
history needed to calculate RSI, EMA, MACD, ATR, or VWAP. The collector does not
invent candles or populate the strategy engine with fabricated indicators.
Candle sourcing/indicator computation is a separate stage. Twenty-second
collection timestamps are local fetch times; the upstream API may return cached
data, so they do not prove that the underlying market data changed every 20s.

Run one snapshot:
```bash
PYTHONPATH=src python -m arena100.market_data --once
```

Run repeated discovery/observation cycles (minimum 20 seconds):
```bash
PYTHONPATH=src python -m arena100.market_data --interval 20
```

Output defaults to `data/market/observations.jsonl`. No API key is required.

## Stage 4 — Real OHLCV and indicator foundation
Added a public GeckoTerminal OHLCV client and indicator calculations for
completed 15m, 1h, and 4h candles. The provider validates candle structure,
sorts timestamps, excludes a forming candle, and explicitly rejects unknown
DexScreener-to-GeckoTerminal chain mappings instead of guessing. Indicators
include EMA 9/21/200, RSI 14, MACD histogram, ATR 14, ADX 14, relative volume,
VWAP gap, Bollinger %B, range position, breakout distance, and multi-timeframe
momentum.

GeckoTerminal's public API documentation describes an approximately 10
requests/minute limit and one-minute caching. This means a full multi-chain
100-bot tournament cannot honestly claim fresh OHLCV for every pool every 20
seconds. The candle client is a data foundation. The deterministic R1g paper execution
engine is now implemented in `src/arena100/round_engine.py`: it assigns each
bot a fresh $1,000 bankroll, sizes positions within each bot's risk/allocation
limits, records paper fills, charges both 0.5% trading fees and configured
network fees, accrues dollar-minute exposure, and applies the official
qualification floor. It consumes only supplied timestamped completed-candle
snapshots and never fetches or fabricates prices itself.

**Live-start blocker:** the 1inch adapter currently covers only its explicitly
supported EVM chains and USDC-quoted pools; unsupported chains and quote assets
must be excluded. A GitHub Actions smoke test is available but has not yet been
run with a real API key. The full pipeline must still connect eligible
DexScreener pairs, verified quotes, completed multi-timeframe candles, and the
one-hour runner before R1g can start. The paper engine's unit tests use
synthetic fixtures strictly for accounting tests; those fixtures are not
market data and do not constitute tournament results.
API documentation: https://api.geckoterminal.com/docs/index.html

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

## Safety and status
Paper-only architecture. No wallets, private keys, exchange credentials, or real
orders. Stage 3 is discovery/observation only: it does not place paper fills,
create candles, run rounds, or calculate tournament results.

## Tests
```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```
