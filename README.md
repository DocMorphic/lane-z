# Lane Z

Paper research for Hyperliquid equity perpetuals, crypto derivatives, and longer-horizon allocations.

**Result as of November 23, 2026.** A paper allocation to limUSD, an externally managed Hyperliquid yield portfolio, beat compounded 4% cash in three consecutive 63-day periods after modeled fees and redemptions. The stressed excess was 0.42, 2.69 and 4.06 USDC on 2,000 USDC each. Historical on-chain quotes and reserves support those paper results. Lane Z’s own trading rules fell short of the repeated cash hurdle. [limUSD replay and audit](docs/liminal-allocation.md)

A separate, prospective limUSD paper run began on November 23. The fixed rolling test measures full-size redemption and after-cost excess over 4% cash for three consecutive 63-day periods. [Forward protocol and runner](docs/liminal-forward.md)

A paired paper cohort opened on November 24 to compare seven-day standard redemption with instant redemption on the same entry. In the three historical windows, the queue model improved stressed paper P&L by 2.70 to 3.65 USDC on 2,000 USDC if settled by the deadline. Verified third-party payouts established comparable throughput in each window. [Historical queue audit](docs/liminal-queued.md) · [Paired forward test](docs/liminal-queue-forward.md)

The wider queue study found full-size peer payouts at all 150 seven-day deadlines and 144 five-day deadlines. One of three non-overlapping windows missed cash for the seven-day rule. The two indexed native-USDC pools together held only 768.32 USDC at the November 24 checkpoint, so secondary-market swaps could fill only part of this size. [Queue timing sensitivity](docs/liminal-buffer-diagnostic.md) · [Secondary-market exit audit](docs/liminal-secondary-exits.md)

## Longer-horizon paper tests

The simplest funding-carry rule held equal spot and short perpetual quantities. It used observed hourly funding rates, four-hour price proxies, full short collateral, and simulated trading costs. The higher-cost scenario with a 25% haircut to positive funding earned 9.03, 2.85, and 14.44 USDC in the three windows, each on 2,000 USDC of starting capital. A forced-exit stress lost money. There were no live orders. [Funding results, risks, and reproduction](docs/spot-carry.md)

Separate tests retired [equity-perp relative strength](docs/relative-strength.md), [NSE ETF timing](docs/nse-trend.md), and [dated BTC futures carry](docs/dated-futures-carry.md) after their holdout or execution-stress results. A [BTC/ETH spot breakout](docs/crypto-breakout.md) reduced drawdown relative to buy-and-hold. Its separate 2026 run lost money.

Additional tests retired [native trend](docs/native-trend.md), [selective carry and HYPE staking](docs/selective-carry.md), [daily relative basis](docs/perp-basis.md), and a funding-gated [equity index and gold portfolio](docs/hip3-allocation.md). They include explicit held-out cash hurdles, full capital accounting and separate stress results.

The [HLP vault](docs/hlp-vault.md) beat cash in its first five periods and missed in two later quarters. Nasdaq [QQQ timing](docs/nasdaq-trend.md) cleared cash in four separate stressed vintages. Passive QQQ earned more in three of those vintages. The [overnight equity-index trade](docs/hip3-overnight.md), [cross-venue crypto carry](docs/cross-venue-carry.md), [JitoSOL hedge](docs/jito-hedge.md), and [cross-asset trend basket](docs/managed-futures.md) fell short. All tests were paper-only.

The Boros funding lock and funding forecast missed the cash hurdle. HyperLend and Felix USDC missed in the latest stressed window. The xHYPE and xLEND allocations passed cash in all three historical windows and trailed limUSD in at least one. The Pendle PT-limUSD screen had one expiry and no completed maturity at review. [Funding lock](docs/boros-lock.md) · [Funding forecast](docs/boros-floating.md) · [HyperLend](docs/hyperlend-usdc.md) · [Felix](docs/felix-usdc.md) · [xTokens](docs/hyperliquid-xtokens.md) · [Pendle PT](docs/pendle-pt.md)

## The millisecond strategy

**TSLA V24 paper result.** At 500 ms the exit model flagged 20 risky positions. It never predicted that closing early would save money at the same time. V24 matched V23's loss of 0.057 USDC over 14 complete dates. Closing on the warning alone cut the worst loss but reduced wins from 12 to 7 and lost 0.156 USDC. [Two trades, exit timing and net results](docs/tsla-v24.md)

**TSLA V23 paper result.** The 30, 60 and 120 second forecasts improved estimates of displayed size but overestimated profitable fills. On 14 complete dates at 500 ms the strategy earned 0.021 USDC before costs and lost 0.057 after fees and slippage. The same rule without the long forecasts lost 0.011. [Liquidity forecasts, entry odds and after-cost results](docs/tsla-v23.md)

**TSLA V22 paper result.** At 500 ms, the market had already moved past our limit on 233 of 283 early orders that reached the book. Only four filled before a favorable quote move within five seconds. V22 lost 0.711 USDC after costs on 11 full dates, compared with 0.612 for V20 and 1.125 for waiting five seconds. [Quote forecasts, fill timing and matched results](docs/tsla-v22.md)

**TSLA V21 paper result.** At 500 ms, the model estimated a 44% average chance of a forced exit on V20 opening orders. The observed rate was 58%. On 11 shared complete dates the loss fell from 0.612 to 0.0047 USDC, largely because the filter rarely traded. Across all 19 complete V21 dates it opened seven positions and lost 0.0236 USDC after costs. [Forecast accuracy, one trade and matched results](docs/tsla-v21.md)

**TSLA V20 paper result.** Retraining on missing quotes and protecting open positions cut the loss from 2.605 to 0.503 USDC on the nine dates shared with V19 at 500 ms. Across all 11 complete dates, V20 lost 0.612 USDC. Positions closed with resting orders earned 0.109, while forced closes lost 0.720. Nine dates had incomplete books. [Re-entry rules, matched periods and exit audit](docs/tsla-v20.md)

**TSLA V19 paper result.** Temporarily withdrawing quotes when both price choices looked unprofitable lost 4.227 USDC across 12 complete dates at 500 ms. Three days made money. Four more dates had incomplete books. On the original three dates, withdrawals cut turnover by 59% and left both prices resting only 7.48% of the time. [Quote withdrawals, late fills and net results](docs/tsla-v19.md)

**TSLA V18 paper result.** Estimating what each quote adds after costs cut the three-date loss to 0.887 USDC at 500 ms. A simpler rule that kept both quotes farther away earned 0.325 USDC on those dates, then lost on every one of ten complete later dates. [Paired order values, coverage and execution checks](docs/tsla-v18.md)

**TSLA V17 paper result.** On the three V16 comparison dates the warned side experienced an adverse move 2.2 times as often as the opposite side. Moving that quote farther away lost 2.37 USDC at 500 ms, compared with 2.26 USDC lost without warnings. All nine complete dates lost money. Four more had incomplete execution evidence. [Forecast, trading costs and inventory follow-up](docs/tsla-v17.md)

**TSLA V16 paper result.** Keeping bids and offers open through the session achieved 88.27% two-sided coverage on three dates at 500 ms. It lost 2.26 USDC after costs. Closing leftover positions accounted for 79% of that loss. Two more dates checked with a second archive also lost money. April and July remained incomplete. [Quote coverage, trade example and costs](docs/tsla-v16.md)

**TSLA V15 paper result.** A schedule fixed before the open found wide spreads about four times as often as the rest of the session. Only 32 of 562 attempts with fills ended balanced at 500 ms. Closing leftover positions helped turn 1.46 USDC of gross spread into a 29.75 USDC net loss over three days. Quoting throughout the session lost 49.88 USDC. [Forecast, two-sided orders and inventory costs](docs/tsla-v15.md)

**TSLA V14 paper result.** The cross-market gap rule lost 0.94 USDC over five weeks at 500 ms. None of the 33 orders based on Binance prices filled. In the two Bybit weeks, 12 trades filled and only one earned money. Nine gaps narrowed, seven mainly because Bybit moved back. Run `python -m lane_z.tsla_v14_review` to check the results offline. [Order audit, costs and trade examples](docs/tsla-v14.md)

**TSLA V13 paper result.** A ten-minute pullback trade kept 45 of 46 fills when order travel increased from 500 ms to two seconds. Across both reserved weeks the strategy lost 2.07 USDC at 500 ms and 2.54 USDC at two seconds. Even before fees and extra slippage, the trades lost money at 500 ms. Run `python -m lane_z.tsla_v13_review` for the offline comparison. [Slower execution, matched trades and all six periods](docs/tsla-v13.md)

**TSLA V12 paper result.** On December 1, adding more frequent prices erased all four of the original 250 ms fills. We could check one of the 15 full weekdays directly. In a separate three-date replay, more frequent execution quotes cut the 250 ms profit from 1.14 to 0.24 USDC. Varying quote delays turned that into a median loss of 0.02 USDC. At 500 ms the result fell short of cash. [Matched orders, order-level evidence and additional hours](docs/tsla-v12.md)

**TSLA V11 paper result.** The three-minute reversal lost 5.04 USDC on 89 trades at 500 ms across two previously unused May weeks. On 15 previously studied sessions, the original short V1 exit earned 5.15 USDC at 250 ms and lost 0.54 at 500 ms. Of 160 faster fills, 144 found no size within the same price limit at the slower arrival. The archive cannot verify that the faster fills were executable. [Weekly results, trade examples and fill checks](docs/tsla-v11.md)

**TSLA V10 paper result.** Posting orders one cent inside the spread lost 1.45 USDC at 250 ms and 1.52 USDC at 500 ms over three regular sessions. Filled orders tended to move against us. On five previously unused June dates, the Hyperliquid-only variant lost money every day at both speeds. The June archive lacked matching Binance quotes. [Passive orders, five new historical sessions and block timing checks](docs/tsla-v10.md)

**TSLA V9 paper result.** The Binance trade-burst rule had no fills at 250 or 500 ms. Its only qualifying TSLA order saw a bid that had already vanished. On the better-calibrated November 25 timing recording at 250 ms, the original V1 strategy went from +0.2443 USDC with fixed median quote delays to a median −0.0285 USDC with varying delays. Waiting for fresh quotes after an outage let every tested run finish. No strategy passed the profitability checks. [Order example, timing results and outage recovery](docs/tsla-v9.md)

**TSLA V8 paper result.** With the quote delays recorded on November 25 and roughly 120 ms of assumed order travel, V1 earned a median +0.3343 USDC on 19 trades across three previously studied dates. Only 15 of 32 timing runs made money on all three. One extra block reduced median net to +0.0183 USDC. Slower snapshots overstated fills, and a second recording exposed unresolved exits during quote outages. We have no fresh full-session confirmation. [Timing tests, competing cancellations and fill checks](docs/tsla-v8.md)

**TSLA V7 timing result.** V1 earned +2.9492 USDC on 85 completed paper trades at 100 ms per order across three previously studied dates, versus +0.2087 on two trades at the 500 ms benchmark. With variable transport, one extra block and 125 ms of extra Binance delay, only one of 32 timing runs stayed positive on every date. Actual order latency and profitability on fresh sessions remain unverified. [Five speeds, fill analysis and timing checks](docs/tsla-v7.md)

**TSLA V6 paper result.** The new model predicts the chance of a fill and what remains after execution costs. It declined every entry across three later sessions, including both V1 winners. Even the best-ranked tenth of the broader opportunities lost an average 0.01441 USDC per completed trade. V1 remains the reference for fast trading. Its two profitable fills do not establish repeatability. [V1 in plain language, an example TSLA short and the V6 model](docs/tsla-v6.md)

**TSLA V5 timing check.** After a 500 ms order delay and a wait for the next observed Hyperliquid block, just 2 of 186 attempts filled across three sessions. V1 earned +0.20868 USDC on 100 USDC requests. Both slower timing scenarios lost money. Widening the price limit produced 121 trades and lost 2.99856 USDC. Neither following nor fading recent trades showed a repeatable advantage across five equity perpetuals. [V5 fill audit, costs and five-market comparison](docs/tsla-v5.md)

**Earlier TSLA regular hours.** V1 remains the research baseline. A new filter estimating fill probability and net profit made +0.60 USDC in the five-session recheck, behind V1's +0.86. Passive orders made +0.25 on two fills. All three lost money over the next eight archived sessions. A separate order-level audit found that 184 of 4,314 apparent full fills lacked the required displayed size. [V4 rules, order-book check and later-week replay](docs/tsla-v4.md)

**December 25 TSLA update.** Faster best quotes removed the Bybit-confirmed V2 opening winner on the one date shared by both archives. V2 lost 0.6690 USDC across eight additional openings. The new five-second breakout made 0.0856 in development and lost 0.4714 the next week. Before the V5 timing check, V1 earned 0.3130 across three dates on the finer feed with only 0.0017 left under extra Binance delay. All results are historical paper replays. [Same-signal fill comparison, corrected TSLA and NVDA results, and V3](docs/tsla-open.md)

**TSLA V2 paper update.** Filtering late prices and thin quotes cut regular-session attempts from 1,141 to 943 over the same ten dates. Net P&L slipped from +1.63914 to +1.61412 USDC. Giving competing trades priority reduced V2 to +0.49342. With 125 ms of extra Binance delay on that archive V2 avoided trading entirely. The reserved December 24 half-day produced one opening loss of 0.01789 USDC and no regular fills. [V2 rules, stress tests, Bybit confirmation and NVDA transfer](docs/tsla-v2.md)

**V1 baseline.** Checking the same signal every 50 ms with 500 ms per order raised net simulated P&L from 0.22860 USDC on 14 trades to 1.63914 USDC on 31 trades over ten regular sessions. An extra 125 ms of Binance feed delay turned the result into a 0.62299 USDC loss. [Timing comparison and fill uncertainty](docs/tsla-cadence.md) · [Earlier exit and fill correction](docs/tsla-robustness.md)

In the original study below, a ridge model runs every 250 ms and estimates the move in the Hyperliquid midpoint after the simulated entry arrives. It combines the target's own book pressure, XYZ100 and peer moves, and, in the strongest version, the Binance perp's returns and short-term basis for the same stock. Its paper orders cross the book only when the forecast clears the observed spread, the fee reserve, and a slippage buffer. The Binance arm's reference policy uses a 5,000 ms hold and 250 ms execution delay per leg. It takes one position at a time per symbol.

| Held-out experiment | Simulated round trips | Net P&L | Net bps on filled entry notional |
| --- | ---: | ---: | ---: |
| Regular session, Hyperliquid signals only | 0 | $0.00 | — |
| Weekend/holiday model, Hyperliquid signals only | 0 | $0.00 | — |
| Binance features, 250 ms order delay | 56 | +$0.64 | +1.84 |
| Binance features, 500 ms order delay | 8 | +$0.10 | +2.21 |
| Binance features, 900 ms order delay | 4 | −$0.13 | −4.23 |
| Binance features, 125 ms added Binance feed delay | 34 | −$0.05 | −0.27 |
| Binance features, 250 ms added Binance feed delay | 10 | −$0.14 | −2.76 |

The positive case uses two held-out regular sessions, roughly $100 requested per order, sampled best quotes, and 0.9 bps taker fees per side. It filled 56 of 140 attempted entries, with 32 partial fills. The weekend model has one held-out session. [Full results](docs/results.md) · [Study protocol](docs/protocol.md) · [Research and sources](docs/research.md)

On November 24, the frozen five-second equity model and a new 30-second cross-venue rule produced 18 premarket attempts and zero fills at 500 ms. A separate ten-second native crypto rule lost in both fresh samples. A 30-second native flow reversal stayed flat in its first two best-quote samples. The three-minute HIP-3 volume breakout lost after stress in all three historical holdouts. [Fresh equity replay](docs/hip3-fresh-fast-2026-11-24.md) · [Native continuation](docs/native-flow-transition.md) · [Native reversal](docs/native-fast.md) · [Volume breakout](docs/hip3-volume-breakout.md)

The November 24 regular-session equity replay earned +0.2200 USDC for the five-second model and +0.0356 USDC for the 30-second rule at 500 ms in one recovered opening segment. Both lost at 900 ms. A later tape and a separate clock-checked November 25 tape both produced zero fills at every delay. [Regular-session evidence](docs/hip3-fresh-fast-2026-11-24.md#regular-session-clock-recovery) · [November 25 audit](results/follow-up/hip3-regular-2026-11-25.json)

## Follow-up venue tests

The frozen Binance model made no trades in the first live Saturday window. A separate reversal rule lost money in paper tests on Hyperliquid, Binance, and Lighter, and a five-second cash queue strategy lost money on the public NYSE Arca sample. [Venue comparison and commands](docs/venue-comparison.md)

India’s NSE cash screen earned ₹7,766 in its September–November price-proxy holdout and lost ₹12,793 in a separate January–May check. [NSE India results and data](docs/nse-india.md)

The market-maker response test added aggressive trades, changes in displayed depth, and Binance repricing to the Lighter model. No forecast met the executable cost gate in validation or on the holdout. [Market maker research and results](docs/market-makers.md)

The two-venue hedge made two attempts. On both, only one leg filled and had to be closed. A current Polymarket snapshot found no complete binary outcome set below its payout before fees. [Hedged paper trades](docs/hedges.md)

## Reproduce the study

Use Python 3.11 or newer. The downloader fetches about 250 MB of compressed first-of-month public samples across all three arms. It keeps quote files in the ignored `data/` directory. The reports record each file's SHA-256.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests

for regime in regular internal binance; do
  python -m lane_z.study fetch --regime "$regime"
  python -m lane_z.study run --regime "$regime"
done
```

## Replay a fresh paper session

The TSLA execution model predicts whether a capped paper order fills at 500 ms and what it earns after costs if it closes. It improved fill forecasts on saved tapes and took no trades on validation or later samples. [Rules, results, and replay commands](docs/tsla-execution-500ms.md)

The public recorder uses Node.js 22.4+ and records both exchanges from a common local clock. Start a session capture around 09:30 New York time and keep it running through 15:57. Use a new output directory per capture. The command takes the output directory and the capture duration in seconds.

```sh
node scripts/capture.mjs data/forward-quotes 24000
python -m lane_z.forward YYYY-MM-DD --data data/forward-quotes \
  --report results/binance.json --output data/forward-result.json
```

Replace `YYYY-MM-DD` with the captured New York session date. Use fresh U.S. regular-session dates for the Binance model. The replay loads the published weights without refitting and labels the result as an unqualified reference diagnostic. Use `--delay-ms` to change the simulated order delay. The recorder and replay use public data and paper positions.
