# Can we spot an expensive forced exit before quoting TSLA?

**The filter reduced losses by trading very little.** At 500 ms, V21 opened seven positions in 19 complete historical sessions. Five required a forced exit. After fees and slippage the strategy lost **0.02355 USDC** on 200 simulated USDC. One session made money, five lost money and 13 had no trades. December 21 had an unresolved order book and no full-day score.

On the **11 complete dates shared with V20**, V20 lost 0.61169 USDC and V21 lost 0.00467. V21 had both a buy and a sell quote resting for just 0.006% of the time across its 19 full dates. It missed both the 80% quoting goal and the requirement to beat the daily equivalent of 4% cash consistently. Keep this experiment offline.

[Protocol](https://github.com/DocMorphic/lane-z/commit/63bb9d3) · [Frozen model and rules](https://github.com/DocMorphic/lane-z/commit/1d8b69e) · [Session results and forecasts](../results/follow-up/tsla-v21/replay/summary.json) · [Reconciled cash](../results/follow-up/tsla-v21/review.json)

## The entry decision

A forced exit happens when the safety rules require us to close a position by trading against the available book. We may have received stale prices, seen the spread widen or run out of time before a funding boundary. Crossing the spread can be expensive. Some forced exits still make money.

When flat, [V20](tsla-v20.md) first chooses a normal quote, a wider quote or no quote on each side. Before sending a new or replacement quote, [V21](../lane_z/tsla_v21_policy.py) asks how likely a forced exit is **if this order opens a position**, and how much the forced portion would lose in that case. The expected cost is probability times conditional cost. Send only when the estimated contribution from resting exits exceeds that cost. Both estimates already include fees and slippage on both legs. A profitable forced close counts as a negative cost.

A resting order within the original replacement tolerance keeps its place. A rejected replacement withdraws the old quote, which can still fill during cancellation. After a position is confirmed, V20's inventory protection and safety exits take over. Each replay makes decisions from its own received prices, trades, confirmed orders and positions.

### One actual paper decision

On [September 1](../results/follow-up/tsla-v21/replay/2026-09-01.json.gz) at 15:24:00 UTC, the first V21 opening order offered 0.050 units at 358.46. On that 17.923 USDC proposal, the model estimated a 48.9% chance of needing a forced exit and a loss of 0.00775 USDC if that happened. The expected cost was 0.00379. The expected resting contribution was 0.00456, so V21 sent the offer with an estimated advantage of only 0.00076 USDC.

It reached the book 604 ms later, filled at 15:24:02.144 and was bought back aggressively at 15:24:12.859 for 17.929 USDC. The price move cost 0.00600. Fees and slippage brought the loss to **0.00994 USDC**.

## How well did it predict?

We reproduced V20's original orders and fills on all 20 dates. We scored the predictions on 206 opening orders in complete intervals, including orders V21 would have rejected. Unfilled quotes never count as successful exits. Of the 206 openings, 120 needed at least one forced close. More than one opening can share an exit.

| Measure on V20 orders | Forecast | Observed |
| --- | ---: | ---: |
| Probability of any forced exit | 44.2% | 58.3% |
| Mean cost on the 120 affected orders | 0.00867 USDC | 0.01122 USDC |
| Mean forced cost across all 206 orders | 0.00426 USDC | 0.00654 USDC |
| Forced rate below the training mean probability | 36.1% | 57.9% |
| Forced rate at or above the training mean | 54.3% | 58.7% |

The two groups had almost identical realized exit rates. Even the 13 V20 openings the rule would have kept needed a forced exit 10 times. Those 13 together earned 0.00348 USDC on the original path. With actual vetoes, the order history and future fill opportunities changed. The filtered replay produced just seven openings, with different outcomes.

| Error, lower is better | Training average | Model |
| --- | ---: | ---: |
| Mean squared probability error (Brier score) | 0.2607 | 0.2731 |
| Mean squared conditional cost error (bp²) | 182.86 | 181.44 |
| Mean squared expected cost error (bp²) | 115.48 | 116.85 |

Only the conditional cost estimate slightly improved on a constant. Neither the probability nor the combined expected cost beat the training average. A smaller trading loss provides little evidence of a reliable forecast here.

## Same periods, after costs

Each pair below uses only intervals both strategies completed flat. This includes idle intervals and verified parts of otherwise incomplete days. The full-day comparison above excludes those partial days.

| 2026 dates | Matched intervals | V20 net USDC | V21 net USDC |
| --- | ---: | ---: | ---: |
| Sep 1, Oct 1, Dec 1 | 21 / 21 | −0.15625 | −0.01121 |
| Dec 7–11 | 32 / 35 | −0.69822 | 0.00000 |
| Dec 14–18 | 33 / 35 | −0.59350 | −0.03700 |
| Dec 21–23 | 16 / 21 | −0.11319 | −0.00430 |
| Nov 30 and Dec 2–4 | 26 / 28 | −0.34671 | +0.02896 |
| **All matched** | **128 / 140** | **−1.90787** | **−0.02355** |

Turnover fell from 7,598.21 to 267.48 USDC. The loss per 10,000 traded fell from 2.51 to 0.88 USDC. The seven V21 openings generated nine filled resting orders including two exits. Before costs V21 made 0.00386 USDC. Fees cost 0.01404 and slippage 0.01337. By closing method, forced closes earned 0.01345 after costs while resting closes lost 0.03700. One winning day, November 30, accounted for +0.02896. Doubling slippage took the total to −0.03693.

### Controls and execution stresses

There were 121 intervals all four policies could score. One control skips only proposals with an expected forced cost above 3.164 basis points, the training 75th percentile among openings. The other accepts a deterministic pseudo-random sample of proposals, using the primary filter's training acceptance rate of 11.58%.

| Rule on these 121 intervals | Turnover USDC | Net USDC | Net per 10,000 traded | Both sides resting |
| --- | ---: | ---: | ---: | ---: |
| V20 | 7,293.04 | −1.74606 | −2.39 | 18.39% |
| Skip high expected cost | 5,906.63 | −1.19184 | −2.02 | 15.27% |
| Random thinning | 1,831.82 | −0.45920 | −2.51 | 1.08% |
| V21 | 267.48 | −0.02355 | −0.88 | 0.006% |

Counting all attempted proposals up to each interval's end or failure, V21 allowed 5,150 of 396,558 (1.30%) on its own replay path. The random rule allowed 11.53% of its proposals. Skipping a quote changes how long that side has been absent and how soon another proposal can be made. The control matched the training rate only. With such different turnover and so few fills we cannot attribute the improvement to forecasting skill.

On September 1, October 1 and December 1 together V21 lost 0.01121 USDC. Requiring trade-through lost 0.00755. Including trades on the cancellation block lost 0.01121. Waiting for cancellation before reposting earned 0.00291 from just two filled orders. Doubling primary slippage lost 0.01721. None cleared 0.02149 USDC **per date**. Random thinning earned 0.06685 on these three dates together but lost money across the broader matched set.

## Method and limitations

* The [training replay](../lane_z/tsla_v21_train.py) applied the fixed V20 rules to 28 archived dates from April 20 to June 12, 2026. These dates are separate from V20's fitting data. V20 was trained through June 1, so generating the earlier training states was retrospective. The 20 evaluation dates were excluded from fitting but studied in earlier versions. This is historical research with no new forward sample.
* Verifying public block headers added 286 timestamps in training and 21 in evaluation. Three of 196 training intervals were excluded, two with missing books and one with an unresolved position. Training retained 231 opening orders including 104 with forced exits. All 20 baseline ledgers matched V20 before and after the shared timing updates. Failures can be more common in difficult markets and limit the conclusions.
* [Features](../lane_z/tsla_v21_policy.py) use received book and trade information, the last minute's invalid and wide quotes, time to the closing guard, quote distance, replacement status and time absent. [Models](../lane_z/tsla_v21_model.py) use penalized logistic regression for probability and ridge regression for signed forced cost and resting contribution. The latter includes zeros for orders closed entirely by force.
* [Opening labels](../lane_z/tsla_v21_labels.py) match the oldest open quantity first. Partial fills share the forecast at send time. For mixed exits only the forced portion contributes to the cost target. The denominator for both cash targets is the proposed 0.050-unit notional known at send time. One basis point is 0.01%. The cost measures actual paper profit or loss on those lots. It cannot tell us what waiting longer would have earned.
* The replay spans 09:35–15:55 New York time and splits at hourly funding boundaries. It preserves 500 ms order and cancellation travel followed by an observed block, 500 ms reporting delay and a 419 ms market data delivery floor. The simulated queue uses displayed size ahead and archived trades. Hyperliquid describes [price-time priority](https://hyperliquid.gitbook.io/hyperliquid-docs/hypercore/order-book). Actual queue positions remain unknown. We reused V20's 0.3 bp maker fee, 0.9 bp taker fee and 0.5 bp slippage per leg. [Exchange fees](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees) vary with volume and market settings.

## Reproduce

From the repository root, the first two commands use only published simulations and model files. The review verifies the training fit, pre-entry forecasts, opening labels, grouped results and both legs of realized cash.

```sh
python -m lane_z.tsla_v21_review
python -m unittest discover -s tests -p 'test_tsla_v21*.py'
```

Regenerating the simulations requires the original [V11](tsla-v11.md), [V13](tsla-v13.md), [V14](tsla-v14.md) and [V20](tsla-v20.md) market archives, delivery recordings and public block evidence. Use new output directories. Add `--download` to retrieve missing public timing evidence only. The replay always loads the pinned published weights. A second local run produced byte-identical training and replay files.

```sh
python -m lane_z.tsla_v21_train --workers 4 --output-dir data/v21-fit
cmp data/v21-fit/model.json results/follow-up/tsla-v21/model.json
python -m lane_z.tsla_v21 --workers 4 --output-dir data/v21-replay
python -m lane_z.tsla_v21_review --folder data/v21-replay
```
