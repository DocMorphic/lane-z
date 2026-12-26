# Do three-minute TSLA trades survive the costs?

**December 26, 2026. Reject the V11 reversal.** The Hyperliquid TSLA perpetual often kept moving after heavy buying or selling. Betting on a reversal lost **5.0376 USDC over 89 paper trades** at 500 ms in two previously unused May weeks. Both weeks lost separately. The same rule made 0.3241 USDC on the three previously studied regular dates, all thanks to December 1.

## The rule in plain language

Check the price every minute. If it moved at least 0.20% in the past minute, look at trades received by then. Require five or more trades and at least 70% of traded value initiated by the side driving the move. Buy after heavy selling or sell after heavy buying. Request 100 USDC and try to close three minutes after a fill.

We [published the plan](https://github.com/DocMorphic/lane-z/commit/eefd5778fba8d987c8c944fb67900250fd86892a) and [froze the implementation](https://github.com/DocMorphic/lane-z/commit/6aefb06ac6cb3db5bbd0b5cf4c807c2da9e794a4) before any historical scores. [Research on US equities](https://arxiv.org/abs/cond-mat/0406696) reports short-term reversals following large price movements. [A study of Nasdaq-100 firms](https://www.sciencedirect.com/science/article/pii/S1062976921000922) examined much rarer one-minute declines. [Sirnes and Dinh](https://www.mdpi.com/2227-7072/9/2/19) studied the role of imbalanced trading and tick sizes. We chose the thresholds and hold for this test. None of these studies establishes a profitable rule on Hyperliquid.

### The first trade of each May week

* **May 11, 09:36 New York.** The price fell 0.323% in a minute. Sellers initiated 87.4% of value across 318 trades known at the decision. Our simulated buy filled 625 ms later for 0.237 units at 421.47. We sold at 421.09. The price move cost 0.0901 USDC. Fees and slippage brought the loss to 0.1180.
* **May 18, 09:45 New York.** The price fell 0.443% and sellers initiated 78.8% of value. We bought 0.242 units at 412.23 and sold at 413.24. This reversal earned 0.2165 USDC net. Most of the week's trades lost.

## Results

The table shows net USDC after simulated trading costs and the number of completed trades. Each row has its own ledger. The two May weeks were reserved before scoring. The June week and three individual dates are separate comparisons using previously studied market sessions.

| Historical sample | 250 ms | 500 ms | 500 ms after dropping best day | Positive days at 500 ms |
| --- | ---: | ---: | ---: | ---: |
| [May 11–15](../results/follow-up/tsla-v11-may11.json) | −4.7043 (51) | −4.3077 (50) | −4.4249 | 1/5 |
| [May 18–22](../results/follow-up/tsla-v11-may18.json) | −1.8299 (38) | −0.7300 (39) | −1.6752 | 1/5 |
| [June 8–12](../results/follow-up/tsla-v11-june.json) | −2.6172 (78) | −3.3111 (79) | −3.4923 | 2/5 |
| [September, October and December 1](../results/follow-up/tsla-v11-regular.json) | +0.3081 (9) | +0.3241 (8) | −0.0890 | 1/3 |

In the first May week at 500 ms, actual simulated fill prices produced a 2.9107 USDC loss before another 1.3970 in fees and slippage. In the next week, the price moves earned 0.3596 USDC. Fees and slippage cost 1.0895. We earned less than one basis point per dollar of entry value before paying about 2.8 bp in costs. One basis point is 0.01%.

We used 200 USDC of fixed paper capital with no interest and no compounding. The cash comparison at 4% effective annual interest was 0.1505 USDC per seven-day week, or 0.0645 across the three isolated dates counting one day per session. This comparison excludes the months between isolated observations. The tests do not model margin, liquidation or annual returns.

### Which choices mattered?

| Net USDC at 500 ms | May 11 week | May 18 week | June 8 week | Three isolated dates |
| --- | ---: | ---: | ---: | ---: |
| 30-second reversal | −4.0114 | −1.4803 | −2.1603 | −0.2118 |
| Three-minute reversal | −4.3077 | −0.7300 | −3.3111 | +0.3241 |
| Five-minute reversal | −3.5494 | −1.6504 | −4.8513 | −0.3304 |
| Follow the move for three minutes | −0.5824 | −0.9056 | −3.6908 | −0.4437 |
| Reverse without checking trade flow | −6.7657 | −3.8403 | −3.6916 | −1.0392 |
| Three-minute reversal, extra block per order | −4.4487 | −1.6215 | −3.0478 | +0.2737 |
| Three-minute reversal, double slippage | −4.8066 | −1.1191 | −4.0926 | +0.2444 |

These portfolios trade independently. Changing direction changes which orders fill. Changing hold time changes the room needed before funding and which subsequent trades can be taken. Doubling slippage reprices identical fills.

We shifted one November 25 delay recording across prices and trades in 32 starting positions. Each timing run lost money in each May week at both speeds. The best 500 ms timing outcomes were −3.7470 and −0.5417 USDC in the two weeks. All 32 runs gained on the three isolated dates at 500 ms, where dropping the best day in the median-delay case erased the gain. Shifting the same tape does not add new dates.

We also compared only the entries shared by all three reversal holds at 500 ms. We matched decision time, direction, execution time, price and size. In the first week, those 42 entries earned −2.9259, −3.2967 and −2.3780 USDC for 30, 180 and 300 seconds respectively. The next week's 35 common entries earned −1.3342, −2.1950 and −1.6504. All three exits lost on both sets. This comparison uses knowledge of later fills, so it only helps explain the results.

## What if we kept V1’s entries?

The [original V1 rule](tsla-v6.md#the-rule-in-plain-language) checks every 50 ms for a five-second price forecast large enough to cover the spread plus 0.028%. It uses TSLA on Hyperliquid and Binance alongside an index, Apple and Microsoft. Five seconds after a fill, it tries to close if Binance has moved against the trade. Otherwise it exits after 30 seconds.

On the three isolated dates, holding for three minutes improved four of six trades at 250 ms. The two versions had identical entries. We then [fixed a follow-up comparison](https://github.com/DocMorphic/lane-z/commit/78813f1) covering three full weeks from [V4](tsla-v4.md). Both exits use the stricter V11 deadlines. The original needs 63 seconds left before the next deadline and the three-minute hold needs 213 seconds.

| Sample | Original at 250 ms | Three minutes at 250 ms | Original at 500 ms | Three minutes at 500 ms |
| --- | ---: | ---: | ---: | ---: |
| [Three isolated dates](../results/follow-up/tsla-v11-v1-regular.json) | +0.2443 (6) | +0.3999 (6) | +0.0242 (2) | +0.0864 (2) |
| [Nov 30 – Dec 4](../results/follow-up/tsla-v11-v1-nov30.json) | +1.8117 (37) | +0.7082 (26) | +0.0788 (6) | −0.2243 (5) |
| [Dec 7–11](../results/follow-up/tsla-v11-v1-dec07.json) | +1.7122 (65) | +0.8584 (44) | −0.4679 (10) | −0.7979 (9) |
| [Dec 14–18, diagnostic](../results/follow-up/tsla-v11-v1-dec14.json) | +1.6216 (58) | +0.9580 (36) | −0.1549 (6) | +1.5500 (5) |

These are all previously studied dates. December 1 appears in two archives and cannot be counted twice. The last week retains the [earlier warning about dates beyond the original study cutoff](tsla-v2.md#additional-price-feed-and-second-stock). We keep it separate when comparing weeks. None of these dates provides forward confirmation.

**The original short exit did better at 250 ms in all three weeks.** It beat the 0.1505 USDC weekly cash comparison even after removing each week's best day (+1.1135, +0.5972, +0.8288) or doubling slippage (+1.4482, +1.0912, +1.0609). At ten times the assumed fees it lost in every week. Holding for three minutes earned less even on the identical 26, 44 and 36 entries, by 0.4921, 0.1313 and 0.2971 USDC respectively. The short exit also freed up 54 more trades.

**At 500 ms the original missed cash every week.** Only 22 of 1,730 orders filled, compared with 160 of 1,759 at 250 ms. The longer exit gained 1.5500 USDC in the last week on just five trades after losing in both earlier weeks. One extra block on each order cut that gain to 0.1281, below cash.

### Varying the quote delays

We used eight evenly spaced starting offsets from the same recording for both V1 exits. Each cell shows median net USDC and the number of paths above cash out of eight. Each simulated path recalculates the entire portfolio.

| Sample | Original at 250 ms | Three minutes at 250 ms | Original at 500 ms | Three minutes at 500 ms |
| --- | ---: | ---: | ---: | ---: |
| Three isolated dates | −0.0223 (2) | −0.1147 (2) | 0.0000 (1) | 0.0000 (2) |
| Nov 30 – Dec 4 | +1.0401 (8) | +0.9475 (5) | +0.1475 (4) | +0.3264 (6) |
| Dec 7–11 | +0.4339 (4) | +0.5564 (6) | −0.1983 (1) | −0.2745 (2) |
| Dec 14–18, diagnostic | +0.6730 (6) | +0.5774 (4) | −0.0276 (0) | +0.6268 (6) |

Across the 15 archived sessions including the diagnostic, the short exit earned +5.1454 USDC at 250 ms and −0.5440 at 500 ms with fixed median receipt delays. Summing the three weeks within each timing path before taking the median gives +2.7046 and −0.1013 USDC respectively. These totals describe the sample only. The weaker weeks matter for repeatability.

### Where did the fast profit come from?

We [checked every simulated short-hold entry](../results/follow-up/tsla-v11-fills.json) after scoring. For each of the 160 filled orders at 250 ms we reconstructed its exact price limit, direction and requested size. We then delayed just that order to 500 ms plus the next observed block and deducted intervening trades again. The last two columns attribute the **original 250 ms profit** to those two sets of orders.

| Week beginning | Fills at 250 ms | No size left at 500 ms | Original net on orders that missed at 500 ms | Original net on orders that still filled |
| --- | ---: | ---: | ---: | ---: |
| Nov 30 | 37 | 31 | +1.7232 | +0.0885 |
| Dec 7 | 65 | 57 | +2.0315 | −0.3194 |
| Dec 14, diagnostic | 58 | 56 | +1.6587 | −0.0371 |
| **Total** | **160** | **144** | **+5.4134** | **−0.2680** |

Only 16 of the 160 original orders still had enough size at the slower arrival. The independent 500 ms portfolio filled 22 because misses and earlier exits changed when it could trade again.

There is also a measurement problem. The book used to simulate those faster fills was a median 390.5 ms old at the match. For 120 entries it was timestamped at or before the order decision. Those trades contributed +4.4910 USDC. The next snapshot came a median 166 ms after the simulated match. It showed no size within the limit on 146 trades, too little on two and enough on 12. Those 12 accounted for just +0.0639 USDC. A later snapshot cannot tell us exactly when an order disappeared. We never use that future observation to select trades.

## Execution and evidence

* We replayed the Hyperliquid `xyz:TSLA` perpetual from 09:35 to 15:55 New York time. For V11 the one-minute window excludes its start and includes its end. Each qualifying trade must have occurred within the minute and arrived by the decision. Both midpoint quotes must be at most two seconds old. Entry spreads cannot exceed 0.05%.
* We applied the [November 25 recording](tsla-v8.md) to receipt times, preserving later archive deliveries and message order. The median floors were 419 ms for Hyperliquid TSLA and 156 ms for Binance TSLA. The Hyperliquid quote delay serves as a proxy for trade delivery. Orders use exchange time separately. The assumed outbound delays have not been measured on a trading account.
* Each 100 USDC request rounds the quantity down to 0.001 units. [Immediate-or-cancel orders](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/order-types) allow 0.02% beyond the visible entry price and 0.10% on exit. Each order travels for the stated delay and waits up to 500 ms for an observed block, then requires another 500 ms for acknowledgment. The replay deducts competing prints from displayed size, keeps partial fills and prevents reuse of consumed exit volume.
* Only one pending order or position is allowed. A stale exit waits for usable quotes. A submitted exit waits for acknowledgment before retrying. Exit retries have a 30-second budget. The strategy skips the first 30 seconds of each funding hour, reserves room to close and rejects any unresolved position, unknown order outcome or funding crossing. All reported paths completed without adding any block timestamps to the input clocks.
* The [Hyperliquid fee schedule](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees) allows different fees by tier, Growth Mode and deployer share. We assumed a taker fee of 0.009% and slippage of 0.005% on each filled leg, in addition to the spread and actual simulated depth costs. These are modeling assumptions. We did not confirm the historical account rate. In the two May weeks, V11 at 500 ms lost 2.5511 USDC on fill prices, then paid 1.5985 in fees and 0.8880 in slippage.
* The three isolated dates use [V6's Tardis and supplementary feeds](tsla-v6.md#reproduce). The weekly CryptoHFTData replays use periodic top-five snapshots, actual trade prints and AWS fill timestamps. The ten May execution windows with buffers contain 423,209 snapshots and 166,800 prints, including 165,591 prints in regular hours. Usable TSLA quote coverage before extra delay ranged from 99.45% to 99.93%. June 12 had only 73.36% and remains in the comparison.
* The 15 V1 sessions matched all 630 previously recorded market file hashes. Their buffered execution windows contained 619,890 snapshots and 206,782 prints. Coverage ranged from 98.89% to 99.95%, including book gaps of 154.6 seconds on December 15 and 157.4 seconds on December 18. No market data were interpolated to fill these gaps.

## Decision

Retire the V11 reversal. Keep the original short V1 exit as the research baseline. The 250 ms result warrants checking the fills against order-level updates on unseen dates with synchronized Binance quotes. The available snapshots cannot establish whether the apparent profit was executable. At the requested 500 ms, neither strategy consistently beat 4% cash. These are historical simulations only. No live orders, watchers or forward runs were started.

## Reproduce

Use the repository root, the `lz4` executable, the [V6 archives](tsla-v6.md#reproduce), the two [V8 delay recordings](tsla-v8.md#reproduce), the [V10 June cache](tsla-v10.md#reproduce) and the [V4 five-feed archives](tsla-v4.md#reproduce) under `data/tsla-fresh-cryptohft`. Raw files stay outside Git. The May loader can fetch missing public archives. The December loader downloads only missing AWS clock data. The study commands can fetch clock evidence if needed. Omit `--download` for offline use with a populated cache. Use unused output paths. The final fill check reads the published V1 reports and the local archives.

```sh
python -m pip install -r requirements-research.txt
python -m unittest discover -s tests
node --test tests/*.test.mjs

python -m lane_z.tsla_v11_days --download
python -m lane_z.tsla_v11_december --download
for group in regular june may11 may18
do
  python -m lane_z.tsla_v11 --group "$group" --workers 3 --download --output "data/v11-$group.json"
done
for group in regular nov30 dec07 dec14
do
  python -m lane_z.tsla_v11_v1 --group "$group" --workers 3 --download --output "data/v11-v1-$group.json"
done
python -m lane_z.tsla_v11_fills --workers 3 --output data/v11-fills.json
```

Both May reports reproduced byte for byte offline. The three isolated V1 sessions also reproduced the earlier three-minute V1 trades at both speeds.
