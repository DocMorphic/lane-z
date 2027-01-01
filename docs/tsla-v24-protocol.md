# TSLA loss severity and exit timing

Offline historical paper simulation only on xyz:TSLA. Preserve [V23](tsla-v23.md) entries, 500 ms order and cancellation travel followed by an observed block, 500 ms reports, 419 ms minimum market delivery time, 200 USDC simulated capital, 0.3 bp maker and 0.9 bp taker fees, and 0.5 bp slippage on each leg. Keep all existing safety exits ahead of model decisions. No live orders, watchers or goals.

## Training and targets

Use the 28 archived April–June sessions and clocks from V21. Reconstruct the frozen V20 paths to obtain more inventory examples than V23's selective entries provide. V23 uses the same protected exit logic as V20. These are retrospective training histories, including dates before V20's June 1 fitting cutoff. Freeze the exit model before scoring the 20 previously studied September–December dates.

At each eligible whole-second check with confirmed inventory, evaluate the remaining lots in two ways. The first uses their actual eventual closing fills on the baseline path. In the second, cancel live orders immediately, wait for the acknowledgment, and close the resulting position against historical depth with the usual delay, limits, retries and book checks. If no orders are resting, request the aggressive close at the decision. Include in-flight trades. Attribute only the quantity already confirmed at the check, oldest first, including its opening costs. Later additions and reversals are reflected in the separate full-policy replay.

Predict two targets in bp of the remaining opening notional. Severity is the positive part of the eventual net loss, zero for profitable outcomes. Exit advantage is immediate net cash minus baseline net cash, signed. Train only on pairs with both outcomes known in completed baseline intervals. Report unavailable pairs. Do not select checks for trading based on future coverage.

Use received spread, quote age, size, imbalance, price moves, trade flow, time remaining, confirmed position age, size, marked net value at the received crossing price and confirmed orders. The model never sees future trades or the simulator's queue estimates. Give each continuous signed inventory episode equal total weight across its eligible pairs. Fit both heads by weighted ridge regression with 0.5 slope penalty, unpenalized intercepts, training standardization and standardized inputs clipped to ±5. Floor forecast severity at zero. Use the weighted 75th percentile of training severity predictions as the fixed risk threshold.

## Decisions and comparisons

When predicted severity meets the risk threshold and the expected advantage is positive, request an early close. Otherwise follow the frozen V23 rules. Retain confirmation timing and never resize an instruction in transit. Compare unchanged V23, severity alone, a stop based on the received net loss at the same threshold, and the first eligible check at least five seconds after an alert in the same position. Also compare the V23 short-input entry variant with and without this exit as a diagnostic.

Verify both original V23 ledgers before any shared clock repairs. Measure forecast errors on unchanged V23 positions against training constants and simple estimates of marked loss and zero exit advantage. Show outcomes at the first alert in each episode without treating overlapping observations as independent trades. Compare full after-cost cash, turnover, two-sided coverage, worst opening result, mean losing opening and forced exits on complete sessions and paired intervals. Exclude an unresolved interval from cash and withhold that date's full result.

Require lower forecast errors than both benchmarks, higher net cash and net per turnover than V23 across matched intervals, and each date above the daily equivalent of 4% annual cash on 200 USDC. Repeat September 1, October 1 and December 1 with trade-through, cancellation-block prints, separate cancellation and reposting, and doubled slippage, with the same cash hurdle. Report the 80% two-sided coverage target separately. Historical improvements require fresh confirmation.
