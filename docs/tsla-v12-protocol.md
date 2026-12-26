# V12 TSLA fill verification plan

December 26, 2026. Historical paper simulation only. [V11](tsla-v11.md) found that 144 of the original strategy's 160 fills at 250 ms lost all available size when the same orders were delayed to 500 ms. We want to know whether the faster simulation counted quotes that were already gone. Do not refit, change entry or exit thresholds, start collectors or place orders.

## One overlapping regular session

Use December 1, the only full weekday overlap between the three V11 five-feed weeks and the finer TSLA updates in our archive. Hold the five CryptoHFTData decision feeds, forecast, trade prints, order terms, quote delays and entry schedule fixed. Reproduce the V11 original short V1 portfolio at 250 and 500 ms, including the eight timing rotations. Use the same fee, slippage, block wait, funding and recovery assumptions throughout.

* Add Tardis TSLA best quotes between the original five-level execution snapshots. A newer quote replaces the old depth. At a shared timestamp, retain only consistent states. Keep the original observed block times for the primary comparison. Separately test the wider V6 clock with each book. Hold all model inputs and prints fixed in all four cases.
* Match every submitted baseline entry at the same limit, size and arrival on the finer book. Count misses becoming fills as well as fills disappearing and partial fills. Attribute original profit only to original trades. Run each complete portfolio independently with its own occupied periods, exits and retries. Withhold scores on unknown arrivals or unresolved positions. Do not extrapolate a correction from one day to other dates.
* The primary outcome is whether the faster portfolio still beats the one-day 4% cash equivalent on 200 USDC after the additional quotes. Show the median over eight recorded quote-delay shifts and the 500 ms comparison. The date has been studied before and cannot qualify a strategy.

## Separate order-by-order check

Use the [verified November 10 order sample](tsla-v4.md#checking-simulated-fills-against-individual-orders) and matching Binance contract. Compare 500 ms snapshots with intervening trades deducted against the reconstructed post-block book for identical hypothetical orders. Poll every 50 ms with 419 ms Hyperliquid and 156 ms Binance receipt floors. Follow the sign of a nonzero, locally known one-second Binance midpoint change. Require fresh quotes and at most 5 bp spread. Report all probes and the subset moving at least 3 bp. Use V1's order size, 2 bp entry cushion, delays and block wait. The sample lasts two minutes. These probes test available size, overlap in time and never count as V1 trades or profit.

## Additional hours with five synchronized feeds

Run V1 unchanged on previously unscored time windows. Use Tardis receipt-timed decisions, TSLA best-quote updates with reconstructed depth, trade prints and observed block times. Preserve a 500 ms primary delay and the 250 ms comparison. Apply the November 25 floors and the same eight timing shifts as V11. Repeat each fixed-delay case with one additional block. Include all windows and keep unknowns explicit. No positions may cross the flat deadline.

* September, October and December 1 are previously used weekdays. Score 04:01–07:59 and 18:01–18:59 New York time separately. Use the preceding minute for warm-up. These hours are outside the earlier V10 and regular-session studies.
* August 1 and November 1 are weekend dates. Use 09:35–15:55 New York time with the regular V11 warm-up convention. These data test how the unchanged rule behaves while the US stock market is closed. Separate both dates from weekday results.
* Report valid forecasts, orders, filled trades, net, doubled slippage and timing sensitivity. Use a full calendar day of 4% cash on 200 USDC per date within each separate comparison. Do not add overlapping cash exposures or count the timing shifts as new data. No weekend or extended-hour result can substitute for untouched regular weekdays. No forward trial is running.

## Follow-up after the December overlap

Adding best quotes erased all four 250 ms fills on December 1. To separate the effect on decisions from the effect on simulated matches, use the three previously studied V11 Tardis sessions. Run all four combinations of TSLA decision feed and execution book, each with and without best-quote updates. The slower feed comes from the actual Tardis incremental depth messages. Retain the full V11 execution book for the finer comparison, including the supplementary December touches. Leave the other four model inputs, print tape, block times, receipt floors, eight timing rotations and V1 rules unchanged. Require exact reproduction of the published V11 fine-feed baseline. Report each date and the three-date aggregate, keeping these distinct from the original CryptoHFTData decisions and from any fresh evidence.

The August and November weekend dates have prior [research exposure](venue-comparison.md#fresh-frozen-binance-signal). The 50 ms replay with newly retrieved depth and prints is a retrospective check. No full date here is an untouched weekday.
