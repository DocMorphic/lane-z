# Can passive TSLA orders earn the spread?

**December 26, 2026. Reject V10.** On Hyperliquid's TSLA perpetual we offered a slightly better price than the market and waited for someone to take it. Prices tended to move against the orders that actually traded. Across three regular sessions, V10 lost **1.4521 USDC at 250 ms** and **1.5179 USDC at 500 ms**, after simulated costs. Both speeds lost on each date. All orders were simulated.

## One paper trade

On September 1 at 13:35:58 UTC, the 500 ms simulation sent an order that bought 0.280 units for 356.85 each. Our passive sell never filled. To close we sold for 356.75 each. The 10-cent move cost 0.0280 USDC. Fees and the slippage allowance cost another 0.0220, bringing the loss to 0.0500 on 99.92 USDC of entry value. The [regular-session ledger](../results/follow-up/tsla-v10-regular.json) contains every baseline trade, including partial fills.

## Why the better quotes lost

At 250 ms we sent 624 entries. Of these, 52 would have traded immediately, so the post-only rule rejected them. Another 532 expired. Of the 40 that filled, nine were partial and 15 received some quantity after we sent a cancellation. A cancellation takes time to reach the venue. Only six trades closed entirely with passive orders. The other 34 accounted for 1.3808 USDC of the 1.4521 loss.

The [price check](../results/follow-up/tsla-v10-selection.json) compares the midpoint five seconds after order placement with our limit, signed so a positive value favors our order. It also measures how far the midpoint moved from the midpoint at placement. We checked every accepted order, weighting each equally. All these prices were observed after the decision. Expired orders made no money. The comparison shows how a signal can look attractive when the best outcomes are concentrated in trades that cannot be filled.

| Travel | Outcome | Orders | From posted price, bp | From placement midpoint, bp |
| --- | --- | ---: | ---: | ---: |
| 250 ms | Filled | 40 | −1.35 | −2.14 |
| 250 ms | Expired | 532 | +1.84 | +0.34 |
| 500 ms | Filled | 45 | −0.78 | −1.70 |
| 500 ms | Expired | 482 | +1.87 | +0.23 |

One basis point (bp) is 0.01%. This pattern is consistent with adverse selection. [Lehalle and Mounjid](https://arxiv.org/abs/1610.00261) study how cancellation latency limits the value of order book information. This comparison cannot tell us why any individual counterparty traded.

## What we tested

We [fixed the rules](https://github.com/DocMorphic/lane-z/commit/bc9af78) and [published the simulator](https://github.com/DocMorphic/lane-z/commit/6119c6d) before scoring. The earlier [V4 passive test](tsla-v4.md) waited at the best price on V1 signals. V10 chooses its own entries and tries to earn the spread on both legs.

1. Check for new quotes every 250 ms. If at least 60% of the combined best bid and ask quantity sits on the bid, bid one cent higher. If the ask dominates, offer one cent lower. Require a spread no wider than 5 bp and at least 2 bp left to the other side. Request 100 USDC rounded down to whole 0.001 lots. See the [tick rules](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/tick-and-lot-size).
2. Require the Hyperliquid quote to be at most 750 ms old. V10 also requires Binance to have moved at most 1 bp over the previous second with both observations at most 500 ms old. The Hyperliquid-only comparison omits this check. We used the [V9](tsla-v9.md) November 25 median receipt delays as minimum delays. Slower receipts kept their original lag. All decisions use local receipt times.
3. Post a [limit order that cannot cross](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/order-types). After transport, wait at most 500 ms for the next observed block. Charge the full visible queue ahead of our limit at arrival. Only actual opposing trades can fill us. A price outside the observed book needs volume strictly through it. Cancellations ahead earn us no credit. Exclude trades in the placement and cancellation blocks by default.
4. Allow 500 ms for acknowledgment and then wait another 500 ms before requesting cancellation. All cancels and orders use the same travel assumptions. After confirmation, post a closing order at the opposite best price if fresh. Request its cancellation two seconds after acknowledgment. After confirmation or rejection, close any remainder with a marketable limit order. Allow 10 bp of movement, fresh local quotes, up to 30 seconds to retry and no double use of depth. We assume a reduce-only close accepts small residuals. Unknown outcomes invalidate the run.
5. Keep one position or order at a time and stay clear of funding boundaries. Apply estimated fees under the [Growth Mode assumption](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees) of 0.3 bp for providing liquidity and 0.9 bp for taking it, plus 0.5 bp slippage on each filled leg. Actual historical account fees and order travel remain unverified.

## Regular sessions and stress tests

The three regular sessions cover September, October and December 1, 2026, from 09:35 to 15:55 New York time. The table shows total net USDC and completed trades. All cases share the same market dates. Each portfolio runs independently, so changing an exit can change which later signals are available.

| Case | 250 ms | 500 ms |
| --- | ---: | ---: |
| [V1 reference from V9](../results/follow-up/tsla-v9-check.json) | +0.2443 (6) | +0.0242 (2) |
| V10 | −1.4521 (40) | −1.5179 (45) |
| V10 with 1 bp slippage per leg | −1.7911 (40) | −1.9107 (45) |
| V10 requiring trades strictly through the price | −1.2785 (38) | −1.3810 (43) |
| V10 including trades in the cancel block | −1.6499 (47) | −1.5981 (46) |
| V10 waiting one extra block | −1.5409 (47) | −1.4464 (46) |
| V10 closing aggressively after entry cancellation | −1.3274 (40) | −1.8140 (46) |
| Hyperliquid only | −2.8258 (82) | −3.5000 (95) |

V10 at 250 ms lost 0.7467 USDC before 0.3665 in fees and 0.3389 in slippage. At 500 ms it lost 0.7022 before 0.4229 and 0.3929 respectively. A fee discount alone cannot rescue these fills. V1 had too few trades to conclude that its gains are reliable.

The [six additional TSLA windows](../results/follow-up/tsla-v10-windows.json) used 08:01–08:59 and 16:01–16:59 on the three dates, with no carry into the next period. V10 submitted 15 premarket and ten after-hours orders per speed. None filled. The Hyperliquid-only version also had no fills.

## Varying quote delays

We shifted the [November 25 delay recording](../results/follow-up/tsla-v10-trace.json) to 32 different starting points on the same three dates. At 500 ms all 32 V10 runs lost, with a median net loss of 1.0852 USDC on a median 27 trades. The best run lost 0.4967. At 250 ms, only 31 runs completed. We withhold a combined result at that speed.

The [October clock check](../results/follow-up/tsla-v10-trace-clock.json) explains why one V10 run stopped. On October 1 the simulated order finished transport at 19:36:34.750 UTC. Consecutive heights 1168159070 and 1168159071 had timestamps of 19:36:34.725 and 19:36:35.366. The next block required a 616 ms wait, outside the 500 ms cap. Both October gaps longer than 500 ms were between consecutive heights. There were no intervening blocks to add. We kept the original timeout and the incomplete paths.

## Five previously unused sessions

We obtained the June 8–12 TSLA archive from [CryptoHFTData](https://www.cryptohftdata.com/exchanges/hyperliquid). We could verify Hyperliquid book snapshots and trades, with no matching Binance quotes on hand. That limits the comparison to the Hyperliquid-only rule we specified in advance. This is a separate historical period that precedes the three later sessions. It cannot confirm forward profitability.

The [initial run](../results/follow-up/tsla-v10-days.json) could not establish one entry outcome at each speed. The AWS fills data omits blocks with no fills. We [specified a follow-up](https://github.com/DocMorphic/lane-z/commit/7bc8a82) and reproduced the original trades, counts and failures. To resolve the affected intervals we paired the original AWS timestamps with heights, read the missing headers from 39 public explorer files, and checked their times against the surrounding known blocks. We added only 274 intervening timestamps to the execution clocks, including gaps affecting the extra-block stress. All variants for a day used the same updated times. No execution prices were added and the 500 ms maximum wait stayed fixed.

[Reconciled results](../results/follow-up/tsla-v10-gaps.json) are net USDC with completed trades in parentheses. Quote coverage describes how often a quote was available within two seconds on a half-second grid before receipt floors. Entry decisions use the stricter 750 ms freshness limit.

| June date | Quote coverage | Longest snapshot gap | 250 ms | 500 ms |
| --- | ---: | ---: | ---: | ---: |
| 8 | 99.2% | 6.5 s | −1.8829 (55) | −1.8604 (54) |
| 9 | 98.5% | 11.3 s | −5.4438 (150) | −6.2096 (166) |
| 10 | 97.3% | 106.3 s | −2.4057 (66) | −2.8276 (77) |
| 11 | 96.5% | 19.4 s | −3.9979 (84) | −3.2243 (81) |
| 12 | 73.4% | 100.6 s | −3.5212 (79) | −3.7384 (87) |
| **Week** | | | **−17.2514 (434)** | **−17.8602 (465)** |

June 12 failed the earlier 90% coverage screen. We kept it visible. Each of the other four dates also lost at both speeds. The losses before fees and slippage were 9.1536 and 9.2416 USDC for the week. Requiring trades strictly through the price left net losses of 16.6292 and 17.4092. The extra-block test lost 18.2022 and 19.5617. Only 12 of 434 trades at 250 ms and 13 of 465 at 500 ms closed entirely with passive orders.

## What the simulator cannot establish

* The clock fixes establish block times. Block data alone cannot tell us whether the displayed quantity survived. The June book was typically sampled about twice a second. This can miss price changes and change whether a post-only order would have crossed. A trade through the price supports the quantity estimate but cannot establish that the order was accepted.
* We used the latest valid venue snapshot at placement, with up to two seconds of age. Trade prints adjust immediate execution depth. They cannot reconstruct a complete queue between snapshots. At 250 ms, 331 V10 entries had no visible queue depth at our limit. Actual [order priority](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/priority-fees) can change during the first 400 ms. We modeled no priority payments, market impact or responses to our own quotes.
* A trading account also faces [request limits](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/rate-limits-and-user-limits). The 250 ms V10 run made 700 placements and 607 cancels. Its 6,779 USDC turnover would contribute about 678 requests at the assumed Growth Mode rate. The initial request allowance and separate cancellation allowance matter. These are counts from a simulation. We did not use an account or simulate throttling.

## Decision

Retire the passive spread rule. The original V1 model remains a research comparison. Neither the passive nor aggressive results establish reliable profit above the 4% annual cash benchmark. The June archive is useful for market-only tests, but it does not supply the other instruments that V1 uses. A useful next comparison would measure the fixed V1 signal on previously untouched synchronized multi-market quotes and actual trades, keeping order latency and fill uncertainty visible. No watcher or forward run was started.

## Reproduce

Use the repository root, [V6 archives](tsla-v6.md#reproduce), the two [V8 delay recordings](tsla-v8.md#reproduce), Python research dependencies and the `lz4` executable. The tests use the published reports and synthetic tapes. Raw archives are excluded from Git. The first three download commands retrieve missing public files. The last two commands with `--download` also fetch missing clock evidence. Omit those flags to stay offline with a populated cache. Use unused output paths.

```sh
python -m pip install -r requirements-research.txt
python -m unittest discover -s tests
node --test tests/*.test.mjs

python -m lane_z.tsla_v10_days --download
python -m lane_z.tsla_v10_windows --download
python -m lane_z.tsla_v10_heights --download
for group in regular days windows trace
do
  python -m lane_z.tsla_v10 --group "$group" --workers 3 --output "data/v10-$group.json"
done
python -m lane_z.tsla_v10_selection --workers 3 --output data/v10-selection.json
python -m lane_z.tsla_v10_gaps --workers 3 --download --output data/v10-gaps.json
python -m lane_z.tsla_v10_trace_clock --download --output data/v10-trace-clock.json
```

The selection and clock checks use SHA-256 digests of the published baseline reports. The June clock check reproduced the same output byte for byte with the network downloads disabled.
