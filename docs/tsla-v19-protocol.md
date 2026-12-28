# Does temporarily pulling a losing quote improve TSLA market making?

Use the frozen [V18 model](tsla-v18.md) on the same sixteen historical xyz:TSLA sessions. Keep the 500 ms order and cancellation delay, 500 ms acknowledgment delay, delivery assumptions, 200 USDC fixed paper capital, positions, guardrails, fees and slippage. No retraining, account access, watchers or live orders.

## Quote decisions

At each eligible check, estimate each side's incremental USDC value against a one-check withdrawal. A side can use the normal or wider V18 target. Take the higher estimate, preferring normal on a tie. Withdraw that side only when **both** estimates are strictly negative. Zero stays eligible. A withdrawal cancels an existing quote or suppresses a new one. Reassess both sides on the next available whole second. Withdrawals may repeat, including on both sides. A model withdrawal never forces an inventory close. Usual risk and time stops still apply.

An old order can fill until cancellation reaches the venue. Reposting waits for confirmation and starts a fresh queue. Only confirmed orders and positions enter the model. Recompute on each policy's own path. V18 trained on single changes followed by normal V16 actions. Repeated and simultaneous withdrawals can move this test away from its training distribution.

## Comparisons

* Replay V18 unchanged. Also run the same per-side price choice as V19 with withdrawals disabled. This second control isolates the effect of allowing withdrawals. Keep the always-wide V18 control as another reference.
* Test a single-action alternative using only the five choices in the training data. From two normal quotes, take the largest strictly positive predicted improvement from widening or withdrawing one side. Prefer a price to a pull when their values tie. Leave both normal on a tie across sides.
* On September 1, October 1 and December 1, repeat the primary rule with trades strictly through the price, fills included in the cancellation block, separate cancel and repost, and twice the slippage allowance. Keep transport at 500 ms.
* Verify V18's saved clocks and control ledgers before adding any necessary public clock evidence. If new blocks are verified, replay all policies on the same updated clock and disclose any changed control. Record results for each complete date. Withhold P&L and coverage when any interval is unresolved. Also show paired complete funding intervals against each control, including inactive intervals. Count actual time with two, one or zero live quotes over the whole scheduled window.
* Report whether withdrawals improve both net cash and net per turnover versus the no-withdrawal control and V18 on the three original dates. Report the existing 80% two-sided coverage check separately. Require complete evidence and net above the daily equivalent of 4% annual cash on every date and stress to claim consistent returns. Avoid treating reduced trading alone as an edge. All dates have been used in prior research.
