# V13 test plan for slower TSLA orders

December 26, 2026. Paper replay only. [V12](tsla-v12.md) showed that a five-second forecast could depend on orders that had already vanished. Test whether a longer move can still pay for trading at 500, 1,000 and 2,000 ms of outbound travel per order. Keep the existing watchers off.

## One primary rule

Use only the Hyperliquid TSLA perpetual. At each whole minute from 09:55 through 15:54 New York time, take the most recent locally received midpoint at four times. Each quote must have been at most two seconds old at its own cutoff. Skip current spreads wider than 5 basis points. A basis point is 0.01%.

1. From 20 minutes ago to five minutes ago, require a rise or fall of at least 0.30%.
2. From five minutes ago to one minute ago, require a move against that trend worth at least 0.05% of the starting midpoint and no more than half of the first move.
3. In the last minute require a recovery of at least half the pullback. Buy in an uptrend or sell in a downtrend. No Binance input, training or future book checks in the signal.
4. Send one immediate-or-cancel request for 100 USDC rounded down to 0.001 units. Allow up to 5 bp beyond the observed touch. Exit all matched lots ten minutes after the entry match with the existing 10 bp exit cushion. Keep one position or pending attempt at a time. Skip the first 30 seconds of each funding hour and require room for the hold plus 39 seconds before funding, 15:55 or the end of data.

These thresholds and the pullback rule are our hypothesis. [Gao and colleagues](https://www.sciencedirect.com/science/article/pii/S0304405X18301351) addressed intraday momentum in an equity index ETF over different windows. That evidence does not establish an effect on an individual equity perpetual.

## Simulating a slow order

* Use the original local quote receipts with the [November 25](tsla-v8.md) floor of 419 ms. Recompute decisions and exits for the eight V11 receipt-delay shifts. Preserve slower observed messages and message order.
* The main case waits for the first observed block after transport, allowing up to 500 ms. A separate simulation waits for the first execution book timestamp at or after that opportunity, allowing up to one second, and matches at the first block at or after that update. This charges the full delay to each leg. Never backdate a later observation. Also test one extra block on each order.
* Use the [V11 depth and trade deductions](tsla-v11.md#execution-and-evidence), partial fills, 500 ms acknowledgments, 30 seconds for exit retries, 0.9 bp assumed taker fees and 0.5 bp slippage per filled leg. Record unknowns and withhold affected totals. Resolve missed block observations only with verified public timestamps. Never interpolate a quote or fill. Reprice the actual fills at 1 bp slippage and at ten times the assumed fees separately.
* Compare the same signal with a 2 bp entry cushion, a three-minute hold, and a ten-minute trade in the opposite direction. These independent comparisons diagnose how the rule works. Do not select a winner from them on these dates.

## What counts as evidence

Use the finer V12 execution data on September, October and December 1 as a previously studied control. Keep the two May weeks and June week from V11 separate. Reserve **April 20–24 and May 4–8** as two additional historical weeks before evaluating P&L. These earlier dates test transfer across sessions. They do not establish forward performance. Preserve all dates including empty or incomplete days.

Use 200 USDC paper capital, no leverage or compounding. The cash hurdle is 4% effective annual growth on 200 USDC over seven calendar days per full week, or three days for the isolated control. Require at least ten completed primary trades per additional week at every speed. Require net above cash independently at all three speeds, after dropping the best day, doubling slippage, waiting for a refreshed book or delaying one block. Require all eight timing runs to finish with median net above cash. One failed condition prevents a pass. Even a pass on snapshots needs confirmation on new regular weekdays with finer execution data.
