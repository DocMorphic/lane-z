# Can we identify a dangerous quote before it trades?

December 26, 2026. Historical paper simulation only. Retain the [V16 plan](tsla-v16-protocol.md), including two-sided quotes, 500 ms order travel, acknowledgment lag, queue, late fills, position limits, funding pauses, 200 USDC and all costs. Keep watchers off.

## Forecast

Use only April 1, May 1, June 1 and July 1, 2026 to fit and set the threshold. These dates have best quotes and trade prints even where precise order execution could not be established. Train a warning about market conditions. Use the actual replay separately to test fills and profit.

* Sample at whole seconds inside the V16 quote window, including checks that may later be busy waiting for confirmation. Use a valid received book at most two seconds old, with at most a 5 bp spread. Skip funding and closing guards.
* For each side, take the V16 flat target 5 bp from midpoint, rounded outward. Label it dangerous if an opposing trade goes strictly through that target between 0.5 seconds (exclusive) and 2.5 seconds (inclusive) later and the exchange midpoint at five seconds is worse for that side than the target. Require a usable midpoint at that horizon within two seconds of the cutoff. This is a market event proxy. It ignores queue position, inventory, order acceptance and actual fill quantity.
* Mirror both sides into a single logistic regression. Use depth imbalance, spread, quote age, total depth, recent midpoint changes and their magnitudes at 1, 3 and 8 seconds, and signed trade pressure and activity over 1 and 5 seconds. Use only received information with the same November 25 median delay floor for quotes and trades. Retain later actual receipts. Standardize on the training rows, penalize the sum of squared slopes with coefficient 5, and leave the intercept unpenalized.
* Warn on the higher-risk side when its fitted probability is at least the 90th percentile of the training per-second maxima. Skip ties. Do not recalibrate by day. Record event rates on the warned side, opposite side at those times, and other seconds. Count unknown labels separately. Labels overlap, so observations are dependent.

## Action and evaluation

On a warning, move only that side's existing V16 target another 5 bp of midpoint outward, rounding outward to cents. Follow normal tolerance, replacement timing and acknowledgment rules. Reassess on the next eligible check. During cancellation we can still be filled. An opposite-side control applies the same adjustment to the other quote at the same warning times, subject to each portfolio's availability. A third path leaves V16 unchanged.

* Compare all three at 500 ms on the September 1, October 1 and December 1 V16 dates. Run the warning through the original 1 s and 2 s delays, through-only, cancellation-block, extra block, refreshed book, separate replacement and double slippage checks. Retain the threshold for all stresses.
* Compare all three at 500 ms over two other full calendar weeks, December 7–11 and 14–18. Use the V11 December snapshot archive. Both weeks have been used for other research and have some book gaps. Report each week independently. No profit or coverage credit for incomplete days or weeks. Show paired complete intervals separately as a diagnostic when necessary.
* Require at least 80% two-sided coverage on every primary day and a higher event rate on the warned side than the opposite side. Require better net USDC and net per turnover than both controls on the three-date group. Require net above 4% annual cash on every primary day and every stress, and on every date in both additional weeks at 500 ms. A pass would justify further paper work only.

## Inventory diagnostic added after the main results

V17 reduced losses from forced closes on the three comparison dates, but increased losses on quantities closed through resting orders. Keep the primary results and decision unchanged. Run one follow-up at 500 ms over the same thirteen dates. Keep the exact warnings, prices, eligibility, timing and costs. Change only the response when a warned sale would reduce a reported long position or a warned purchase would reduce a reported short. In that case use the normal V16 target. A full order can still trade past zero when the known position is small. Never use unreported fills.

Replay the unmodified V17 alongside it to count such warnings. Check that the original fills and orders match the archived replay. Compare net, net per turnover and the cost of each type of close, using only matching complete intervals for diagnostic comparisons. This is an exploratory check on previously seen data. It cannot change the primary verdict.
