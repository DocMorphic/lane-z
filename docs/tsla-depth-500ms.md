# TSLA paper replay with depth and trades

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
python -m lane_z.tsla_depth --quotes data/tardis --depth data/tsla-depth \
  --output data/tsla-depth-500ms-reproduction.json
```
