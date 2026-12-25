# Can we still trade at the price TSLA showed us?

**December 25, 2026 · Historical paper replay.** The original TSLA rule made **+0.20868 USDC on two completed trades in 186 attempts** after the timing and quote checks below. One December trade supplied 84% of that gain. With either slower order delivery or extra delay on the Binance feed, the result turned negative. Keep the model as a research control. There is too little evidence to claim a repeatable advantage over 4% cash.

## Where the trades went

We replayed the same three sessions from the [previous study](tsla-v4.md) on September 1, October 1 and December 1, 2026. A paper order requests 100 USDC on Hyperliquid's TSLA perpetual. Each row reruns decisions from a flat position. Profit is net USDC for the whole period.

| How we timed execution | Completed trades | Net |
| --- | ---: | ---: |
| [Original quotes](../results/follow-up/tsla-v5-tsla.json) at exactly 500 ms | 10 | +0.31299 |
| Add a [second quote archive](../results/follow-up/tsla-v5-tsla-check.json) on December 1, still exactly 500 ms | 9 | +0.26947 |
| Add the wait to the next observed block after 500 ms on each order | 2 | +0.20868 |
| Same block rule with 750 ms order delay | 1 | −0.08631 |
| Same block rule with 500 ms orders and 125 ms extra Binance delay | 1 | −0.04181 |

The [order-by-order audit](../results/follow-up/tsla-v5-audit.json) reproduced all ten original decisions. Eight had moved beyond our limit by the time the simulated order could match. All eight were still eligible to send. Across all 186 attempts, the median quoted price moved **6.43 basis points** in the direction we predicted, making entry more expensive. The order allowed just 2 basis points. One basis point is 0.01%, or one cent on 100 USDC. All 184 misses were outside the price limit.

The remaining trades were both shorts. October 1 made 0.03349 after a five-second exit signal. December 1 made 0.17519 after a 30-second exit signal. September 1 had no fills. Combined gross profit after crossing the book was 0.26453. Fees took 0.03591 and the slippage reserve took 0.01995. Repricing the same trades at 1 bp slippage per leg left +0.18873. At ten times the assumed fee, they lost 0.11448.

## What happens if we accept a worse entry?

We [set one wider limit before rerunning](https://github.com/DocMorphic/lane-z/commit/f03fb346e45fb43088eddc3807c903fb055f3d2c) after identifying price misses. Give the entry the same 10 bp allowance as the exit. Keep the forecast, order size, fees, holding rule and timing unchanged. Replay every decision from scratch because more fills keep us busy longer.

| TSLA at 500 ms | Attempts | Trades | Sep 1 | Oct 1 | Dec 1 | Total net |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2 bp limit | 186 | 2 | 0 | +0.03349 | +0.17519 | +0.20868 |
| 10 bp limit | 142 | 121 | −1.31851 | −0.82674 | −0.85332 | −2.99856 |

**Reject the wider entry.** It lost on all three dates. Of the 121 trades, 52 filled only part of the requested size. The midpoint moved in our favor by 0.88788 USDC in total, but crossing the book cost 1.52066. We were down 0.63278 before another 1.52086 in fees and 0.84492 in slippage. At 750 ms it lost 3.28644 on 119 trades. With the extra 125 ms of Binance delay it lost 3.07206 on 128 trades. [Full wider-limit ledger](../results/follow-up/tsla-v5-audit.json)

The next useful change to [V4](tsla-v4.md) would be to train its fill and profit estimates on **orders priced at the next block**. At the strict limit these sessions provide only two fills. Fitting another filter to those two outcomes would give little evidence about future trades. Reserve new dates for evaluation.

## Can we trade after other people hit the book?

We [froze the two new rules and block timing code](https://github.com/DocMorphic/lane-z/commit/5897d255941b1372eea0daee6643a61ada4685f6) before scoring the five markets. Lo and Hall's [research on order book recovery](https://www.sciencedirect.com/science/article/pii/S0165188915001797) motivated a simple question. After a burst of buying or selling, is there still a gap we can trade, or does the price reverse? Anonymous prints cannot identify a market maker's intent.

1. Every 50 ms from 09:35 to 15:55 New York time, add the dollar value of aggressive buys and subtract aggressive sells over the last second. Count a trade only after receipt. Require at least 100 USDC of net pressure in either direction.
2. Wait for a Hyperliquid quote at or after the latest observed trade timestamp. It must be at most 500 ms old. Require a Binance quote at most 250 ms old and at least 100 USDC on both relevant sides. Cap the Hyperliquid spread at 5 bp.
3. Adjust Binance prices for the typical difference between venues over the preceding minute. Use the mean log price ratio sampled every 250 ms, excluding the current observation, with at least 75% coverage. Compare the adjusted Binance bid to the Hyperliquid ask for a buy and the adjusted ask to the bid for a sell.
4. Require the price gap to cover half the current spread for the exit, 2.8 bp for round-trip fees and slippage, and the 2 bp entry allowance. Take the first qualifying signal per latest trade timestamp. A missed or blocked signal still consumes that opportunity.
5. **Follow** trades a qualifying gap in the same direction as local pressure. **Fade** trades one in the opposite direction. These are separate simulations. Both send the exit five seconds after an entry fill.

The [early TSLA check](../results/follow-up/tsla-v5-early.json) used best quotes and trades only on April 1, May 1, June 1 and July 1. Follow earned 0.22635 on three fills and fade earned 0.09929 on two. **All five occurred on May 1.** On the three later dates with depth, following pressure lost money each day. It earned 0.10161 gross and paid 0.18759 in fees and slippage. Fading lost 0.04772 on one trade. We excluded V1 from the early check because the dates overlap model development.

### Five-market comparison

Each cell gives net USDC and completed trades in parentheses. We kept each symbol and rule separate. The 750 ms and delayed Binance columns are independent changes to the main 500 ms case. All include the wait for an observed block.

Market | Rule | Attempts at 500 ms | 500 ms | 750 ms | Binance +125 ms
--- | --- | ---: | ---: | ---: | ---:
TSLA | v1 | 186 | +0.20868 (2) | -0.08631 (1) | -0.04181 (1)
TSLA | follow | 80 | -0.08598 (8) | -0.28178 (7) | -0.08488 (4)
TSLA | fade | 68 | -0.04772 (1) | -0.06701 (2) | -0.06173 (2)
NVDA | v1 | 70 | +0.00000 (0) | -0.16023 (2) | -0.16661 (2)
NVDA | follow | 121 | -0.08226 (4) | -0.02616 (8) | -0.11811 (3)
NVDA | fade | 115 | -0.03458 (2) | -0.12435 (5) | -0.11945 (3)
META | v1 | 119 | -0.15861 (2) | -0.19305 (2) | +0.02322 (2)
META | follow | 45 | -0.04397 (3) | -0.04397 (3) | -0.04397 (3)
META | fade | 34 | +0.05241 (1) | -0.06476 (2) | -0.04619 (1)
AMZN | v1 | 45 | +0.00000 (0) | +0.00000 (0) | +0.00000 (0)
AMZN | follow | 31 | +0.00000 (0) | +0.00000 (0) | +0.00000 (0)
AMZN | fade | 26 | +0.00000 (0) | +0.00000 (0) | +0.00000 (0)
GOOGL | v1 | 62 | +0.01248 (1) | -0.37690 (4) | -0.15042 (3)
GOOGL | follow | 33 | -0.06478 (2) | -0.17784 (4) | +0.01376 (1)
GOOGL | fade | 37 | +0.00407 (1) | +0.00000 (0) | -0.02754 (2)

All five instruments share the same three calendar dates. META, AMZN and GOOGL extend coverage to new markets for this depth test. We used the original TSLA weights unchanged on those three symbols with each symbol's own Hyperliquid and Binance quotes and the original XYZ100, AAPL and MSFT inputs. NVDA used its own frozen model. The two pressure rules have no fitted weights. No market and rule combination was profitable in all three timing scenarios. The rows overlap, so adding them would double count opportunities. These samples cannot establish an annual return or forward performance.

## What the simulator knows

The [V1 model](tsla-cadence.md) predicts a five-second price move. Its entry must clear the displayed spread plus 2.8 bp. It sends an exit five seconds after a fill if the Binance midpoint reversed against the position, otherwise at 30 seconds. All rules use receipt time for decisions and limit prices. The order sizes round down to 0.001 units. One order or position can be active per simulation. Entry is immediate-or-cancel with a 2 bp allowance unless explicitly changed. Exits have 10 bp of room, with up to ten seconds for retries. Each acknowledgment takes another order delay. A time buffer keeps trades away from hourly funding.

We charge 0.9 bp of modeled taker fees plus 0.5 bp slippage on each executed leg, in addition to the spread and any depth walked. The discounted fee is a research assumption. Actual charges depend on [Hyperliquid fee schedules](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees). Binance contributes information only. We simulate no hedge leg there.

The prior simulation used the latest exchange state at precisely 500 ms. A price can change in the block where an order first has a chance to execute. The [block replay](../lane_z/tsla_blocks.py) now uses the first observed Hyperliquid timestamp at or after transport. It takes the post-update book at that time. The clock combines best-quote changes for BTC, ETH, the target and available Hyperliquid peers with target trades. BTC and ETH contribute only timestamps. The [Hyperliquid best quote feed](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/websocket/subscriptions) reports changes, so quiet blocks can be absent. The snapshot time alone cannot establish [order priority](https://hyperliquid.gitbook.io/hyperliquid-docs/hypercore/order-book) or which block a real order would enter.

We merge [Tardis](https://docs.tardis.dev/historical-data-details/hyperliquid) best quotes with available five-level depth. A newer best quote replaces older depth. Conflicting quotes at the same timestamp invalidate that state. We deduct intervening prints from executable size. The block clock applies to both legs, retries and acknowledgment timing. If a block cannot be observed within 500 ms after transport, the simulator marks the arrival unknown. An unknown entry or unresolved position prevents a period score.

### A gap in the archive

On December 1, the Tardis clock jumped from 14:47:01.733 to 14:47:03.386 UTC. Under the strict rule the original TSLA V1 period was unscoreable. Simply allowing up to two seconds produced three trades worth +0.25933, including a short that waited an extra 786 ms. We investigated the gap before accepting that fill.

- At 14:47:02.100 UTC the strategy saw a bid of 418.55. A short required about 418.47 or better.
- Transport ended at 14:47:02.600. [Adjacent explorer heights](../results/follow-up/tsla-v5-clock.json) 1241660826 and 1241660827 bracket that time at .574 and .653. That gives a 53 ms wait.
- A [CryptoHFTData](https://www.cryptohftdata.com/docs/wire-format-hyperliquid-futures) venue update at .443 showed a bid of 418.09. This was below our minimum. The extra archive arrived too late to inform the decision and only helps reconstruct execution.

This was a follow-up check after seeing missing data. We added ten public block timestamps bracketing the five affected arrivals and the second archive's available best quotes for the entire December 1 session on all five instruments. We applied those quotes to both order legs and kept the decision feeds fixed. The 500 ms and two-second block wait caps now give the same three-date figures. We then [checked all four matching times](../results/follow-up/tsla-v5-matches.json) for the two surviving V1 trades against consecutive explorer heights. Each matched the first recorded block at or after transport. This confirms those timestamps. Whether our paper orders would have received that liquidity remains uncertain.

## Reproduce the results

With the repository dependencies installed, the first two commands need only the published ledgers. The comparison replaces December 1 with its checked version exactly once. The original reports retain missing-data flags. The files named `-check.json` contain just December 1.

```sh
python -m lane_z.tsla_v5_compare
python -m unittest discover -s tests
```

The raw market archives stay local. For a full rerun, install `requirements-research.txt` and supply the files listed by relative path and SHA-256 in the [original](../results/follow-up/tsla-v5-tsla.json) and [checked](../results/follow-up/tsla-v5-tsla-check.json) reports. Use fresh output filenames. Run from the repository root.

```sh
base=data/tsla-next/v5-new
python -m lane_z.tsla_v5 --group tsla --root data --clock-root "$base/clock" \
  --output data/v5-tsla.json
python -m lane_z.tsla_v5 --group tsla --root data --clock-root "$base/clock" \
  --supplement-root data/tsla-fresh-cryptohft --output data/v5-tsla-check.json
python -m lane_z.tsla_v5_audit --root data --clock-root "$base/clock" \
  --supplement-root data/tsla-fresh-cryptohft --output data/v5-tsla-audit.json
```

For `nvda` use the same primary root. For `meta`, `amzn` and `googl` use `$base` as the primary root. All four use `$base/alternate` for the December check. The `early` group uses `data` with no supplement. The comparison command reads the published ledgers in `results/follow-up`. To verify public times, send the [explorer](https://rpc.hyperliquid.xyz/explorer) a `blockDetails` request for each recorded height and compare the returned height and block time in milliseconds. Observe the [API limits](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/rate-limits-and-user-limits).
