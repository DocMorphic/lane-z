# What is a resting TSLA order worth after costs?

**V18 lost 0.887 USDC on the three comparison dates at 500 ms.** It lost less than V16 or V17. Simply quoting farther away on both sides earned 0.325 USDC on the same dates, then lost on every one of the ten complete later dates. We have no consistent profit. These are historical simulations of Hyperliquid's xyz:TSLA perpetual on 200 USDC of fixed paper capital.

[Plan fixed before fitting](https://github.com/DocMorphic/lane-z/commit/3d40c43) · [Frozen model](../results/follow-up/tsla-v18/model.json) · [Replay fixed before scoring](https://github.com/DocMorphic/lane-z/commit/e556b9f) · [All results](../results/follow-up/tsla-v18/replay/summary.json)

## A concrete decision

With no inventory and a midpoint of 400, our normal prices are 399.80 to buy and 400.20 to sell. For the bid we compare buying at 399.80, buying at 399.60 and pulling that bid for one check. For the offer we compare 400.20, 400.40 and pulling that offer. The other side follows the normal rule during each comparison. Pulling is a reference for estimating the value of an order. The trading rule continues trying to quote both sides.

At an eligible check, V18 predicts how much the normal and wider prices on each side will add to net cash compared with temporarily pulling that side. It widens the one side with the largest positive estimated improvement. On ties, or when neither adjustment is an improvement, it uses both normal targets. A small price change may leave an old order in line. Current inventory shifts the targets as in [V16](tsla-v16.md).

## Results after fees and slippage

| Three comparison dates | Net USDC | Net per 10,000 traded | Turnover USDC | Filled maker orders | Both prices resting |
| --- | ---: | ---: | ---: | ---: | ---: |
| V16, inventory adjustment | −2.264 | −1.72 | 13,177 | 547 | 88.27% |
| V17, adverse move warning | −2.366 | −2.21 | 10,724 | 439 | 88.58% |
| V18, estimated order value | −0.887 | −1.44 | 6,170 | 267 | 89.68% |
| Always widen both sides | +0.325 | +1.44 | 2,250 | 85 | 89.25% |

| Session and ledger | V18 net USDC | Always wide net USDC | Filled orders on wide quotes |
| --- | ---: | ---: | ---: |
| [September 1](../results/follow-up/tsla-v18/replay/2026-09-01.json.gz) | −0.004 | +0.241 | 14 |
| [October 1](../results/follow-up/tsla-v18/replay/2026-10-01.json.gz) | −0.133 | +0.108 | 15 |
| [December 1](../results/follow-up/tsla-v18/replay/2026-12-01.json.gz) | −0.750 | −0.025 | 56 |

V18 lost 0.328 USDC gross, then paid 0.251 in fees and 0.309 in slippage before rounding. Matching the oldest open quantity first, positions closed by resting orders lost 0.546 net and those closed by forced exits lost 0.341. The model widened a side at 42,189 of 43,172 actionable checks. It sent 35,297 individual cancellation requests, over twice the 15,784 for always-wide quoting. Frequent changes can cost queue priority and leave earlier quotes exposed during cancellation. We did not isolate a causal cost per cancellation.

## Why better individual decisions still lost money

On the three comparison dates we replayed 52,528 decisions from the original V16 order states. V18 would widen a side in 50,920 cases. For 37,175 of those (73.0%), it estimated that both the normal and wider choices on that side were worth less than pulling for a check.

| Mean per selected comparison in millionths of a USDC | Predicted | Replayed |
| --- | ---: | ---: |
| Normal quote versus pull | −95.51 | −59.27 |
| Wider quote versus pull | −5.77 | −11.43 |
| Improvement from widening | +89.74 | +47.84 |

Widening helped in 1,313 comparisons, hurt in 987 and had no effect in 48,620. The gain per decision was about half what the model predicted. **Both prices underperformed the temporary pull on average.** Each comparison changes only one decision. The windows overlap and the starting state comes from V16. Adding these numbers up would double-count trades. Only the full simulation follows the positions and orders that repeated V18 decisions produce.

## Other December sessions

V18 had five fully verifiable days out of 16. The two additional complete days were December 10 (−0.948 USDC) and 16 (−0.699). A stale or missing book at placement or an unresolved inventory exit prevented full results on eleven dates. The always-wide rule had 13 complete days. Its ten complete dates after December 1 lost 6.413 USDC combined. The dates with missing outcomes differ by strategy.

Each funding interval starts and ends flat. Below we compare only intervals that completed for all four strategies. Each row is a partial-period diagnostic. No full-week profit is assigned.

| Matched intervals only | V16 USDC | V17 USDC | V18 USDC | Always wide USDC |
| --- | ---: | ---: | ---: | ---: |
| December 7–11, 28 of 35 | −12.93 | −10.40 | −6.90 | −3.80 |
| December 14–18, 25 of 35 | −8.89 | −8.95 | −5.57 | −2.83 |
| December 21–23, 11 of 21 | −2.87 | −2.14 | −1.45 | −0.16 |

The two-sided coverage check passed on all three original dates. V18 missed the required daily cash hurdle of 0.0215 USDC (4% annual growth), including before the tougher execution tests. Wider prices had fewer fills and less turnover. Quoting farther away was insufficient to produce a repeatable profit.

## Execution stress and second archive

The always-wide result prompted a [separate historical check](../results/follow-up/tsla-v18/wide/summary.json). The rule starts 0.10% away from the midpoint on both sides, with the original inventory adjustment, round-out and replacement tolerance.

| Net USDC on the original three dates | V18 | Always wide |
| --- | ---: | ---: |
| 500 ms order travel | −0.887 | +0.325 |
| 1 second | −1.075 | +0.310 |
| 2 seconds | −1.982 | −0.706 |
| 500 ms, require trades strictly through the limit | −0.949 | +0.325 |
| 500 ms, include cancellation-block trades | −0.878 | +0.442 |
| 500 ms, wait another block | −0.807 | +0.427 |
| 500 ms, confirm cancellations before reposting | −1.687 | −0.422 |
| 500 ms, double slippage | −1.196 | +0.212 |

The original simulation assumes cancellation and replacement can happen in the same block. Waiting for confirmation changed the sign of the fixed wide rule's result. The refreshed-book stress could not verify all intervals. The separate [CryptoHFTData](https://www.cryptohftdata.com/exchanges/hyperliquid) reconstruction at 500 ms used snapshots, trade prints and AWS block times on the same dates. It lacked sufficiently recent books at some order arrivals in every September and October interval. Only six of the 21 intervals completed on both feeds, all on December 1. Those six lost 0.029 USDC on the original feed and 0.828 on the second. This leaves both winning days unconfirmed by the second quote source.

## Did the one-second result repeat?

The wide control at one second earned 0.074, 0.115 and 0.121 USDC respectively on the three original dates. Each beat the daily cash allowance even at twice the slippage. We then [checked all thirteen later sessions](../results/follow-up/tsla-v18/confirmation/summary.json) without changing the rule. **The eight complete later dates lost 4.942 USDC combined.** Only December 16 and 22 earned money, about 0.035 and 0.036 USDC. Neither beat cash with double slippage. Five sessions had unresolved orders or positions. The complete dates differ between speeds, so the two totals do not establish which speed is better.

To isolate discrepancies between trade records we also replaced only the prints on the three original dates while retaining the original quote and block feeds. All 42,532 original trades during the session matched by time, side, price and quantity with multiplicity. The second archive had six additional prints. Replacing prints left each daily result unchanged at both speeds. The missing evidence concerns the quotes available at execution. The measured gain did not persist across dates, so the result does not justify a live or forward deployment.

## Methods and limits

Training used May 1, May 4–8 and June 1 only. Of 131,740 eligible checks we retained 131,644 complete five-way comparisons. We withheld all five outcomes for the other 96 because of uncertain arrival, book or exit evidence. On May 1 and June 1, additional best quotes enter only simulated execution. The other five sessions use periodic snapshots. A mirrored [ridge regression](../lane_z/tsla_v18_value.py) estimates two values per side from the received book, trade flow and acknowledged inventory and orders. It cannot see the simulation's estimate of volume ahead.

Each [simulation branch](../lane_z/tsla_v18_branches.py) copies the original orders, partial sizes, displayed queue ahead and position. The chosen action changes only the first check. Subsequent checks run V16. After five seconds, or earlier near the end of a funding interval, the first available check requests cancellation. Fills in transit still count. After confirmation the replay closes remaining inventory with the usual marketable limit and retry rules. Every alternative must end flat. Subtracting net cash from the corresponding pull removes the common starting position's value. Queue position and market impact remain uncertain in historical data.

We kept [V16 timing and costs](tsla-v16.md#evidence-and-limits), including a 419 ms minimum market-data delay, block waits, 500 ms acknowledgments, 0.3 bp per maker fill, 0.9 bp per taker fill and 0.5 bp slippage per leg. These are assumptions. [Actual fees](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees) depend on account and market settings. The November delay sample is applied retrospectively. All dates had appeared in previous research, including the three late December dates in V4. No live or forward trading took place.

## Reproduce

From the repository root with the project environment, inspect the published ledgers without raw data.

```sh
python -m lane_z.tsla_v18_review
python -m unittest discover -s tests -p 'test_tsla_v18*.py'
```

The V18 files contain the 500 ms decisions as ordered arrays of decision time in UTC microseconds, known position in lots, normal and wider bid estimates, normal and wider offer estimates, then chosen side (1 bid, −1 offer, 0 unchanged). The separate short comparisons contain time, the four estimates and the four measured differences in the same order. On the 13 dates shared with V17 the replay verifies V16 and V17 orders and fills against [their saved ledgers](../results/follow-up/tsla-v17/replay/summary.json) before referencing them. It saves fresh controls on December 21–23.

To regenerate, use the [V16](tsla-v16.md#reproduce), [V13](tsla-v13.md), [V17](tsla-v17.md#reproduce) and V4 December archives. Supply unused output paths. The data command fetches only missing public late-December block clocks. The model command fits a local copy. Evaluation verifies the published model hash. The wide control check requires the published V18 results and fetches missing public September and October snapshots, trades and clocks. Omit `--download` for cached runs.

```sh
python -m lane_z.tsla_v18_data --download
python -m lane_z.tsla_v18_train --workers 4 --download --output data/v18-fit.json
python -m lane_z.tsla_v18 --workers 4 --download --output-dir data/v18-play
python -m lane_z.tsla_v18_wide --workers 3 --download --output-dir data/v18-wide
python -m lane_z.tsla_v18_confirmation --workers 4 --download --output-dir data/v18-later
```
