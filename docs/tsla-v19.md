# Does temporarily pulling a losing quote help?

**V19 lost 4.227 USDC across 12 complete historical TSLA sessions at 500 ms.** Three sessions made money and nine lost money. Four others lacked enough book data to score. Across the 12 complete dates there were 421 resting orders with fills. The strategy lost 3.276 USDC before costs, then paid 0.447 in modeled fees and 0.504 in slippage.

On the three original comparison dates it lost 0.408 USDC with withdrawals enabled versus 0.535 with the same pricing rule and withdrawals disabled. Pulling cut trading volume by 59%, but the loss per dollar traded rose by 86%. Both prices were available together just 7.48% of the time. This fails the profit and two-sided coverage tests.

[Plan fixed before replay](tsla-v19-protocol.md) · [Code fixed before scoring](https://github.com/DocMorphic/lane-z/commit/ef83f39) · [All daily and interval results](../results/follow-up/tsla-v19/summary.json)

## The rule

Once per eligible second, the [frozen V18 model](tsla-v18.md#methods-and-limits) compares two prices for each side of Hyperliquid's xyz:TSLA perpetual. Each estimate measures how much the quote adds after costs relative to pulling it for one check. For example, with a midpoint of 400, no inventory and a tight spread, the bid choices are 399.80 and 399.60.

* If **both** bid estimates are negative, cancel the bid or leave it empty. Otherwise use the better target, preferring normal on a tie. A zero estimate qualifies.
* Apply the same rule to the offer. Both sides can be empty. Check again at the next eligible second, waiting for acknowledgments. A new order goes to the back of the displayed queue.
* Removing a quote leaves any open position in place. The existing inventory, feed and time limits still cancel orders and close exposure.

## Three comparison dates

| 2026 session and paper ledger | Pull if negative | Same pricing, never pull | V18 | Both sides resting with pulls |
| --- | ---: | ---: | ---: | ---: |
| [September 1](../results/follow-up/tsla-v19/2026-09-01.json.gz) | −0.096 | −0.083 | −0.004 | 7.30% |
| [October 1](../results/follow-up/tsla-v19/2026-10-01.json.gz) | +0.122 | +0.085 | −0.133 | 7.51% |
| [December 1](../results/follow-up/tsla-v19/2026-12-01.json.gz) | −0.434 | −0.537 | −0.750 | 7.63% |

| Rule at 500 ms | Net USDC | Net per 10,000 traded | Turnover USDC | Filled maker orders | Both sides resting |
| --- | ---: | ---: | ---: | ---: | ---: |
| V19, pull if negative | −0.408 | −1.87 | 2,176 | 87 | 7.48% |
| Same pricing, never pull | −0.535 | −1.01 | 5,315 | 229 | 90.04% |
| Allow one change from normal, including a pull | −1.016 | −1.84 | 5,521 | 237 | 23.41% |
| V18, widen at most one side | −0.887 | −1.44 | 6,170 | 267 | 89.68% |
| Always widen both sides | +0.325 | +1.44 | 2,250 | 85 | 89.25% |

V19 lost 0.2043 USDC before costs, then paid 0.0946 in modeled fees and 0.1088 in slippage. Disabling withdrawals lost only 0.0555 before costs. The 0.2764 saving on fees and slippage explains the smaller net loss despite worse gross trading. The always-wide rule [lost on ten subsequent complete sessions in V18](tsla-v18.md#other-december-sessions).

Changing the fill assumptions also left V19 underwater. Requiring trades strictly through the price gave −0.408 USDC. Including trades in the cancellation block gave −0.404. Waiting for cancellation confirmation before replacing a changed price gave −0.421. Doubling slippage gave −0.517. All kept 500 ms travel.

## What happened when we withdrew

Across 38,576 eligible checks, the model chose to withdraw both sides 14,068 times. Counting each side separately, 39,630 decisions kept a side empty and 10,339 requested a cancellation. A fresh quote rested on the same side before the interval ended in 10,310 of those requests. The median time from request to repost among them was 5.522 seconds. Over the whole scheduled window V19 spent 54.97% of the time with one side up and 37.56% with neither.

On September 1 at 09:38:06 New York time, both bid estimates were negative. The replay requested a cancellation, but the bid bought 0.050 at 355.35 just 288 ms later, before cancellation could arrive. A resting offer sold that quantity at 353.78 at 09:42:26.106. That pair lost 0.0813 USDC after costs.

Across all three dates, 1.208 of 4.304 units filled on resting orders while model cancellations were in transit. Of those, 0.893 opened exposure and 0.315 closed it. Matching the oldest open lot first, positions **opened during withdrawal** earned 0.003 USDC net. Other entries lost 0.410 USDC. The example above shows the timing risk, but the aggregate loss came from other entries. This grouping cannot estimate the effect of speeding up cancels.

When holding inventory, V19 spent **49.0%** of that time without a resting quote that could reduce the position, up from 1.8% with withdrawals disabled. This includes guard and closing periods. Positions closed with a resting quote lost 0.203 USDC net and those closed by forced exits lost 0.204. This is a separate breakdown of the same P&L.

The model learned from one change at a time followed by normal quoting. A quote already existed in 98.55% of the training observations per side, compared with just 33.85% at V19 decisions here. Repeatedly deciding when to return to an empty book asks the model to handle a state it rarely saw in training.

## Other December sessions

| 2026 dates | Verified V19 daily net in USDC, in date order | Missing days |
| --- | --- | --- |
| December 7–11 | −0.935, −0.733, unknown, −0.372, −0.483 | 9 |
| December 14–18 | −0.848, unknown, unknown, +0.078, −0.298 | 15, 16 |
| December 21–23 | −0.288, +0.060, unknown | 23 |

Of the 13 later sessions, V19 finished nine and lost 3.819 USDC combined. December 17 and 22 were the only winners. Five intervals across four dates had inadequate book evidence at placement. We withheld P&L and coverage for those dates. Adding 112 verified block times across nine dates resolved timing gaps and left both published V18 controls unchanged on all 16 dates.

The two strategies encountered different gaps. The table below includes only intervals where **both** the primary and the otherwise identical no-withdrawal strategy finished, including intervals with no trades. These are partial results. A missing interval can coincide with a difficult market.

| December dates | Shared intervals | Pull net USDC | Keep net USDC | Pull net per 10,000 | Keep net per 10,000 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 7–11 | 28 / 35 | −2.466 | −5.360 | −4.71 | −3.40 |
| 14–18 | 23 / 35 | −1.223 | −4.438 | −3.72 | −4.00 |
| 21–23 | 9 / 21 | −0.115 | −0.983 | −1.29 | −4.28 |
| All shared later intervals | 60 / 91 | −3.803 | −10.780 | −4.04 | −3.70 |

On those 60 intervals, allowing pulls cut turnover from 29,173 to 9,413 USDC. Loss per dollar traded improved in the last two groups but worsened overall. V19 had both prices up for 6.89% of the shared time, compared with 95.79% for the same pricing without withdrawals.

**Keep V19 offline.** The next research question is whether a model trained on periods with no resting quote can tell when to return. It should also distinguish adding to a position from trying to close one. These results do not establish that either change would be profitable.

## Methods and limits

These are historical paper replays on 200 USDC fixed capital. All 16 dates have appeared in earlier research. The daily cash hurdle was 0.02149 USDC, equivalent to 4% annual growth. The separate coverage target was 80% with both sides resting on each comparison date.

The [replay](../lane_z/tsla_v16_replay.py) covers 09:35–15:55 New York time and tracks simulated resting time including breaks in quoting. Seven intervals per date start and finish flat. Each new resting quote is for 0.050 units. Normal prices start 0.05% from the midpoint with an inventory adjustment. Wider prices move another 0.05% away. The original 0.02% replacement tolerance remains.

We applied the [V16 execution assumptions](tsla-v16.md#evidence-and-limits), including at least 419 ms of data delay, 500 ms of order and cancellation travel plus the wait for an observed block, and 500 ms for acknowledgments. A reported order can already have filled while its update is in transit. The model sees only received market data and confirmed orders and positions. The [queue approximation](../lane_z/tsla_v16_match.py) charges volume ahead before filling at the limit and credits no unobserved cancellations. Replay cannot establish exact [queue priority](https://hyperliquid.gitbook.io/hyperliquid-docs/hypercore/order-book) or market impact. We modeled 0.003% maker fees, 0.009% taker fees and 0.005% slippage per leg. [Account and market fees can vary](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees).

## Reproduce

From the repository root in the project environment, review the published ledgers and verify the reports without raw market data.

```sh
python -m lane_z.tsla_v19_review
python -m unittest discover -s tests -p 'test_tsla_v19*.py'
```

Each ledger contains simulated orders and fills. Primary decisions record UTC microseconds, confirmed inventory in lots, a confirmed-order mask (1 bid, 2 offer, 3 both), and four incremental USDC estimates in normal bid, wider bid, normal offer, wider offer order. The `reused` field identifies identical controls stored in the [V18 ledgers](../results/follow-up/tsla-v18/replay). All control comparisons use the same verified block clock for each date.

To replay from the [V18 archives](tsla-v18.md#reproduce) and the published model, use an unused output path. Add `--download` only if public block timing evidence is missing from the cache.

```sh
python -m lane_z.tsla_v19 --workers 4 --output-dir data/v19-replay
```
