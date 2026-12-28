# When should a TSLA quote return?

**V20 lost 0.612 USDC after costs on 11 complete historical sessions.** Two days earned money and nine lost money. Nine more had missing book evidence. The 187 resting orders with fills on complete days produced a gross loss of 0.152 USDC including the cost of crossing the spread on forced closes. Modeled fees added 0.222 and slippage added 0.238 to the loss. Doubling slippage took the loss to 0.849.

The new rule learned to quote again after stepping away. Once a position is confirmed, it pulls the side that adds exposure and tries to keep a correctly sized exit quote available. On the **nine dates both versions completed**, losses fell from 2.605 USDC for V19 to 0.503 for V20. V20 still missed the cash benchmark and the original goal of quoting both sides throughout the session. It stays offline.

[Protocol fixed before fitting](tsla-v20-protocol.md) · [Frozen model and rules](https://github.com/DocMorphic/lane-z/commit/2ec4c78) · [Session and interval results](../results/follow-up/tsla-v20/replay/summary.json) · [Exit triggers](../results/follow-up/tsla-v20/exits.json)

## The same trading periods

Comparing the same intervals matters because the two models ran into gaps on different days. We matched periods that both finished with no position, including periods with no trades. These partial results include verified intervals from incomplete days. They are separate from the complete-day totals above.

| 2026 sessions | Matched intervals | V19 net USDC | V20 net USDC | V19 net per 10,000 traded | V20 net per 10,000 traded |
| --- | ---: | ---: | ---: | ---: | ---: |
| Sep 1, Oct 1, Dec 1 | 21 / 21 | −0.408 | −0.156 | −1.87 | −1.26 |
| Dec 7–11 | 32 / 35 | −2.537 | −0.698 | −4.71 | −3.44 |
| Dec 14–18 | 30 / 35 | −1.175 | −0.593 | −3.42 | −2.93 |
| Dec 21–23 | 16 / 21 | −0.091 | −0.113 | −0.98 | −1.50 |
| Extra dates, Nov 30 and Dec 2–4 | 26 / 28 | −1.020 | −0.347 | −2.91 | −2.24 |
| **All matched** | **125 / 140** | **−5.232** | **−1.908** | **−3.39** | **−2.51** |

Turnover fell from 15,435 to 7,598 USDC across these intervals. V20 improved the loss per dollar traded in four of the five groups. It did worse on the last December group, where none of the three dates could be fully scored. We verified an additional 76 block times across nine dates. The original V19 orders and fills matched exactly on all 16 shared dates.

For the comparison of all five rules, 96 intervals had complete evidence for every rule. V20 lost 1.561 USDC. Retraining alone lost 2.236, the inventory rule alone lost 3.980 and V19 lost 5.001. Always quoting both sides when flat with the new protection lost 7.265. That version traded 24,148 USDC and had both prices resting 75.14% of the time. V20 traded 6,626 USDC and quoted both sides 16.23% of the time.

| Daily V20 net USDC | Complete dates | Book gaps, unscored |
| --- | --- | --- |
| Original three | Sep 1 −0.008, Oct 1 −0.077, Dec 1 −0.071 | None |
| Dec 7–11 | Dec 10 −0.101, Dec 11 −0.154 | Dec 7, 8, 9 |
| Dec 14–18 | Dec 14 −0.018, Dec 15 −0.146, Dec 16 +0.037, Dec 17 +0.032 | Dec 18 |
| Dec 21–23 | None | Dec 21, 22, 23 |
| Extra dates | Nov 30 −0.015, Dec 4 −0.091 | Dec 2, 3 |

## Original comparison dates

With the new forecasts and position limits, net paper P&L was −0.008 USDC on [September 1](../results/follow-up/tsla-v20/replay/2026-09-01.json.gz), −0.077 on [October 1](../results/follow-up/tsla-v20/replay/2026-10-01.json.gz) and −0.071 on [December 1](../results/follow-up/tsla-v20/replay/2026-12-01.json.gz). These were the only three dates with execution stresses.

| 500 ms rule | Net USDC | Net per 10,000 traded | Maker orders filled | Both sides resting | Time holding without exit quote |
| --- | ---: | ---: | ---: | ---: | ---: |
| V19 unchanged | −0.408 | −1.87 | 87 | 7.48% | 49.03% |
| V19 plus inventory protection | −0.419 | −2.02 | 92 | 5.49% | 3.13% |
| Retrained model alone | −0.280 | −2.12 | 47 | 25.26% | 51.36% |
| **V20 with both changes** | **−0.156** | **−1.26** | **42** | **24.75%** | **3.36%** |
| Always quote both sides when flat, with protection | −0.686 | −2.07 | 126 | 82.42% | 1.23% |

The final column divides time with no resting quote that could reduce inventory by time holding a position. Total time holding fell from 101.6 minutes under V19 to 36.1 under V20. The continuous version was the only one to exceed 80% two-sided coverage in aggregate, and it lost the most on these three dates.

V20 lost 0.0305 USDC before trading costs and paid 0.0639 in fees and 0.0619 in slippage. Strict trade-through fills produced −0.156 net. Counting trades in the cancellation block gave −0.259. Waiting for cancellation confirmation before replacing a changed order gave −0.325. Doubling slippage gave −0.218. All used 500 ms travel.

## Where the losses came from

On these three dates 14,988 quotes returned to the book after a decision to stay out, and 24 filled at least partially. We count a return when the prior eligible check while flat withdrew or skipped that side, and the next check in the same interval was flat with that side absent and posted a new accepted quote. Positions opened by these quotes lost 0.181 USDC net. Other entries earned 0.025 USDC. We assign closing costs to the oldest open quantity first.

Grouping the same trades by exit, resting closes lost 0.007 USDC and forced closes lost 0.1495 USDC. The [exit audit](../results/follow-up/tsla-v20/exits.json) replayed the saved strategy and required identical decisions, orders and fills. Of 24 forced closes, 18 followed a received price older than two seconds and lost 0.140 USDC. The other six followed a spread over five basis points and lost 0.010. This breakdown describes the exits that happened. It cannot say whether holding through unreliable quotes would have made money.

Across **all 11 complete dates**, 106 of 48,118 returning orders filled at least partially. Positions opened on those returns lost 0.578 USDC net. All other entries lost 0.033. The following table groups the same P&L by closing method. Both legs' costs belong to the matched position.

| How exposure closed | Units | Net USDC |
| --- | ---: | ---: |
| Resting quote | 2.803 | +0.109 |
| Spread above 5 bp, 30 exits | 1.440 | −0.319 |
| Price older than 2 seconds, 30 exits | 1.471 | −0.178 |
| Time boundary, 10 exits | 0.550 | −0.217 |
| Small residual, 4 exits | 0.032 | −0.006 |

**Forced closes lost 0.720 USDC after costs.** The trigger with the biggest loss across the full set was a wide spread. Resting exits only occur when another trader takes our price. Selecting these successful matches after the fact overstates what we can earn by waiting. A useful next test would estimate the chance and cost of a forced close *before* posting a new entry. Keep the existing safety exits in place.

## How a quote returns

V19 learned almost entirely from orders already on the book. Its training data had a missing quote on just 1.45% of side observations. In V20 that share was **69.50%**. Each new forecast uses received market data, confirmed orders and positions, and how long a quote has been absent at eligible checks. That timer resets when the order is seen again or the next funding interval begins. It stops increasing after 30 seconds.

When flat, the model compares the normal and wider price on each side with staying out for one check. If both estimates on a side are negative, withdraw it or leave it empty. Otherwise choose the better price, preferring normal on a tie. A new quote joins the back of the displayed queue. The earlier order can fill during cancellation. The two sides can both be empty.

When holding a confirmed long position, pull the bid and keep a sell quote at whichever price scores better. Do the reverse for a short position. For instance, if we know we own 0.030 units at a market price around 400, an exit order can offer at most 0.030. If another 0.010 sells in transit, our paper exchange rejects the stale request for 0.030. The next check uses the updated position. Older orders can still reverse exposure before cancellation. For a confirmed residual below the modeled 10 USDC posting minimum, cancel, wait for confirmation and attempt an aggressive close. Inventory, feed and time limits still take priority. These are modeled protections. The archive cannot verify exact exchange handling of a stale [reduce-only order](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/order-types).

## What the model learned from

The [training code](../lane_z/tsla_v20_train.py) ran the frozen V19 policy on May 1, May 4–8 and June 1, 2026. It generated histories for training on the same seven dates used to fit V19's model. At each eligible check we copied the partial orders, queue estimates and inventory into five paper simulations. We kept both of V19's choices once, then changed one side at a time to its two alternatives. At subsequent checks each simulation followed V19 on its own reported orders and position. At the first available check from five seconds onward, or the existing earlier boundary, we requested closure and included fills during cancellation and the cost of closing.

Both price targets estimate the extra net cash relative to withdrawing the same side for that check. The [mirrored ridge model](../lane_z/tsla_v20_policy.py) uses a shared fit with separate effects when a quote is missing or a fill would add to or reduce exposure. Only the simulator sees the estimated volume ahead. The labels measure a single change with V19 continuing afterward. They do not model every sequence of V20 decisions or protected exit sizes. Only a full replay can measure their combined result.

Of 101,191 checks, 101,127 had all five outcomes. Incomplete evidence removed 64 comparisons. Two of 49 training intervals stopped early on unknown books. Prior observable states remained eligible. A row is informative here if at least one price choice changed net cash by more than 0.000000000001 USDC versus a pull.

| State at a training check | Side observations | Informative |
| --- | ---: | ---: |
| Flat, no quote | 122,281 | 3,055 |
| Flat, resting | 43,511 | 747 |
| Adding to inventory, no quote | 9,298 | 3,476 |
| Adding to inventory, resting | 8,933 | 3,576 |
| Reducing inventory, no quote | 8,989 | 3,361 |
| Reducing inventory, resting | 9,242 | 3,239 |

Only 2.50% of the flat, missing-quote rows changed cash during the short comparison. Overlapping comparisons cannot be added up as earnings. All dates in this study have appeared in earlier Lane Z work. The four extra dates were outside V19 but used in earlier experiments.

## Timing, evidence and reproduction

We used [V19 timing and cost assumptions](tsla-v19.md#methods-and-limits) on 200 USDC fixed paper capital. Market data arrives at least 419 ms late. Each order or cancellation travels 500 ms and waits for an observed block. Reports take another 500 ms. A fill at the limit must consume the displayed quantity ahead. Earlier cancellations of other orders give us no assumed improvement in [queue position](https://hyperliquid.gitbook.io/hyperliquid-docs/hypercore/order-book). Actual priority and market impact are unknown. We charged 0.3 basis points per maker fill, 0.9 per taker fill, and another 0.5 of slippage per leg. [Actual fees](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees) depend on the account and market.

A normal order is 0.050 units. Pricing starts 0.05% from the midpoint, with inventory adjustment, and widening adds 0.05%. The 0.02% replacement tolerance remains. Sessions span 09:35–15:55 New York time and split at hourly funding boundaries. Each of seven intervals starts and ends flat unless unresolved. Daily cash requires 0.02149 USDC, the daily equivalent of 4% annual growth. The separate coverage target requires both sides resting for at least 80% of each comparison date.

Review the published paper ledgers without raw data from the project environment.

```sh
python -m lane_z.tsla_v20_review
python -m unittest discover -s tests -p 'test_tsla_v20*.py'
```

The decision arrays store UTC microseconds, known position in lots, a confirmed-order mask (1 bid, 2 offer, 3 both), seconds absent on bid and offer, then normal and wider values on the bid followed by normal and wider values on the offer. An order without a size field has 50 lots of 0.001 units each. A reused V19 control is referenced in its [prior ledger](../results/follow-up/tsla-v19) after checking the exact order and fill history.

To regenerate with the [V18 archives](tsla-v18.md#reproduce) and [V11 December data](tsla-v11.md), choose new output paths. The replay verifies the published model digest. Add `--download` to training or replay for missing public block timing evidence only. Exit diagnostics are local and require an exact match to the primary decisions, orders and fills.

```sh
python -m lane_z.tsla_v20_train --workers 4 --output data/v20-fit.json
python -m lane_z.tsla_v20 --workers 6 --output-dir data/v20-replay
python -m lane_z.tsla_v20_exits --folder data/v20-replay --workers 4 --output data/v20-exits.json
```
