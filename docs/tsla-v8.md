# Can the TSLA paper strategy get there in time?

**December 25, 2026. Replaying a short recording of local quote delays cut median profit from +1.69 to +0.33 USDC.** Waiting one extra Hyperliquid block left +0.02 USDC. These are totals across three previously studied dates at approximately 120 ms of assumed outbound travel per order. We still lack a measured order delay and a fresh full session. Keep V1 paper-only.

The [original V1 rule](tsla-v6.md#the-rule-in-plain-language) tries to catch a Hyperliquid price that has yet to react to Binance. Every 50 ms it estimates the next five seconds of price movement. The forecast must cover the spread, fees and slippage. Each order requests 100 USDC and allows a 0.02% worse entry. The strategy closes after five seconds if Binance has turned against it, otherwise after 30 seconds.

## Where the time goes

We [fixed the comparison](https://github.com/DocMorphic/lane-z/commit/3648e667bd278a4a6ad229496bb02d47399ee909) before running it. We reused the September 1, October 1 and December 1 regular sessions from [V7](tsla-v7.md). The archive recorder typically saw Binance updates only 2–3 ms after their exchange timestamps. That makes a meaningful difference for a signal that loses much of its value in less than a second.

A [bounded, anonymous measurement](../results/follow-up/tsla-v8-route.json) on December 25 took 24 pairs of requests on two warm connections. The local clock needed a +145.191 ms correction. Checks before and after the sample gave an uncertainty allowance of 20.938 ms. The probe applied the correction in memory, leaving the system clock alone.

| Public request measurement | Median | 95th percentile |
| --- | ---: | ---: |
| [Binance server time](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Check-Server-Time) to receipt | 120.0 ms | 131.6 ms |
| Binance round trip | 243.5 ms | 254.3 ms |
| [Hyperliquid TSLA book request](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/websocket/post-requests) round trip | 237.9 ms | 240.8 ms |
| Age of the returned TSLA snapshot | 547.8 ms | 815.6 ms |

The snapshot includes time since the book was sampled. We never use its age as wire travel time. [Hyperliquid's published order timing](https://hyperliquid.gitbook.io/hyperliquid-docs/hypercore/overview) includes receiving a committed response and describes a co-located client. Neither that figure nor these requests establishes how long an order from this machine would take to arrive.

## Public timing scenarios

We delayed each Binance update to at least the sampled Binance server-time age and each Hyperliquid update to at least half the sampled Hyperliquid round trip. We retained later original receipts and preserved message order. The Hyperliquid archive already exceeded this minimum on every update. Only Binance changed in this comparison. We recalculated the entire strategy, including reversal checks, exits and retries.

For each of 32 seeds, one paired draw applies to every 500 ms interval. Each order waits for the next observed block after transport, then another 500 ms for acknowledgment. The extra-block scenario skips that first opportunity on each order. The short sample yields tightly clustered outbound assumptions of 119–121 ms for half the round trip or 238–242 ms for the full round trip. The latter is a stress assumption. Neither is a measured order speed.

[Route results and per-date figures](../results/follow-up/tsla-v8-check.json) use 0.9 bp of taker fees under the [Growth Mode assumption](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees) and 0.5 bp slippage per leg on actual volume. Historical fees are unconfirmed. A basis point is 0.01%. The 1 bp column doubles slippage on the same fills. Trades and USDC are medians across the 32 paths. The two counts distinguish pooled profit from profit on every date.

| Feed and order scenario | Trades | Net USDC | Net at 1 bp | Positive overall | Positive on all dates |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original feeds, half round trip | 80 | +2.9493 | +2.3845 | 32 | 32 |
| Adjusted feeds, fixed 100 ms | 74 | +2.0507 | +1.5951 | 32 | 32 |
| **Adjusted feeds, half round trip** | **66** | **+1.6865** | **+1.2833** | **32** | **31** |
| Same, one extra block | 44 | +0.5426 | +0.2833 | 32 | 23 |
| Adjusted feeds, full round trip | 24.5 | −0.0531 | −0.2059 | 10 | 0 |
| Same, one extra block | 7 | +0.0908 | +0.0541 | 26 | 0 |
| Adjusted feeds, fixed 500 ms | 3 | +0.0317 | +0.0092 | 25 | 0 |
| Higher Binance age within clock uncertainty, half round trip | 55 | +1.3000 | +0.9939 | 32 | 32 |
| Same, one extra block | 30 | +0.3650 | +0.2045 | 32 | 27 |

The main case had a median 173 submissions. Across the three dates, the daily median time from the Binance update to the simulated entry block ranged from 285 to 290 ms, including missed entries. Taking away each path's best day left a median +0.7219 USDC. With one extra block and 1 bp slippage, just **one of 32** paths made money every day. Different fills change which subsequent trades are available. An occasional improvement when orders slow down can simply reflect skipping a loss.

All 32 paths reuse the same market history. Their counts cannot tell us the probability of making money on a new day. Three isolated days of gains on repeatedly reused order size also cannot establish a return on capital or a comparison to 4% annual cash.

## Recorded streaming delays

The quick public requests missed something important. In our [clock-checked November 25 recording](hip3-fresh-fast-2026-11-24.md#next-date-confirmation), the typical Binance update was 156 ms old on receipt. The typical Hyperliquid TSLA update was **419 ms** old, versus 239–281 ms in the three archive sessions. A signal based on those local quotes may be trying to trade a price that has already vanished.

After the public timing comparison we [specified a follow-up](https://github.com/DocMorphic/lane-z/commit/a86973cdcc2bf617c9f604205aa8fdcea3fc4ced). We kept the three market dates and replaced only the receipt delay assumptions. Each feed retained any original delay that was longer. Neither recording contributed prices or directions. The original November windows themselves had no V1 fills in [V7](tsla-v7.md#other-dates-and-remaining-limitations).

* **Medians** use a constant minimum age per feed measured over its complete verified clip, including the exit buffer.
* **Timing traces** repeat 553 seconds of November 25 or 382 seconds of November 24, rotating the starting point in 32 equal steps. We use the same rotation on all five feeds. Receipts between samples are interpolated. A gap above two seconds in either venue or receipt time holds new updates until the next receipt. We caught and corrected the handling of receipt stalls before scoring the completed runs. The gaps could include quiet periods, so this is deliberately conservative.

[Recorded timing results](../results/follow-up/tsla-v8-feeds.json) below are median net USDC. Parentheses show how many of 32 runs finished positive on all three dates. When any path left an unresolved position we give the number of complete paths and withhold the profit. The median-feed, fixed 500 ms cases repeat the same calculation because both delays are constant.

| Receipt assumptions | 119–121 ms outbound | Same plus one block | 238–242 ms outbound | Fixed 500 ms |
| --- | ---: | ---: | ---: | ---: |
| Nov 25 medians | +0.5084 (0) | +0.0365 (0) | +0.2687 (32) | +0.0242 (0) |
| **Nov 25 timing trace** | **+0.3343 (15)** | **+0.0183 (5)** | **−0.0088 (4)** | **0.0000 (0)** |
| Nov 24 medians | +1.5771 (32) | +0.5425 (32) | +0.1750 (32) | +0.1114 (0) |
| Nov 24 timing trace | 14/32 complete | 21/32 complete | 27/32 complete | +0.0250 (0) |

The November 25 trace produced a median **19 round trips** at the faster speed. Total net ranged from −0.2170 to +0.6850 USDC. Twenty-six paths were positive overall. Dropping each path's best day left a median +0.0816. Waiting another block left 11 trades and just 17 positive paths overall. At 1 bp slippage per leg that last median fell to **−0.0484 USDC**. The clean result with the November 25 medians at 238–242 ms depended on just eight trades and did not carry over to the trace.

November 24 had less reliable clock calibration and a gap of over 16 seconds between local TSLA receipts. In some placements of the interruption, V1 could not close within its ten-second retry window. Closing trades without a current quote, or quietly discarding those paths, would misrepresent the risk. The short recordings give no reliable estimate of how often these interruptions occur.

## How slower snapshots affect fills

On December 1 the merged [V7 data](tsla-v7.md) had 134,393 book updates with a median spacing of 128 ms. The five-level CryptoHFTData snapshots had 40,816 with median spacing of 539 ms. The merged tape also includes the snapshots' best quotes. The sources overlap. Neither reveals the exact place of a simulated order in the [matching sequence](https://hyperliquid.gitbook.io/hyperliquid-docs/hypercore/order-book).

The [same-order comparison](../results/follow-up/tsla-v8-overlap.json) changed only the execution book, holding the entry side, limit, quantity, trade prints and arrival block fixed. It reproduced V7's original feeds and symmetric 100 or 500 ms transport and acknowledgment. Of the 75 attempts at 100 ms, **16 misses became full fills** when using just the slower snapshots. Five partial fills became full. Total filled quantity rose from 5,304 to 10,218 lots. At 500 ms each book filled one entry out of 86, on different orders.

Running complete portfolios separately gave the following results. Each fill blocks subsequent decisions until the trade closes and acknowledgment arrives.

| Transport | Merged tape | Snapshots alone |
| --- | ---: | ---: |
| 100 ms | 31 trades, +1.8982 USDC | 43 trades, +3.1013 USDC |
| 500 ms | 1 trade, +0.1752 USDC | 1 trade, +0.1564 USDC |

This is why we excluded days with only periodic snapshots from the fast confirmation test. One overlap shows material disagreement. It cannot provide a general correction factor for other days.

## What competitors submitted during one paper short

For the [December 1 short](tsla-v6.md#the-december-1-short) at 14:37:28.650 UTC, we checked the actual [explorer blocks](../results/follow-up/tsla-v8-block.json). The first eligible block timestamps agreed with both V7 fills. This particular short still earned +0.1871 USDC at 100 ms and +0.1752 at 500 ms in V7. For [asset 110001](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/asset-ids) we counted individual TSLA requests sent after the decision through the entire match block. We excluded four items in transactions reporting errors.

| From decision through simulated match | Blocks | New orders | Modifications | Cancellation requests | Marked fast |
| --- | ---: | ---: | ---: | ---: | ---: |
| 151 ms elapsed, 100 ms transport | 3 | 82 | 21 | 163 | 162 |
| 563 ms elapsed, 500 ms transport | 9 | 236 | 36 | 471 | 470 |

Of 103 new and modified orders in the first interval, 99 were post-only. Hyperliquid documents [priority for fast cancellation requests](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/exchange-endpoint). These counts include both sides at all prices. They cannot establish which quotes disappeared, which requests succeeded or how another trader made money. These events took place after the decision. They were never signal inputs.

## What would change the conclusion?

A useful next check needs previously unused regular sessions with timestamped Binance and Hyperliquid updates, trade prints, execution depth and block times. Keep the forecast and exits fixed. Compare fast and 500 ms orders on exactly the same dates, including missed orders, and retain every session, including flat days.

We found no additional full TSLA session meeting those requirements in the accessible archives. [Tardis provides monthly samples](https://docs.tardis.dev/downloadable-csv-files/overview). The usable full sessions after model development were already studied. The [QuantFeatures archive](https://huggingface.co/datasets/QuantFeatures/hyperliquid-tick-data) lists Hyperliquid best quotes and trades but requires manual access approval. We did not submit any contact information, accept terms or start a collector.

## Reproduce

Use the [V6 archive layout](tsla-v6.md#reproduce) and research dependencies. The recorded feed comparison additionally requires the original [November recordings](../lane_z/tsla_v7_windows.py). Their hashes are verified before use. The route and overlap comparisons do not need those recordings. Raw quotes, block archives and local caches stay outside Git. Run from the repository root with unused output filenames.

```sh
python -m unittest discover -s tests
node --test tests/probe-tsla-route.test.mjs

set -- --root data --clock-root data/tsla-next/v5-new/clock \
  --aws-root data/tsla-next/v6/aws --supplement-root data/tsla-fresh-cryptohft
python -m lane_z.tsla_v8 "$@" --workers 3 --output data/v8-check.json
python -m lane_z.tsla_v8 "$@" --workers 3 --recorded --output data/v8-feeds.json
python -m lane_z.tsla_v8_overlap "$@" --output data/v8-overlap.json
```

The optional block diagnostic needs the two files listed with SHA-256 digests in the [block report](../results/follow-up/tsla-v8-block.json), the lz4 executable and Python msgpack. We used lz4 1.10.0 and msgpack 1.2.4. Store the two .rmp.lz4 files together under the directory passed below.

```sh
python -m lane_z.tsla_v8_block --shard-root data/tsla-next/v8-archive --output data/v8-block.json
```

All commands above are offline. The route comparison uses the [published timing sample](../results/follow-up/tsla-v8-route.json) by default. For a separate, bounded network check on macOS with Node 22, run `node scripts/probe-tsla-route.mjs data/new-route.json`. This opens public connections, requests server time and TSLA snapshots, and exits. Supply `--route data/new-route.json` to run a different sensitivity. Samples above the 500 ms order horizon are rejected.
