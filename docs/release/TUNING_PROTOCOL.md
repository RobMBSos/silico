# Paired numerical sizing experiment

**Question.** Does the built-in search in `chip tune` find a better feasible design than independent random sampling with the same budget? The tasks, seeds, method, and comparisons below were fixed before this run. They cover these three supplied circuits only. This experiment uses no models or layouts.

## Fixed inputs

Use the [reference Linux ARM64 image](REPRODUCIBILITY.md#toolchain-identity), the supplied SPICE files, the limits in each `task.toml`, and all seven corners in each evaluator. Keep the image ID fixed. Use the unchanged starter and `design/tune.json` of each of these tasks.

| Task | Objective | Better |
| --- | --- | --- |
| [Five-transistor amplifier](../../tasks/analog/ota5t/spec.md) | Worst bandwidth × load / supply current | Higher |
| [Miller amplifier](../../tasks/analog/miller/spec.md) | Worst bandwidth × load / supply current | Higher |
| [Low-dropout regulator](../../tasks/analog/ldo/spec.md) | Worst quiescent current, µA | Lower |

## Procedure

1. Measure the baseline once for each circuit. Both searches start at that measurement in every pair. A complete starter that misses limits is allowed. A broken or incomplete starter stops the study.
2. Run seeds 0 through 9 for each circuit. Each method gets **24 additional evaluations** in eight batches of three. Concurrency may vary. Each proposal uses a fresh directory and a separate container without network access. Alternate the order of methods by seed, starting with the built-in search on even seeds.
3. Use `harness.tune.Search` with its default exploration and feedback. For random search, draw a fresh independent uniform coordinate in [0,1) for each dimension from Python's `random.Random(seed)` in parameter order. Use the same linear or logarithmic transform, rounding, legal bounds and duplicate rejection. Neither method may evaluate the starter again. No manual changes, retries of infeasible points, transfer between seeds or tuning of the algorithm after viewing the results.
4. Save the candidate values, hashes, raw outputs and decisions. Missing measurements and limit violations count against the budget. Stop on a missing evaluation, a container or tool failure, or a duplicate. Compare feasible scores only. Include the starter as the incumbent when it passes. Keep the earlier design on ties.
5. For each task, report the number of feasible proposals, runs with a feasible result, runs that beat the starter, wins, ties, losses and median final score for each method. A feasible result wins against an infeasible one. Two runs without a feasible design are a tie. Never assign a numerical score to an infeasible result.

## Interpretation

Compute the paired difference from the two final feasible scores in each seed. Make positive favour the built-in search. For a lower-is-better objective subtract the built-in score from the random score. For the other two objectives subtract the random score from the built-in score. Do not pool the scores of different tasks. Report the individual differences and their median.

Use an order-statistic interval for the median only when all ten pairs have feasible scores. For ten independent continuous draws the second to ninth sorted values give coverage of 1 − 2 × (1 + 10) / 1024, or 97.85%. Include the full range as a conservative check across all three tasks. Ties make these intervals conservative. The seeds here are fixed. These intervals are sensitivity summaries under a seed sampling assumption, with no inference about new circuits. Withhold a per-task advantage if either interval includes zero, if any paired score is missing, or if a replay changes the decision. A small subset run is a smoke test.

A point that meets all the simulated limits still needs independent circuit review. This study cannot establish model performance, manufacturing yield or an improvement outside the declared search spaces.
