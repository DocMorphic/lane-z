# Can an early warning protect a resting TSLA quote?

**The model identified the riskier side, but widening that quote lost money.** At 500 ms, V17 lost 2.37 USDC on the three V16 comparison dates. V16 lost 2.26 USDC. All nine complete dates across the wider study were negative. Four dates had insufficient evidence for daily P&L. These are historical simulations of Hyperliquid's xyz:TSLA perpetual on fixed paper capital of 200 USDC.

[Plan fixed before fitting](https://github.com/DocMorphic/lane-z/commit/6351378) · [Frozen model and replay](https://github.com/DocMorphic/lane-z/commit/9d16cc8) · [Signal and trading results](../results/follow-up/tsla-v17/replay/summary.json)

## What changes during the day

Suppose TSLA is at 400 and we hold no position. [V16](tsla-v16.md) normally bids 399.80 and offers 400.20. If the warning points to buyers pushing the price up, V17 moves the sale price to 400.40. It keeps the bid at 399.80. We can still sell at the old price before the cancellation arrives. An opposite-side control instead lowers the bid to 399.60 and keeps the original offer.

The [model](../lane_z/tsla_v17_signal.py) learns which side faces a particular risk. For a sale, an aggressive buyer must trade above the original flat offer between 0.5 and 2.5 seconds after the decision. Five seconds after the decision, the exchange midpoint must still be above that offer. The bid rule is symmetric. The forecast measures this event at hypothetical prices. A real order might sit at a different price because of inventory or queue priority.

The [training dates](../results/follow-up/tsla-v17/model.json) were April 1, May 1, June 1 and July 1. We had 82,613 usable seconds with 1,080 adverse events across 165,226 side observations. We excluded 2,038 seconds with unknown outcomes from fitting. The model uses received prices, displayed sizes, quote age and aggressive buying and selling over the last few seconds. Both quotes and trades have a 419 ms minimum receipt delay, using a November recording as a timing assumption even on earlier dates. Later archive receipts remain late. The 1.345% warning threshold is the training 90th percentile of the larger of the two scores.

## Did the warning predict anything?

| Market observations | Warnings with known outcome | Adverse on warned side | On opposite side | Per side without warning |
| --- | ---: | ---: | ---: | ---: |
| September, October and December 1 | 4,021 | 176 (4.38%) | 80 (1.99%) | 0.46% |
| December 7–11 | 11,646 | 792 (6.80%) | 399 (3.43%) | 0.89% |
| December 14–18 | 8,117 | 590 (7.27%) | 297 (3.66%) | 0.58% |

The apparent advantage is relative. On the first three dates, the warned side was 2.2 times as likely to experience the adverse event as the other side. Even so, over 95% of warnings did not see that event on the flagged side. The forecast pointed to only 176 of 789 adverse observations overall. The replay could consider a wider price at 2,549 of 4,021 warnings because other orders were awaiting confirmation or risk controls intervened. Normal replacement tolerance still applies.

These counts include all eligible seconds, even in intervals that could not be fully traded. The weekly groups respectively had 88 and 178 unknown five-second marks, including five and four warnings. Overlapping forecast windows can describe the same price move. [Research on cancellation latency](https://arxiv.org/abs/1610.00261) motivates checking execution separately.

## What it cost

| Three comparison dates at 500 ms | Two-sided coverage | Maker orders with fills | Turnover USDC | Net USDC | Net per 10,000 traded |
| --- | ---: | ---: | ---: | ---: | ---: |
| V16 unchanged | 88.27% | 547 | 13,177 | −2.26 | −1.72 |
| Widen warned side | 88.58% | 439 | 10,724 | −2.37 | −2.21 |
| Widen opposite side | 88.34% | 503 | 12,096 | −2.27 | −1.88 |

V17 saved 0.13 USDC on positions closed by forced orders. Positions closed with another resting quote lost an additional 0.23 USDC using [oldest-lot-first accounting](../lane_z/tsla_v16_review.py). Gross loss was 1.361 USDC before 0.468 in fees and 0.536 in slippage. The 200 USDC account needed to earn 0.0215 USDC per day to beat the 4% annual cash benchmark.

The three daily net results were −0.43, −0.48 and −1.45 USDC. The unchanged V16 control reproduced every original order and fill. With the new warning, one-second travel lost 2.30 USDC and two-second travel lost 2.89. At 500 ms, requiring trades strictly through the price lost 2.39, including cancellation-block trades lost 2.40, waiting an extra block lost 2.40 and doubling slippage lost 2.90. Separate cancellation and reposting lost 1.82 and reduced two-sided coverage to 78.62%. The refreshed-book stress lacked a timely September observation and has no three-day total.

## Additional December weeks

Each 09:35–15:55 New York session contains seven independent intervals between funding boundaries. The additional weeks use the [archived periodic snapshots and trades](tsla-v11.md). We compared only intervals completed by all three paths. No full-week profit is assigned.

| Matched intervals only | V16 net USDC | Warning net USDC | Opposite net USDC |
| --- | ---: | ---: | ---: |
| December 7–11, 31 of 35 | −13.02 | −10.59 | −10.76 |
| December 14–18, 32 of 35 | −9.37 | −9.34 | −10.00 |

December 7, 9, 11 and 17 lacked reliable books at placement or complete exit evidence. On the remaining dates the warning lost 2.43, 1.57, 2.56, 1.66, 1.43 and 2.56 USDC respectively on December 8, 10, 14, 15, 16 and 18. None of these dates is a forward test. Other experiments had already used these archives.

## Could we keep a quote that helps us exit?

This [follow-up](https://github.com/DocMorphic/lane-z/commit/1c773fe) was chosen after seeing the results. We reused the saved warnings and changed one thing. When already long, keep the normal V16 offer even if the model warns about selling. When short, keep the normal bid under a buying warning. The decision uses the position known after the acknowledgment delay. A full fill can reverse a small position.

On the first three dates 426 of 2,549 actionable warnings concerned a side that could reduce inventory. [Keeping that side closer](../results/follow-up/tsla-v17/inventory/summary.json) lost 2.385 USDC against 2.366 for V17. Losses on forced closes fell by 0.105, while losses on resting closes increased by 0.124. Loss per 10,000 traded improved from 2.21 to 2.10. On matching complete intervals the follow-up lost 11.09 versus 10.59 in the first December week and 9.19 versus 9.34 in the second. It completed December 11 as well, losing 2.15 USDC that day. All ten complete follow-up days lost money.

The primary decision remains **failed**. Keep the strategy offline. A more useful forecast would compare the expected after-cost value of leaving an actual order in its current place in line against canceling and reposting. That requires modeling fills while the cancellation is in flight, missed profitable trades and the cost of closing whatever position remains. The market event predicted here omits all three.

## Reproduce

The [replay](../lane_z/tsla_v17.py) uses the [V16 timing and cost assumptions](tsla-v16.md#evidence-and-limits), including 0.3 bp maker fees, 0.9 bp taker fees and 0.5 bp slippage per leg. Historical prints cannot establish exact queue position or how live traders would respond to our orders. The model mirrors bids and offers, caps midpoint returns at 25 bp in either direction and uses zero return for a missing lagged quote. The risk threshold is fixed across all test dates.

Check the saved forecasts, original control ledgers, fill accounting, interval comparisons and verdict without market data.

```sh
python -m unittest discover -s tests -p 'test_tsla_v17*.py'
```

With the [V16 input files](tsla-v16.md#reproduce) and [December archives](tsla-v11.md), choose unused output paths. The first command fits a local copy. The replay verifies the published model hash. The inventory diagnostic verifies and uses the published replay. Add `--download` to either replay command only if public clock evidence is missing.

```sh
python -m lane_z.tsla_v17_train --output data/v17-model.json
python -m lane_z.tsla_v17 --workers 4 --output-dir data/v17-replay
python -m lane_z.tsla_v17_inventory --workers 4 --output-dir data/v17-inventory
```
