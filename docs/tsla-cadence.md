# Checking the TSLA signal every 50 ms

**Result.** In the same ten 2026 sessions, the faster check raised net paper P&L from **+0.22860 to +1.63914 USDC**. The second week also improved. Delaying the Binance feed by another 125 ms turned the faster rule negative in both weeks. The paper result depends heavily on timing and on which displayed orders were still available.

## Comparable regular sessions

All amounts below are net USDC. The two rows use the same 09:35–15:55 New York decision window as the [previous study](tsla-robustness.md). The previous analysis had already used these dates to develop the exit. This study chose the 50 ms schedule on the first week, then [fixed it in code](https://github.com/DocMorphic/lane-z/commit/9f25739f53f438d868561cd508f58168f3cc46d7) before scoring the second week and additional windows.

| CryptoHFTData dates | Fills at 250 ms checks | Net | Fills at 50 ms checks | Net |
| --- | ---: | ---: | ---: | ---: |
| [Nov 30 – Dec 4](../results/follow-up/tsla-cadence-development.json) | 5 | −0.08498 | 13 | +0.78148 |
| [Dec 7–11](../results/follow-up/tsla-cadence-recheck.json) | 9 | +0.31358 | 18 | +0.85766 |
| **Total** | **14** | **+0.22860** | **31** | **+1.63914** |

The faster rule filled 31 of 1,141 attempts (2.7%), up from 14 of 797 (1.8%). It won 19 of 31 trades. Six days were profitable, two lost money and two had no fills. Removing the best day left +0.85481 USDC. December 7 contributed 0.78433 of the second week's 0.85766 USDC gain. No entries were unknown, every position closed and none crossed funding in the main replay.

The 31 trades earned 2.48913 USDC after the spread, before modeled fees of 0.54642 and slippage reserve of 0.30357. Fees assume the base Growth Mode tier of 0.9 bp per leg, plus a separate 0.5 bp slippage reserve per leg. These are assumptions on executed turnover. At a 9 bp standard fee, the same fills lost 3.27863 USDC. [Trade.xyz rates](https://docs.trade.xyz/perpetuals/mechanics/fees) · [Hyperliquid fee schedules](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees)

## What the simulator does

1. Re-evaluate the [frozen five-second forecast](tsla-execution-500ms.md) every 50 ms. Five offset schedules each compute features at the original 250 ms intervals. This preserves the model's return, imbalance and trailing basis windows. Each decision can use only quotes received by then.
2. Keep the same entry. The forecast must exceed the displayed spread plus 2.8 bp in absolute value, with spread capped at 5 bp. Request 100 USDC in the forecast direction with an immediate-or-cancel limit 2 bp beyond the observed touch. All schedules share one pending order or position. After a miss, wait for the acknowledgment before attempting another order.
3. Allow 500 ms per order. Use the same [five-level depth and trade-through correction](tsla-robustness.md#what-changed). Check the Binance move once, five seconds after filling. If it moved against the trade, send the exit then. Otherwise, send it after 30 seconds. Keep the 10 bp exit limit, retry budget and funding guard. The entire replay uses paper orders.

## Execution uncertainty

Only two of the 31 regular-session entries still had enough size within the original limit on the next recorded snapshot. The median age of the sampled book at entry was 420 ms. A later snapshot cannot establish whether the earlier order filled. This check is recorded only after the replay and never selects a trade. A recorder with order-level events and block ordering could resolve more of this uncertainty. [HyperCore matching](https://hyperliquid.gitbook.io/hyperliquid-docs/hypercore/order-book) · [Archive timestamps](https://www.cryptohftdata.com/docs/wire-format-hyperliquid-futures)

| Separate regular-session checks, 50 ms decisions | Closed | Net USDC |
| --- | ---: | ---: |
| Standard paper assumptions | 31 | +1.63914 |
| Double the slippage reserve to 1 bp per leg | 31 | +1.33558 |
| Give the next 50 ms of competing trades priority | 30 | +1.56967 |
| 750 ms order delay | 8 | +0.28611 |
| Extra 125 ms of Binance feed delay | 19 | −0.62299 |
| Same delayed feed, skip Binance quotes older than 250 ms | 1 | −0.11414 |

The slower order and delayed feed checks were fixed before scoring. The 750 ms case uses a 1.5-second retry interval. Each delay scenario replays the full sequence including changes to which later orders are eligible.

Two exploratory checks followed the first results. The **age guard** uses the Binance venue timestamp of the most recently received quote and blocks new entries once it is more than 250 ms old. It left the main ledger unchanged and avoided most trades in the delayed-feed case. The **competing trades** stress gives public trades in the next 50 ms priority when debiting displayed liquidity on entry and exit. It makes no newer displayed liquidity available. This deliberately pessimistic ordering is a sensitivity check only.

## Unused parts of the same dates

We reserved these windows before testing. The open covers 09:30–09:35 and the close covers 15:57–16:00 New York time. Each gets one minute of warm-up and requires room to complete the last retry strictly before the end of the window. No trades overlap the regular-session replay. These windows share dates with the main sample, so we report them separately.

| Window | Fills at 250 ms checks | Net | Fills at 50 ms checks | Net |
| --- | ---: | ---: | ---: | ---: |
| Opening minutes | 2 | +0.33646 | 11 | +2.24151 |
| Closing minutes | 0 | 0 | 0 | 0 |

One December 7 opening short accounted for +1.46256 USDC. The replay sold at 370.53 and a public sell swept that bid 16 ms after modeled arrival. Giving competing trades priority for 50 ms removed this fill and another losing trade, leaving +1.07117 USDC across nine opening trades. At 750 ms per order the opening result fell to −0.36126. With an extra 125 ms of feed delay, one arrival was unknown on December 1, so that run cannot be scored as a complete period.

## Cross-checks and rejected entries

- On the [Tardis tapes](../results/follow-up/tsla-cadence-tardis.json), the faster regular replay earned +0.26285 USDC on 16 fills. September 1 and October 1 lost a combined 0.25163. December 1 earned 0.51448 and overlaps the main archive. We never add the two providers together.
- The [date-mismatch batch](../results/follow-up/tsla-cadence-diagnostic.json) includes labels beyond the December 14 research cutoff. It is excluded from evidence of performance. The same faster regular replay lost 0.13574 USDC on 18 fills there. The opening replay earned 0.38502 on 14 fills.
- Two alternatives ran only on the first week's regular sessions. A signal based on the Binance premium relative to the preceding minute, aligned with the forecast, lost 0.15569 USDC on 21 closed trades with one unknown entry. It was incomplete. A momentum signal requiring order-flow and queue support lost 10.35879 USDC over 332 trades. Neither advanced.

The next useful test is a new, independently timed set of regular sessions with more granular execution records. These results establish neither reliable fills nor forward profitability.

## Reproduction

Install the research dependencies and retain the [archive inputs](tsla-robustness.md#reproduction) locally. The ledgers contain file hashes, timestamps and per-trade costs. Run each group separately. Output paths must be new.

```sh
python -m pip install -r requirements-research.txt
python -m lane_z.tsla_cadence --root data/tsla-fresh-cryptohft \
  --days 2026-11-30 2026-12-01 2026-12-02 2026-12-03 2026-12-04 \
  --output data/tsla-cadence-development.json
python -m lane_z.tsla_cadence --root data/tsla-fresh-cryptohft \
  --days 2026-12-07 2026-12-08 2026-12-09 2026-12-10 2026-12-11 \
  --output data/tsla-cadence-recheck.json
python -m lane_z.tsla_cadence --source tardis --root data \
  --days 2026-09-01 2026-10-01 2026-12-01 --output data/tsla-cadence-tardis.json
python -m lane_z.tsla_cadence --root data/tsla-fresh-cryptohft \
  --days 2026-12-14 2026-12-15 2026-12-16 2026-12-17 2026-12-18 \
         2026-12-21 2026-12-22 2026-12-23 \
  --output data/tsla-cadence-diagnostic.json
```
