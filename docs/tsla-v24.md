# When should the TSLA paper strategy close early?

**V24 made no early exits.** It lost the same **0.05704 USDC** as [V23](tsla-v23.md) over 14 complete dates, starting with 200 simulated USDC. Seven dates earned money, five lost money and two had no trades. Only two beat the daily equivalent of 4% annual cash growth, about 0.02149 USDC. Six more dates lacked enough book evidence for a full result.

We kept V23's 30, 60 and 120 second liquidity forecasts and its entry rules. Once a position opened, V24 asked two questions every eligible second.

1. How much could we lose by following the usual exit rule? The model estimates the average loss counting winning outcomes as zero. A warning starts at **8.50 basis points** of the remaining opening value, about 0.017 USDC on a 20 USDC position.
2. Would cancelling the resting orders and selling or buying back the remaining position now save money after costs? An early close requires both a warning and a positive predicted saving.

The model warned about 20 positions. It never predicted a saving at the same time. **Keep the strategy offline.** The stronger result from closing on the warning alone depended on a single trade and still lost money overall.

[Protocol](tsla-v24-protocol.md) · [Frozen model and rules](https://github.com/DocMorphic/lane-z/commit/735ec0a) · [Replay scores](../results/follow-up/tsla-v24/replay/summary.json) · [First warnings and cash reconciliation](../results/follow-up/tsla-v24/review.json)

## Two similar warnings, two different outcomes

Both trades bought 0.050 units. Times are UTC in 2026. The early-sale prices below come from the separate replay that acted on the loss warning alone. Both sales include the delay to cancel, receive confirmation and reach the book.

| Date | Entry | Warning time | Forecast loss | Early sale | Usual sale | Early net USDC | Usual net USDC |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| Dec 16 | 366.27 | 19:40:59 | 8.58 bp | 365.92 | 366.87 | −0.02153 | +0.02597 |
| Dec 23 | 388.53 | 14:52:52 | 8.60 bp | 388.26 | 386.70 | −0.01777 | −0.09576 |

On December 16, closing early locked in a loss before the recovery. On December 23, closing early would have saved 0.07799 USDC. That interval had enough data to verify both outcomes. Other intervals on December 23 were incomplete.

Across the 20 first warnings, an early close helped 9 times and hurt 11. It saved **0.03751 USDC** in total. As a sensitivity check, removing the single December 23 interval changes the saving to **a loss of 0.04048 USDC**. Every first warning can be audited in `first_risk_warnings` in the reconciliation.

## Complete dates and partial evidence

All strategies below shared the same 14 full dates, covering 98 intervals. Each date spans the regular US stock session. Opening counts group partial fills of the same order. Forced exits include aggressive closes triggered by the model or the existing safety rules. Dollar values are in USDC after the modeled costs, except turnover.

| Rule | Wins / openings | Forced exits | Mean loss | Worst opening | Turnover | Net bp of turnover | Net USDC |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| V23, V24 or five seconds after a V24 alert | 12 / 23 | 11 | −0.01877 | −0.03796 | 851.74 | −0.67 | −0.05704 |
| Close on predicted loss alone | 7 / 23 | 17 | −0.01635 | −0.03052 | 851.61 | −1.84 | −0.15634 |
| Stop at the same loss using the latest price | 7 / 23 | 17 | −0.01609 | −0.03052 | 851.62 | −1.98 | −0.16885 |
| Short-term inputs only, with or without V24 | 4 / 11 | 5 | −0.00871 | −0.01714 | 408.29 | −0.26 | −0.01061 |

The warning alone reduced the size of the average loss. It also cut the number of winners from 12 to 7. The main rule earned 0.02086 before costs. Fees of 0.03532 and slippage of 0.04259 consumed that gain. Resting exits contributed +0.01694 after costs and forced exits contributed −0.07399. Both buy and sell quotes were resting together for only **0.066%** of the time, far below the 80% target.

Of 140 scheduled intervals, 133 could be verified for the main rule and both simpler stops. Including those verified portions of incomplete dates changes the ranking.

| Rule | Wins / openings | Forced exits | Mean loss | Worst opening | Net bp of turnover | Net USDC |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| V23 or V24 | 16 / 33 | 16 | −0.02770 | −0.09576 | −2.09 | −0.25557 |
| Close on predicted loss alone | 10 / 33 | 24 | −0.01659 | −0.03052 | −1.79 | −0.21806 |
| Stop at the latest price | 10 / 33 | 24 | −0.01597 | −0.03052 | −1.81 | −0.22039 |

The short-term comparison shared 132 verified intervals with V24. Its +0.02862 USDC there fell to −0.00127 with doubled slippage. It lost 0.00656 on its own 15 complete dates. Incomplete intervals have unknown returns. They do not count as zero.

On September 1, October 1 and December 1, the main rule earned 0.03813 USDC combined. Requiring trades through our price gave the same result. Including prints on the cancellation block gave +0.01919. Cancelling and reposting separately gave **−0.07731**. Doubling the slippage charge on the original fills gave +0.02533. None of the three base dates beat the daily cash hurdle.

## Why the rule stayed silent

The [model](../lane_z/tsla_v24_model.py) uses two ridge regressions. Inputs include recent trades, spread, depth, imbalance, price changes, quote age, time left, acknowledged orders, position age and an estimate of current net value. For each confirmed position we simulate keeping the existing exit rule and separately requesting an immediate close. Their after-cost difference is the target for predicted savings. We weight each continuous long or short position equally across its checks.

| Checks passing each requirement | Training | Original V23 replay |
| --- | ---: | ---: |
| Paired outcomes | 36,115 | 5,012 |
| Forecast loss at least 8.50 bp | 9,198 | 1,728 |
| Positive forecast saving | 47 | 5 |
| Both together | 5 | 0 |

Even during training the rule would have triggered in only two of 203 positions. At high risk in the replay, the most favorable forecast still expected an early close to cost an extra 0.90 bp. Across all paired checks, the model expected an extra cost of 3.57 bp on average. The observed cost was 2.67 bp. These checks cover 32 positions with eligible decisions. Repeated observations of one position do not create independent trades.

| Episode-weighted mean squared error in bp² | Training mean | Simple estimate | Model |
| --- | ---: | ---: | ---: |
| Loss if we wait | 137.42 | 59.19 | 73.16 |
| Saving from closing early | 99.78 | 106.43 | 100.77 |

Estimating loss from the latest received crossing price beat the model. For exit savings, the model beat a zero estimate but lost to the constant training average. Neither forecast cleared both comparisons. We kept the original threshold unchanged. A useful next experiment would compare moving the resting exit closer to the market with waiting or crossing immediately. It would need to account for losing queue priority, fees and fills during cancellation.

## Evidence and limits

* The [protocol](https://github.com/DocMorphic/lane-z/commit/d645086) preceded fitting. We reconstructed V20's less selective orders on 28 April–June archive dates to obtain more positions. These retrospective histories include dates before V20's own fitting cutoff. We excluded 454 checks in unresolved intervals and 14 unavailable immediate exits. The 8.500665 bp cutoff is the weighted 75th percentile of training predictions.
* The 20 September–December dates were already used in earlier experiments. This is historical paper research. A fresh forward result remains unknown. Both original V23 ledgers reproduced on every date. No additional clock repairs were needed. All 5,012 checks in completed baseline intervals had a resolved alternative. Another 99 checks occurred in incomplete intervals. The replay makes decisions before knowing whether an interval will finish.
* Orders and cancellations travel for 500 ms and reach the next observed block. Reports take another 500 ms. The market feed has a 419 ms minimum delay. Safety exits always take priority. The [immediate-close simulation](../lane_z/tsla_v24_branch.py) includes fills during cancellation, then uses confirmed remaining size and historical depth. The accounting matches the oldest open quantity first. Multiple attempts at an aggressive exit share the ledger's blended execution price. Queue position and how the market would react to our own orders remain uncertain.
* We used 0.3 bp maker fees, 0.9 bp taker fees and 0.5 bp slippage per leg for continuity. These are simulation assumptions. See Hyperliquid's [order priority](https://hyperliquid.gitbook.io/hyperliquid-docs/hypercore/order-book) and [fee schedule](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees).

## Reproduce

The published pairs and simulated ledgers support an offline refit, decision checks and independent cash reconciliation. No credentials or raw market downloads are required for these checks.

```sh
python -m lane_z.tsla_v24_review
python -m unittest discover -s tests -p 'test_tsla_v24*.py'
```

With the [V23 archive inputs](tsla-v23.md#reproduce), use unused output directories to repeat the training and replay. Replay loads the pinned model. Each daily ledger contains `shadow` checks on the unchanged V23 positions, `decisions` for V24 and `runs` for the simulations. Unchanged controls reference the V23 ledgers. The training and replay runs each reproduced byte for byte locally.

```sh
python -m lane_z.tsla_v24_train --workers 4 --output-dir data/v24-check/fit
cmp data/v24-check/fit/model.json results/follow-up/tsla-v24/model.json
cmp data/v24-check/fit/pairs.json.gz results/follow-up/tsla-v24/pairs.json.gz
python -m lane_z.tsla_v24 --workers 4 --output-dir data/v24-check/replay
diff -rq data/v24-check/replay results/follow-up/tsla-v24/replay
```
