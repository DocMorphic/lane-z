# TSLA paper replay after correcting stale fills

The early exit earned **+0.22860 USDC** on 14 simulated round trips over two weeks. Holding for 30 seconds earned **+0.07066 USDC** on the same fills. The first week lost money under both rules. The two dates added to the original eight produced just one fill and a small loss. No consistent profit has been established.

## Two weeks of CryptoHFTData

Amounts are net USDC after the spread, fees and slippage reserve. The 500 ms replay matched identical entries, sides and sizes under both exit rules. All positions closed, with no unknown entries or funding crossings. Usable five-second forecasts covered 88.7% to 97.8% of each day's eligible grid.

| 2026 sessions | Closed | Fixed 30 seconds | Early exit | Early exits used |
| --- | ---: | ---: | ---: | ---: |
| Nov 30 – Dec 4 | 5 | −0.34087 | −0.08498 | 3 |
| Dec 7–11 | 9 | +0.41153 | +0.31358 | 2 |
| **Total** | **14** | **+0.07066** | **+0.22860** | **5** |

- The early exit closed 14 trades from 797 attempts. It made 0.61567 USDC before fees and the reserve, paid 0.24883 in simulated fees and set aside 0.13824 for slippage. Four days earned money, three lost and three had no fills. Fourteen trades share just seven active sessions.
- Removing the best day left +0.05330 USDC. Doubling the slippage reserve to 1 bp per leg left +0.09036. Standard fees of 9 bp per leg produced −2.01088. At 750 ms only two orders filled and neither triggered the early exit. Slower execution changed which trades filled.
- Five exits changed. The improvement on December 3 and 4 outweighed a worse result on December 8. The early exit reduced realized drawdown from 0.42174 to 0.22114 USDC, based on closed trades only.

### Reconciling the previous estimate

The previous eight dates (December 2–11) produced 29 fills for +0.62156 USDC under the old fill logic. Replaying all signals with the corrected logic left 13 fills and **+0.08137** for the fixed hold. The early exit earned **+0.23685** on those dates. On the six-session subset previously reported at −0.03002, the corrected fixed and early exits earned −0.11368 and +0.13976 respectively. Those six sessions are part of the eight.

We developed the early exit using those eight dates. November 30 and December 1 complete the two calendar weeks. They precede development in time, and December 1 also appeared in a separate Tardis study. November 30 lost 0.00825 with the early exit. December 1 had no CryptoHFTData fills. These are historical simulations. [Two-week ledger, costs and input hashes](../results/follow-up/tsla-strict-two-weeks.json)

A [separate exploratory check](../results/follow-up/tsla-strict-rolling-development.json) refit the existing fill and conditional profit regressions on 30-second labels from the wider 1 bp candidate screen. Training started with December 2–4 and expanded using only previous days. Across December 7–11 the positive-expectation screen lost 0.16982 USDC on eight closes. Adding the training fill-rate gate lost 0.57526 on two. Neither screen influenced the two exit rules.

### Separate date discrepancy

The data service supplied [eight additional sessions](../results/follow-up/tsla-strict-date-mismatch-diagnostic.json) labeled December 14–18 and 21–23. Those labels extend past the December 14 research cutoff. We excluded this whole batch from the two-week figures and from evidence of forward performance. As a sensitivity check, the fixed hold lost 0.21884 USDC and the early exit lost 0.18434 USDC. The early exit rule lost money on all four trades, including one held for 30 seconds. The older fill logic would have reported +0.70633 on 16 closes for the fixed hold.

## What changed

The earlier replay subtracted public trades from displayed size only at the identical price. A higher buy price can also reveal that cheaper offers vanished. On December 8 the archive showed an ask at 359.73 and then a buyer trading at 359.90 before our hypothetical order arrived. The old simulation bought at 359.73 and booked +0.4291 USDC. The new simulation misses that entry. Hyperliquid matches in price-time order. [Matching rules](https://hyperliquid.gitbook.io/hyperliquid-docs/hypercore/order-book) · [Archive timestamps and aggressor sides](https://www.cryptohftdata.com/docs/wire-format-hyperliquid-futures)

For each entry and exit, use the latest venue snapshot at or before arrival. Between its timestamp (exclusive) and arrival (inclusive), subtract same-price aggressive volume and discard any cheaper asks that buyers traded through. Also discard an ask at or below a subsequent aggressive sell because that price was reachable as a bid. Apply the mirror image to bids. A new snapshot can restore depth. This still cannot observe every cancellation or establish the order of hypothetical transactions inside a block. It can miss real replenishment between samples. A missed order frees the simulator to act on a later signal, so the comparison reruns the whole policy.

## Exit experiment

Both rules use the original [frozen five-second forecast](tsla-execution-500ms.md), spread and cost gate, 100 USDC requested per entry, 2 bp entry limit, 10 bp exit limit, five levels of depth, 500 ms per order, and a single position. The signal uses quotes received by decision time. All entries leave room for the full hold, both order delays and up to ten seconds of retries before a funding boundary.

- **Fixed** sends the exit 30 seconds after the entry fills.
- **Early exit** checks the Binance TSLA midpoint once, five seconds after the entry fills. If its change since the fill is negative for a long or positive for a short, send the exit then. Otherwise, including unavailable or unchanged prices, send it at 30 seconds. The first possible close is 6 or 31 seconds from the entry decision. Entry criteria stay fixed. Closing early can free up the next entry sooner.

Fees are 0.9 bp and the slippage reserve is 0.5 bp per side on executed turnover. The fee assumes the base Growth Mode tier. The archive does not establish a trader's actual fee on every date. Two independent stresses reprice the same fills with 1 bp slippage or a 9 bp standard fee. A separate 750 ms replay recomputes fills, the funding guard and the retry interval, which rises from 1 to 1.5 seconds. Unknown arrivals, unresolved positions and funding crossings disqualify an aggregate. [Trade.xyz rates](https://docs.trade.xyz/perpetuals/mechanics/fees) · [Hyperliquid fee schedules](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees)

## Original Tardis tape check

The correction reduces the September 1 and October 1 comparison to three fills from ten. At 5, 15 and 30 seconds those three trades lost 0.13454, 0.07859 and 0.02834 USDC respectively. The December 1 Tardis session closed one trade for +0.04352 USDC at 30 seconds. Keep that day separate from the CryptoHFTData replay of the same date. [Hold comparison](../results/follow-up/tsla-strict-tardis-holds.json) · [December 1](../results/follow-up/tsla-strict-tardis-2026-12-01.json)

## Reproduction

Install the research requirements and store the hourly Parquet files under the relative paths in each ledger's SHA-256 map. Each session has 42 files. The [archive API](https://www.cryptohftdata.com/docs/rest-introduction) accepts one relative path per download. Keep raw files local. The [earlier replay](tsla-depth-500ms.md#reproduction) describes the Tardis inputs. The strict fill correction is the default.

```sh
python -m pip install -r requirements-research.txt
python -m lane_z.tsla_rolling --cryptohft data/tsla-fresh-cryptohft --output data/tsla-strict-rolling-development.json
python -m lane_z.tsla_robustness --cryptohft data/tsla-fresh-cryptohft \
  --days 2026-11-30 2026-12-01 2026-12-02 2026-12-03 2026-12-04 \
         2026-12-07 2026-12-08 2026-12-09 2026-12-10 2026-12-11 \
  --output data/tsla-strict-two-weeks.json
python -m lane_z.tsla_robustness --cryptohft data/tsla-fresh-cryptohft \
  --days 2026-12-14 2026-12-15 2026-12-16 2026-12-17 2026-12-18 \
         2026-12-21 2026-12-22 2026-12-23 \
  --output data/tsla-strict-date-mismatch-diagnostic.json
python -m lane_z.tsla_depth --quotes data/tardis --depth data/tsla-depth \
  --compare-holds --output data/tsla-strict-tardis-holds.json
python -m lane_z.tsla_depth --quotes data/tardis --depth data/tsla-depth \
  --fresh-30s 2026-12-01 --output data/tsla-strict-tardis-2026-12-01.json
```
