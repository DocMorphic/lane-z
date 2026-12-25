# How fast does the TSLA paper strategy need to be?

**December 25, 2026. V1 earned 2.95 USDC after costs on 85 trades with 100 ms of simulated transport per order.** It made money on each of the three full dates. At the original 500 ms it made 0.21 on two trades. Slower data and an extra block often erased the consistency. We have no fresh full session or measured order latency to confirm the fast result.

## The five delays

A Binance move can point to where Hyperliquid's TSLA perpetual is heading. The [V1 rule](tsla-v6.md#the-rule-in-plain-language) checks every 50 ms. It goes long or short when a five-second forecast exceeds the spread plus modeled costs. It asks for 100 USDC and allows a price change of at most 0.02% on entry. If Binance reverses against the position after five seconds, V1 sends an exit. Otherwise it sends one after 30 seconds.

We [fixed the rules before scoring](https://github.com/DocMorphic/lane-z/commit/c06fa5ff1c011b8723c83e7a964f1325d4fb5458). Each row uses the same original forecast and quotes on September 1, October 1 and December 1, 2026. All figures below are historical simulations. Each cell in the last four columns is net USDC. A trade means one completed round trip, including partial fills.

| One-way delay | Orders sent | Trades | Sep 1 | Oct 1 | Dec 1 | Total |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 50 ms | 180 | 101 | +0.4785 | +0.7337 | +2.3484 | **+3.5606** |
| 100 ms | 169 | 85 | +0.3421 | +0.7089 | +1.8982 | **+2.9492** |
| 250 ms | 183 | 49 | −0.0085 | +0.4058 | +0.8013 | +1.1985 |
| 500 ms | 186 | 2 | 0 | +0.0335 | +0.1752 | +0.2087 |
| 750 ms | 185 | 1 | −0.0863 | 0 | 0 | −0.0863 |

The simulator waits for the next observed Hyperliquid block after each order reaches the venue. Acknowledgment then takes another one-way delay. A position or an outstanding order can block the next decision. Each row therefore has its own sequence of orders, retries and exits. [Full ledgers and input hashes](../results/follow-up/tsla-v7-check.json)

At 100 ms the simulator filled 34 of the 85 entries only partially. The strategy earned 4.6631 USDC after crossing the book. Fees cost 1.1018 and slippage cost 0.6121. December supplied 64% of the final result. Removing December left +1.0510. Removing just the single best trade left +2.4876. These totals cannot be interpreted as a return on a funded account. They cover three nonconsecutive dates previously studied in [V5](tsla-v5.md) and [V6](tsla-v6.md).

## When the price went away

To isolate entry speed, we took the exact 186 orders sent at 500 ms and tried each individually at every delay. The decision, side, limit and requested quantity stayed fixed. These attempts can overlap, so we count fills only. The table above measures what the sequential strategy could earn.

| Delay | Median time to match including block wait | Full fills | Partial fills | Outside limit | No size left |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 50 ms | 93.5 ms | 82 | 35 | 69 | 0 |
| 100 ms | 140.0 ms | 61 | 39 | 86 | 0 |
| 250 ms | 290.0 ms | 26 | 28 | 128 | 4 |
| 500 ms | 537.5 ms | 2 | 0 | 184 | 0 |
| 750 ms | 792.0 ms | 1 | 1 | 184 | 0 |

At decision time the median visible Hyperliquid quote was already **379.5 ms old**. Looking back at the exchange's own timestamps, 44 orders were already outside the price limit at the moment we sent them. We only used that information after the replay. A further 25 were outside by the first match opportunity at 50 ms. Of the 117 that could fill at 50 ms, 115 missed at 500 ms.

## What breaks the result?

Each column changes one assumption at a time. The first two replay all orders. The last two change the cost charged on the original filled volume.

| Delay | Binance data 125 ms later | Expire displayed size after 250 ms | 1 bp slippage per leg | 9 bp fee per leg |
| ---: | ---: | ---: | ---: | ---: |
| 50 ms | +1.7598 | +3.5992 | +2.7857 | −8.9919 |
| 100 ms | +1.5307 | +2.8971 | +2.3371 | −6.9671 |
| 250 ms | +0.0027 | +1.0302 | +0.9136 | −3.4168 |
| 500 ms | −0.0418 | +0.2087 | +0.1887 | −0.1145 |
| 750 ms | −0.0782 | −0.0863 | −0.0963 | −0.0418 |

The main replay charges 0.9 bp of taker fees and 0.5 bp slippage on the actual amount executed on each leg. One basis point is 0.01%. We retained this discounted fee assumption for comparability. Public TSLA metadata checked on November 25 and December 25 showed growth mode enabled. These observations cannot establish the exact historical rate on every trade. [Hyperliquid fee schedules](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees) · [Trade.xyz rates](https://docs.trade.xyz/perpetuals/mechanics/fees)

### Uneven delivery and missed blocks

We [specified an additional timing check](https://github.com/DocMorphic/lane-z/commit/8c0a7dc47733839033a613a8a6e5f0df26877470) after seeing the fixed-delay results. It assigns a 100 ms outbound delay to 80% of time bins, 250 ms to 15% and 500 ms to 5%, in expectation. These are assumed weights. Acknowledgment always takes 500 ms. Each of 32 random seeds assigns a delay to every 50 ms interval in advance. The same seed gives the same delays at the same times across scenarios. Entry, exit and retry orders use the interval in which they are sent.

| Timing assumption | Minimum net | Median net | Maximum net | Positive total | Positive on all three dates |
| --- | ---: | ---: | ---: | ---: | ---: |
| Variable transport | +1.7078 | +2.5985 | +3.2691 | 32/32 | 32/32 |
| Wait one more observed block per order | +0.7939 | +1.6853 | +2.3073 | 32/32 | 8/32 |
| Add 125 ms Binance delay | +0.6143 | +1.2971 | +1.9038 | 32/32 | 32/32 |
| Both changes | −0.1322 | +0.2493 | +0.6816 | 30/32 | **1/32** |

The 32 paths reuse the same market history. They measure sensitivity to order timing. They provide no additional independent dates. [Per-day timing results](../results/follow-up/tsla-v7-jitter.json)

### Connection check

A [one-time check](../results/follow-up/tsla-v7-heartbeat.json) on December 25 sent 24 [public WebSocket heartbeats](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/websocket/timeouts-and-heartbeats) on one warmed connection. Median round-trip time was 244.82 ms and the nearest-rank 95th percentile was 328.53 ms. No account, order or subscription was involved.

A heartbeat cannot establish one-way latency, order processing time, route symmetry or inclusion in a particular block. We tried two illustrative outbound timings by drawing from the 24 samples with replacement and rounding up to the next millisecond. We kept the 500 ms acknowledgment and the same three dates. Each cell shows median net USDC with the number of paths profitable on all three dates in parentheses.

| Outbound timing proxy | Ordinary block wait | Extra block | Extra Binance delay | Both changes |
| --- | ---: | ---: | ---: | ---: |
| [Half the measured round trip](../results/follow-up/tsla-v7-rtt-2.json) | +2.7014 (31/32) | +1.7869 (11/32) | +1.0357 (0/32) | +0.2791 (14/32) |
| [Full measured round trip](../results/follow-up/tsla-v7-rtt-1.json) | +1.0522 (7/32) | +0.3334 (23/32) | +0.0109 (2/32) | −0.0185 (0/32) |

These proxies are separate scenarios. They do not bound a real order's latency. In the last cell, every path lost money overall and the median path had just two trades.

## Is an earlier signal better?

We tested two ideas using only quotes available by decision time. [Research on order flow imbalance](https://arxiv.org/abs/1011.6402) motivated the first. Public best quotes show changing size but cannot identify which market maker acted or distinguish cancellations from trades.

**Binance pressure before the price moves.** Over 250 ms, measure changes in the best bid and ask queues. Require pressure equivalent to at least one typical one-sided queue, a matching current imbalance, and no movement in the Binance midpoint. Require Binance and Hyperliquid quotes at most 250 and 500 ms old respectively. The Hyperliquid entry price must have stayed constant with no size decline for 500 ms. Take at most one signal per distinct Binance update. Keep V1's exit rule, entry limit, size and spread cap.

Of 10,283 signals, Binance's observed midpoint moved in the predicted direction 3,080 times over the next 500 ms, moved against it 1,242 times and stayed flat 5,961 times. The signed average change was only 0.153 bp. Binance supplied the signal. We traded the Hyperliquid price in the simulation. The sequential rule closed 1,982 trades at 500 ms, losing 13.3153 USDC before fees and slippage and **65.8915 USDC after costs**. It lost on all three dates. Reject this rule.

**Watch for thinning liquidity on Hyperliquid.** Of the 186 original submissions, 110 saw a change to the entry-side price in the prior 500 ms. The price held steady on 76, including 20 with a net decline in size. The strategy that restricted V1 to unchanged prices with stable or rising displayed size sent 75 orders and filled none at 500 ms. Skipping those signals changed the order sequence.

## Other dates and remaining limitations

- [Four earlier dates](../results/follow-up/tsla-v7-early.json) had best quotes and trade prints only. They overlap V1 model development, so we tested only the pressure rule. All four 500 ms runs had an unresolved exit. We report no aggregate profit on these dates.
- [Two November recordings](../results/follow-up/tsla-v7-windows.json) allowed 13 minutes and 35 seconds of decisions in total. We excluded a November 24 outage, an earlier quarantined recording and stale quotes. We paired the original best quotes with independent trade and block timestamps. V1 had no fills at any speed. The pressure rule lost 0.5249 USDC on 13 trades at 500 ms. These recordings were used in previous research and have no full depth.
- The [execution clock](tsla-v6.md#timing-and-costs) can miss quiet blocks. A later observed block may already reflect cancellations or other orders. [Price-time priority](https://hyperliquid.gitbook.io/hyperliquid-docs/hypercore/order-book) and our actual queue position cannot be reconstructed from snapshots. Unknown arrivals, unresolved positions and funding crossings disqualify sequential results.

Keep V1 as the research control. Use **100 ms as a hypothesis to test** on genuinely new full sessions, alongside the 500 ms benchmark, without tuning to these dates. The speed advantage is promising in the replay. It has yet to demonstrate repeatable forward profits or sustained returns above 4% cash.

## Reproduce

Install the research dependencies and use the [V6 archive layout](tsla-v6.md#reproduce). The full-session reports use the same local Tardis, AWS and supplemental inputs. Raw market data stays local. Run from the repository root with unused output filenames.

```sh
python -m unittest discover -s tests
base=data/tsla-next/v5-new
aws=data/tsla-next/v6/aws
python -m lane_z.tsla_v7 --group check --root data --clock-root "$base/clock" \
  --aws-root "$aws" --supplement-root data/tsla-fresh-cryptohft --output data/v7-check.json
python -m lane_z.tsla_v7 --group early --root data --clock-root "$base/clock" \
  --aws-root "$aws" --output data/v7-early.json
python -m lane_z.tsla_v7_jitter --root data --clock-root "$base/clock" \
  --aws-root "$aws" --supplement-root data/tsla-fresh-cryptohft --output data/v7-jitter.json
```

For the heartbeat scenarios append `--heartbeat results/follow-up/tsla-v7-heartbeat.json --divisor 2` or `--divisor 1` to the last command and use separate outputs. To take a new bounded network sample, run `node scripts/probe-hyperliquid-rtt.mjs data/new-heartbeat.json` with Node 22 or later. This is the only command here that opens a network connection.

For the short recordings use `--group windows --root data --trade-root data/tsla-next/v7/trades --aws-root data/tsla-next/v7/aws` with a separate output. The [loader](../lane_z/tsla_v7_windows.py) requires the original local captures and verifies their archived hashes. The report lists the required hourly files. For future archived full sessions, supply the matching files and use `--group later --days` with ordered full-session ISO weekdays from one later week. The runner does not check the holiday calendar. All strategy replays are offline.
