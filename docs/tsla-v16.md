# Does keeping a bid and offer open all session pay?

**December 26, 2026. All five complete TSLA paper sessions lost money.** On the three dates shared with V15, Hyperliquid had both of our simulated quotes available 88.27% of the time. We lost 2.26 USDC after costs on 200 USDC of fixed paper capital. Two more dates with supplemental book data lost 2.53 USDC together. We could not verify April or July. Keep this strategy offline.

[Rules fixed before scoring](https://github.com/DocMorphic/lane-z/commit/ce3d297) · [Initial simulator](https://github.com/DocMorphic/lane-z/commit/78b16bb) · [Primary results](../results/follow-up/tsla-v16/summary.json) · [Supplemental check](../results/follow-up/tsla-v16-supplement/summary.json)

## What being early bought us

On [September 1](../results/follow-up/tsla-v16/2026-09-01.json.gz) at 09:35:06.557 New York time we bid 356.03 and offered 356.40. The offer waited almost nine seconds before a buyer took 0.050 units. Buyers took two more offers at 356.71 and 356.93 before we bought anything. At 09:35:38.605 we bought back 0.050 at 356.64. Matching that purchase to the first sale gives **a loss of 0.012 USDC before costs**. We were still short 0.100 units. Offering both prices did not guarantee we could trade both at the original spread.

[Hyperliquid prioritizes price, then time](https://hyperliquid.gitbook.io/hyperliquid-docs/hypercore/order-book). We left orders in line, including partially filled orders, until the target moved more than 0.02% of the midpoint. We reviewed the latest received book every second when free to send. We replaced depleted quotes and kept inventory across trades. [V15](tsla-v15.md) canceled each pair after ten seconds plus acknowledgment and closed any imbalance.

At a midpoint of 400, the starting targets were a bid at 399.80 and an offer at 400.20, each for 0.050 TSLA. After buying 0.050 units both targets would shift down by 0.04, making a sale more attractive. The tolerance can keep existing orders in place through a small shift. We stopped and closed the position at 0.200 reported units in either direction, allowing up to 0.300 with orders still in transit.

## Results at 500 ms

Coverage measures time when **both orders were actually resting** in the simulation. Each denominator is the entire 380-minute window from 09:35 through 15:55 New York time. It includes order travel, pauses around hourly funding and session end, and pauses for stale, invalid or unusually wide quotes. We used the [same inventory and pricing rules](tsla-v16-protocol.md) throughout.

| 2026 session and evidence | Both sides | One side | Neither | Maker orders with fills | Gross USDC | Net USDC |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [September 1](../results/follow-up/tsla-v16/2026-09-01.json.gz) | 87.66% | 0.80% | 11.54% | 151 | −0.30 | −0.63 |
| [October 1](../results/follow-up/tsla-v16/2026-10-01.json.gz) | 87.59% | 0.72% | 11.69% | 143 | −0.12 | −0.44 |
| [December 1](../results/follow-up/tsla-v16/2026-12-01.json.gz) | 89.57% | 1.32% | 9.11% | 253 | −0.62 | −1.19 |
| **Three comparison dates** | **88.27%** | **0.94%** | **10.78%** | **547** | **−1.04** | **−2.26** |
| [May 1 with second archive](../results/follow-up/tsla-v16-supplement/2026-05-01.json.gz) | 90.83% | 2.04% | 7.13% | 427 | −0.92 | −2.02 |
| [June 1 with second archive](../results/follow-up/tsla-v16-supplement/2026-06-01.json.gz) | 92.15% | 0.38% | 7.48% | 74 | −0.28 | −0.51 |

The three comparison dates reached 80% coverage individually. The seven-date requirement remains unverified. No complete date earned the daily cash benchmark of 0.0215 USDC, the daily equivalent of 4% annual growth on 200 USDC.

## Why the orders lost money

On the three comparison dates, matching each closing fill to the oldest open quantity gives the following [breakdown](../lane_z/tsla_v16_review.py). A forced close uses an order priced to trade immediately. Costs include both legs.

| How the position closed | TSLA units closed | Gross USDC | Net USDC |
| --- | ---: | ---: | ---: |
| Another resting quote filled | 9.601 | +0.128 | −0.470 |
| Forced close | 7.527 | −1.166 | −1.795 |
| **Total before rounding** | **17.128** | **−1.039** | **−2.264** |

Forced closes accounted for **79% of the net loss**. Of 125 such closes, 119 followed a stale, invalid or wide market, three hit the inventory threshold and three came at a time boundary. Even the positions closed through resting orders earned too little to pay the costs. Overall we charged 0.567 USDC in fees and 0.659 in slippage. These accounting groups depend on how we match lots. They do not tell us what would have happened if we had left positions open longer.

Being early still left cancellation risk. Of 26.729 units traded through resting quotes, 7.674 units (28.7%) filled after we sent a cancellation or at the instant we sent it, before the venue acted. Waiting for the cancel acknowledgment before reposting reduced two-sided coverage to 79.70% and lost 2.83 USDC.

## Fair comparison and stress checks

The [V15 full-session policy](../results/follow-up/tsla-v15/summary.json) lost 49.88 USDC on 199,934 USDC of turnover. V16 traded smaller quantities farther from the midpoint and turned over 13,177 USDC. Loss per 10,000 USDC traded fell from 2.49 to 1.72. Multiple changes contributed. At the same V16 sizes, removing only the inventory price adjustment lost 2.99 USDC, or 2.02 per 10,000 traded. Peak absolute inventory fell from 0.250 unadjusted to 0.214 adjusted.

| Comparison across September, October and December | Both sides | Net USDC |
| --- | ---: | ---: |
| 500 ms order delay | 88.27% | −2.26 |
| 1 second delay | 87.67% | −2.88 |
| 2 second delay | 84.11% | −4.53 |
| 500 ms, require trades strictly through the price | 88.28% | −2.36 |
| 500 ms, include cancellation-block trades | 88.28% | −2.55 |
| 500 ms, wait one more block | 88.18% | −2.77 |
| 500 ms, cancel and confirm before reposting | 79.70% | −2.83 |
| 500 ms, double slippage | 88.27% | −2.92 |
| 500 ms, no inventory price adjustment | 88.27% | −2.99 |

The fresh-book stress lacked a new book within one second in a September interval, so it has no three-day total. Every scenario uses independent simulated orders. The same-block replacement assumption is optimistic about sequencing. Quotes that would trade immediately at submission to the exchange are rejected in line with [post-only behavior](https://hyperliquid.gitbook.io/Hyperliquid-docs/for-developers/api/exchange-endpoint).

## Evidence and limits

* The original April through July best-price archive could not establish the book within two seconds of placement in 18 of 28 funding intervals. The [supplemental check specified after scoring](https://github.com/DocMorphic/lane-z/commit/57d7a36) used additional [CryptoHFTData](https://www.cryptohftdata.com/exchanges/hyperliquid) best quotes only at execution. It kept the decision feed, historical trades, block sources and scoring unchanged. The April 1 opening file returned HTTP 404. Four July intervals remained unresolved. No incomplete session receives daily coverage or P&L. These are previously studied dates, with no forward or live trading.
* The [V13 timing model](tsla-v13.md#data-quality-and-execution) includes at least 419 ms of quote delivery delay, outbound travel, an observed block with a maximum 500 ms wait, and 500 ms for acknowledgments. We require opposing prints after the posting block, debit displayed volume ahead, and allow no queue advancement from inferred cancellations. Outside visible depth, only prints beyond the order can fill it. These archives cannot establish exact priority or market impact.
* [Modeled fees](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees) are 0.003% on resting fills and 0.009% on aggressive fills, plus 0.005% slippage per leg. Actual terms depend on the market and account. The replay assumes small residuals can be closed reduce-only, retries marketable limits for up to 30 seconds, and closes before funding. It models no interest, leverage or liquidation.

## Reproduce

Run the following offline from the repository root with the project environment. The reviewer checks ledger hashes, lots and cash flow using the published files.

```sh
python -m lane_z.tsla_v16_review
python -m unittest discover -s tests -p 'test_tsla_v16*.py'
```

To reconstruct fills, use the [V6 archives](tsla-v6.md#reproduce) and [V8 delay recording](tsla-v8.md#reproduce). The optional `--download` flag fetches missing public clock evidence and, in the second command, supplemental hourly books. Omit it for a cached run. Choose unused output directories. The supplement verifies the published primary summary and uses its assumptions.

```sh
python -m lane_z.tsla_v16 --workers 4 --download --output-dir data/v16-primary
python -m lane_z.tsla_v16_supplement --download --output-dir data/v16-supplement
```
