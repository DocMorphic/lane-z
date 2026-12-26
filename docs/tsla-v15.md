# Can we plan when to quote TSLA before the open?

**December 26, 2026. We could forecast when the gap between buyers and sellers would be wider. We lost money trying to earn it.** On three historical dates, wider spreads appeared on 13.46% of scheduled seconds inside the chosen windows and 3.21% outside. With 500 ms of order travel, the scheduled quotes lost 29.75 USDC after costs. Quoting throughout the regular session lost 49.88 USDC. These are historical simulations on 200 USDC of fixed paper capital.

[Plan fixed before scoring](https://github.com/DocMorphic/lane-z/commit/faaf7f1) · [Initial simulator](https://github.com/DocMorphic/lane-z/commit/7fa43a3) · [Results and complete schedule](../results/follow-up/tsla-v15/summary.json)

## Earlier in the queue

[V1](tsla-v6.md) checked for a new price signal every 50 ms. That number measured how often it looked. The market data could already be old, and the order still had to reach Hyperliquid. In [V14](tsla-v14.md#binance-signals-arrived-too-late), 32 of 33 orders based on Binance were already outside the price limit at submission.

This time we posted a bid and an offer together before anyone traded with them. [Hyperliquid uses price then time priority](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/order-book), so an earlier order at the same price can be ahead in line. That advantage only helps when we want the fill. [Research on cancellation latency](https://arxiv.org/abs/1610.00261) explains why leaving an outdated price available can be expensive.

## What we could predict

We split 09:35–15:55 New York time into 76 five-minute windows. We used April 1, May 1, June 1 and July 1 only to choose the 19 windows that most frequently showed a spread above 0.016%. That is the assumed cost of two maker fills including slippage. Fourteen windows fell between 09:35 and 10:50. We kept the same schedule for every later day. The [forecast](../lane_z/tsla_v15_schedule.py) uses no prices from the day being predicted. Actual orders use locally available prices during the day.

| Evaluation date | Wide seconds in planned windows | Elsewhere | Scheduled net at 500 ms | Full session net at 500 ms |
| --- | ---: | ---: | ---: | ---: |
| [September 1](../results/follow-up/tsla-v15/2026-09-01.json.gz) | 642 / 5,700 | 531 / 17,100 | −7.25 | −13.82 |
| [October 1](../results/follow-up/tsla-v15/2026-10-01.json.gz) | 332 / 5,700 | 313 / 17,100 | −9.71 | −16.33 |
| [December 1](../results/follow-up/tsla-v15/2026-12-01.json.gz) | 1,327 / 5,700 | 801 / 17,100 | −12.79 | −19.72 |
| **Total** | **2,301 / 17,100** | **1,645 / 51,300** | **−29.75** | **−49.88** |

The denominator includes every scheduled second. A stale or invalid quote contributes no opportunity. Across the 64,232 usable observations, 3,946 cleared the cost threshold (6.14%). A wide displayed spread alone cannot establish that both sides would fill. Earlier work used these dates and we inspected their overall spread distribution before the experiment. Three first-of-month sessions give limited evidence about other days.

## What happened to the orders

We checked the book every 15 seconds. When flat and eligible we posted equal quantities to buy and sell, targeting at most 100 USDC on either side. Each price was at least 0.02% away from the latest midpoint. After ten seconds plus the placement acknowledgment, we requested cancellation. Once cancellation was confirmed we closed any remaining position. This samples the session, with gaps between quotes. The [execution code](../lane_z/tsla_v15_replay.py) prevents the next attempt while the previous one is active.

**September 1, 09:35 New York time.** We offered to buy 0.280 units for 356.04 each or sell them at 356.19. Only the sale filled. We had to buy back the units at 356.29, losing 0.028 USDC before costs. Fees and slippage brought the loss to 0.050 USDC.

At 500 ms the scheduled strategy submitted 1,021 pairs. Of 562 pairs with any fill, 523 traded on only one side. Another seven traded unequal quantities. Only 32 ended balanced. On 25 order sides, some quantity filled at or after the cancellation request and before it took effect.

| P&L across three days at 500 ms, in USDC | Scheduled | Full session |
| --- | ---: | ---: |
| Gross spread on quantities matched on both sides | +1.46 | +1.75 |
| Gross gain or loss on unmatched positions | −19.94 | −29.88 |
| Fees | −6.05 | −11.75 |
| Slippage allowance | −5.21 | −10.00 |
| **Net, calculated before rounding** | **−29.75** | **−49.88** |
| Net per 100 pairs submitted | −2.91 | −1.39 |

The scheduled strategy lost less overall because it submitted fewer pairs. It lost more per attempt. Counting how often the spread is wide directs us toward times when holding leftover inventory is especially costly in this sample.

## Checks on execution

| Net USDC with active pairs in parentheses | 500 ms | 1 second | 2 seconds |
| --- | ---: | ---: | ---: |
| Preselected windows | −29.75 (562) | −28.99 (539) | −16.23 (287) |
| Full session, same width | −49.88 (1,121) | −49.95 (1,148) | −29.28 (681) |
| Full session, join the best bid and ask | −70.39 (1,706) | −64.31 (1,622) | −33.09 (809) |

Longer delays also change how many pairs can be submitted. At 500 ms the scheduled strategy lost 29.77 USDC when requiring trades strictly through the limit, 29.81 including fills in the cancellation block, 28.99 waiting one more block, 28.86 waiting for refreshed quotes and 34.96 doubling slippage. No policy passed the [predefined checks](tsla-v15-protocol.md). The principal question for a follow-up is whether, **conditional on one side filling**, the other side is likely to trade before the position becomes expensive to close.

We used the [V13 order clock](tsla-v13.md#data-quality-and-execution) on placements, cancellations and forced exits, and its 419 ms median Hyperliquid quote delay floor. Later receipts stay late. We charged 0.3 basis points for maker fills, 0.9 for forced taker fills and 0.5 for slippage per leg. These are [modeled fee assumptions](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees). Orders can be rejected, partially filled or missed. We charged displayed queue size ahead, credited no cancellations ahead and required subsequent opposing trades. The historical data cannot identify exact queue position or how our own orders would affect other traders. The replay assumes any remaining position can use a reduce-only exit. It excludes leverage, liquidation, interest on idle balances and forward performance.

## Reproduce

Use the [V6 local archives](tsla-v6.md#reproduce) and [V8 delay recordings](tsla-v8.md#reproduce). The simulation verifies the archived market inputs and uses no trading credentials. Choose a new output directory. The report tests check the saved ledgers offline without raw market data.

```sh
python -m pip install -r requirements-research.txt
python -m lane_z.tsla_v15 --workers 3 --output-dir data/v15-replay
python -m unittest discover -s tests -p 'test_tsla_v15*.py'
```

The three daily files contain compressed JSON records for every cycle with a fill and aggregate counts for idle or missed cycles. Hashes refer to the uncompressed JSON. The offline rerun matched all three ledgers and the summary byte for byte after decompression.
