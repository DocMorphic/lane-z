# TSLA V8 paper replay plan

December 25, 2026. Can V1 still cover costs if both the data and the order travel over a route like this machine's? Can slower book snapshots reliably tell us which fast orders would fill?

This is a sensitivity study on the three previously examined regular sessions of September 1, October 1 and December 1, 2026. Keep [V7](tsla-v7.md)'s original V1 model, entry criteria, size, 50 ms cadence, 5/30 second exit, costs, print debits, observed block clock and 500 ms maximum block wait. No refit or parameter selection. No orders, subscriptions, background collection or changes to the existing watchers.

## Connection

Take 24 concurrent pairs of public requests on warm connections with a 500 ms pause between pairs. Compare the [Binance server time](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Check-Server-Time) with receipt time corrected using two independent network clocks before and after the sample. Measure round-trip time for a [Hyperliquid WebSocket information request](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/websocket/post-requests) for the TSLA book. Report the age of the book separately, since it includes time since the snapshot. No exchange order, streaming feed or matching latency can be identified directly from these requests.

## Route assumptions

Use seeds 0 through 31 and one uniform draw with replacement per absolute 500 ms UTC interval per date. Each draw preserves the paired measurements. Pick the interval by venue time for a quote and local send time for an order. Share draws across scenarios, feeds and order legs. Round delay estimates up to whole milliseconds. Use a constant 500 ms acknowledgment following block inclusion throughout this study.

For each Binance quote impose a minimum receipt delay equal to the sampled server-time age. For each Hyperliquid feed impose half the sampled information round trip. Retain any later original receipt and delay following messages as necessary to preserve their order. Recompute all features, entries and reversal checks with these clocks. Leave the venue execution tape intact.

Run the following sequential portfolios independently.

| Data | Outbound order transport | Extra blocks before matching |
| --- | --- | --- |
| Original | Half the measured Hyperliquid round trip | 0 |
| Adjusted | Fixed 100 ms | 0 |
| Adjusted | Half the measured Hyperliquid round trip | 0 and 1 |
| Adjusted | Full measured Hyperliquid round trip | 0 and 1 |
| Adjusted | Fixed 500 ms | 0 |
| Adjusted, Binance floor raised by the clock uncertainty | Half the measured Hyperliquid round trip | 0 and 1 |

The main comparison uses the adjusted feeds with half the Hyperliquid round trip, including the additional block scenario. Assess per-date net, trades, net excluding the best date, and net at 1 bp slippage per leg. Report counts positive on all three dates and distinguish these from positive pooled results. Do not rank the runs or pick a winning path. Suppress aggregate performance for a scenario with any unknown entry, incomplete exit or funding crossing. The paths repeat three days of market history and cannot establish forward profitability.

## Book comparison

On December 1, reproduce the original V7 unlagged 100 and 500 ms benchmarks, including matching acknowledgment delays. At each speed reprice its exact submitted entries against both the V7 merged execution tape and the five-level CryptoHFTData snapshots. Hold each side, timestamp, limit, requested size, block and trade tape fixed. Compare full, partial, missing and unknown fills and total filled lots. These attempts can overlap, so do not sum their profits.

Separately replay a complete sequential portfolio per speed and execution tape. Only change the execution book. Retain the original V7 decision feeds and timers. Report the cadence, input hashes and any unresolved orders. Both tapes incorporate some of the same observations. Neither establishes actual priority within a block. Treat material fill disagreement as grounds against using slower snapshots alone to validate 100 ms performance.

## Follow-up after the route results

Public request durations may understate the actual ages of streamed quotes. We saw a median Hyperliquid TSLA age above 400 ms and a long Binance gap in the [clock-checked November 25 recording](hip3-fresh-fast-2026-11-24.md#next-date-confirmation). Before scoring this additional check, fix two separate feed assumptions for that recording and the less certain November 24 monotonic recording. Keep each recording separate. Use only its clocks. No price, volume or trading direction from the recordings enters the strategy.

1. Impose each feed's median observed receipt age as a minimum, including on Hyperliquid. Retain the original receipt whenever it is later.
2. Repeat each recording's timing pattern from V7 warmup to decision stop, with a different starting phase for each of the 32 seeds. Align all five feeds by venue time. Interpolate each channel's receipt times between adjacent venue timestamps. If either the exchange interval or the receipt interval exceeds the existing two-second quote freshness limit, withhold intervening messages until the next observed receipt. Keep the final receipt for duplicate venue timestamps. Respect original receipts and preserve message order across repeats. This models an interruption conservatively, since a gap may also mean a quiet market.

Use the same order timing samples and 500 ms acknowledgment as the route study. Run half the round trip, half plus one block, the full round trip and fixed 500 ms separately. Recompute the entire V1 strategy in each case on the same three dates. Apply the same rule for incomplete simulations. These short recordings cannot estimate how frequently stalls occur. Treat this as a sensitivity check only.
