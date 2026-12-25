# Did Binance trade bursts give us an earlier TSLA entry?

**December 25, 2026. Reject the V9 entry signal. Keep the original V1 exit timing and retain the new outage recovery for paper research.** Under the November 25 median receipt delays, V9 submitted one TSLA order at 250 ms and missed. It submitted none at 500 ms. The signal also produced zero fills when we replayed the varying quote delays. We have no evidence of repeatable profit or a return above 4% annual cash.

## The one qualifying TSLA order

On December 1 at 14:50:19.100 UTC, the model saw heavy selling on Binance. It forecast a favorable move of 4.08 basis points over five seconds and 3.71 over 30 seconds if a short filled. The simulated round-trip cost allowance was 2.8 basis points. One basis point is 0.01%.

| What the simulator could see | TSLA bid |
| --- | ---: |
| Last local update, already 480 ms old | 418.87 |
| Minimum acceptable sale price before rounding | 418.786226 |
| Bid at the exchange when we sent the order | 418.10 |
| Bid when the simulated order could match 269 ms later | 417.80 |

The bid was already too low when we decided to sell. We learned that from the venue tape after the simulation. Only the local update was available for the decision. Speeding up this order alone could not have recovered the old price.

## Why the apparent advantage disappeared

In a [follow-up analysis](../results/follow-up/tsla-v9-audit.json) we tried all 7,563 eligible burst events individually, before filtering for early signals or forecasts. For each one we compared the **price on screen** with the opposite side of the book when an exit could have arrived after 30 seconds. We then repeated that calculation starting at the actual simulated entry price for filled orders. The trials overlap, so the numbers describe average price moves, in basis points, before fees. They cannot be added as profit.

| Order travel | Filled | Missed | From screen on misses | From screen on fills | From simulated fill |
| --- | ---: | ---: | ---: | ---: | ---: |
| 250 ms | 6,036 | 1,527 | +2.88 | +0.27 | **−0.32** |
| 500 ms | 5,808 | 1,755 | +3.08 | +0.11 | **−0.49** |

The best-looking moves concentrated in orders we could no longer fill. At 250 ms, 1,519 of the 1,527 misses were outside the entry price limit and eight had no size left. The five-second averages from simulated fills were also negative, at −0.38 and −0.56 bp respectively. No fee discount can turn a negative gross average into a positive one on the same fills.

## What we built

[Research on equity order flow](https://arxiv.org/abs/1108.1632) motivated testing whether repeated buys or sells might continue. [Albers and coauthors](https://arxiv.org/abs/2108.09750) studied short-term price discovery across Bitcoin venues and showed why trading costs matter when interpreting forecasts. Neither paper validates this TSLA strategy.

We [published the plan](https://github.com/DocMorphic/lane-z/commit/512f797a4c5151605885046f52b97e527940a57e) before training and [froze the implementation and weights](https://github.com/DocMorphic/lane-z/commit/efa63c8d81bc4c514bd81746cd469a33d9892502) before evaluation.

1. **Look for a burst.** Every 50 ms, look at the Binance TSLA contract's last 250 ms of trades received. Require at least three executions, 1,000 USDT, four times the usual quarter-second volume over the prior minute, and 80% of volume initiated by one side. Require a new trade, fresh prices and a Hyperliquid spread at most 5 bp. Take the first qualifying observation and wait one second before considering another.
2. **Check the price and size.** Require the Binance midpoint to have changed at most 1 bp in absolute terms over the last 250 ms. This measures the difference between endpoints. Prices can still move within that interval. Look back 500 ms at the entry side on Hyperliquid. Reject an order if its price has worsened over 2 bp, displayed value is under 100 USDC, or at most half the recent peak size remains at that price. These updates can suggest disappearing liquidity but cannot identify market makers or distinguish every trade from a cancellation.
3. **Forecast after a potential fill.** Four ridge regressions cover two order speeds and two exit times. They use trade sizes and direction, book depth at the best prices, changes in displayed size, price moves, relative pricing and receipt ages. Train on eligible simulated fills from April, May, June and July 1. Predict the signed gross move from the entry's volume-weighted price to the best opposite-side price at the hypothetical exit match. Require a positive five-second forecast and more than 2.8 bp at 30 seconds. These forecasts assume a fill. Actual exits can walk the book, fill partially or miss.
4. **Send and close on paper.** Request 100 USDC. Allow 2 bp of entry movement and 10 bp on exit. Take the next observed block after transport, then wait 500 ms for acknowledgment. Keep one position or pending order at a time. V9 checks the last five seconds of Binance momentum every five seconds. Send the exit when momentum stalls, reverses or goes stale, or at 30 seconds at the latest.
5. **Handle outages.** If the local exit quote goes stale, wait for the first usable update before retrying. Wait for acknowledgment on sent orders. Allow up to 30 seconds after the first scheduled close to send retries. Reserve 62 seconds before funding and other deadlines. If a submitted order's outcome is unknown or a position cannot close, invalidate the result. The original rule reserved 42 seconds and allowed ten seconds for retries.

The [training report](../results/follow-up/tsla-v9-training.json) covers 7,360 detected bursts. The 250 ms regressions used 4,772 five-second and 4,764 thirty-second observations. The 500 ms models used 4,373 and 4,372. Missing future prices are excluded from fitting. The early tapes have best prices and trade prints only. The later tapes add depth. The matrix and models never see future block times or prices at decision time.

## Regular sessions

We reused September, October and December 1, 2026, from 09:35 to 15:55 New York time. The [November 25 recording](tsla-v8.md#recorded-streaming-delays) supplied median age floors of 156 ms for Binance and 419 ms for Hyperliquid TSLA. We used the Binance quote delay as a proxy for its trade feed. We kept any later original receipts and preserved message order. These clocks were measured after some of the market dates, so this is a timing sensitivity. The two order speeds are assumptions.

[Sequential portfolio results](../results/follow-up/tsla-v9-check.json) include simulated spread, partial fills, intervening trade debits, 0.9 bp taker fees under the [Growth Mode assumption](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees) and 0.5 bp slippage per leg. Historical account fees are unconfirmed. Every row starts flat. Values are total net USDC with completed trades in parentheses. A zero from an unfilled signal is flat.

| Rule | 250 ms | 500 ms |
| --- | ---: | ---: |
| All bursts, no forecast filter | −90.8840 (3,000) | −91.8208 (2,853) |
| Early bursts only | −69.3412 (2,153) | −68.0787 (2,074) |
| Early bursts with liquidity checks | −59.3126 (1,837) | −58.9995 (1,778) |
| Liquidity and forecasts, dropping only the early condition | +0.0001 (1) | 0 (0) |
| **V9 with all checks** | **0 (0)** | **0 (0)** |
| [V1](tsla-v6.md#the-rule-in-plain-language) | +0.2443 (6) | +0.0242 (2) |
| V1 plus outage recovery | +0.2443 (6) | +0.0242 (2) |
| V1 plus recovery and momentum exit | +0.0203 (6) | −0.0914 (2) |

At 250 ms, trading every burst earned 5.2991 USDC in midpoint movement. Spread and book execution cost 20.7681, fees cost 48.4811, and slippage cost 26.9339. The liquidity check reduced turnover. It did not make those trades profitable.

Across the later hypothetical entries with known fills and exit prices, the model reduced five-second root mean squared error from 2.876 to 2.741 bp at 250 ms and from 2.883 to 2.773 bp at 500 ms versus predicting the respective training mean. At 30 seconds it moved from 6.750 to 6.706 bp and from 6.675 to 6.672 bp. The small error reduction did not create an executable edge.

V1 at 250 ms earned +0.0582, −0.0034 and +0.1895 USDC in date order. At 500 ms it was flat, lost 0.0418 and gained 0.0660. With one extra block at 250 ms, V1 earned +0.1455 on just three trades and lost 0.0464 after dropping its best trade. Doubling slippage on the ordinary 250 ms V1 fills left +0.2186. It pushed V1 with the new momentum exit below zero. Keep the original 5/30 second exit timing.

## Different windows and a second instrument

* [TSLA premarket and close](../results/follow-up/tsla-v9-windows.json) used four additional segments on September and October 1. The premarket decision windows ran from 09:01 to 09:29 and the closing windows from 15:57 to 16:00, with the flat deadline at each stop. V9 issued no orders in either window. At 250 ms, taking all bursts lost 2.4821 USDC premarket and 0.3559 near the close. These segments share dates with regular trading.
* [Micron, xyz:MU](../results/follow-up/tsla-v9-mu.json) used its own quotes, trades and book, with the TSLA weights and receipt-delay assumptions. We chose MU for the highest coverage by file volume among MU, COIN, HOOD and PLTR before scoring. V9 sent one order at 250 ms, which missed, and none at 500 ms. Dropping the early condition produced +0.0249 USDC on ten trades at 250 ms. At 1 bp slippage it lost 0.0687. This market transfer reuses the same three calendar dates.

## What happens when quote delays vary?

The [recorded delay results](../results/follow-up/tsla-v9-trace.json) shift the start of each short November recording 32 ways against the same three market dates. Each run uses both feeds' delay patterns. A run counts as complete only when all three dates could be evaluated. **V9 had zero fills across both recordings and both order speeds.** The table shows V1 with the new outage handling and its original exit timing. Net amounts are medians in USDC across runs.

| Delay recording | Order travel | Complete before → after recovery | Net | Net at 1 bp slippage | Positive overall | Positive on all dates |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Nov 25 | 250 ms | 32 → 32 | −0.0285 | −0.0558 | 11/32 | 2/32 |
| Nov 25 | 500 ms | 32 → 32 | 0.0000 | 0.0000 | 5/32 | 0/32 |
| Nov 24 | 250 ms | 27 → 32 | +0.0746 | +0.0229 | 23/32 | 4/32 |
| Nov 24 | 500 ms | 32 → 32 | +0.0250 | +0.0069 | 17/32 | 0/32 |

The better clock calibration on November 25 makes that recording more useful. At 250 ms, the positive result under constant delays disappeared when the delays varied. November 24 had a gap over 16 seconds between local TSLA quotes. Even after recovery, dropping the best day in each 250 ms run left a median loss of 0.0245 USDC. The rotations tell us how sensitive the outcome is to timing. They add no new trading days.

## Can V1 close after a quote outage?

We [specified this follow-up](https://github.com/DocMorphic/lane-z/commit/a87c49996b531d09d1d98472179b18cafad0db65) after the initial V9 results. The [V8 recovery check](../results/follow-up/tsla-v9-recovery.json) first reproduced the [original runs](../results/follow-up/tsla-v8-feeds.json) on each day. We then used the same V1 signal and exit timers with the longer retry window, fresh-quote rule and 62-second entry buffer. The extra buffer can exclude some entry attempts. Here we used the faster V8 assumption of 119–121 ms of travel per order, based on half a public request's round trip. We have no measured trading latency.

| Recording and block timing | Complete before → after | Final exit sends over 10 s late | Median net USDC | At 1 bp slippage | Positive on all dates |
| --- | ---: | ---: | ---: | ---: | ---: |
| Nov 25, next block | 32 → 32 | 0 | +0.3343 | +0.2247 | 15/32 |
| Nov 25, one extra block | 32 → 32 | 0 | +0.0183 | −0.0484 | 5/32 |
| Nov 24, next block | 14 → 32 | 22 | +0.7690 | +0.5761 | 17/32 |
| Nov 24, one extra block | 21 → 32 | 13 | +0.2516 | +0.1265 | 15/32 |

Late sends count simulated closes across all rotations, including repeated exposures to the same outage. The longest wait from the scheduled close to the last exit send was 14.293 seconds. The position remains at risk while waiting. Completing a replay does not guarantee that a longer real outage would be survivable.

## Decision and next evidence

Keep V1 with the original five-second reversal check, 30-second hold limit and the new recovery code as a paper benchmark. Drop the burst entry and the five-second momentum exit. The [criteria set before evaluation](tsla-v9-protocol.md#evidence) require positive results on each date at both speeds, including cost and timing stress. Neither strategy passed. There was no new full trading date or live forward test in this study. Further threshold changes on these dates risk fitting a handful of fills. The next useful evidence would be a new week of synchronized receipt times, trades, book updates and blocks with the rules frozen. Keep watchers off.

## Reproduce

Use the [V6 archive layout and dependencies](tsla-v6.md#reproduce) and both [V8 timing recordings](tsla-v8.md#reproduce). The TSLA files cover April, May, June, July, September, October and December 1, 2026. MU uses the last three dates. Under `data/tsla-next/v9/` add the following local archives, using each ISO date as `YYYY-MM-DD` and either `TSLAUSDT` or `MUUSDT` as `SYMBOL`.

* Save the original [Tardis Binance futures trades](https://docs.tardis.dev/downloadable-csv-files/data-types#trades) with exchange and receipt timestamps in microseconds as `trades/YYYY-MM-DD-SYMBOL-trades.csv.gz`.
* Place the [Binance public USD-M daily trade files](https://github.com/binance/binance-public-data) at `binance/SYMBOL-trades-YYYY-MM-DD.zip` with their adjacent `.zip.CHECKSUM` files.
* For MU, include best quotes at `tardis/YYYY-MM-DD-{MUUSDT,XYZ-MU}.csv.gz` and Hyperliquid files at `tsla-depth/YYYY-MM-DD-XYZ-MU-{book_snapshot_5,incremental_book_L2,trades}.csv.gz`.

All 1,843,934 TSLA and 5,649,042 MU trades in the receipt archives matched Binance by trade ID, aggressor side, quantity, price and exchange time. Binance listed another 113 regular-session TSLA trades (95 training and 18 evaluation) and 87 MU trades without archived receipt times. We excluded them. Raw feeds and local recordings stay outside Git.

From the repository root, use new output filenames. The commands run offline. Scoring loads the committed training report after checking its hash. The audit checks the committed regular-session report and the recovery comparison verifies the stored V8 inputs and results.

```sh
python -m unittest discover -s tests
node --test tests/*.test.mjs
for group in train check windows mu trace
do
  python -m lane_z.tsla_v9 --group "$group" --workers 3 --output "data/v9-$group.json"
done
python -m lane_z.tsla_v9_audit --workers 3 --output data/v9-audit.json
python -m lane_z.tsla_v9_recovery --workers 3 --output data/v9-recovery.json
```
