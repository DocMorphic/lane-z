# TSLA paper execution at 500 ms

The TSLA model estimates two quantities for the existing Binance-to-Hyperliquid signal. A regularized logistic regression estimates the probability of filling any size on a $100 paper order at 500 ms. A ridge regression estimates net USDC if the entry fills and the position closes under the paper exit rule. The original model still sets the side. The two new estimates use order-book imbalance, depth, quote age, the spread, and features describing how Binance leads Hyperliquid.

## Execution and evaluation

- The 250 ms decision grid uses only quotes received by decision time. Fixed candidates have a frozen forecast magnitude above 1 bp and a displayed spread at most 5 bps. The wider candidate screen supplies examples of both fills and misses. A paper signal needs positive expected net profit and a fill probability at least as high as the training cohort's known fill rate.
- At decision time, set an immediate-or-cancel limit 2 bps beyond the visible entry price. At 500 ms, the simulator applies the limit to the latest usable venue-time quote and its displayed size. Partial fills count as fills. A known miss earns zero. An unavailable arrival quote stays unknown. The simulator rejects observations beyond the captured venue timestamps. [Hyperliquid quote subscriptions](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/websocket/subscriptions) · [Immediate-or-cancel semantics](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/exchange-endpoint)
- After five seconds from entry, send the opposite paper order with a 10 bp cushion and 500 ms order latency. Retry remaining size every second for up to ten seconds after the first exit attempt. The scorer excludes exit labels with unresolved inventory or a funding crossing. The policy replay marks such runs incomplete. One position or pending attempt is allowed at a time.
- Both the labels and replay deduct the modeled **0.9 bp fee and 0.5 bp slippage per side** on actual matched notional. Bid and ask executions already account for the spread. These are fixed research assumptions, and actual fees depend on venue settings and tier. The comparable midpoint-only baseline uses the same costs both at entry and when scoring. The archived replay's old gate is reproducible with `--legacy-gate`. [Hyperliquid fee schedules](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees)
- The score multiplies fill probability by net profit conditional on a resolved fill. It assumes fills close according to the policy. The report counts unanswered arrivals and unresolved exits so a partial ledger cannot qualify on closed P&L alone.
- Fit on April 1, May 1, and June 1, 2026. Score July 1 validation and September 1 and October 1 historical holdouts. These dates were used in earlier Lane Z studies and support a historical diagnostic. Compare fill probabilities with a constant training fill rate using Brier score, and closed-fill dollar forecasts with the mean training result using RMSE. The policy also reports the older midpoint-only signal and no trade. Qualification requires complete, positive validation with at least 25 closed trades. Adjacent decisions share book states and outcomes. Session dates are the meaningful units for repeatability. [Brier and other proper scores](https://sites.stat.washington.edu/raftery/Research/PDF/Gneiting2007jasa.pdf) · [Validation for dependent data](https://www.biom.uni-freiburg.de/mitarbeiter/dormann/roberts-et-al-2017-ecography.pdf/at_download/file)

## Saved-tape results

The same frozen TSLA signals are also scored against [sampled depth and public trades at 500 ms](tsla-depth-500ms.md).

| Sample | Fill Brier, model / baseline | Net RMSE per closed fill, model / baseline | Model attempts | Net paper P&L |
|---|---:|---:|---:|---:|
| July 1 validation | 0.188 / 0.220 | 0.0492 / 0.0491 USDC | 0 | 0 USDC |
| September 1 and October 1 | 0.237 / 0.261 | 0.0355 / 0.0371 USDC | 0 | 0 USDC |
| November 24 monotonic window | 0.207 / 0.229 | 0.0329 / 0.0325 USDC | 0 | 0 USDC |
| November 25 clock-checked window | 0.208 / 0.242 | 0.0534 / 0.0517 USDC | 0 | 0 USDC |

Lower forecasting errors are better. The fill model improved on the constant **32.1%** training rate on all four samples. The dollar model was slightly worse than the training mean on validation and both short November windows. The policy closed one winning paper trade in development and stayed flat on every later sample. It did not qualify. The two November windows were recorded previously and cover roughly ten minutes each. [November 24 predictions](../results/follow-up/tsla-execution-2026-11-24.json) · [November 25 predictions](../results/follow-up/tsla-execution-2026-11-25.json)

## Research implications

Order-flow imbalance has documented short-term predictive power in equities, and researchers have used small logistic models to evaluate signals from book imbalance. The effect sizes in those papers refer to their markets and targets. Huth and Abergel found that a lead–lag midpoint forecast could be accurate and still lose after crossing the spread. That is why this model predicts visible fills and net dollars separately. [Cont, Kukanov, and Stoikov](https://arxiv.org/abs/1011.6402) · [Gould and Bonart](https://arxiv.org/abs/1512.03492) · [Huth and Abergel](https://arxiv.org/abs/1111.7103)

Hyperliquid publishes a best-quote update when its best bid and offer change on a block. That gives a visible-liquidity proxy at the assumed arrival time. A stronger measurement would use incremental depth, trades, and order-level events to check the displayed liquidity and same-block sequencing. Tape replay also rejects quotes dated after receipt in the scoring window. Clock calibration and connection coverage still matter. [Hyperliquid WebSocket docs](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/websocket/subscriptions) · [Hyperliquid node data schemas](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/nodes/l1-data-schemas)

## Reproduction

Use an existing set of the public Lane Z quote files. The study saves model weights, feature names, data hashes, and the complete split-level diagnostics. Replay uses that model without refitting and emits per-candidate predictions for a later recorded tape. An explicit UTC window is useful for short captures. Allow time after the last decision for both the exit and its retries.

```sh
python -m lane_z.tsla_execution study --data data/tardis \
  --output data/tsla-execution-500ms-reproduction.json

python -m lane_z.tsla_execution replay 2026-11-25 --data data/equity-fast/2026-11-25-clock-checked \
  --utc-window 17:51:54 18:01:15 --model results/tsla-execution-500ms.json \
  --output data/tsla-execution-2026-11-25-reproduction.json
```

[Published model and historical diagnostics](../results/tsla-execution-500ms.json)
