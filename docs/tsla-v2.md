# TSLA V2 paper replay

> **December 25 correction.** The [updated replay](tsla-open.md) supersedes this report’s Tardis TSLA and NVDA fill estimates. It uses best-price changes between snapshots on both entry and exit. It also checks the CryptoHFTData signals against independent execution data on December 1 and reports eight additional Bybit-confirmed opening sessions. The original figures below are kept for comparison.

**Keep the timing checks. Profitability is still unproven.** On the same ten 2026 regular sessions, V2 submitted 198 fewer orders than V1 and gave up 0.02503 USDC. When we delayed Binance by 125 ms on those CryptoHFTData tapes, V2 avoided the loss by skipping every entry. The one new trading date produced a small loss.

All amounts below are net USDC after the spread, a modeled fee and a slippage reserve. A fill means a simulated entry followed by a completed exit. The system placed no real orders. These historical replays cannot measure future returns.

## What V2 actually does

1. **Every 50 ms**, calculate the [existing five-second forecast](tsla-execution-500ms.md) using only received quotes. Keep the 250 ms spacing of its historical features. Go long on a positive signal or short on a negative signal when the absolute forecast exceeds the displayed spread plus 2.8 basis points. Skip spreads above 5 basis points.
2. **Check the data feed.** The newest Binance TSLA quote must be at most 250 ms old by venue time. At least 11 of the 20 preceding quarter-second observations must also meet that test. The additional history check blocks entries on a consistently late feed even when one quote happens to arrive quickly.
3. **Check available size.** For a buy, require at least 100 USDC worth of displayed Hyperliquid asks at the best price and 100 dollars of Binance bids at the best price. Reverse the sides for a short. These are aggregate quotes. They reveal neither individual market makers nor whether those orders will still exist after the delay.
4. **Send one paper order.** Request 100 USDC with an immediate-or-cancel limit 2 basis points beyond the touch. Allow 500 ms to reach the venue. Use the top five recorded levels and [debit intervening trades](tsla-robustness.md#what-changed). After a miss or final exit, wait 500 ms for acknowledgment before re-entry.
5. **Exit on a reversal or at the deadline.** Five seconds after a fill, compare the Binance midpoint to the one visible at fill time. If it moved against the trade, send the exit then. Otherwise, send it at 30 seconds. Allow another 500 ms, a 10 basis point limit and one-second retries for up to ten seconds. Reserve the full 41 seconds before funding. Missing entry coverage, an unresolved position or a funding crossing disqualifies the period. A sent exit into unknown depth leaves the position unresolved.

[V1](https://github.com/DocMorphic/lane-z/tree/tsla-v1) uses steps 1, 4 and 5. We [fixed V2 in code](https://github.com/DocMorphic/lane-z/commit/a8dc6fe2cf7dbc3c13806aa8c3c5d93f1ae0378f) after the first week's development runs and before scoring the reserved windows. We had already used both weeks to study earlier versions. The V1 control is rerun on the same timeline as V2 and checked against the [previous ledgers](tsla-cadence.md).

## Regular trading hours

The decision window is 09:35–15:55 New York time with the first minute used to initialize the basis feature. The weekly rows refer to CryptoHFTData. Totals exclude all other windows and providers.

| Period | V1 attempts / fills | V1 net | V2 attempts / fills | V2 net |
| --- | ---: | ---: | ---: | ---: |
| [Nov 30 – Dec 4](../results/follow-up/tsla-v2-development.json) | 381 / 13 | +0.78148 | 314 / 13 | +0.78148 |
| [Dec 7–11](../results/follow-up/tsla-v2-recheck.json) | 760 / 18 | +0.85766 | 629 / 16 | +0.83264 |
| **Ten days** | **1,141 / 31** | **+1.63914** | **943 / 29** | **+1.61412** |

V2 won 18 of 29 trades. Six days were profitable, two lost money and two had no fills. Removing the best day left +0.82979. Gross P&L of 2.40816 paid 0.51046 in simulated fees and 0.28359 in slippage reserve. The model assumes 0.9 basis points of Growth Mode taker fees and 0.5 basis points of slippage per leg on actual turnover. The archive cannot verify a particular account's fee tier. At 1 basis point of slippage the same trades earned +1.33053. At 9 basis points of fees per leg they lost 2.97999. [Hyperliquid fee schedules](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees)

### What happens when execution gets worse

| Regular-session scenario | V1 net | V2 fills | V2 net | V2 without its best trade |
| --- | ---: | ---: | ---: | ---: |
| Standard paper replay | +1.63914 | 29 | +1.61412 | +1.12035 |
| First competing event gets priority | +0.51845 | 23 | +0.49342 | −0.00035 |
| Displayed size expires after 250 ms | +0.18566 | 3 | +0.18566 | −0.10464 |
| 750 ms order delay | +0.28611 | 4 | +0.04378 | −0.08508 |
| Extra 125 ms of Binance feed delay | −0.62299 | 0 | 0 | — |

The feed check kept V2 flat under delay. It provides no evidence of an edge while trading with a slow feed. At normal speed the five-second health check removed no additional eligible regular signals after the latest-quote and size filters.

At arrival, **26 of 29** regular fills relied on a Hyperliquid snapshot older than 250 ms. Median age was 424 ms. Only two still showed sufficient size within the original limit on the next snapshot. The next snapshot is an after-the-fact diagnostic and cannot establish the earlier fill.

- In the **priority** check, find the first public depth or trade timestamp at or after arrival. If it falls within 250 ms, debit all trades at that timestamp before the simulated order. No later displayed size is credited. The archive lacks actual block ordering. This tests one plausible disadvantage in the race to fill. [HyperCore ordering](https://hyperliquid.gitbook.io/hyperliquid-docs/hypercore/order-book) · [Recorded timestamps](https://www.cryptohftdata.com/docs/wire-format-hyperliquid-futures)
- The **expiry** check assumes all displayed size vanishes once the recorded snapshot is more than 250 ms old at arrival. Missing coverage remains unknown. Both checks apply to entries and exits, including retries, and rerun the entire order sequence.
- In the **slower** replay both order delays increase to 750 ms and retries are spaced 1.5 seconds apart. The feed delay changes Binance receipt times only.

For scale, 100 USDC compounded at 4% annually earns about 0.07525 USDC in seven days. The two regular V2 weeks cleared that amount under the standard replay and the priority check. The second week's expiry result was +0.00789 and the slower result was −0.10683. The 100 USDC is an order budget. The comparison gives no portfolio return and includes no annualized trading estimate.

## New windows and other markets

- **[December 24](../results/follow-up/tsla-v2-half-day.json)** was reserved until the code was fixed. The [early close](https://www.nyse.com/trade/hours-calendars) shortened the regular decision window to 12:55. V2 had ten regular attempts and one premarket attempt, all missed. Its single opening buy earned 0.01000 before costs and lost **0.01789** after costs. V1 lost 0.14378 on two opening trades. The V2 fill used a 464 ms old snapshot. Bybit confirmation kept this trade. The expiry check removed it.
- **[09:01–09:29 premarket](../results/follow-up/tsla-v2-premarket.json)** was a previously unused window on the original ten dates. Both rules earned +0.58748 across two trades. Priority reduced it to −0.03064 on one trade. Expiry left no trades. This window finishes before the opening warm-up.
- **09:30–09:35 opening minutes** on the ten reused dates gave V2 +2.36236 on eight trades and V1 +2.24151 on eleven. One December 7 short supplied +1.46256. A public sell swept its bid 16 ms after modeled arrival. Giving competing trades priority left +0.89980 for V2. At 750 ms V2 lost 0.19313. Delayed-feed V1 had an unknown December 1 arrival and cannot be scored for the full opening sample.

## Strategies screened in development

These comparisons use only the first five regular sessions. The event version runs when a received Binance best price changes. It recalculates the entire five-second feature history and prior minute of basis at the event's exact receipt time. Its exit timers use elapsed time independently of later event density. The hybrid schedules both triggers with one shared pending order or position.

| Decision rule | Fills | Net | Net with competing priority |
| --- | ---: | ---: | ---: |
| 50 ms with latest-quote age and size checks | 13 | +0.78148 | +0.26996 |
| V2 with the additional history check | 13 | +0.78148 | +0.26996 |
| V2 requiring stable or improved supporting quotes | 10 | +0.60926 | +0.09774 |
| Price events alone | 17 | +0.50846 | +0.04203 |
| Price events with latest-quote age and size checks | 15 | +0.59861 | +0.13218 |
| Same events with reversals checked every five seconds | 15 | +0.49878 | +0.03235 |
| Both triggers with latest-quote age and size checks | 17 | +0.50846 | +0.04203 |

The supporting-quote rule rejects a falling bid for a long or a rising ask for a short, as well as falling size at an unchanged supporting price. It compares distinct receipt times. It cannot separate order cancellations from executions. The adaptive exit compares every new five-second checkpoint against the midpoint at entry. Neither change improved the first-week comparison, so neither advanced to V2.

## Additional price feed and second stock

**Bybit confirmation** requires the received Bybit TSLAUSDT midpoint to have moved in the trade direction over the last second. A flat, missing or stale endpoint blocks entry. It leaves the forecast weights, trading venue and exits unchanged. We tested the rule on December 24 and on Tardis, then extended the same check to both reused weeks. The extra feed can veto an attempt and leave the strategy free for another one, so totals can increase or decrease. [Bybit timestamp and update semantics](https://www.cryptohftdata.com/docs/wire-format-bybit)

| Ten reused dates | V2 | V2 with Bybit | With Bybit and priority | With Bybit and expiry |
| --- | ---: | ---: | ---: | ---: |
| Regular | +1.61412 | +1.32625 on 28 | +0.49342 | −0.10464 |
| Open | +2.36236 | +2.59530 on 7 | +1.13274 | +1.92945 |

The opening comparison is exploratory. The best trade accounted for 1.46256 USDC and four of seven fills relied on depth older than 250 ms. Bybit confirmation also kept the losing December 24 trade. In a follow-up check at 750 ms per order, this opening variant lost 0.19313 on four fills. It also lost 0.13952 at the open on Tardis at 750 ms. Faster decisions and agreement between exchanges cannot establish that the quoted price is still available at arrival.

**[Tardis TSLA](../results/follow-up/tsla-v2-tardis.json)** covers September 1, October 1 and December 1. Regular V1 earned +0.26285 on 16 trades. V2 lost 0.09986 on nine. Adding Bybit reduced the regular loss to 0.03536 on eight. With 125 ms of extra Binance latency, V2 still traded on this provider and lost 0.08870 on five. In the opening window, V2 and the Bybit variant both earned +0.23137 on seven trades. October 1 alone lost 0.48158 at the open. December 1 overlaps the main archive. Provider results stay separate.

**[Tardis NVDA](../results/follow-up/tsla-v2-nvda.json)** uses the same three dates, NVDA's own frozen model and Binance NVDAUSDT. The receipt and depth loaders validate the instrument before mapping its data into the common replay. Both rules lost 0.17806 in regular hours. All five fills occurred on December 1. Two opening trades made +0.26787, dropping to +0.05487 on one trade with competing priority and zero trades with expiry. These results do not justify adding NVDA.

**[December 14–23 diagnostic](../results/follow-up/tsla-v2-diagnostic.json)** stays separate. These data were first examined in a run whose research cutoff preceded some of their date labels. They were already seen when V2 was developed. On these eight dates V2 lost 0.26570 in regular hours on 16 fills, versus V1's loss of 0.13574. At the open V2 earned +0.46645 on twelve fills. Excluding its best opening trade left −0.36963. None of these dates contributes to the ten-day totals or counts as a fresh test.

## Decision

Keep V1 as the reference and the feed checks as a paper safeguard. The Bybit-confirmed opening rule is worth a further independent check, but its results are concentrated in a handful of fills. The next useful evidence would be new full trading dates with order-level records that show cancellations and matching order around the simulated arrival. Neither strategy has demonstrated consistent forward profit.

## Reproduction

Use the [hourly archive layout](tsla-robustness.md#reproduction) and [Tardis tape layout](tsla-depth-500ms.md#reproduction). The daily SHA-256 maps give the exact paths under each root. The full CryptoHFTData comparison adds seven Bybit order-book files per date. The December 24 replay loads Bybit hours 14–17 UTC automatically. Keep Tardis Bybit quotes in `data/tsla-bybit` because Binance uses the same filename. NVDA files follow the TSLA layout with NVDA in the instrument names. Raw data stays local. Use new paths for output files.

```sh
python -m pip install -r requirements-research.txt
python -m lane_z.tsla_v2 --root data/tsla-fresh-cryptohft --bybit \
  --days 2026-11-30 2026-12-01 2026-12-02 2026-12-03 2026-12-04 \
  --output data/v2-development.json
python -m lane_z.tsla_v2 --root data/tsla-fresh-cryptohft --bybit \
  --days 2026-12-07 2026-12-08 2026-12-09 2026-12-10 2026-12-11 \
  --output data/v2-recheck.json
python -m lane_z.tsla_v2 --root data/tsla-fresh-cryptohft --windows premarket \
  --days 2026-11-30 2026-12-01 2026-12-02 2026-12-03 2026-12-04 \
         2026-12-07 2026-12-08 2026-12-09 2026-12-10 2026-12-11 \
  --output data/v2-premarket.json
python -m lane_z.tsla_v2 --root data/tsla-fresh-cryptohft --days 2026-12-24 \
  --windows regular open premarket --output data/v2-half-day.json
python -m lane_z.tsla_v2 --root data --source tardis \
  --days 2026-09-01 2026-10-01 2026-12-01 --output data/v2-tardis.json
python -m lane_z.tsla_v2 --root data --source nvda \
  --days 2026-09-01 2026-10-01 2026-12-01 --output data/v2-nvda.json
python -m lane_z.tsla_v2 --root data/tsla-fresh-cryptohft \
  --days 2026-12-14 2026-12-15 2026-12-16 2026-12-17 2026-12-18 \
         2026-12-21 2026-12-22 2026-12-23 --output data/v2-diagnostic.json
python -m unittest discover -s tests
```
