# TSLA opening trades under a faster quote replay

**Decision on December 25, 2026 — keep the strategies in research.** The Bybit-confirmed V2 rule lost 0.6690 USDC across eight additional openings. The new five-second breakout lost 0.3857 USDC across the original two weeks. The strongest remaining lead is the simpler V1 rule in regular hours, but only ten trades on three dates support it on the finer feed.

All figures are historical paper P&L in USDC. Each order requests 100 USDC on Hyperliquid at 500 ms one-way delay unless marked otherwise. Execution includes the spread and any depth walked, plus a modeled 0.9 basis point taker fee and 0.5 basis point slippage reserve per leg on actual turnover. The fee is a Growth Mode assumption. The archive cannot verify account charges. [Hyperliquid fee schedules](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees)

## How one profitable short disappeared

At the December 1 open, the [original trade](../results/follow-up/tsla-open-development.json) required a buyer at **415.906802 or better**. A 485 ms old snapshot suggested that the short could fill at 415.91. A best bid update just 8 ms before the order's modeled arrival showed **415.74**. The order missed when replayed with that update.

December 1 is the only shared date between the ten main sessions and the three later Tardis samples. We held the [CryptoHFTData](https://www.cryptohftdata.com/docs/wire-format-hyperliquid-futures) signals, local quotes, limits, timers and delays fixed. Only the execution data changed. A miss can free the strategy to try again, so the replay recomputes every subsequent order. [Paired trade ledger](../results/follow-up/tsla-overlap.json)

| December 1 rule | Original fills | Original net | Tardis execution fills | Tardis execution net |
| --- | ---: | ---: | ---: | ---: |
| V1 open | 1 | +0.42811 | 1 different trade | +0.28172 |
| V2 with Bybit, open | 1 | +0.42811 | 0 | 0 |
| V3 open | 1 | +0.14252 | 1 | +0.13292 |
| V1 regular | 2 | +0.23521 | 2 different trades | +0.00141 |
| V2 with Bybit, regular | 2 | +0.23521 | 2 different trades | +0.00141 |

The two original regular-session sells also faced bids below their limits. The new winners and losers cannot be extrapolated to the other nine dates. Their independent best quotes were unavailable.

## Why the execution model changed

On September 1, October 1 and December 1, [Tardis](https://docs.tardis.dev/historical-data-details/hyperliquid) recorded five levels about every 500 ms and also captured best bid and offer changes by block. The earlier replay used quotes to decide and depth plus trades to simulate fills. A cancellation between snapshots could leave the replay trading against a price that had vanished.

The revised replay uses **local receipt time** for every decision. For both entry and exit, it uses the most recent **exchange-time** state at or before arrival. A newer best quote replaces both sides and removes any older deeper size. Simultaneous depth and best quotes must agree on both top prices and sizes to retain depth. A conflict makes that state unknown. The replay still debits intervening trade prints. Missing entry coverage, unresolved positions and funding crossings disqualify a result. Public quotes cannot establish where a hypothetical order would be placed in [HyperCore's matching sequence](https://hyperliquid.gitbook.io/hyperliquid-docs/hypercore/order-book).

In the **separate three-date Tardis replay**, six of the original seven V2 + Bybit opening entries had a best quote outside their limit at arrival, including all three winners. These seven trades were a different sample from the seven in the ten-day main study. Using the updated execution model left one new September trade. Giving competing trades priority removed that trade too. [Original entry checks and updated fills](../results/follow-up/tsla-open-tardis.json)

### Both decisions and execution from Tardis

These results supersede the Tardis rows in the [V2 report](tsla-v2.md). Regular means 09:35–15:55 New York time and open means 09:30–09:35. Each scenario reruns the entire position and acknowledgment sequence.

| Market and rule | Fills at 500 ms | Net | Competing priority | Expire after 250 ms | 750 ms orders |
| --- | ---: | ---: | ---: | ---: | ---: |
| [TSLA](../results/follow-up/tsla-touch-tardis.json) V1 regular | 10 | +0.31299 | +0.13522 | +0.26947 | +0.04352 |
| TSLA V2 with Bybit, regular | 4 | +0.10046 | +0.10173 | +0.05856 | +0.04352 |
| TSLA V1 open | 4 | +0.74165 | +0.45361 | +0.74165 | −0.04046 |
| TSLA V2 with Bybit, open | 1 | +0.32359 | 0 | +0.32359 | +0.54566 |
| [NVDA](../results/follow-up/tsla-touch-nvda.json) V2 regular | 0 | 0 | 0 | 0 | −0.16661 |
| NVDA V2 open | 1 | +0.21300 | 0 | +0.21300 | +0.08001 |

V1 regular was positive on each date, with +0.12107 left after removing its best trade. Only one trade filled at 750 ms. Delaying the Binance feed by 125 ms left +0.00171 on two trades. The opening V1 result depended on one December trade worth +0.72744. These samples are too small for a claim of repeatability.

## Did the earlier opening gains repeat?

[V2 with Bybit](tsla-v2.md#additional-price-feed-and-second-stock) checks the five-second forecast against costs, rejects slow or thin quotes and requires the last second of Bybit price movement to agree. It exits after five seconds on a Binance reversal, otherwise after 30 seconds.

| CryptoHFTData openings | Fills at 500 ms | Net | 750 ms orders |
| --- | ---: | ---: | ---: |
| [Nov 30 – Dec 4](../results/follow-up/tsla-open-development.json) | 1 | +0.42811 | 0 |
| [Dec 7–11](../results/follow-up/tsla-open-recheck.json) | 6 | +2.16718 | −0.19313 |
| [Dec 14–23 diagnostic](../results/follow-up/tsla-open-diagnostic.json) | 12 | −0.66898 | −0.55215 |
| [Dec 24 half-day](../results/follow-up/tsla-open-half-day.json) | 1 | −0.01789 | 0 |

One December 7 short generated 1.46256 of the first ten sessions' 2.59530 USDC. A sell swept the bid just 16 ms after simulated arrival. On the additional eight dates the loss started before fees, with −0.33332 gross. All 32 mixed-delay runs lost money there. These eight dates now include Bybit confirmation but had already been studied under other rules and had a [prior research cutoff discrepancy](tsla-v2.md#additional-price-feed-and-second-stock). They remain diagnostic. None of the dates is forward evidence.

## V3 tested a different idea

Could a move sustained on three exchanges avoid chasing short-lived price differences? The [opening range research by Zarattini and coauthors](https://papers.ssrn.com/sol3/Delivery.cfm?abstractid=4729284&mirid=1) studied US stocks. This experiment uses a one-minute range on equity perpetuals with its own confirmation, sizing and exit rules.

1. Sample each venue's TSLA midpoint every 50 ms during the first minute from 09:30 New York time. Require at least 90% valid observations on each venue.
2. Starting at 09:31, require Hyperliquid, Binance and Bybit to stay above their respective opening highs for five seconds to buy. Sell short on the symmetric move below all three lows. Each direction gets one chance, even if the order misses.
3. Require a Hyperliquid spread at most 5 basis points and at least 100 USDC displayed on the entry side with equivalent support on Binance. Hyperliquid quotes expire after two seconds. Each external feed must have a quote no more than 250 ms old and pass that test at least 11 times in the previous 20 quarter-second samples.
4. Send an immediate-or-cancel paper order up to 10 basis points beyond the displayed price. Send the exit **five seconds after the fill**. Both orders take 500 ms to arrive. Allow a 10 basis point exit limit and up to ten seconds of retries. Use one position at a time, wait for acknowledgment and retain V2's 41-second safety margin before 09:35 or funding.

We [froze the implementation](https://github.com/DocMorphic/lane-z/commit/5caf3325e7b9baecb4b2ef540f0b76f49182e61e) after development on the first five dates and before scoring the other groups. Earlier work had used these markets and dates. The table keeps archives and periods separate.

| V3 sample | Fills | Net | Priority | 750 ms orders | Profitable delay paths |
| --- | ---: | ---: | ---: | ---: | ---: |
| Nov 30 – Dec 4 development | 4 | +0.08563 | +0.03384 | +0.04353 | 32/32 |
| Dec 7–11 recheck | 3 | −0.47138 | −0.47138 | −0.47664 | 0/32 |
| Dec 14–23 diagnostic | 7 | −0.00505 | −0.07354 | +0.03145 | 7/32 |
| Dec 24 half-day | 1 | +0.02983 | +0.02983 | +0.03485 | 32/32 |
| [Sep, Oct and Dec 1](../results/follow-up/tsla-open-tardis.json) | 3 | +0.23097 | +0.23097 | +0.15397 | 32/32 |
| [May, Jun and Jul 1](../results/follow-up/tsla-open-early.json) | 2 | −0.22650 | −0.22650 | −0.22839 | 0/32 |

The early Tardis comparison uses best quotes and trades only. No deeper levels were inferred. V2 is excluded because these dates precede or overlap its model validation.

**Why V3 failed.** Its first week lost 0.05689 after removing the best trade. In week two all three trades lost. Price movement and crossing the spread cost 0.38750 before another 0.05392 in fees and 0.02996 in slippage. Reducing the entry allowance to 2 basis points still lost 0.14690 over the two weeks. For scale, 100 USDC at 4% annual compound growth earns about 0.07525 in seven days. The order size is only a comparison amount. These sparse fills do not establish a portfolio return.

Other [first-week alternatives](../results/follow-up/tsla-open-development.json) included a price gap adjusted for the typical difference between exchanges, an immediate breakout and a bet on reversal after confirmation. The flexible gap made 0.04356 on two trades and had zero fills at 750 ms. The immediate breakout using V2 exits went from +0.41107 to −0.21260 at 750 ms. Trading against the sustained move with a five-second exit lost 0.45305.

**Stress assumptions.** Priority lets the first public event within 250 ms after arrival consume liquidity before the order. Expiry removes displayed size older than 250 ms. Mixed-delay paths independently vary each submission between 500, 625 and 750 ms with hypothetical probabilities of 80%, 10% and 10%. Acknowledgment takes another 500 ms. Each seed uses the same delay for a given send timestamp across policies. The 32 paths reuse the same sessions and do not increase the sample size.

**Next evidence worth collecting.** Keep V1 regular fixed for unseen full dates with block-level quotes and trades. Compare fill availability, after-cost P&L, and the result without the best trade across multiple separated periods, including slower execution. More tuning on these dates would select for quirks of the samples. No watcher or order submission is needed for archive replay.

## Reproduce

Use the [V2 input layout](tsla-v2.md#reproduction). The daily file hashes identify the required sources. CryptoHFTData opening runs use only the 14 UTC hour for the dates above. The paired run needs the full day. The public ledgers contain derived results and input hashes. Raw market files remain local. Use unused output paths.

```sh
python -m pip install -r requirements-research.txt
for group in development recheck diagnostic half-day; do
  python -m lane_z.tsla_open --root data/tsla-fresh-cryptohft --group "$group" \
    --output "data/open-$group.json"
done
for group in early tardis; do
  python -m lane_z.tsla_open --root data --group "$group" --output "data/open-$group.json"
done
for market in tardis nvda; do
  python -m lane_z.tsla_v2 --root data --source "$market" --touch \
    --days 2026-09-01 2026-10-01 2026-12-01 --output "data/touch-$market.json"
done
python -m lane_z.tsla_overlap --crypto-root data/tsla-fresh-cryptohft --tardis-root data \
  --day 2026-12-01 --output data/overlap.json
python -m unittest discover -s tests
```
