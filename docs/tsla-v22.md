# Can we join a TSLA quote before the market moves?

**Joining early still lost money.** With 500 ms order travel, V22 lost **0.711 USDC** on 200 simulated USDC over 11 complete sessions. V20 lost 0.612 and V21 lost 0.0047 on the same dates. Waiting another five seconds to act on the same signals lost 1.125. The forecast helped relative to waiting, but the original quoting rules both did better. V22 stays offline.

The archive shows the market's best bid and ask, including quotes from different participants. We cannot identify individual market makers or infer their intent. This test predicts where displayed liquidity will move.

[Plan fixed before fitting](https://github.com/DocMorphic/lane-z/commit/f4e8f4d) · [Frozen model and decisions](https://github.com/DocMorphic/lane-z/commit/09fa4d1) · [Forecast scores and daily results](../results/follow-up/tsla-v22/replay/summary.json) · [Cash reconciliation](../results/follow-up/tsla-v22/review.json) · [Fill timing](../results/follow-up/tsla-v22/timing.json)

## The entry rule

Every eligible second the [model](../lane_z/tsla_v22_train.py) forecasts both best prices in two stages. First it estimates the change from the last received price to the time a new order would arrive at the venue. Then it estimates the **additional change over the next five seconds**. Only this second part can represent a move still ahead when the order reaches the book.

When flat, act if both best prices should rise by at least a cent after arrival and both should finish above their received prices. Try to buy at the last received best bid. Reverse the rule for falling prices and offer to sell at the received best ask. The predicted absolute post-arrival midpoint move must reach the training 90th percentile, 0.155 basis points. At a price of 400, the one-cent minimum is stricter at 0.25 basis points.

The other side follows [V20](tsla-v20.md). So do both sides when there is no signal, and all protective orders once inventory is confirmed. This uses V20 as the base because [V21](tsla-v21.md) barely traded. The replay compares both prior rules unchanged. A stale price can be rejected on arrival if it would cross the book. A resting order within the 2 bp replacement tolerance keeps its place.

## Did the bid and ask move as predicted?

The model saw 437,613 eligible seconds across 20 previously studied dates and had both outcome prices for 436,121. The following numbers compare mean squared error in squared basis points with predicting no price change. For the post-arrival comparison, the starting point for scoring both moves is the actual arrival book. The strategy never sees that book before sending.

| Horizon | Bid, unchanged | Bid, model | Ask, unchanged | Ask, model |
| --- | ---: | ---: | ---: | ---: |
| Received quote to arrival | 1.51125 | 1.44770 | 1.53782 | 1.47673 |
| Arrival through five seconds later | 7.73580 | 7.73243 | 7.77729 | 7.77148 |
| Received quote through five seconds after arrival | 9.54962 | 9.46135 | 9.61461 | 9.51436 |

Before arrival the improvement was about 4% on each side. **After arrival it was just 0.044% for bids and 0.075% for asks.** The bid forecast improved on 12 of 20 dates, the ask on 15 and both on 12. The second-by-second windows overlap and can capture the same move many times.

There were 522 signals with known outcomes, 275 up and 247 down. Over the five seconds after arrival, the midpoint moved as predicted 272 times (52.1%), against the signal 242 times, and stayed flat eight times. Both best prices moved as predicted 246 times (47.1%). The mean move in the forecast direction was +0.352 bp. That is a market price change, before considering whether we could trade.

## How often did we get in early?

The 522 signals include times when the simulator was busy or protecting a position. It sent 324 early orders. Of those, 41 would have crossed the opposite price and were rejected. **Only four of the 283 resting orders filled before a subsequent favorable quote revision.** The average lead for those four was 812 ms.

The [timing check](../lane_z/tsla_v22_timing.py) looks for the first observed best bid strictly above our buy price or best ask strictly below our sell price within five seconds of arrival. For example, on [September 1](../results/follow-up/tsla-v22/replay/2026-09-01.json.gz) at 13:37:11 UTC, V22 submitted a bid at 356.45. When it arrived 557 ms later, the best bid was already 356.46. Our order never filled.

| What the archive showed | Resting orders | Orders that filled |
| --- | ---: | ---: |
| Market already beyond our limit on arrival | 233 | 16 |
| Moved beyond it after arrival, within five seconds | 33 | 5 |
| No such move within five seconds | 17 | 6 |

Of the 33 orders with a later move, four filled strictly before it, one filled afterward, 23 were still unfilled at the move and never filled, and five were withdrawn before it. This measures timing against the observed market. Snapshots can miss brief changes between updates. A later improvement in the displayed price does not guarantee a profitable exit.

**The fills selected worse outcomes.** For the 283 resting orders, the average midpoint change in the intended direction was +0.288 bp. Among the 27 that filled, it was **−4.504 bp**, with just three favorable moves. Both statistics measure from arrival until five seconds later. All 27 orders first filled within those five seconds, so the move may include price changes before the fill. The realized positions opened by these orders lost 0.28040 USDC after costs across all verified intervals. Resting exits lost 0.17154 and forced exits lost 0.10886. This is an attribution of P&L to the opening orders. Replaying a different strategy also changes later orders and inventory.

## Cash comparisons

The first column includes only the 11 dates that all six rules completed. The wider comparison uses the 128 of 140 funding intervals all six could finish, including inactive periods. It includes valid portions of incomplete sessions. Every comparison uses the same clocks, size, fees and slippage.

| Strategy | 11 full dates, USDC | 128 intervals, USDC | Turnover on 128 intervals | Net per 10,000 traded |
| --- | ---: | ---: | ---: | ---: |
| V20 | −0.61169 | −1.90787 | 7,598.21 | −2.51 |
| V21 | −0.00467 | −0.02355 | 267.48 | −0.88 |
| **V22 early** | **−0.71087** | **−2.19571** | **8,623.84** | **−2.55** |
| Wait five seconds, then use the current quote | −1.12468 | −2.56651 | 9,073.47 | −2.83 |
| Reverse the forecast direction | −1.07277 | −2.49620 | 9,317.68 | −2.68 |
| Quote only the favored side on signals while flat | −0.06161 | −0.31345 | 1,340.98 | −2.34 |

On the 11 complete dates, three were positive and eight were negative. The gross loss of 0.19359 USDC plus 0.24827 in fees and 0.26901 in slippage produced the 0.71087 loss. Doubling slippage took the loss to 0.97988. Both quotes were resting 18.32% of the time. Daily P&L was withheld for December 2, 3, 7–9, 18 and 21–23 because at least one order lacked reliable book evidence.

On September 1, October 1 and December 1 together V22 lost 0.25655 USDC. Requiring trade-through gave the same result. Including cancellation-block trades lost 0.35927, separate cancellation and reposting lost 0.31161, and doubling slippage lost 0.33191. Quoting only on signals gained 0.03251 on those three dates combined but lost money on the broader set. The 4% cash hurdle requires 0.02149 USDC **per date**. Neither the repeated cash hurdle nor the 80% two-sided coverage goal passed.

## Training and execution assumptions

The [model](../results/follow-up/tsla-v22/model.json) learned from 607,967 usable seconds out of 609,407 eligible seconds across 28 April–June 2026 sessions. The comparison uses the same September–December dates as V21. They were excluded from fitting, but prior versions studied them. No forward observations are included.

We added [receipt-time features](../lane_z/tsla_v22_features.py) for changes to displayed size and best prices over one and five seconds, including the rate and imbalance of book revisions. These extend the existing spread, depth, price movement and trade inputs. The design draws on [order flow imbalance](https://arxiv.org/abs/1011.6402), [queue imbalance](https://arxiv.org/abs/1512.03492) and [latency and adverse selection](https://arxiv.org/abs/1610.00261). These studies motivate the measurements. The results here concern a different market and execution model.

The [ridge regression](../lane_z/tsla_v22_model.py) shares weights across mirrored bid and ask inputs with separate outputs for each horizon. Both changes use the received midpoint as denominator. Standardization, target clipping and trigger threshold use training data alone. Evaluation keeps extreme outcomes. One basis point equals 0.01%.

The paper book uses received data with a 419 ms delivery floor, 500 ms order and cancellation travel followed by an observed block, and 500 ms acknowledgments. A 0.050-unit order joins behind displayed size, using [price-time priority](https://hyperliquid.gitbook.io/hyperliquid-docs/hypercore/order-book) and recorded trades. Unknown cancellations, unobserved priority and the impact of our hypothetical orders remain limitations. The [fee schedule](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees) varies. We kept the V20 assumptions of 0.3 bp maker and 0.9 bp taker fees plus 0.5 bp slippage per leg. V20 and V21 original orders and fills matched on all 20 dates. No new block repairs were needed.

## Reproduce

From the repository root, review the published ledgers and run the V22 tests without market archives or credentials.

```sh
python -m lane_z.tsla_v22_review
python -m unittest discover -s tests -p 'test_tsla_v22*.py'
```

With the [V21 archive inputs](tsla-v21.md#reproduce) and new output paths, regenerate the training fit, run the replay with the pinned model and compare the results. The timing diagnostic checks the published orders against regenerated received prices and signals. A second local run produced byte-identical model and replay files.

```sh
python -m lane_z.tsla_v22_train --workers 4 --output-dir data/v22-fit
cmp data/v22-fit/model.json results/follow-up/tsla-v22/model.json
python -m lane_z.tsla_v22 --workers 4 --output-dir data/v22-replay
diff -rq data/v22-replay results/follow-up/tsla-v22/replay
python -m lane_z.tsla_v22_timing --workers 4 --output data/v22-timing.json
cmp data/v22-timing.json results/follow-up/tsla-v22/timing.json
```
