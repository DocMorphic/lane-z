# Can Hyperliquid catch up to another TSLA market?

**December 26, 2026. Reject this rule.** Across five historical weeks the 500 ms replay lost **0.9363 USDC** on 200 USDC of paper capital. It made money on one of 12 completed trades. All 12 came from two days. The three Binance weeks produced zero fills at 500 ms. The two Bybit weeks produced all of the loss.

[Protocol](tsla-v14-protocol.md) · [Results and assumptions](../results/follow-up/tsla-v14/summary.json) · [Every 500 ms paper order](../results/follow-up/tsla-v14/orders.json)

## The idea

If TSLA normally trades a little higher on another exchange, that difference alone tells us very little. We measured the usual relationship over five minutes, then looked for unusually large gaps that survived two consecutive checks. We traded only on Hyperliquid. Binance or Bybit supplied the comparison price. The trade could lose money even when the gap closed.

We [published the rule](https://github.com/DocMorphic/lane-z/commit/6511237) and [fixed the implementation and inputs](https://github.com/DocMorphic/lane-z/commit/6156f95) before measuring profits. December 7 quote frequencies informed the gap threshold. This was historical paper research. No orders went to an exchange and no background jobs were enabled.

## Five full weeks

Net USDC after fills, fees and slippage. Parentheses show completed trades. Each delay applies to both the entry and the exit before waiting for an observed block. The hurdle was 4% effective annual cash interest, or 0.1505 USDC per seven days on 200 USDC. The sum of the five weekly hurdles was +0.7525 USDC. We evaluated each week separately.

| Reference and week | 500 ms | 1 second | 2 seconds |
| --- | ---: | ---: | ---: |
| [Binance, Nov 30–Dec 4](../results/follow-up/tsla-v14/nov30.json) | 0 (0) | 0 (0) | 0 (0) |
| [Binance, Dec 7–11](../results/follow-up/tsla-v14/dec07.json) | 0 (0) | −0.1253 (1) | −0.1088 (2) |
| [Binance, Dec 14–18](../results/follow-up/tsla-v14/dec14.json) | 0 (0) | 0 (0) | 0 (0) |
| [Bybit, Apr 27–May 1](../results/follow-up/tsla-v14/apr27.json) | −0.9363 (12) | −0.8859 (12) | −0.7556 (12) |
| [Bybit, Jun 1–5](../results/follow-up/tsla-v14/jun01.json) | 0 (0) | 0 (0) | 0 (0) |
| **25 sessions** | **−0.9363 (12)** | **−1.0111 (13)** | **−0.8644 (14)** |

At 500 ms, 50 signals led to 45 orders. Four signals were too close to a funding or session boundary and one arrived while the strategy was busy. The trades lost 0.6009 USDC at the simulated execution prices, including spread and available depth. Fees cost 0.2156 and the extra slippage allowance cost 0.1198. Faster orders or lower fees alone have little support in these results.

## Why the trades failed

### Binance signals arrived too late

The three weeks produced 36 signals. Of the 33 orders sent at 500 ms, **32 were already outside the price limit at the moment of submission** on the venue tape. One still had available size at the limit and lost it by the matching block. We checked the book at submission only after running the strategy, using the original price limits and debiting intervening trades. It is an estimate from periodic snapshots. The strategy never saw that check.

At submission, the median Hyperliquid quote was 1,188 ms old versus 172 ms for Binance. This timing difference can create an apparent gap. At **11:03:46 New York time on December 1**, for example, the strategy saw TSLA offered at 422.00 on Hyperliquid and tried to buy 0.236 units. Its limit was 422.211 before rounding. The most recent exchange snapshot already showed 422.74 when the order was sent, then 422.79 at its matching block 553 ms later. The order expired unfilled.

The [offline order audit](../lane_z/tsla_v14_orders.py) reproduced all seven period ledgers, including unfilled orders in the counts, before reporting which limits were still reachable at submission. The send-time check simulates no transport and never enters the profit totals.

### Bybit often moved back

Nine of the 12 gaps narrowed by the time the strategy tried to exit. In seven of those nine, Bybit contributed more to the narrowing. In only two did Hyperliquid contribute more. A gap could shrink while both prices moved against the trade. For this explanation we compared locally available midpoints at the decision and 30 seconds after the fill, keeping the original price ratio fixed. Only the simulated execution prices determine profit.

On **April 28 at 09:55:18 New York time**, an adjusted price gap of 0.1052% suggested buying. The simulation bought 0.265 TSLA units at 376.46. The midpoint gap shrank from 10.78 to 3.35 basis points. Bybit had fallen 12.08 basis points and Hyperliquid had fallen 4.65. The exit sold at 376.24 for a **loss of 0.0862 USDC** after costs. Ten of the 12 trades occurred that day, with the other two on April 27.

The April week also had sparse opportunities. Only 5,713 of 114,000 seconds had both usable current quotes and enough recent valid history. That rose to 88,676 in the June week, when the only qualifying signal fell inside a trading restriction. The weekly comparisons cover different dates, so the results cannot rank the exchanges.

## Checks on execution and repeatability

All rows below sum the same five weeks independently. Every variant kept its own orders and positions. The entry and exit changes were diagnostic comparisons.

| Net USDC | 500 ms | 1 second | 2 seconds |
| --- | ---: | ---: | ---: |
| Wait for a new book at or after the first eligible block | −1.0495 | −0.9632 | −0.6904 |
| Wait one more block | −1.0867 | −1.0068 | −0.7500 |
| Delay the reference by another 500 ms | −0.0994 | −0.1645 | −0.0308 |
| Double slippage | −1.0561 | −1.1409 | −1.0041 |
| Multiply fees by ten | −2.8769 | −3.1135 | −3.1284 |
| Tighten entry from 5 to 2 basis points | −0.7967 | −0.7356 | −0.6212 |
| Exit after three minutes | −0.6458 | −0.3250 | −0.0990 |
| Exit after ten minutes | −1.4542 | −1.4269 | −1.2274 |
| Take the opposite side | −3.1603 | −3.0579 | −3.2230 |

A three-minute exit at two seconds earned 0.3958 USDC in the December 7 week on just two trades. It still lost money across the five weeks. With the extra 500 ms on the reference feed, only one trade filled at each speed. In all eight variations of the quote delay recording, the primary rule missed cash in every week at every speed. These variations replay the same market events. They provide no extra independent dates.

### Same dates and more frequent prices

* On September 1, October 1 and December 1, we fed both comparisons the same finer Hyperliquid prices. [Binance](../results/follow-up/tsla-v14/fine_binance.json) yielded one October trade worth −0.0034 USDC at 500 ms and −0.0013 at one second, with no fills at two seconds. [Bybit](../results/follow-up/tsla-v14/fine_bybit.json) yielded no signals. These controls are separate from the weekly totals. December 1 overlaps.
* Separately, we added [Tardis best quotes](https://docs.tardis.dev/historical-data-details/hyperliquid) to the weekly execution books on May 1, June 1 and December 1. Decisions, trade prints and block times stayed fixed. The December 1 order missed on both books at all three speeds. The other dates had no orders. **This comparison cannot verify any of the 12 April fills.**

## How to reproduce it

Run the offline report from the repository root with research dependencies installed. It checks ledger hashes and rebuilds period totals from the daily trades. Add `--json` for the breakdown of costs and gap changes. No market data or account access is needed for review.

```sh
python -m lane_z.tsla_v14_review
```

For a full replay use the [V11 setup for the December weeks, quote recordings and three finer dates](tsla-v11.md#reproduce) and the [V6 first-of-month quotes](tsla-v6.md#reproduce) for May 1 and June 1. New inputs are pinned in the [archive manifest](../results/follow-up/tsla-v14-inputs.json). The first command below can retrieve the remaining public market archives. The second can fetch evidence for missing block times. Omit download flags with a complete cache. Choose unused output paths.

```sh
python -m lane_z.tsla_v14_days --download
python -m lane_z.tsla_v14 --download --workers 5 --output-dir data/v14-replay
python -m lane_z.tsla_v14_review --folder data/v14-replay
python -m lane_z.tsla_v14_orders --folder data/v14-replay --workers 5 --output data/v14-orders.json
python -m unittest discover -s tests
node --test tests/*.test.mjs
```

The [signal](../lane_z/tsla_v14_signal.py) uses the median reference-to-Hyperliquid midpoint ratio from 304 to five seconds earlier. It needs at least 240 valid pairs. It compares the adjusted reference bid against the Hyperliquid ask for a buy and the adjusted ask against the bid for a short. Require at least 8 basis points twice with newer quotes on both markets. Each emitted signal consumes the opportunity even if the simulator cannot send it. Another signal requires a valid gap below 2.8 basis points and at least 30 seconds since emission.

The [Bybit reader](../lane_z/tsla_v14_bybit.py) rebuilt 13 daily books from snapshots and deltas, with 1,609,827 regular-session messages and no detected update ID gaps. The [Bybit timestamps](https://bybit-exchange.github.io/docs/v5/websocket/public/orderbook) show matching engine and publication times. We added the Binance delay proxy after publication and measured quote age from the engine timestamp. The [execution assumptions](tsla-v13.md#data-quality-and-execution) retain the 419 ms Hyperliquid and 156 ms Binance median receipt floors, slower archive receipts, 100 USDC target order size, fees of 0.9 basis points and slippage of 0.5 basis points on each leg. Historical account fees, true local latency and actual fills are unverified. These results establish no live or forward performance.
