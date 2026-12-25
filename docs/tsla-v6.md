# TSLA after the order reaches Hyperliquid

**December 25, 2026. V1 remains our strongest fast TSLA paper strategy in this comparison.** It made 0.20868 USDC on two trades. V6, the new model for predicting fills and profit, skipped both. V1 lost money when we delayed either the orders or the Binance quotes. None of these results demonstrates a reliable advantage over cash.

## The rule in plain language

Imagine you see Tesla's price falling on Binance while a buyer on Hyperliquid still offers a higher price. There may be time to sell to that buyer and buy back cheaper. There may also be another trader who gets there first.

1. Every 50 ms a [fixed statistical model](tsla-cadence.md) estimates where the midpoint of the Hyperliquid TSLA perpetual will move over five seconds. It uses recent price changes, buying and selling pressure, the same stock's Binance contract, an equity index, AAPL and MSFT.
2. If the predicted move exceeds the current bid–ask spread plus 0.028% in fees and slippage, buy for an upward move or sell short for a downward move. Skip spreads above 0.05%. At most one order or position can be active.
3. Request 100 USDC and allow the entry price to worsen by at most 0.02%. The simulation lets 500 ms pass, then tries to fill at the next observed block. It cancels any unfilled quantity immediately. A missed order earns zero.
4. Five seconds after a fill, check whether Binance has moved against the trade since the fill. If so, send the exit. Otherwise send it after 30 seconds. The exit also takes 500 ms plus the wait for a block. It can cross by up to 0.10% and retry for up to ten seconds.

### The December 1 short

At 14:37:28.650 UTC, V1 forecast a drop of about 0.0339%. Its cost threshold was 0.0304%, so it sent a short. The best visible bid was 418.31 and the minimum acceptable sale price was about 418.23.

| What happened in the replay | Result |
| --- | ---: |
| Order delay plus wait for the block | 500 + 63 ms |
| Sell 0.239 units at 418.25 | 99.96175 USDC |
| Buy back at 417.40 after the 30-second exit signal | 99.75860 USDC |
| Gross profit | +0.20315 USDC |
| Fees and slippage | −0.02796 USDC |
| **Net profit** | **+0.17519 USDC** |

V6 estimated a 25.1% chance of filling and a loss of 0.01460 USDC if filled. It would have skipped that order. This example supplied **84% of V1's entire gain**. See the [paper ledger](../results/follow-up/tsla-v6-check.json) under December 1, V1, block, decision `1796135848650000`.

## What we changed

The [earlier replay](tsla-v5.md) found that eight of ten apparent fills had already moved past the entry limit by the time the order could match. For V6 we [froze two estimates](https://github.com/DocMorphic/lane-z/commit/e4160f8284feb5b9e192cb51793d22071eeb1c67) before evaluating the later sessions.

- A logistic regression predicts whether the order fills any quantity after the 500 ms transport delay and the wait for an observed block.
- A ridge regression predicts profit in USDC on a completed fill, including partial size, the actual simulated exit, the spread, fees and slippage. A known miss earns zero. The order's expected value is fill probability times that conditional profit. V6 requires a positive result.

Both regressions see only quotes received by decision time. They use the spread, displayed value at the entry price, size imbalance, quote ages, one-second returns and the current gap between exchanges relative to the preceding minute. Returns, imbalances and the gap are signed for the proposed side. Historical inputs with missing prices use a neutral value and a missing-data indicator. The receipt and venue clocks stay separate. Later book states, trades, block timestamps and realized waiting times can affect execution and learning targets only.

### Where the examples came from

Two past V1 fills could not support a profit model. We instead used [four earlier sessions](../results/follow-up/tsla-v6-training.json) on April 1, May 1, June 1 and July 1. Once per second after one minute of history, compare the Binance and Hyperliquid midpoints, subtract their previous minute's typical log price difference and simulate trading toward Binance when the remaining gap exceeds 0.01%. The comparison requires at least 75% of the preceding 240 observations. Quotes must be at most two seconds old. We kept V1's spread cap, size, order delay, price limits and exit rules. These examples use no predictions from V1, whose original development overlaps these dates.

| Training observations | Count |
| --- | ---: |
| Eligible hypothetical orders | 16,889 |
| Unknown arrival, excluded from both estimates | 35 |
| Known outcome for the fill model | 16,854 |
| Known misses | 4,773 |
| Fills with unresolved exit, excluded from the profit model | 117 |
| Completed examples for the net profit model | 11,964 |

These examples overlap in time. We never add their profits together. Only the sequential paper simulations below track strategy P&L. Unresolved exits may differ systematically from completed trades. V6 estimates profit assuming a fill can close, and any unresolved position or unknown arrival disqualifies a sequential result.

## Historical comparison

Each run starts flat. The later dates were September 1, October 1 and December 1. We had already inspected these dates in previous studies, so the results are historical diagnostics. There was no forward collection. Values are total net USDC with completed trades in parentheses.

| Rule | 500 ms orders | 750 ms orders | 500 ms orders with 125 ms extra Binance delay |
| --- | ---: | ---: | ---: |
| V1 | +0.20868 (2) | −0.08631 (1) | −0.04181 (1) |
| V1 with V6 approval | 0 (0) | 0 (0) | 0 (0) |
| One-second gap rule with V6 approval | 0 (0) | 0 (0) | 0 (0) |

V1 sent 186 orders at the standard timing. September had no fills. October made 0.03349 USDC and December made 0.17519 USDC. V6 sent no orders in any scenario. It avoided the delayed scenarios' losses and missed both standard-timing wins.

### Did V6 recognize better trades?

V6 predicted 4.54 fills on V1's 186 attempted orders. Two actually filled in the replay. On those two the model forecast an average loss of 0.01166 USDC per close. The realized average was a gain of 0.10434. Estimating zero profit on every V1 attempt gave a slightly smaller prediction error than V6. A challenge for this approach is that roughly 72% of the broader training examples filled, compared with just 1.1% of V1 orders.

On the broader one-second check, 8,694 of 11,391 hypothetical orders filled and closed. **None had a positive forecast.** After scoring, we sorted the 11,391 decisions by predicted profit conditional on filling and split them into ten groups. The ranking never determined which trades to send.

| Group of decisions | Completed examples | Predicted net per close | Realized net per close |
| --- | ---: | ---: | ---: |
| Lowest 10% | 993 | −0.04115 | −0.03565 |
| Highest 10% | 470 | −0.02276 | −0.01441 |

All ten groups lost money on average. The ranking separated larger losses from smaller ones. Lowering the threshold to force trades has little support in these results.

| Error measure, lower is better | V6 | Constant from training | Always predict zero |
| --- | ---: | ---: | ---: |
| Fill probability Brier score, broader check | 0.12951 | 0.18286 | 0.76323 |
| Net USDC root mean square error per opportunity, broader check | 0.05101 | 0.05210 | 0.05556 |
| Fill probability Brier score, V1 submissions | 0.00922 | 0.50914 | 0.01075 |
| Net USDC root mean square error per opportunity, V1 submissions | 0.01336 | 0.03028 | 0.01308 |

The constant model predicts the training fill rate and multiplies that rate by mean net profit per training close. A zero prediction assigns no chance of a fill and zero profit. V1's two trades are too little evidence to assess reliability. We kept both reference models and the [full diagnostics](../results/follow-up/tsla-v6-check.json) so a future session can be judged against the same rules.

## Timing and costs

The [public AWS blockchain archive](https://registry.opendata.aws/aws-public-blockchain/) supplied timestamps of blocks with fills. The [clock reader](../lane_z/tsla_v6_clock.py) requests the Parquet footer and only the `block_time` column by byte range. It verifies source versions, hashes, clock units and hourly coverage. We combined those times with the [existing change and trade clocks](tsla-v5.md) and retained the December 1 cross-check. Across seven session windows including time reserved for exits, gaps longer than 500 ms fell from 393 to 13. The new clock independently agreed with all four [explorer checks](../results/follow-up/tsla-v5-matches.json) for V1's two trades. All V1 trades and totals matched the prior study.

Blocks without fills or quote changes may remain invisible. The replay uses the post-update book at the first observed block after transport, including an exact match. Earlier sessions use best quotes and trade prints. Later sessions also include available five-level depth. An intervening print can remove displayed size. A later quote can invalidate an older depth snapshot. Neither feed establishes the [queue position](https://hyperliquid.gitbook.io/hyperliquid-docs/hypercore/order-book) a real order would have received.

We assume 0.9 basis points of taker fees plus 0.5 basis points of slippage per executed leg on actual turnover, in addition to the spread and any depth walked. The discounted fee is a modeling assumption. [Hyperliquid fee schedules](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees) depend on the market and account. The strategy trades only the Hyperliquid perpetual. Binance supplies information. No account or real money is involved.

## Reproduce

The test suite reconciles the published reports without network access. Rebuilding the study requires the local quote, depth and trade archives described in [V5](tsla-v5.md#reproduce-the-results), including the December supplement. Raw data stays out of Git. The first command below downloads public timestamp columns for the seven dates. The training and evaluation commands run offline and require unused output paths.

```sh
python -m pip install -r requirements-research.txt
python -m lane_z.tsla_v6_clock --root data/tsla-next/v6/aws
python -m lane_z.tsla_v6 --group train --root data \
  --clock-root data/tsla-next/v5-new/clock --aws-root data/tsla-next/v6/aws \
  --output data/v6-training.json
python -m lane_z.tsla_v6 --group check --root data \
  --clock-root data/tsla-next/v5-new/clock --aws-root data/tsla-next/v6/aws \
  --supplement-root data/tsla-fresh-cryptohft --output data/v6-check.json
python -m unittest discover -s tests
```

Evaluation verifies and loads the committed training artifact by SHA-256. For new full sessions, supply their ISO dates to the clock downloader and run the offline evaluator with `--group later --days` followed by the same dates. Use ordered weekdays from one later week with complete market files. The date check does not infer holidays or early closes. No background watcher is required.
