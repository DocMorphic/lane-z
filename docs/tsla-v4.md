# TSLA regular hours with fill forecasts and passive orders

**December 25, 2026. Keep V1 as the research baseline.** The new V4 filter earned less than V1 on the five-session recheck. Both lost money on the subsequent eight-session diagnostic. Passive entry traded too rarely to justify its queue assumptions. None demonstrated repeatable after-cost returns above cash.

This is historical paper trading. Each order requests 100 USDC on Hyperliquid's TSLA perpetual. Each result is total net USDC for that period after simulated spread, fees and slippage. A fill in these tables means a completed round trip. No live orders or background collection were involved.

## Same dates and signals, different entries

| CryptoHFTData period | V1 net (fills) | V4 net (fills) | Passive net (fills) |
| --- | ---: | ---: | ---: |
| [Nov 30 – Dec 4 training](../results/follow-up/tsla-v4-development.json) | +0.78148 (13) | fitted here | +0.10893 (3) |
| [Dec 7–11 recheck](../results/follow-up/tsla-v4-recheck.json) | +0.85766 (18) | +0.60229 (11) | +0.25159 (2) |
| [Dec 14–23 diagnostic](../results/follow-up/tsla-v4-diagnostic.json) | −0.13574 (18) | −0.21355 (13) | −0.27595 (2) |
| [Dec 24 half-day](../results/follow-up/tsla-v4-half-day.json) | 0 (0) | 0 (0) | 0 (0) |

We [froze the implementation and V4 coefficients](https://github.com/DocMorphic/lane-z/commit/fb193c1019b39311de1e95f149fce61e660a65b1) before scoring the later groups. The dates had already been used for earlier strategies. December 14–23 retains the [prior date-label caveat](tsla-v2.md#additional-price-feed-and-second-stock). The test periods are historical comparisons and provide no new forward evidence.

For scale, 100 USDC at 4% annual compound growth earns 0.07525 over seven calendar days and 0.10751 over ten. All three cleared the first comparison on December 7–11 and missed the second on December 14–23. The order budget is a comparison amount. These numbers do not estimate an annualized portfolio return.

On [three separate Tardis sessions](../results/follow-up/tsla-v4-tardis.json) with [best-price updates between snapshots](tsla-open.md), V1 earned +0.31299 on ten fills. The subsequent [V5 block and quote check](tsla-v5.md) reduced those ten to two for +0.20868. Passive entry lost 0.03587 on one. September 1, October 1 and December 1 precede the end of V4 training, so the model was excluded. December 1 also appears in the main archive. We keep the feeds separate.

### How fragile were the five-session gains?

| Dec 7–11 scenario | V1 | V4 | Passive |
| --- | ---: | ---: | ---: |
| 500 ms per order | +0.85766 | +0.60229 | +0.25159 |
| Remove the best trade | +0.36389 | +0.22584 | −0.09632 |
| 750 ms per order | −0.19324 | −0.08641 | −0.98265 |
| Delay Binance receipts by 125 ms | −0.45946 | +0.10690 | −0.69750 |
| Increase slippage to 1 bp per leg | +0.68234 | +0.49682 | +0.23163 |
| Ten times the fee assumption | −1.98264 | −1.10643 | +0.03616 |

Giving competing trades priority reduced V4 to −0.00688 and V1 to +0.24849. Expiring displayed size older than 250 ms left each with just one fill worth +0.00789. These are [separate execution sensitivities](tsla-v2.md#what-happens-when-execution-gets-worse). Every timing change replays all decisions. Fee and slippage changes reprice the same turnover.

## What changed

**V1 control.** The [existing model](tsla-cadence.md) polls every 50 ms from 09:35 to 15:55 New York time, with an earlier cutoff on December 24. It sends an immediate-or-cancel order up to 2 basis points beyond the displayed price if the five-second forecast clears the spread and 2.8 basis points of costs. At five seconds after a fill, send the exit if Binance has reversed. Otherwise send it at 30 seconds. Both orders take 500 ms in the main replay. One order or position can be active at a time. Acknowledgment, retries, funding and missing-coverage checks carry over from V1.

**Clock correction.** CryptoHFTData nanosecond receipts now round up to the first observable microsecond. This prevents a message just after the decision from entering the forecast. Source hours are checked before rounding. All V1 attempt counts, trades and costs matched the earlier reports across the normal, delayed, slower, priority and expiry scenarios. Previous studies retain their original rounding for reproduction.

**V4 filter.** Using only V1's 381 submitted training orders avoids treating closely spaced signals while busy as separate trades. The model sees only the forecast margin after costs, the age of the Hyperliquid quote and the age of the Binance quote at decision time. Logistic regression estimates the probability of any fill. A regularized linear model estimates net USDC conditional on a completed fill, including the actual V1 exit rule. There were only 13 training fills.

V4 multiplies the two estimates. It submits only if the product exceeds the training average net per attempt of 0.002051 USDC, including zero for misses. Unknown arrivals or unresolved exits invalidate the training cohort. Skipping a trade can free the strategy to enter later, so V4 has its own order timeline.

| V4 orders sent | Attempts | Predicted fills | Simulated fills | Predicted net | Simulated net |
| --- | ---: | ---: | ---: | ---: | ---: |
| Dec 7–11 | 620 | 20.90 | 11 | +1.83317 | +0.60229 |
| Dec 14–23 | 620 | 21.85 | 13 | +1.83722 | −0.21355 |

Predictions sum per-order fill probabilities and expected net values from the submitted-order logs. The filter overestimated both. On December 14–23 it earned 0.14971 gross, paid 0.23352 in modeled fees and reserved 0.12974 for slippage. Even free execution would have fallen well short of the prediction.

The reports also score all **V1** attempts, including those V4 would skip. On December 7–11 the fill probability's mean squared error narrowly beat the constant training rate (0.02321 versus 0.02323). On December 14–23 it was worse (0.02304 versus 0.02281). The net prediction error on closed fills exceeded the training-mean baseline in both groups. The model has no established forecasting advantage.

**Passive alternative.** This uses the V1 direction without the V4 filter. A buy joins the visible bid and a sell joins the ask. Reject any order that would cross on arrival. At acknowledgment send a cancel, effective at 1.5 seconds after the decision and confirmed at 2 seconds. With 750 ms latency the same sequence takes 2.25 and 3 seconds. We model [post-only orders](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/order-types) and [price-time priority](https://hyperliquid.gitbook.io/hyperliquid-docs/hypercore/order-book).

- All displayed volume at the limit goes ahead of us. Count opposite-side trades strictly after arrival and before cancellation. A smaller subsequent quote earns no priority.
- If the limit is beyond visible depth, give no credit for trades at the limit. A trade through the limit can fill only up to the observed traded quantity. A stricter variant always requires a trade through.
- Keep partial fills and time the exit from the first fill. No new position can open before acknowledgment. A missing arrival book or unresolved position disqualifies a run.
- Apply a 0.3 bp maker fee on filled entry turnover and a 0.9 bp taker fee on the exit. Marketable entries pay 0.9 bp. Reserve another 0.5 bp per leg for both policies. These are modeled Growth Mode costs. Actual market and account rates can differ. [Hyperliquid fee schedules](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees)

Of 727 passive attempts on December 7–11, five crossed on arrival, 720 expired unfilled and two filled. Queue depth at the limit was unknown on 516 attempts. Both fills also survived the trade-through-only rule. Passive entry saved fees on very little volume and lost money before fees on the eight later sessions.

## Checking simulated fills against individual orders

A [0xArchive sample](https://0xarchive.io/samples/evaluation/manifest.json) provided order-level data for November 10. We reconstructed the TSLA book from 15:01:35.730 to 15:03:35.739 UTC. The 30,953 updates across 1,354 active blocks matched both subsequent checkpoints exactly by order ID, side, price and lot count. We paired 208 distinct trades with matching maker updates and counted each trade once. [Reconstruction guide](https://0xarchive.io/resources/market-data-guides/hyperliquid-order-book-data-api) · [Audit output](../results/follow-up/tsla-queue-audit.json)

We deliberately sampled the reconstructed book every 500 ms to five levels and probed both directions every 50 ms with 500 ms order latency. This gave 4,770 overlapping checks. The experiment isolates book sampling. It lacks network receipt times, hypothetical matching priority, the V1 signal and exits. It cannot estimate a return or a strategy-wide error rate.

| Simulated order check | Finding |
| --- | --- |
| Post-only acceptance | The sampled book missed 381 of 949 rejections and incorrectly rejected 107 more. |
| Queue at a visible price | Displayed size disagreed in 1,418 of 3,219 comparable checks. Another 495 fell beyond five levels. |
| Full 100 USDC request at V1's limit | Snapshot-only replay overstated 225 of 4,365 apparent full fills. Accounting for intervening trades reduced this to 184 of 4,314. |
| Any size within the limit | Even with intervening trades, 154 of 4,347 apparent opportunities had no resting size at arrival. Another 42 were missed. |

The full-size check rounds each request down to the 0.001 TSLA lot grid. The comparison uses all resting orders inside the same price limit at the arrival block. A displayed order can still be canceled or consumed before a hypothetical order matches.

## Data coverage and next comparison

The [November spacing probes](../results/follow-up/tsla-november-spacing.json) measure median time between received TSLA snapshots in each sampled hour, excluding synthetic hourly seeds. Earlier weekday samples were roughly 5–12 seconds apart. November 30 was about 539 ms. This agrees with the [provider's historical coverage note](https://www.cryptohftdata.com/exchanges/hyperliquid). We found no additional full regular sessions with comparable feeds for a fresh test.

The offline runner now accepts one later week at a time. It keeps the published training report fixed, rejects duplicate or out-of-order dates, and checks all five quote feeds. I chose a maximum median spacing of one second and at least 90% valid observations on a 500 ms grid as data-quality checks. Neither check guarantees an executable quote. It reports excess over seven days of 4% cash even for a shorter supplied week. Include all full sessions for fair comparisons. The runner checks weekdays only and does not infer exchange holidays or early closes.

## Reproduce

Use the [V2 file layout](tsla-v2.md#reproduction) without Bybit. Raw archives stay local. Output paths must be unused.

```sh
python -m pip install -r requirements-research.txt
python -m lane_z.tsla_v4 --group development --root data/tsla-fresh-cryptohft \
  --output data/v4-development.json
for group in recheck diagnostic half-day; do
  python -m lane_z.tsla_v4 --group "$group" --root data/tsla-fresh-cryptohft \
    --training results/follow-up/tsla-v4-development.json --output "data/v4-$group.json"
done
python -m lane_z.tsla_v4 --group tardis --root data --output data/v4-tardis.json
python -m unittest discover -s tests
```

For the independent book audit, save the [checkpoints](https://0xarchive.io/samples/evaluation/data/hip3/xyz-tsla/l4_checkpoints.parquet), [order updates](https://0xarchive.io/samples/evaluation/data/hip3/xyz-tsla/l4_orderbook.parquet) and [trades](https://0xarchive.io/samples/evaluation/data/hip3/xyz-tsla/trades.parquet) as `sample-l4_checkpoints.parquet`, `sample-l4_orderbook.parquet` and `sample-trades.parquet` under `data/tsla-next/v4-extra`. The loader checks all three file hashes before replay.

```sh
python -m lane_z.tsla_queue_audit --root data/tsla-next/v4-extra --output data/queue-audit.json
```

To score a later archived week, use `--group later --days` followed by its full-session ISO dates, the CryptoHFTData root, the published training report and a new output path. This mode reads files on demand. No watcher or order client is required.
