# TSLA liquidity and profitable entry forecasts

Historical paper simulation only on Hyperliquid xyz:TSLA. Keep 500 ms order and cancellation travel followed by an observed block, 500 ms reports, the recorded 419 ms delivery floor and the [V22 costs](tsla-v22.md). Preserve the V20 exit policy, inventory limits and queue simulation. No order client, account, watchers or live market collection.

## Fix the split and targets before training

Use the verified V21 archives. Train the liquidity models on the nine April 20–30 sessions. Freeze them, then learn the order outcomes from the remaining 19 May–June sessions. V20 was trained through June 1 and is applied retrospectively to reconstruct its proposals. All training is earlier than the 20 previously researched September–December comparison dates. There is no new forward sample.

At 30, 60 and 120 seconds after actual 500 ms order arrival, predict where each best quote will be relative to arrival and how much displayed size it will carry. Use the price change in basis points of the arrival midpoint and log ratio of endpoint size to arrival size. These describe the top of the book, including price-level changes. Evaluate each horizon independently. Require observed block timing and fresh, valid endpoint books before the closing guard. Never use future eligibility or the arrival book to decide which orders to send.

Use received V22 inputs, current top size and trailing 30, 60 and 120 second book features. Share a mirrored ridge fit across sides per horizon, with penalty 0.1, standardized inputs clipped to ±5 and training targets clipped to ±100 bp or ±8 log units. Compare unclipped squared errors with no change and a simple fit using only the last received size on that side. Keep the signs of both size forecasts. Invert the price sign for bids when decoding to market direction.

## Opening orders

Use new or replacement V20 proposals while confirmed flat, including post-only rejections and unfilled proposals. Never count retained orders twice. Require room for the longest forecast using the known closing time and maximum one-second send-to-block wait. Exclude whole funding intervals with unknown execution from order labels. Reconcile partial and reversing fills oldest first. Count only the opening portion of a fill. A win requires strictly positive cash on those lots after actual simulated exits including fees and slippage on both legs. Forecast horizons are separate from exit timing.

Estimate opening probability on proposals, then conditional win probability and mean net bp on openings. Multiply the two probabilities to get the probability of a profitable opening per submission. Multiply opening probability by conditional net to get expected net bp per proposal. Use standardized penalized logistic regressions with slope penalties of 0.1 times each event variance, and 0.5 ridge on conditional cash. Normalize by the 0.050-unit proposed notional. Include V21 pre-send order and market inputs and both sides' liquidity forecasts at all three horizons.

Keep a proposal only if expected net is positive and its joint win probability reaches the training base rate. Pull stale replacements on a veto, preserving transit exposure. Skip new entries in the final 121 seconds before the guard. Preserve existing quotes within tolerance and protect confirmed inventory exactly as V20. Compare the same decision without the long forecasts and deterministic random thinning at the primary training retention rate. Include original V20, V21 and V22 ledgers.

## Evaluation

On the original unfiltered V20 path score all eligible proposals including would-be vetoes. Compare opening, conditional win and joint Brier errors and conditional and per-proposal net squared errors to fixed training averages and the model without long forecasts. Show calibration, acceptance and realized net on these orders. Separately replay each rule with its own orders and inventory. Withhold daily cash for a missing interval. Compare complete dates and matched intervals including inactivity, fees, turnover, two-sided coverage and forced exits.

Keep the original three comparison dates for strict trade-through, cancellation-block trades, separate cancel and repost, and doubled slippage. Require improved joint Brier and expected net error against both controls, higher net cash and net per turnover than V20, V21, V22 and the short-input rule on the three dates, and daily cash above 4% annual equivalent on 200 USDC across dates and stresses before fresh confirmation. Report the 80% two-sided coverage criterion independently.
