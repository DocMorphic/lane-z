# Did the fast TSLA orders actually have a price to trade at?

**December 26, 2026. All four apparent 250 ms fills vanished on the one full weekday we could check directly.** The original model earned +0.2071 USDC after simulated costs on December 1 when fills used periodic order book snapshots. With more frequent best prices it earned zero. At 500 ms it lost 0.0468 USDC on one trade. We cannot verify [V11’s +5.1454 USDC across 15 sessions](tsla-v11.md#where-did-the-fast-profit-come-from) using the available data. The other 14 weekdays remain unresolved.

We [published the plan](https://github.com/DocMorphic/lane-z/commit/004c4f2) and [fixed the replay](https://github.com/DocMorphic/lane-z/commit/92d0ae0) before scoring the December comparison and additional windows. All results are historical paper simulations of the Hyperliquid TSLA perpetual. No watcher or forward trial was started.

## One trade explains the problem

At 09:56:40.700 New York time on December 1, the [original V1 rule](tsla-v6.md#the-rule-in-plain-language) wanted to sell 0.237 TSLA units. Its lowest acceptable price on the cent grid was 420.48. The simulator allowed 250 ms to reach the venue and waited 50 ms for the next observed block.

| Time in New York | Event |
| --- | --- |
| 09:56:40.700 | The simulated order was sent. |
| 09:56:40.903 | A more recent quote showed the best buyer offering only 420.32. |
| 09:56:41.000 | The order reached its simulated matching block. The slow snapshot still showed 420.48. |

The old simulation credited a sale at 420.48 and a later buyback for **+0.1522 USDC net**. With the new evidence the order expired unfilled. The later quote was used only to check execution. The model had exactly the same information at the decision in both cases.

## Same orders, more frequent prices

[December 1 ledger and matched entries](../results/follow-up/tsla-v12-overlap.json). Both versions used the original five CryptoHFTData decision feeds, 14,038 trade prints, entry limits, requested sizes and block times. The recorded five-level snapshots had 40,816 observations with a median spacing of 539 ms. Adding [Tardis best-quote updates](https://docs.tardis.dev/historical-data-details/hyperliquid) brought this to 132,882 observations and 128 ms. A newer best quote replaces old depth. At a shared timestamp, the best prices and sizes must agree. There were no conflicting or empty states on this date.

| Order travel per leg | Snapshot fills | Net USDC | Fills with finer quotes | Net USDC |
| --- | ---: | ---: | ---: | ---: |
| 250 ms | 4 / 101 | +0.2071 | 0 / 101 | 0.0000 |
| 500 ms | 0 / 94 | 0.0000 | 1 / 94 | −0.0468 |

We first checked each submitted order at its original arrival, including misses. All four shorts at 250 ms lost their bids. Two lower bids appeared before the matching block and two appeared in the block itself. At 500 ms one apparent miss became a buy at 422.91. We then replayed each portfolio independently, since a fill prevents another trade until the position closes. The buy exited at 422.83. Its price loss was 0.0189 USDC and costs were 0.0279.

Two timing checks addressed different sources of error.

* **Message delivery.** Sliding the November 25 delay recording across the same day in eight positions yielded seven profitable snapshot runs out of eight at 250 ms. With finer quotes, all eight had zero fills. At 500 ms both versions had a median of zero. These rotations reuse the same market events.
* **Block times.** Expanding the observed arrival clock from 269,399 to 312,552 timestamps with [V6 evidence](tsla-v6.md) raised the snapshot result to +0.3624 USDC at 250 ms and +0.0830 at 500 ms. The two finer results were unchanged. The main clock uses AWS fill-bearing blocks and the target's trade prints. Neither clock establishes where an actual order would have landed within a block.

A positive session had to earn more than 0.02149 USDC to beat one day of cash at 4% effective annual interest on 200 USDC. The finer result missed that hurdle at both speeds.

## Can individual orders confirm the measurement error?

The [November 10 check](../results/follow-up/tsla-v12-l4.json) used a separate two-minute [0xArchive sample](https://0xarchive.io/samples/evaluation/manifest.json) with 30,953 changes to individual orders in 1,354 active blocks. We reconstructed the full book, matched both later checkpoints and reconciled 208 distinct trades against resting order updates.

Every 50 ms we considered a 100 USDC order in the direction of the previous second's Binance move. We compared the same order against the complete book after its matching block and a five-level snapshot sampled every 500 ms with intervening trades deducted. This measures size available inside a limit. The probes overlap, never open positions and use no V1 forecast.

| Travel | Apparent full fills | Full size in reconstructed book | Partial only | No size | Unknown probes excluded from these counts |
| --- | ---: | ---: | ---: | ---: | ---: |
| 250 ms | 1,541 | 1,350 | 30 | 161 | 5 |
| 500 ms | 1,396 | 1,238 | 20 | 138 | 10 |

The snapshots also missed 52 full-size opportunities at 250 ms and 77 at 500 ms. When Binance had moved at least 0.03% in a second, only 56 of 89 apparent full fills at 250 ms had the full amount available. At 500 ms the figure was 50 of 52. There were 2,147 probes per speed, including 314 in that subset. The two minutes cannot supply a correction factor for other periods or prove that a real order would have filled.

## What changed when we separated the forecast and the fill?

After seeing the December overlap, we [specified a second comparison](https://github.com/DocMorphic/lane-z/commit/1f22844) on September, October and December 1. We changed how often the model saw TSLA prices and how often the simulator updated the prices available to trade. Every other market feed, model coefficient, block time, receipt-delay setting and trading cost was fixed. Each portfolio ran separately.

This [three-date replay](../results/follow-up/tsla-v12-feeds.json) uses the Tardis feeds. Its December inputs differ from the first study. The slower TSLA feed comes from actual five-level depth messages at a median spacing of 538 ms. The faster execution book adds best quotes at 126–132 ms median spacing, including [V11’s supplementary December touches](tsla-v5.md#a-gap-in-the-archive). In September one recorded depth message arrived twice. We verified identical prices and quantities at every level, retained both deliveries for model inputs and counted one execution state.

| Quotes used for decisions | Book used for fills | 250 ms net USDC (trades) | 500 ms net USDC (trades) | 250 ms median net with varying delays |
| --- | --- | ---: | ---: | ---: |
| Snapshots | Snapshots | +0.3792 (22) | +0.0400 (3) | +0.1102 |
| Snapshots | Finer | +0.0641 (9) | −0.1163 (2) | −0.0063 |
| Finer | Snapshots | +1.1417 (19) | +0.0400 (3) | +0.3269 |
| Finer | Finer | +0.2443 (6) | +0.0242 (2) | −0.0223 |

With finer decisions at 250 ms, **15 of the 19 apparent entries lost all available size** at the same simulated arrival. One full entry shrank to a partial fill. One previously missed order had some size. The complete portfolio produced six trades because the new fills and misses also changed which later orders it could take.

| Fine decisions and execution | Sep 1 | Oct 1 | Dec 1 | Total | Excluding best day |
| --- | ---: | ---: | ---: | ---: | ---: |
| 250 ms | +0.0582 | −0.0034 | +0.1895 | +0.2443 | +0.0548 |
| 500 ms | 0.0000 | −0.0418 | +0.0660 | +0.0242 | −0.0418 |

Three separate one-day cash exposures earned 0.06448 USDC. The faster case cleared cash at the fixed quote delays. It beat cash in only two of eight delay rotations. The 500 ms case beat cash in one of eight. Doubling slippage on the fixed fills left +0.2186 and +0.0104 respectively. These three dates reproduced all previously published V11 fine-feed trades and the eight timing results at both speeds.

## Additional hours

We [checked eight separate windows](../results/follow-up/tsla-v12-windows.json) with all five decision feeds, reconstructed TSLA depth, best prices, actual trades and observed block times. The three weekdays used new hours on known dates. The weekend dates had been used for [other research](weekend-momentum.md) and [an earlier Binance comparison](venue-comparison.md#fresh-frozen-binance-signal). This is a new V1 execution check on previously studied dates.

| New York time | Dates | 50 ms checks | Usable forecasts | TSLA trade prints | Entry orders |
| --- | --- | ---: | ---: | ---: | ---: |
| 04:01–07:59 | Sep, Oct and Dec 1 | 856,800 | 19,310 | 9,043 | 0 |
| 18:01–18:59 | Sep, Oct and Dec 1 | 208,800 | 393 | 1,428 | 0 |
| 09:35–15:55 | Aug 1 and Nov 1, weekend | 912,000 | 177 | 5,051 | 0 |

Only 19,880 of 1,977,600 checks had complete model inputs at the fixed delays. No forecast cleared the entry conditions. The timing shifts also produced no signals. Both order speeds and the extra-block cases remained flat. The replay could not establish an execution success rate in these windows. Cash earned 0.06448 USDC in each weekday comparison and 0.04299 in the separate weekend comparison.

## What we can conclude

We should stop crediting a fast strategy with reliable profits on the strength of periodic snapshots. Improving the inputs to the model alone left an optimistic simulation when the execution book was still slow. Even the finer quotes lack individual order priority. Our two-minute reconstruction shows that the errors can go in either direction.

We found one full weekday overlap among the 15 earlier sessions. [Tardis public samples](https://docs.tardis.dev/downloadable-csv-files/overview) cover the first UTC day of each month. The [public AWS market data](https://aws-public-blockchain.s3.amazonaws.com/?list-type=2&prefix=v1.1/hyperliquid/mainnet/market_data/20261202/15/l2Book/) we checked lacked the TSLA contract, and the [0xArchive order-level sample](https://0xarchive.io/samples/evaluation/manifest.json) did not cover the December dates. No account was opened and no paid data were requested.

The remaining test needs full, previously unused regular weekdays with synchronized Binance quotes, all four Hyperliquid inputs, trades and sufficiently frequent changes to the execution book. Reuse the same frozen model and order rules. Until then, the December 1 result is evidence of an error in the original measurement. It cannot determine the P&L on the 14 other dates.

## Assumptions and reproduction

V1 checks for a five-second move that covers the spread plus 0.028%. It requests 100 USDC rounded down to 0.001 units and allows a 0.02% worse entry. It checks Binance five seconds after matching and exits if Binance has turned against the position. Otherwise it sends the exit after 30 seconds. The [V11 execution rules](tsla-v11.md#execution-and-evidence) retain competing prints, partial fills, a 0.10% exit cushion, 30 seconds of recovery, the funding guard and one active order or position. Every order includes the named travel time, up to 500 ms for the next observed block and 500 ms acknowledgment. Unknown outcomes invalidate a portfolio. The [fee assumption](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees) is 0.9 bp plus 0.5 bp slippage per leg on actual volume. Both order speed and historical fees are unconfirmed.

Start with the [V11 local inputs](tsla-v11.md#reproduce), the three [V4 order-level sample files](tsla-v4.md#reproduce) and the [November 10 Binance hour](https://api.cryptohftdata.com/v1/download?file=binance_futures/2026-11-10/15/TSLAUSDT_orderbook.parquet) at `data/venue/hours/binance_futures_2026-11-10_15_TSLAUSDT.parquet`. Install the research dependencies and have `lz4` on PATH. The window loader can retrieve missing public Tardis files and AWS time columns. The order-level check can retrieve one hour of AWS times. Omit download flags for offline use with a populated cache. Use new output paths.

```sh
python -m pip install -r requirements-research.txt
python -m lane_z.tsla_v12_windows --download
python -m lane_z.tsla_v12_l4 --download --output data/v12-l4.json
for group in overlap windows feeds
do
  python -m lane_z.tsla_v12 --group "$group" --workers 3 --output "data/v12-$group.json"
done
python -m unittest discover -s tests
node --test tests/*.test.mjs
```

The four V12 reports reproduced byte for byte with downloads disabled. The tests reconcile the published ledgers and use synthetic order books, so they run without local market archives.
