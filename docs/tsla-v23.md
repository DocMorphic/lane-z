# Can 30–120 second liquidity forecasts find profitable TSLA orders?

**V23 predicted displayed size more accurately at all three horizons, but the orders lost money.** On the 14 complete historical dates, 23 orders opened positions and 12 earned money. The average winner made 0.01245 USDC. The average loser cost 0.01877. Trading earned 0.02086 before modeled costs. Fees of 0.03532 and slippage of 0.04259 left **−0.05704 USDC** on 200 simulated USDC. The rule without the longer forecasts lost 0.01061 on the same dates.

Seven days were positive, five negative and two had no trades. Only two beat the daily equivalent of 4% annual cash growth. Six more dates lacked enough book evidence for full-day P&L. This is a historical paper experiment. It stays offline.

[Protocol](https://github.com/DocMorphic/lane-z/commit/8bbd4b4) · [Frozen liquidity fit](https://github.com/DocMorphic/lane-z/commit/6fd7f35) · [Frozen order models and rules](https://github.com/DocMorphic/lane-z/commit/dcca60c) · [Session scores](../results/follow-up/tsla-v23/replay/summary.json) · [Cash reconciliation](../results/follow-up/tsla-v23/review.json)

## What the model predicts

At each eligible second, estimate how far the best bid and ask will move and how much size will be displayed at those two prices 30, 60 and 120 seconds **after the proposed order reaches the exchange**. The forecast is made before sending. Future arrival data is used only for scoring. The best price itself may change, so the size ratio describes the quantity at the best price at each endpoint. The archive cannot identify individual market makers or hidden liquidity.

On each new or replacement [V20](tsla-v20.md) order while flat, the second model estimates three quantities.

* The probability that this submission fills enough to open exposure.
* The probability that the opening quantity earns money after all closing costs, conditional on opening.
* The expected net result if the order opens exposure, including both wins and losses.

Multiply the first two probabilities to get the chance of a profitable opening per submission. Multiply the first probability by the third estimate to get expected net return per submission. V23 requires a positive expected return and a profitable-opening probability of at least **0.09327%**, the training base rate. It keeps existing orders within the 2 bp replacement tolerance. A veto cancels a stale quote without replacing it. The old order can fill in transit. We stop sending new or replacement entries 121 seconds before the closing guard, leaving room for the longest horizon and the maximum modeled time to reach a block. All V20 inventory protection and safety exits remain in place. Forecast lengths do not prescribe how long to hold a position.

For the [first approved proposal](../results/follow-up/tsla-v23/example.json) on September 1, the paper strategy bid 355.72 for 0.050 units. The model assigned a 0.406% opening chance and a 67.6% chance of winning if filled. The chance of **both** was just 0.274%. It expected only 0.00000835 USDC net per submission. The bid did not open a position.

## What was predictable?

We compared each forecast with assuming no change and with a regression using only the latest received size on the same side. The table shows mean squared errors pooled over the bid and ask. Lower is better. Price errors use squared basis points and size errors use squared log ratios. Overlapping forecast windows can describe the same market move.

| Horizon | Verified seconds | Price, unchanged | Price, size only | Price, V23 | Size, unchanged | Size, size only | Size, V23 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 30 s | 432,447 | 49.494 | 49.484 | 49.699 | 4.932 | 4.714 | 4.681 |
| 60 s | 428,163 | 101.126 | 101.109 | 101.358 | 5.020 | 4.776 | 4.744 |
| 120 s | 419,777 | 201.275 | 201.248 | 201.661 | 5.065 | 4.806 | 4.781 |

For displayed size, V23 beat both baselines on each of the 20 dates at each horizon. The gain over the size-only fit was small, **0.53–0.70%**. Size direction accuracy rose from 53.4% at 30 seconds to 54.7% at 120 seconds, counting unchanged sizes in the denominator. The price forecasts beat both baselines on only two, three and four dates respectively.

## Which orders made money?

First we scored every eligible proposal on the original V20 path before applying any veto. The 102,780 submissions in completed intervals included 28 post-only rejections. Of 196 orders that opened positions, 70 earned money. The model predicted a profitable opening on 0.113% of submissions on average. The observed rate was **0.068%**.

| Error on the same V20 proposals | Constant training average | Without long forecasts | V23 |
| --- | ---: | ---: | ---: |
| Opening probability, Brier | 0.00190365 | 0.00189824 | 0.00189786 |
| Win probability given opening, Brier | 0.23008 | 0.24613 | 0.25909 |
| Profitable opening probability, Brier | 0.00068067 | 0.00068039 | 0.00068091 |
| Expected net bp per proposal, squared error | 0.58236 | 0.58206 | 0.58195 |
| Net bp given opening, squared error | 288.47 | 282.50 | 291.17 |

V23 slightly improved the opening and expected net errors. Its profitable-opening probabilities scored worse than either baseline. Ranking by that probability alone put 17 winners in the top 10% of proposals, along with 30 other opening orders. Those 47 positions together lost 0.43376 USDC.

The full entry rule would have approved 13,384 of the original proposals. Of these, 27 opened and 11 won, losing 0.11332 USDC collectively. After applying vetoes in the actual paper replay, later orders and inventory changed. Across **all 133 complete intervals** it submitted 16,445 eligible orders. Six were rejected, 33 opened and 16 won. The rule predicted a 0.293% profitable-opening rate on these submissions and realized 0.097%. The average winner earned 0.01346 USDC while the average loser cost 0.02770. Resting exits contributed +0.00770 and forced exits −0.26327 for **−0.25557 USDC**. This includes verified portions of incomplete dates, separately from the 14 full dates above.

## Comparing like periods

The two rules with and without the long forecasts shared 14 complete dates, the most direct comparison for this question. V23 turned over 851.74 USDC and lost 0.67 per 10,000 traded. The version without the long forecasts turned over 408.29 and lost 0.26 per 10,000. V23 had both sides resting for only 0.066% of those sessions.

For a comparison including every control, nine dates and 121 intervals had complete evidence for all six policies. Each column below has its own common denominator. The 121 intervals include periods from incomplete days and periods with no trades.

| Rule | Nine shared dates, net USDC | 121 intervals, net USDC | Turnover on 121 intervals | Net per 10,000 traded |
| --- | ---: | ---: | ---: | ---: |
| V23 with long forecasts | +0.01674 | −0.28742 | 1,180.58 | −2.43 |
| Without long forecasts | −0.03972 | −0.00323 | 558.58 | −0.06 |
| Random thinning | −0.19014 | −0.59808 | 2,043.11 | −2.93 |
| V20 | −0.49754 | −1.82784 | 7,443.43 | −2.46 |
| V21 | +0.01775 | −0.02355 | 267.48 | −0.88 |
| V22 | −0.59672 | −2.11569 | 8,469.06 | −2.50 |

The initial September 1, October 1 and December 1 dates earned +0.03813 USDC combined. All three were positive but each missed the daily 0.02149 USDC cash benchmark. Strict trade-through gave the same total, including cancellation-block trades gave +0.01919 and doubling slippage gave +0.02533. Requiring separate confirmation before reposting turned it into a loss of 0.07731. The 14 full dates together lost 0.09963 with doubled slippage. December 2, 7, 17, 18, 21 and 23 have no V23 daily total because of book gaps.

## Method and limitations

* [Liquidity fit](../lane_z/tsla_v23_liquidity.py) used nine April sessions, with 196,295 usable seconds at 30 s, 194,334 at 60 s and 190,486 at 120 s. [Trailing features](../lane_z/tsla_v23_features.py) include top-of-book order flow, size relative to recent quotes, price movement, spread, revisions and valid coverage. Available history can be shorter at the session start. Work on [order flow imbalance](https://arxiv.org/abs/1011.6402) motivates looking at changes in the displayed book.
* Receipt-time features and retrospective targets are separate. A 419 ms delivery floor applies to quotes and trades. The model uses a shared ridge fit across mirrored sides for each horizon. Training caps price changes at ±100 bp and log size ratios at ±8. Evaluation uses unclipped outcomes. Size multipliers in the example are exponentiated forecasts of log ratios, a geometric measure.
* [Order fit](../lane_z/tsla_v23_train.py) used the next 19 May–June sessions with the frozen April model. V20 was trained through June 1 and was used retrospectively to recreate those orders. We verified the original opening labels before fitting. Among 58,971 eligible proposals, 145 opened positions and 55 earned money. The random comparison used the 13.15% training acceptance rate. Replay outcomes use the same 20 previously studied September–December 2026 sessions, held out from fitting. These dates are not fresh forward observations.
* The [order models](../lane_z/tsla_v23_model.py) use logistic regression for opening and conditional profit, with ridge regression for conditional net bp. The short-input comparison removes the liquidity forecasts and keeps the same eligibility, fitting method and thresholds. Inputs to the long model include predicted bid and ask changes and size ratios for each horizon. The forecast score excludes unresolved intervals and the scheduled final window. Raw decision counters also include checks before an interval later failed.
* The simulated 0.050-unit order travels for 500 ms and reaches the next observed block. Acknowledgments and cancellations retain the original delay. The simulator follows [price-time priority](https://hyperliquid.gitbook.io/hyperliquid-docs/hypercore/order-book) using visible queues and recorded trades. Exact queue priority and the effects of adding our orders are unknown. We kept fees of 0.3 bp maker and 0.9 bp taker plus 0.5 bp slippage per leg. [Actual fees](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees) depend on volume and market settings.
* We match quantities oldest first. Only the opening portion of a reversal owns the subsequent P&L. Partial fills share the original prediction and we divide by the proposed notional known at send time. Sixteen additional verified block timestamps were shared by the trading policies. All three historical controls reproduced the original ledgers before and after the timing updates. The liquidity and original V20 order forecast scores retain the frozen comparison clocks.

## Reproduce

From the repository root, the published [ledger review](../lane_z/tsla_v23_review.py) and synthetic tests need no market download or credentials. In each compressed ledger, `shadow` stores the eligible V20 proposals and `entries` stores V23 submissions. Each row gives send time in UTC microseconds, side (+1 buy, −1 sell), proposed price, opening flag, net USDC, net bp, full and short predictions, and the two approval flags. Each prediction contains the opening probability, conditional win probability and conditional net bp.

```sh
python -m lane_z.tsla_v23_review
python -m unittest discover -s tests -p 'test_tsla_v23*.py'
```

With the [V21 and V22 archive inputs](tsla-v22.md#reproduce) and new output paths, the following commands regenerate the results. Each stage loads the pinned upstream fit. Add `--download` to replay only if public block timing evidence is missing. To inspect another paper decision, change the example's day, path or zero-based index.

```sh
python -m lane_z.tsla_v23_liquidity --workers 4 --output data/v23-check/liquidity.json
cmp data/v23-check/liquidity.json results/follow-up/tsla-v23/liquidity.json
python -m lane_z.tsla_v23_train --workers 4 --output data/v23-check/model.json
cmp data/v23-check/model.json results/follow-up/tsla-v23/model.json
python -m lane_z.tsla_v23 --workers 4 --output-dir data/v23-check/replay
diff -rq data/v23-check/replay results/follow-up/tsla-v23/replay
python -m lane_z.tsla_v23_example --day 2026-09-01 --path entries --index 0
```
