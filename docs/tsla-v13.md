# Can a ten-minute TSLA trade survive slower orders?

**December 26, 2026. Reject the pullback rule. Keep the execution checks.** In two reserved historical weeks the Hyperliquid paper strategy lost 2.07 USDC at 500 ms and 2.54 USDC at two seconds. Almost every entry still filled when we slowed down. The price moves after entry were too weak to cover costs. [Full results](../results/follow-up/tsla-v13/summary.json) · [Test plan](tsla-v13-protocol.md)

## Read the results without downloading market data

From the repository root with the Python dependencies installed, run the following command.

```sh
python -m lane_z.tsla_v13_review
```

The command checks the recorded ledger hashes, displays all six periods and explains how the profit changed when orders took longer. Add `--json` for the precise breakdown. No trading account, network access or running collector is needed.

## How it works

The old strategy tried to catch a price before it disappeared. [V12](tsla-v12.md) showed how easily a stale book could make that look profitable. This time we looked for a move that lasted minutes.

1. Check the midpoint between Hyperliquid’s best bid and ask each minute. Find a rise or fall of at least 0.30% over 15 minutes.
2. Wait four minutes for a partial move back. It must retrace at least 0.05% of the starting price and no more than half the initial move.
3. If the price recovers at least half the pullback in the next minute, try to trade in the original direction. Buy after a rise or sell short after a fall.
4. Request 100 USDC and try to close ten minutes after the entry fills. Hold only one position at a time. Skip stale quotes, wide spreads, overlapping orders and trades too close to funding or the session deadline.

**The first trade on May 4** illustrates the rule. At 10:20 New York time, TSLA had fallen 0.383%, rebounded 0.154%, then fallen another 0.118%. The 500 ms replay sold 0.255 units at 391.93 and bought them back at 389.22. Gross profit was 0.69105 USDC. Fees and slippage left **0.6632 USDC**. The other trades that day reduced the gain to 0.5283 USDC.

The setup is a hypothesis specific to this experiment. [Gao and colleagues](https://www.sciencedirect.com/science/article/pii/S0304405X18301351) found a relationship between early and late returns in equity ETFs. [Herberger and colleagues](https://doi.org/10.1007/s11408-020-00356-2) found no comparable momentum in their tests of German blue chips. Neither study tests this TSLA rule. We [published the exact conditions](https://github.com/DocMorphic/lane-z/commit/ab712ce) and [froze the implementation and inputs](https://github.com/DocMorphic/lane-z/commit/84660e4) before measuring performance.

## The two reserved weeks

All numbers are net USDC after costs. Parentheses show completed paper trades. Each speed applies to both entry and exit, before waiting for a block. The comparison is 4% effective annual cash interest on 200 USDC, or **0.1505 per seven-day week**. The trading account receives no interest and does not compound.

| Week | 500 ms | 1 second | 2 seconds | Winning days at 500 ms |
| --- | ---: | ---: | ---: | ---: |
| [April 20–24](../results/follow-up/tsla-v13/apr20.json) | −2.5507 (21) | −3.3228 (20) | −3.0602 (20) | 0/5 |
| [May 4–8](../results/follow-up/tsla-v13/may04.json) | +0.4808 (25) | +0.4816 (26) | +0.5194 (25) | 2/5 |
| **Two weeks** | **−2.0699 (46)** | **−2.8412 (46)** | **−2.5408 (45)** | **2/10** |

In the 500 ms case there were 77 signals. Eighteen arrived while another order or trade was active. Twelve were too close to the hourly or session boundary. Of the 47 orders submitted, 46 filled and 18 made money. The trades lost 0.7851 USDC at the simulated execution prices, including the bid–ask spread and available depth. Fees cost another 0.8259 and slippage 0.4589.

| Check at 500 ms | April 20 week | May 4 week |
| --- | ---: | ---: |
| Baseline | −2.5507 | +0.4808 |
| Wait for a book update before matching | −2.8420 | +0.4501 |
| Wait one extra block | −2.5401 | +0.4512 |
| Double slippage | −2.7602 | +0.2315 |
| Multiply fees by ten | −5.9455 | −3.5578 |
| Drop the best day | −2.3441 | −0.5176 |
| Median with varying quote delays | −3.0142 | +0.4808 |
| Narrow the entry price limit from 5 to 2 bp | −2.7488 | +0.5814 |
| Exit after three minutes | −1.5158 | +0.0302 |
| Take the opposite side | +0.7098 | −2.2785 |

May 5 alone earned 0.9984 USDC. Dropping that day erased the weekly gain at all three speeds. All eight quote-delay shifts beat cash in the May week at each speed. None beat it in April. Changing the trade direction helped in April and lost more in May. No comparison beat cash in both weeks.

## What did the extra delay cost?

For each slower simulation we matched entries by decision time, direction and filled quantity. A change in one fill can affect later trades because the strategy cannot trade again while a position is open. The last column before the total accounts for those unmatched orders and changes in size.

| Compared with 500 ms over the two reserved weeks | Equal-size pairs | Entry effect | Exit effect | Fee and slippage change | Other trades | Total change |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 second | 43 | −0.0140 | −0.1170 | +0.0000 | −0.6404 | −0.7713 |
| 2 seconds | 45 | +0.0262 | −0.2191 | +0.0000 | −0.2781 | −0.4709 |
| Wait for updated book at 500 ms | 45 | +0.0234 | −0.0230 | +0.0000 | −0.3224 | −0.3221 |

The 45 trades present at both 500 ms and two seconds lost 2.3480 and 2.5408 USDC respectively. The one additional trade at 500 ms earned 0.2781. That explains why shortening order travel helped a little while the entire strategy still lost money. Figures are rounded. Matching is an after-the-fact explanation and never selects trades.

## Already studied sessions

The following controls are separate from the two reserved weeks. The three isolated dates have finer quotes. Their cash hurdle is 0.0645 USDC over three daily exposures. The other rows use full weeks. The June week retains the low-coverage June 12 session.

| Period | 500 ms | 1 second | 2 seconds | 500 ms excluding best day |
| --- | ---: | ---: | ---: | ---: |
| [May 11–15](../results/follow-up/tsla-v13/may11.json) | +1.3734 (30) | +1.3348 (30) | +0.8244 (29) | −0.0344 |
| [May 18–22](../results/follow-up/tsla-v13/may18.json) | −2.1381 (26) | −2.5025 (26) | −2.8188 (25) | −2.4419 |
| [June 8–12](../results/follow-up/tsla-v13/june.json) | −2.1419 (39) | −2.1431 (39) | −2.0204 (38) | −2.3924 |
| [September 1, October 1 and December 1](../results/follow-up/tsla-v13/regular.json) | −0.3069 (8) | −0.4909 (8) | −0.4990 (8) | −0.4284 |

Across all 28 sessions, the 500 ms simulation completed 149 trades for −5.2834 USDC. It lost 7.0545 at two seconds. The five weeks and the three individual dates are historical observations from different months. These totals describe the sample and do not estimate an annual return.

## Data quality and execution

* The new weeks contain 140 hourly [CryptoHFTData](https://www.cryptohftdata.com/exchanges/hyperliquid) files and 70 hours of [AWS block timestamps](tsla-v6.md#reproduce). The buffered windows include 422,546 snapshots and 148,936 distinct trade prints. Regular hours contain 147,733 prints. At the median delivery floor, 3,569 of 3,600 checks had fresh quotes at all four required times. April 24 had a 101.349 second book gap. The weekly book data are periodic snapshots and cannot prove a real fill.
* The [signal](../lane_z/tsla_v13_signal.py) uses the last delivered price at each original cutoff. Quotes expire after two seconds. We use the [November 25](tsla-v8.md) median floor of 419 ms or eight shifts of the same recording, preserving later archive receipts. Shifts are sensitivity checks on the same dates.
* The [order clock](../lane_z/tsla_v13_order.py) allows up to 500 ms for the first observed block after transport. The refresh comparison then waits up to one second for a new venue book at or after that block, then up to 500 ms for the next eligible block. The original order limit stays fixed. The hold clock starts when the order matches. We verified six additional block times during the April week and eight during the May 11 week using the [clock audit](../lane_z/tsla_v11_clock.py).
* Simulated orders use a 0.001 lot size, a 5 bp entry cushion, a 10 bp exit cushion, 500 ms acknowledgments, partial fills and up to 30 seconds for exit retries. The clock reserves 39 seconds beyond the hold. Intervening trades reduce available size. An unknown order or unresolved exit invalidates the run. All reported paths completed.
* One basis point is 0.01%. We assumed 0.9 bp of taker fees under [Hyperliquid Growth Mode](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees) and 0.5 bp slippage per leg on actual volume. Historical account fees and live order speeds are unverified. No leverage, margin, liquidation or forward performance is modeled.

## Reproduce the full simulation

Use the [V11 archive setup](tsla-v11.md#reproduce) for the controls. The new loader verifies the ten daily input hashes. Use a new directory for the output. The download flags retrieve missing historical market files or block evidence only. Omit them when the local cache is complete.

```sh
python -m pip install -r requirements-research.txt
python -m lane_z.tsla_v13_days --download
python -m lane_z.tsla_v13 --workers 3 --download --output-dir data/v13-replay
python -m lane_z.tsla_v13_review --folder data/v13-replay
python -m unittest discover -s tests
node --test tests/*.test.mjs
```

All six ledgers and the summary reproduced byte for byte offline. The simulator cannot send an order or start a watcher.
