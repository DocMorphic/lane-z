# TSLA V21 forced-exit forecast before entry

Offline historical paper simulation only. Keep the [V20](tsla-v20.md) price and inventory rules, 500 ms order and cancel travel plus an observed block, 500 ms acknowledgments, delivery floor, 200 USDC fixed capital, 0.3 bp maker and 0.9 bp taker fees, and 0.5 bp slippage per leg. No account access, watchers or live orders.

## Forecast

Score each side independently when V20 would send a new or replacement quote while confirmed flat. The inputs are available before sending. Keep a resting order within the original replacement tolerance. A veto cancels a stale quote without replacing it. All older orders remain exposed in transit. Preserve every V20 protection, position exit, and safety stop.

Predict the probability that **any opening quantity will require a forced exit, conditional on the proposed order opening exposure**. For affected orders predict the signed cost of the forced portion including price movement, fees and slippage on both legs. A profitable close has negative cost. This is the realized loss conditional on how the position closed. It does not measure hypothetical savings from disabling the exit.

Use one training observation per distinct opening order in a complete funding interval. Match opening and closing quantities oldest first. Group partial fills, including split passive and forced exits, by their order of origin. Only the opening portion of a reversal counts. Unfilled orders contribute no observations to the conditional targets. Scale cash by the proposed 0.050-unit notional known at send time, in basis points. Report the probability, cost conditional on a forced close, their product, and the passive contribution including zeros.

Use the frozen V20 strategy to generate examples on April 20–24, April 27–30, May 11–15, May 18–22, June 2–5 and June 8–12, 2026. All 28 sessions are outside V20's fitting dates and the 20 replay dates. V20 itself was trained through June 1 and is applied retrospectively to obtain earlier training states. Do not fit on evaluation outcomes. Verify the input archives and block evidence. Withhold an entire interval with unresolved execution, even if an order already closed.

Fit logistic regression for the probability and linear regression for conditional forced cost and unconditional passive contribution. Standardize on the training sample, clip standardized inputs to five standard deviations and penalize slopes only. Use mean-loss ridge penalties of 0.1 for logistic regression and 0.5 for each cash model. Use received spread, age, depth, imbalance, movement and trade activity, recent invalid and wide quotes, time to the closing guard, and the candidate quote's distance, replacement and absence information.

## Rules and comparisons

* Primary V21 accepts only when predicted passive contribution exceeds probability times conditional forced cost. Apply this as a veto on V20 proposals. Avoid subtracting the loss a second time from V20's existing net forecast.
* Run V20 unchanged. Compare a filter vetoing only expected forced costs above the training 75th percentile among openings, and a deterministic thinning control with the primary rule's training acceptance rate on proposals. These controls are diagnostics.
* Score forecasts on the unchanged V20 path before judging the filtered replay. Keep the rejected opening outcomes in this evaluation. Compare probability Brier score and conditional cost and expected cost mean squared error against constant training estimates. Show calibration, including the predicted and observed rates. Do not claim forecasting skill if the corresponding errors fail to improve.
* Replay all 20 previously researched V20 sessions. Verify original V20 ledgers before any shared timing repairs. Use paired complete intervals including flat periods, and show full dates separately. Withhold full-day P&L for any missing interval. Report after-cost profit, turnover, two-sided coverage, and the forced and passive breakdown. Repeat the three original dates with strict trade-through, cancellation-block trades, separate cancel and repost, and doubled slippage.
* Require net and net per turnover to improve against V20 on the comparison dates. Require every date and stress to beat the daily equivalent of 4% cash before seeking fresh confirmation. Report the 80% two-sided coverage criterion independently. Keep the model offline.
