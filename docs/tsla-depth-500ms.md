# TSLA paper replay with depth and trades

**Correction.** The historical tables below used exact-price debits. A buy that traded above an old ask could leave that cheaper ask available in the simulation. The same issue affected bids. The [corrected replay](tsla-robustness.md) removes levels traded through between snapshots. It supersedes the older estimates. The commands below use the legacy flag to reproduce the original calculations.

The frozen TSLA model stayed flat on both historical holdout dates. The original, cost-matched midpoint signal completed ten paper round trips after adjusting displayed depth for trades observed before arrival. September lost approximately 0.1124 USDC and October gained approximately 0.1122 USDC. The combined result was effectively flat.

## Data and execution

These are the September 1 and October 1, 2026 quote tapes already used by the TSLA model. The replay keeps its receipt-time inputs, weights, and entry gates. Open and pending positions can change which later signals each simulation attempts. Tardis publishes normalized depth updates and trades for the same instrument and dates. The book reconstruction processed **318,488** depth messages and matched all **195,875** reference snapshots at identical venue and receipt times. The trade tape supplied **58,355** unique aggressor prints across the two UTC dates. The depth messages in these files are sampled five-level snapshots, typically about 540 ms apart in the U.S. session. They leave gaps between observations. [Tardis Hyperliquid data](https://docs.tardis.dev/historical-data-details/hyperliquid) · [CSV format and reconstruction](https://docs.tardis.dev/downloadable-csv-files/overview)

Every variant uses $100 requested notional, a two-basis-point entry limit, 500 ms per order, and a five-second hold. Exits use a ten-basis-point price limit and may retry once per second for up to ten seconds after the first exit attempt. The replay applies **0.9 bp of modeled taker fees and 0.5 bp of slippage reserve per executed leg** to actual simulated turnover. [Frozen model and assumptions](tsla-execution-500ms.md) · [Hyperliquid fee schedules](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees)

- **Best quotes.** Use the original sampled best bid and ask, with size at that one price.
- **Depth.** Walk up to five recorded levels in price order as of modeled arrival. Respect the limit and allow partial fills.
- **Depth with trade adjustment.** Use the same walk and reduce displayed size by public aggressive volume on the same side and at the same price between the book timestamp and simulated arrival. Prints stamped at the book time may already be reflected in the snapshot. The adjustment counts only strictly later prints. A price level is debited for any simulated size already taken at that price during the same close.

The trade adjustment can withhold real liquidity that was replenished between samples. Cancellations and the order of hypothetical fills inside a block also remain uncertain. The results describe visible-liquidity simulations. [HyperCore matching rules](https://hyperliquid.gitbook.io/hyperliquid-docs/hypercore/order-book)

## Paper results

The cost-matched midpoint reference uses the original five-second forecast and asks it to cover the displayed spread and the same modeled fees and slippage the replay charges. It sent **64 paper attempts across the two dates** under each execution variant.

| Execution data | September closes / net USDC | October closes / net USDC | Total closes / net USDC |
| --- | ---: | ---: | ---: |
| Best quotes | 1 / +0.00816 | 0 / 0.00000 | 1 / +0.00816 |
| Reconstructed depth | 6 / −0.14292 | 14 / +0.30005 | 20 / +0.15714 |
| Depth with trade adjustment | 3 / −0.11240 | 7 / +0.11217 | 10 / −0.00022 |

For the 4,054 candidate decisions with covered arrivals, adding intervening prints reduced modeled size on 464 decisions, including 333 that went from some fill to zero. This comparison tests each candidate as a standalone paper attempt. The results file lists the closed trades of the frozen and midpoint rules with decision, entry and exit in Unix microseconds and the fee, slippage reserve, and net for each trade.

A separate stress submitted the existing **1 bp candidate screen** without the model's fill and economic gates. With depth and the trade adjustment, it made **1,372 attempts**, closed **832 round trips**, and netted **−14.79 USDC**. Those fills earned **6.61 USDC gross** before **13.76 USDC of fees** and **7.64 USDC of slippage reserve**. It lost money on each date. The wider screen helps diagnose execution and is distinct from the frozen policy, which made zero attempts. Every replay closed its simulated positions. [Full diagnostics and input hashes](../results/follow-up/tsla-depth-500ms.json)

## Longer paper holds

The exit comparison uses the same tapes, five-second forecast for entries, depth with the trade adjustment, and 500 ms per order. It sends exits after holding for 5, 15, or 30 seconds from entry. All three runs require enough time for the last possible 30-second exit retry, 41 seconds from the entry decision, before the next hourly funding boundary and inside recorded depth. The common window removed 11 wider-screen decisions and zero midpoint entry signals.

| Hold | Midpoint attempts | Closed trades | September net USDC | October net USDC | Total net USDC |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 5 s | 64 | 10 | −0.11240 | +0.11217 | −0.00022 |
| 15 s | 62 | 10 | −0.00648 | +0.06808 | +0.06160 |
| 30 s | 60 | 10 | +0.04377 | +0.09850 | +0.14227 |

All three midpoint runs closed the same ten entries at the same prices and sizes. The longer holds skipped a few subsequent attempts that would have missed in the five-second run. The 30-second exit earned 0.40696 USDC gross and retained 0.14227 USDC after 0.17016 USDC of fees and 0.09453 USDC of slippage reserve. The frozen fill-and-profit model stayed flat at every hold. The wider screen lost money even before the slippage reserve at both longer holds. Its after-cost losses were 8.16 USDC at 15 seconds and 6.37 USDC at 30 seconds. All runs closed their inventory within the budget and stayed clear of funding. This comparison reuses two dates and ten midpoint fills. It measures the impact of extending exits and leaves profitability on fresh sessions unverified. [Per-trade ledger and full diagnostics](../results/follow-up/tsla-depth-hold-comparison.json)

## December sessions with the 30-second exit

The later-session check freezes the same cost-matched midpoint entry and 30-second exit, with 500 ms per leg, 0.9 bp fees and 0.5 bp slippage per leg. It keeps the same price limits, funding guard, and trade adjustment. The December 1 tape uses Tardis best quotes, five-level depth, and trades. December 8 and 9 are separate checks with CryptoHFTData. On those dates, derive top quotes from the provider's recorded Hyperliquid book snapshots and Binance depth events, use the provider receipt timestamps for features, and cap Hyperliquid execution at five levels as before. A change of data source changes the timing and coverage of the information reaching the model. [Tardis Hyperliquid data](https://docs.tardis.dev/historical-data-details/hyperliquid) · [CryptoHFTData Hyperliquid format](https://www.cryptohftdata.com/docs/wire-format-hyperliquid-futures) · [Binance depth reconstruction](https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/websocket-market-streams/How-to-manage-a-local-order-book-correctly)

| Session | Data source | Attempts | Closed | Net USDC |
| --- | --- | ---: | ---: | ---: |
| December 1 | Tardis | 61 | 4 | +0.03662 |
| December 8 | CryptoHFTData | 119 | 8 | +0.45242 |
| December 9 | CryptoHFTData | 60 | 5 | +0.19916 |
| **Total** | | **240** | **17** | **+0.68820** |

The midpoint-only rule closed all positions with no funding crossings or unknown entry outcomes. It made 1.16327 USDC gross, then paid 0.30540 USDC in modeled fees and 0.16967 USDC in slippage reserve. The frozen fill-and-profit model stayed flat. The wider entry screen lost on the two completed runs. Its December 9 run halted with one unresolved exit and had negative closed P&L. Usable five-second forecasts covered 50.4%, 90.5%, and 88.7% of the respective session grids, including differences in publication cadence and feed gaps. Positive net results on three previously untested dates give a small historical sample, with four fills on the date using the same data source as the hold comparison. [December 1 ledger](../results/follow-up/tsla-depth-fresh-30s-2026-12-01.json) · [December 8 and 9 ledger](../results/follow-up/tsla-depth-fresh-30s-cryptohft.json)

The reports list input hashes, clock diagnostics, and paper fills. For December 1, use the download loop below with the new date and fetch the five best-quote files listed under `quote_audit` in the December 1 ledger. For December 8 and 9, install `requirements-research.txt` and save the hourly CryptoHFTData Parquet files at the relative paths listed in that ledger.

```sh
python -m lane_z.tsla_depth --legacy-exact-prints --quotes data/tardis --depth data/tsla-depth \
  --fresh-30s 2026-12-01 --output data/tsla-fresh-30s-december-01.json
python -m lane_z.tsla_depth --legacy-exact-prints --cryptohft data/tsla-fresh-cryptohft \
  --fresh-30s 2026-12-08 2026-12-09 --output data/tsla-fresh-30s-december-08-09.json
```

## Six more sessions from CryptoHFTData

The expanded replay uses the same CryptoHFTData source as December 8 and 9. It applies the frozen midpoint entry, 30-second hold, 500 ms per order, and the same fee and slippage assumptions to six previously untested regular sessions. All six midpoint runs were scoreable. On December 11 one buffered Binance update had arrived 17.58 ms before the REST snapshot needed to interpret it. The replay makes its reconstructed quote available at the snapshot receipt. [Binance local book rules](https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/websocket-market-streams/How-to-manage-a-local-order-book-correctly)

| Session | Attempts | Closed | Net USDC |
| --- | ---: | ---: | ---: |
| December 2 | 15 | 0 | 0.00000 |
| December 3 | 56 | 3 | +0.02848 |
| December 4 | 48 | 3 | −0.13734 |
| December 7 | 217 | 5 | −0.06266 |
| December 10 | 57 | 2 | +0.10444 |
| December 11 | 69 | 3 | +0.03708 |
| **Total** | **462** | **16** | **−0.03002** |

Gross profit was 0.40131 USDC. Modeled fees reduced it to 0.12403 USDC, and the 0.15404 USDC slippage reserve pushed the net below zero. Three sessions were profitable, two lost, and one had zero fills. Excluding the best session, the other five netted −0.13445 USDC. Including December 8 and 9 brings the same-archive results to +0.62156 USDC over 29 fills. The frozen fill-and-profit model stayed flat on the six added sessions. [Expanded replay and trade ledgers](../results/follow-up/tsla-depth-fresh-30s-cryptohft-expanded.json)

```sh
python -m lane_z.tsla_depth --legacy-exact-prints --cryptohft data/tsla-fresh-cryptohft \
  --fresh-30s 2026-12-02 2026-12-03 2026-12-04 2026-12-07 2026-12-10 2026-12-11 \
  --output data/tsla-fresh-30s-december-expanded.json
```

## Reproduction

Use the public best-quote files and the frozen model from the [TSLA study](tsla-execution-500ms.md). Keep the underlying depth and trade files in the ignored data directory.

```sh
mkdir -p data/tsla-depth
for day in 2026-09-01 2026-10-01; do
  date_path=$(printf '%s' "$day" | tr '-' '/')
  for kind in incremental_book_L2 book_snapshot_5 trades; do
    curl -fsSL "https://datasets.tardis.dev/v1/hyperliquid/$kind/$date_path/XYZ-TSLA.csv.gz" \
      -o "data/tsla-depth/$day-XYZ-TSLA-$kind.csv.gz"
  done
done
python -m lane_z.tsla_depth --legacy-exact-prints --quotes data/tardis --depth data/tsla-depth \
  --output data/tsla-depth-500ms-reproduction.json
python -m lane_z.tsla_depth --legacy-exact-prints --quotes data/tardis --depth data/tsla-depth \
  --compare-holds --output data/tsla-depth-hold-comparison-reproduction.json
```
