# Compare sizing searches on the SKY130 OTA

`scripts/compare-ota.py` asks a narrow question: from the supplied amplifier, how do the four guided trials compare with a conventional one-size-at-a-time search and with the search built into Silicø, when each gets four trials? It needs no account and calls no model.

The multiplier has its own comparison in [SEARCH.md](SEARCH.md).

## Run it

Use Python 3.11 or newer and Docker with the [full chip tools image](REPRODUCIBILITY.md) installed locally. The script never downloads the image and every evaluation runs with container networking disabled.

```sh
python3 scripts/compare-ota.py --workers 1 --out runs/ota-search-1
python3 scripts/compare-ota.py --out runs/ota-search-2 --seeds 0
```

| Option | Meaning |
| --- | --- |
| `--out` | A folder that does not exist yet. Nothing is written anywhere else |
| `--seeds` | One built-in search for each seed. Default: 0 1 2 |
| `--workers` | Searches that run side by side, at most 3. Default: the number `chip tune` uses on your computer |

Three seeds give 22 evaluations. Each of five searches gets four trials, with the original circuit checked before and after the searches. A single seed gives 14 evaluations. A 22-evaluation rehearsal with one worker took 498 seconds on a 14-core Mac with the tools installed. The time includes other activity on the same host.

## Results on the reference image

| Search | Best feasible FOM | Change from 839.1170 | Trials outside limits |
| --- | ---: | ---: | ---: |
| Guided | 906.2121 | +8.00% | 0 |
| One size at a time | 896.1154 | +6.79% | 1 |
| Built-in, seed 0 | 856.2685 | +2.04% | 1 |
| Built-in, seed 1 | 839.7815 | +0.08% | 1 |
| Built-in, seed 2 | 851.0063 | +1.42% | 2 |

Five of 20 proposals failed a constraint. For example, a FOM near 914.86 came with only 38.30 dB of gain, below the 40 dB minimum. The highest eligible score is lower. The guided winner increases device gate area from 78 to 102 µm². See the [complete metric comparison](BENCHMARKS.md) for gain, phase and the separate extracted result.

## What is compared

| Search | How it picks the next sizes | Uses earlier results | Uses the seed |
| --- | --- | --- | --- |
| guided | The fixed list behind Guided trials in Studio | No | No |
| one-at-a-time | Doubles one size. If that is no better, halves it. Then goes on to the next size: input width, input length, mirror width | Yes | No |
| built-in | `harness.tune.Search`, the search of `chip tune`. Two trials spread over the whole range, then two near the best design | Yes, for the last two | Yes, for the spread and the later steps |

Guided and one-at-a-time run once, because a seed would not change them. The built-in search runs once for each seed. Every seed is reported, with the lowest, median and highest result. **Do not quote only the best seed:** three seeds together spend 12 trials, not four.

What is the same for all of them:

- **Trials.** Four each, the length of the guided list. A trial that misses a limit still counts.
- **Start.** The supplied circuit and its measured rank.
- **Evaluator.** The fixed test of the `ota` task, in an image named by its content identifier. Every trial is simulated afresh, also when two searches choose the same sizes.
- **Information.** No search sees the results of another.

## The design space

All searches change the same three sizes and nothing else. The script refuses any other change.

| Size | Transistors | Range | Supplied |
| --- | --- | --- | --- |
| `input_w` | XM1 and XM2, width | 1 to 48 µm | 20 |
| `input_l` | XM1 and XM2, length | 0.5 to 2 µm | 1 |
| `mirror_w` | XM3 and XM4, width | 1 to 48 µm | 8 |

The range and the 0.005 µm grid are the ones that [spec.md](../../tasks/analog/ota/spec.md) sets for a layout. The mirror length stays at 2 µm and the bias transistors keep their sizes, because the guided list does not change them.

The searches share this space but do not use it equally:

- **guided** visits only four points, all with an input width of 32 or 40 µm.
- **one-at-a-time** reaches only factors of two from the supplied sizes, cut off at the ends of the range.
- **built-in** can reach any point on the grid. It starts by spreading trials over the whole range, on a logarithmic scale.

## What is measured and how a design is chosen

The score is the task's figure of merit, unity-gain bandwidth in MHz × 2 pF / current in mA. The denominator includes current drawn from VDD and any positive DC current supplied by the input source. Power uses 1.8 V and 0.9 V respectively. Reverse input current earns no credit. Higher FOM is better. The lowest value across the seven corners counts.

The bias current and its mirror are fixed here, so the supply current hardly moves. **In this space the score mostly rewards bandwidth.** It gives no credit for a smaller area, more gain than required or a wider phase margin. The report shows gain, power and gate area next to the score for that reason.

Each trial gets one of three labels:

| Label | Meaning | Effect |
| --- | --- | --- |
| feasible | Measured in all seven corners and inside every limit | Can be chosen |
| infeasible | Measured, but outside at least one limit | Uses its trial and is never chosen, however high its score |
| unmeasured | The evaluator failed, or a value is missing, is not a number or is not the worst of the seven corners | The search gets no result and the run fails |

The best trial of a search is its feasible trial with the highest score. A tie keeps the earlier one. The searches rank trials by the rule of `chip loop` and `chip tune`, in which any feasible design beats any infeasible one.

## What a run saves

| Path | Content |
| --- | --- |
| `results.json` | Settings, seeds, space, limits, tool versions, image identifier, SHA-256 of the inputs and scripts, and for each trial its sizes, label, score, missed limits, metrics in every corner and evaluator time. Updated after each trial |
| `REPORT.md` | One row for each search |
| `<search>/trial-<n>/task/` | The exact files that were evaluated |
| `<search>/trial-<n>/runs/` | Simulator log, testbench of each corner and raw metrics |

The exit code is 0 only when the state is `COMPLETE`: every trial was measured, and the same sizes always gave the same metrics. Otherwise the report says what went wrong. Do not use the comparison then.

## Limits

- **The guided list is not blind.** Its results on this circuit were recorded before this comparison existed. A good result for it is no evidence that it would do well on a new circuit.
- **The conventional search is not blind either.** Its rule was written with those results known. The factor of two, the order of the sizes and trying the larger value first are ordinary choices, but other choices would give other results.
- **Four trials are few for the built-in search.** On its own, `chip tune` would spread its first eight trials for three sizes before it learned anything. The script shortens that to two so that the search can use its results at all. It also asks for one candidate at a time, while `chip tune` asks for up to three. This is no measure of `chip tune` with a normal budget.
- **Three seeds are a small sample.** They show that the seed matters. They do not support a claim that one method is better in general.
- **One circuit, three sizes.** The best design in this space may be known from other methods, and nothing here shows how a search scales.
- **Simulation of the schematic only.** There is no layout, no wiring load, no mismatch between transistors and no silicon. The seven corners cover process at 27 °C and the typical process at −40 and 125 °C, at one supply voltage.
- **Times are not a result.** Searches that run side by side share the processor. Use `--workers 1` for times that depend less on each other.
- **No model takes part.** Nothing here supports a claim about AI proposals.

## Tests

```sh
uv run python -m unittest tests.test_compare_ota
```

They use made-up scores, no container and no account.

## Check two simulators

Both simulators preferred the fourth guided design over the starting OTA at the typical SKY130 corner, 27 °C and 1.8 V. For this comparison the schematic sees the same 2 pF load, 10 µA bias supply and 1 Hz to 10 GHz sweep in each tool. The [seven-corner results](BENCHMARKS.md) use the worst value of each metric and give different scores.

| Typical-corner quantity | Starter, ngspice | Starter, Xyce | Trial 4, ngspice | Trial 4, Xyce |
| --- | ---: | ---: | ---: | ---: |
| Supply current, µA | 28.9540 | 28.9540 | 29.1886 | 29.1886 |
| Gain at 1 Hz, dB | 44.6324 | 44.6324 | 43.2933 | 43.2933 |
| Unity-gain bandwidth, MHz | 14.9910 | 15.0102 | 16.6466 | 16.6895 |
| Phase margin, degrees | 82.3886 | 82.4481 | 80.9832 | 81.0958 |
| Bandwidth per current, MHz·pF/mA | 1035.5046 | 1036.8290 | 1140.6234 | 1143.5605 |

The largest relative difference was 0.258%, in the bandwidth of trial 4. We set a 1% review threshold before the comparison. Gain uses its linear ratio for that check. Both input currents had magnitude below 1 pA, so they have no percentage difference in the report.

**The device implementations differ.** Xyce 7.10 reads the same SKY130 files but reports substituting BSIM4 4.6.1 for 4.5, increasing a junction-potential parameter to 0.1 and resetting source and drain conductance. Xyce limits the printed warnings. Read `dc.log` and `ac.log` before interpreting the agreement. The two simulators share a model library. These results cover two schematics and one operating condition.

Run this after the [image check](REPRODUCIBILITY.md#toolchain-identity). The second command needs only the public source tree, Python and the saved folder.

```sh
python3 -B scripts/check_simulators.py --out runs/two-simulators
python3 -B scripts/check_simulators.py --verify runs/two-simulators
```

Read `comparison.json`. The checker recalculates both AC responses from 501 complex samples each. It checks the ngspice measurements against the sweep and the reference result, requires a single downward unity crossing and reports any disagreement in ranking. The release benchmark continues to use ngspice 47.

## Compare sizing on three other circuits

**The built-in search found more feasible proposals on each circuit. Neither method won reliably across the ten seeds.** Both used the same bounds, grid and budget. See the [fixed protocol](TUNING_PROTOCOL.md) and [commands](REPRODUCIBILITY.md#optional-follow-up-experiments). The three starters passed, so all ten runs per method and circuit finished with a feasible choice even when every new proposal failed.

The two numbers in each paired column below are **built-in / random**. Each method evaluated 240 proposals per circuit. The score for a run includes its starter as a possible choice. Amplifier scores use worst-case bandwidth times load divided by supply current. Higher is better. The regulator uses worst-case quiescent current in µA. Lower is better.

| Circuit | Starter | Median final score | Feasible proposals | Incomplete proposals | Runs improving the starter | Wins / ties / losses for built-in |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Five-transistor OTA | 533.1329 | 715.1822 / 721.3110 | 145 / 105 | 0 / 0 | 10 / 10 | 5 / 0 / 5 |
| Miller amplifier | 977.5493 | 1064.2347 / 977.5493 | 36 / 7 | 150 / 167 | 10 / 3 | 8 / 0 / 2 |
| LDO regulator | 30.3693 | 20.1436 / 21.0356 | 84 / 37 | 27 / 28 | 10 / 9 | 6 / 0 / 4 |

Incomplete trials consumed budget and could never win. All 317 incomplete Miller trials lacked a qualifying slew measurement in at least one corner. Of these, 58 also lacked a complete bandwidth and phase result. All 55 incomplete regulator trials lacked a qualifying phase margin. Each other rejected proposal violated at least one numerical limit. The raw traces retain objective readings when available, alongside the failed limits.

### Paired differences

Compare the two final feasible scores at the **same seed**. Positive numbers favour the built-in search. For the regulator, a positive number is the current saved in µA. These differences have separate units and scales. The median of differences generally differs from the difference of the two medians.

| Seed | Five-transistor OTA | Miller amplifier | LDO regulator |
| ---: | ---: | ---: | ---: |
| 0 | −20.1705 | 19.5046 | 2.4518 |
| 1 | −1.6116 | 736.5183 | 7.4883 |
| 2 | −63.4654 | 9.1515 | −0.3124 |
| 3 | 2.4323 | −481.0194 | −11.2547 |
| 4 | 48.0490 | 46.9998 | −1.9888 |
| 5 | −42.3654 | 618.6750 | 12.5647 |
| 6 | −44.5394 | −24.0280 | 0.4970 |
| 7 | 4.2348 | 97.4441 | −3.0897 |
| 8 | 0.4751 | 162.6008 | 2.7341 |
| 9 | 14.4934 | 308.8847 | 1.5439 |
| Median | −0.56825 | 72.22195 | 1.02045 |
| Second to ninth ordered difference | −44.5394 to 14.4934 | −24.0280 to 618.6750 | −3.0897 to 7.4883 |
| Full range | −63.4654 to 48.0490 | −481.0194 to 736.5183 | −11.2547 to 12.5647 |

Every interval spans zero. Under the protocol, no circuit supports a claim of a consistent advantage. The two complete repetitions matched across all 1,443 evaluations each, including losses, limit violations and missing measurements. A separate seed-0 run of `chip tune` with one worker reproduced the 24 proposals for each task. Applying and reevaluating each selected design gave the same score.

**Inspect the other measurements before adopting a result.** For example, the lowest current the built-in search found for the regulator was 16.5275 µA at seed 8. Load regulation worsened from 9.19 to 14.56 mV, close to the 15 mV limit. Dropout rose from 472.16 to 538.26 mV. The task records dropout without imposing a maximum. An application with a stricter supply budget needs its own limit. These runs cover circuit simulation only and use no language model.
