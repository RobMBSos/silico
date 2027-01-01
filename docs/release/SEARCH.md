# How much did the multiplier improve?

The example asks for a smaller area–delay product (ADP) while keeping unsigned 16 × 16 multiplication correct. ADP is synthesized cell area in µm² times estimated minimum period in ns, divided by 1,000. It is measured before routing at a typical corner. It excludes latency, power and wire delays. A lower score can come with more cycles, a larger circuit or a layout that misses timing.

Use the [reference environment](REPRODUCIBILITY.md). Each command takes a fresh output directory. They use the local Docker image and make no model calls. No API key, account or model quota is needed to reproduce any row.

## Four trials per search

```sh
for seed in 0 1 2; do
  python3 scripts/compare-search.py compare --seed "$seed" --out "runs/search-$seed" || break
done
```

Every method starts with the same original, ADP **62.4085**. Each trial registers partial products and adds them. Width controls the number of bits in each slice. All 16 alternatives add one cycle to the original. The shared harness evaluates every proposal with the same rules as `chip loop`. A blocked or failed proposal uses a trial. Ties keep the earlier design. Each search only sees its own outcomes. The original runs before and after the comparison.

| Search | How it chooses widths | Seed 0 | Seed 1 | Seed 2 |
| --- | --- | ---: | ---: | ---: |
| Guided | Fixed list of 6, 8, 10 and 7 bits | 52.4036 | 52.4036 | 52.4036 |
| Random | Sample without replacement | 52.4036 | 54.2025 | 57.5877 |
| Sweep | Even spacing, 1, 6, 11 and 16 bits | 54.0982 | 54.0982 | 54.0982 |
| Adaptive | Seeded spread, then refine near the best | 52.4036 | 52.4036 | 53.3562 |

These are best valid scores after **four** trials each. The three seeds are separate budgets. The guided list had already been tried on this task, and the space is small. This experiment illustrates selection under constraints. It cannot establish the best general search procedure. See [the OTA comparison](OTA_SEARCH.md) for a continuous sizing problem.

## Replay four recorded design proposals

```sh
python3 scripts/compare-search.py replay --recorded --exhaustive --layout --out runs/recorded
```

[The four proposals](../../examples/proposals/replay.json) came from one supervised model session. The session was given the public multiplier and interface requirements. The four complete RTL files and hypotheses were captured before scoring. The session received no measured scores for those proposals. Expected decisions were added after the initial evaluation. Replay reads those fixed files, checks their hashes and runs the evaluator locally. It does not regenerate the designs or test a live provider integration.

| Trial | Design | Cycles | Area (µm²) | Period (ns) | ADP | Decision |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| 0 | Original | 1 | 9,062.44 | 6.8865 | 62.4085 | Start |
| 1 | Four choices per two input bits | 2 | 9,097.48 | 4.3658 | 39.7178 | Keep |
| 2 | Radix-4 Booth, three stages | 3 | 11,697.47 | 4.2100 | 49.2463 | Discard |
| 3 | Radix-8 Booth, six partial rows | 1 | 7,711.15 | 5.0348 | 38.8241 | Keep |
| 4 | Alternative recoding, two stages | 2 | 9,879.48 | 4.4493 | 43.9568 | Discard |

Trial 2 has the shortest period. Its additional cell area loses against trial 1. Trial 3 wins on the combined score. Trial 4 passes the functional checks but does not beat trial 3. Every measurement stays in the report.

Trial 3 reduces pre-layout ADP by **37.79%**. It moves some of the arithmetic after the register. Only 7 of the 33 outputs, counting the valid flag, connect directly to register outputs in the synthesized netlist. The original has 33. A downstream circuit can have less time for its own logic.

The routed checks here and below assume 4 ns input and output delays, 0.25 ns clock uncertainty and 33.442 fF output loads. Both worst slacks in this table occurred at `max_ss_100C_1v60`, slow transistors at 100 °C and 1.60 V with maximum wiring parasitics.

| Routed at 20 ns on SKY130 | Footprint (mm²) | Setup slack (ns) | Hold slack (ns) |
| --- | ---: | ---: | ---: |
| Original | 0.0415424 | +3.000 | +2.274 |
| Trial 3 | 0.0310882 | +2.184 | +2.039 |

Both passed the physical and functional checks. The footprint shrank by about 25%, and timing margin fell. The trial does not demonstrate a faster routed system. Inspect both `layout-baseline/verified.zip` and `layout/verified.zip`.

`--exhaustive` runs [a separate arithmetic checker](../../examples/proposals/check.cpp) with Verilator on the selected RTL. It feeds all 4,294,967,296 unsigned input pairs and checks the product and latency against C++ arithmetic. That is two-state simulation with a continuous stream of valid inputs. The separate four-state testbench exercises reset, stalls, validity and the gate netlists on a finite set of vectors. This is not a formal equivalence proof.

The other searches vary only a slice width. The recorded proposals change the architecture, and their development used a separate session whose time and cost are outside these trials. No evidence here establishes a general AI advantage or a reduction in engineering hours.

## Two follow-up checks

```sh
python3 scripts/controls.py --layout --exhaustive --out runs/controls
```

**Keep the output boundary.** A separate [registered version](../../examples/controls/registered.v) of trial 3 restores 33 direct outputs. It was designed after observing the trial results and does not enter the four-trial competition. Its area is 6,628.86 µm² and its period is 6.8855 ns. Its ADP is 45.6430. Every unsigned input pair passed on RTL. **The layout was rejected.** At the same 20 ns target, setup slack was −0.931 ns. The command succeeds only if it reproduces the specific rejection with a completed gate test and the other expected measurements. No verified ZIP is issued for that design.

**Remove an operation that changes no bits.** Each pair uses the same fixed evaluator. Replace `(part_0 << 0)` with `part_0` in the generated RTL. This changes how the tools map the logic.

| Slice width | Guided text | Zero shift removed |
| --- | ---: | ---: |
| 6 | 57.5877 | 57.6822 |
| 7 | 52.4036 | 48.8107 |
| 8 | 63.4483 | 50.0907 |
| 10 | 54.2025 | 55.5628 |

The rewritten 8-bit version beats the original guided 7-bit winner. Quote the improvement for the exact source and recipe. Width alone cannot explain the ranking.

## Compare designs with the same output registers

```sh
python3 -B scripts/registered.py --out runs/registered
```

This second round follows the setup failure above. The team fixed the four alternative sources ([1](../../examples/registered/1.v), [2](../../examples/registered/2.v), [3](../../examples/registered/3.v), [4](../../examples/registered/4.v)) and a selection rule before measurement. The candidates were designed with knowledge of the earlier results. Keep this round separate from the original four proposals.

Run every design through the same 20 ns layout. Require one cycle of latency and 33 output bits connected directly to flip-flops in the synthesized netlist. Of the designs that improve the original ADP and also pass layout, choose the lowest ADP, breaking ties by trial order. Check all 4,294,967,296 unsigned input pairs on the chosen RTL. A failure invalidates the search.

| Design | ADP | Footprint, mm² | Setup, ns | Hold, ns | Decision |
| --- | ---: | ---: | ---: | ---: | --- |
| Original | 62.4085 | 0.041542 | +3.000 | +2.274 | Reference |
| 1 · radix-8 Booth | 42.4454 | 0.034198 | −1.349 | +1.801 | Setup failed |
| 2 · radix-4 with a full 3a adder | 36.6143 | 0.031639 | +0.520 | +2.213 | Four slew violations |
| 3 · radix-4 with a split 3a adder | 40.2149 | 0.031139 | +2.035 | +2.304 | Selected |
| 4 · radix-4 Booth | 44.1620 | 0.033634 | +2.916 | +2.288 | Passed with a higher score |

Design 3 uses 7,066.78 µm² of cells and has an estimated period of 5.6907 ns. **ADP fell by 35.56% and the routed footprint by 25.04%.** Core sizing depends on synthesized area and a target utilization of 40%, so a smaller footprint is partly a consequence of that choice. The setup margin fell by 0.97 ns. Both worst slacks for the five layouts above occurred at `max_ss_100C_1v60` with 4 ns input and output delays and 0.25 ns clock uncertainty. The 33 direct connections refer to synthesis. The routed original and design 3 use output buffers. Design 2 had four excessive pin transitions under this recipe. A different implementation could produce a different outcome. No rejected design gets a verified archive.

The first run used the earlier paired measurement of the original. The replay measures the original again. It checks the decision, the failure reasons, the routed measurements and all exported files. The sources match a narrow SKY130 task. This result cannot predict improvements on other blocks.

### What survived routing?

The selected registered design used **20.68% less placed standard-cell area**. Its worst slow-corner input path was **9.04% longer**. Design 4 has a higher pre-layout score than design 3 but better routed setup margin and slightly less standard-cell area. It occupies a larger die outline. A team optimizing for routed timing could choose differently.

| Design | Estimated period before layout (ns) | Typical input path (ns) | Slow input path (ns) | Placed standard cells (µm²) |
| --- | ---: | ---: | ---: | ---: |
| Original | 6.8865 | 7.522 | 14.241 | 25,638.3 |
| Guided 7-bit split, two cycles | 5.1739 | 7.522 | 14.239 | 25,481.9 |
| Registered 3, one cycle | 5.6907 | 8.063 | 15.528 | 20,337.0 |
| Registered 4, one cycle | 5.7224 | 7.514 | 14.294 | 20,033.0 |

The input path is the data arrival time on the worst setup path less the 4 ns external input delay. Typical means `nom_tt_025C_1v80`, slow means `max_ss_100C_1v60`. These paths cannot establish a maximum clock frequency. The layout target was 20 ns throughout. The area column is OpenROAD's `design__instance__area__stdcell` in the final metrics.

### How early can inputs arrive?

The five registered layouts have no register-to-register paths in the timing report. Their worst hold paths start at synchronous reset. For the guided two-cycle design the original worst hold path runs between registers.

The [extended check](REPRODUCIBILITY.md#check-the-entire-preview) runs OpenSTA separately on the final netlist and extracted parasitics at nine corners. It first reproduces both worst paths under the original constraints. Then it changes only the earliest input delay from 4 ns to 0 ns. The latest stays at 4 ns. The earlier arrival violated input hold at all nine corners of each layout. The critical input was reset in 78 of 81 reports. The other three came from bit 8 of operand b in recorded proposal 3. These counts include a repeat of the original layout as the registered baseline.

**Read each minimum from the ideal rising clock edge, before the assumed port drivers.** These model limits include 0.25 ns of clock uncertainty and 5% timing derating. They are distinct from a measured hold time at a physical pin. The replay measures the worst path separately for each input group. Its required minimum is the negative of that group's hold slack with 0 ns delay. Each column takes the largest requirement over the nine corners. The last column gives the clock delay at the capturing register for the worst input.

| Design | Original worst hold (ns) | Operand min (ns) | Valid min (ns) | Reset min (ns) | Capture clock delay (ns) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original | +2.274 | 1.124 | 1.591 | 1.726 | 1.947 |
| Guided 7-bit split | +0.105 | 1.605 | 1.816 | 1.902 | 2.139 |
| Recorded proposal 3 | +2.039 | 1.961 | 1.837 | 1.958 | 2.177 |
| Registered 3 | +2.304 | 0.808 | 1.577 | 1.696 | 1.908 |
| Registered 4 | +2.288 | 0.448 | 1.593 | 1.712 | 1.912 |

The largest overall requirement in each row occurs at `max_ss_100C_1v60`. Much of it comes from the time the clock takes to reach the register. A real driver may have its own delayed clock. These results do not tell us whether an actual upstream register would violate hold.

### Would two copies work together?

The replay also measures earliest and latest arrivals at the product and valid outputs. As a first check, pair the product outputs with the operand inputs of an identical copy and pair the two valid signals. Compare them in the **same corner**. Assume zero delay between blocks and an extra 0.25 ns of adverse clock skew in addition to the uncertainty already in the timing model.

- Hold margin equals earliest output arrival minus minimum input delay minus the extra skew.
- Setup margin equals latest allowed input delay minus latest output arrival minus the extra skew. The latest allowed delay is 4 ns plus the group's original setup slack.

| Design | Product hold (ns) | Product setup (ns) | Valid hold (ns) | Valid setup (ns) |
| --- | ---: | ---: | ---: | ---: |
| Original | +0.058 | +3.712 | −0.087 | +17.405 |
| Guided 7-bit split | −0.040 | +2.759 | −0.104 | +17.408 |
| Recorded proposal 3 | −0.129 | −0.900 | −0.096 | +17.384 |
| Registered 3 | +0.135 | +2.258 | −0.089 | +17.411 |
| Registered 4 | +0.298 | +3.251 | −0.095 | +17.427 |

Each entry is the smallest calculated margin across corners. **Valid-to-valid hold is negative at all three fast corners for every layout**, including the original. Without the extra skew allowance, the smallest valid margin per layout ranges from +0.146 to +0.168 ns across all nine layouts. The comparison can use different bits or edges, which can overstate the risk.

These hold margins are not a lower bound. The output drives 33.442 fF here. A lighter load switches sooner and reduces the hold margin. The receiving path also includes the delay of an assumed input driver. Treat small positive margins as inconclusive. Connecting blocks changes load, transition time, wiring delay and clock relationships. Check the actual pins, delays and clocks together before integration. The next experiment routes a connected pair under a different, shared clock tree.

### Route two multipliers together

The [connected experiment](../../examples/connected/PROTOCOL.md) tests the original and registered 3 in a second setting. Each design uses two copies of the same multiplier. The first product's low and high halves feed the next operands and the first valid output drives the next valid input. The first layout attempt is primary. Both copies share one placement, router and clock tree in Studio's standard SKY130 Verilog flow. It has different settings from the single-block multiplier recipe.

```sh
python3 examples/connected/run.py --out runs/connected
python3 examples/connected/run.py --verify runs/connected
```

The first command requires the [reference image](REPRODUCIBILITY.md#toolchain-identity) and a fresh output directory. The second runs offline. A zero exit means both known rejections were reproduced. **Neither pair meets the full 50 MHz specification.** The exact experiment is available for inspection in `report.json`, with all six paths per corner in each `boundary.log`.

| Connected pair | Whole design setup (ns) | Product setup / hold (ns) | Valid setup / hold (ns) | Worst slew count | Result |
| --- | ---: | ---: | ---: | ---: | --- |
| Original | −2.599 | +2.545 / +0.376 | +17.227 / +0.412 | 2 | Rejected |
| Registered 3 | −0.797 | +1.633 / +0.352 | +17.300 / +0.412 | 4 | Rejected |

For both pairs, all 4,164 testbench checks passed at RTL, on synthesized gates and on routed gates. A separate OpenSTA run used the actual wires and cell models to check all nine corners. Tracing the 66 registers separated product from valid. Both internal paths met setup and hold even after an extra arithmetic deduction of 0.25 ns. The router inserted a delay cell on the short valid path in both pairs. This measures the repaired connection under the shared clock tree. It cannot establish the timing of two separate macros.

The worst setup path comes from an external operand, `b[6]` for the original and `a[11]` for registered 3, with input arrival at 4 ns. Both pairs also have pins that switch too slowly. These are sufficient reasons to reject them, even with zero routing, DRC and LVS errors. Compare the input timing budget and driver assumptions with the intended parent design before changing the multiplier or the target clock.

### Retry at the same clock

The two rejections above led to a separate experiment. Could changing which corners guide placement and cell sizing repair the violations **without relaxing any final check**? Keep the original folder. Run both commands from the same source tree.

```sh
python3 examples/connected/run.py --retry runs/connected --out runs/connected-retry
python3 examples/connected/run.py --verify runs/connected-retry --retry runs/connected
```

The first command rebuilds both pairs. The second rechecks all four layouts offline. It compares the resolved configurations field by field. Only `PNR_CORNERS` and `RSZ_CORNERS` change. Placement and routing see typical, slow and fast device models. Resizing uses the slow and fast models. The clock stays at 20 ns, utilization at 40%, port load at 33.442 fF and input delay at 4 ns. Both runs still check all nine combinations of wire and device corners.

| Retried pair | Whole design setup / hold (ns) | Product setup / hold (ns) | Valid setup / hold (ns) | Placed cell area (µm²) | Die outline (µm²) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original | +3.241 / +0.369 | +5.859 / +0.369 | +17.275 / +0.420 | 34,225.3 | 69,274.5 |
| Registered 3 | +4.209 / +0.258 | +7.013 / +0.258 | +17.279 / +0.397 | 30,027.5 | 58,847.9 |

Both retries passed the 4,164 testbench checks at RTL, on synthesized gates and after routing. Setup and hold passed, no slow signals remained and all required physical checks cleared. For this connected design, registered 3 uses **12.27% less functional cell area** including the added buffers and **15.05% less die area**. It has about 0.11 ns less hold margin. The comparison uses the unrounded area reports. The earlier 25.04% footprint saving was for a single multiplier in a different flow.

The repair has costs. For registered 3 the layout tool's default power estimate rose from 12.05 to 12.76 mW and hold slack fell from 0.352 to 0.258 ns. For the original the estimate rose from 24.26 to 26.05 mW. The tool assumes signal activity. It has no trace of the operands. In these four SKY130 builds the saved `power__total` exactly matched the last configured timing corner, `max_ff_n40C_1v95`, when the installed flow reported all nine corners again. Neither circuit has been fabricated.

A second, local control added the multiplier's [optimization constraints](../../tasks/digital/mul16/eval/opt.sdc) to the same corner change. It limited fanout to six and transition time to 0.42 ns during optimization. **Both placements failed** with OpenROAD `DPL-0038` when utilization exceeded 100%. There are no final timing or area results for that control. The commands above reproduce the two default attempts and the two corner retries. They omit the failed extra-constraints control.

In three fresh repetitions of these four builds, all reported circuit metrics and decisions matched. Each repaired pair also reproduced its own GDS byte for byte after excluding the library and structure dates. This shows repeatability on one tool image and host.

In Studio, use **Retry with slow and fast corners** on an eligible SKY130 result. Review setup, hold, slew and estimated power beside the first result. Download the earlier layout from **Versions you tested**. See [the Verilog guide](RTL.md#retry-a-layout) for the conditions.

### How much does input activity matter?

Comparing 26.05 with 12.76 mW suggests a 51% saving. **With the same three streams of 16-bit operands, the estimated saving was 15.03%.** The two comparisons also use different cell conditions and tool settings. Changing just the operands on the same pair of layouts changes the estimate considerably.

Keep both folders from [the timing retry](#retry-at-the-same-clock). Run the optional [power example](../../examples/connected/power.py) with the reference image. It uses the two **passing** layouts and leaves the original reports alone. Allow about 85 MiB for the new records. The second command rechecks the saved inputs and outputs without Docker.

```sh
python3 -B examples/connected/power.py --base runs/connected --retry runs/connected-retry --out runs/connected-power
python3 -B examples/connected/power.py --base runs/connected --retry runs/connected-retry --verify runs/connected-power
```

| Inputs at 50 MHz | Original, mW | Registered 3, mW | Mean paired change |
| --- | ---: | ---: | ---: |
| 16-bit, three sequences | 3.5642 | 3.0284 | −15.03% |
| Same words masked to eight bits | 1.5198 | 1.2871 | −15.31% |
| Both inputs steady at zero | 0.2838 | 0.2827 | −0.41% |
| All bits alternate together | 5.2057 | 3.4331 | −34.05% |

Each sequence has 512 cycles with a valid input on every cycle. Both designs receive the same operands. With eight-bit inputs, the first product always fits in 16 bits. That holds one operand of the second multiplier at zero. Even with both inputs fixed, the clock keeps switching.

The [stimulus generator](../../examples/connected/switching.py) takes the first two big-endian 16-bit words of SHA-256 of the ASCII string `silico-activity-1/s/j`. Replace `s` with 0, 1 or 2 and `j` with 0 through 511 in decimal. Warm up with pairs 510 and 511. Apply the next inputs 4 ns after each rising clock edge. Record settled states after each rising edge, input change and falling edge. Check the clock, reset, valid signals, operands, both products and the return to the initial state. Every connected pin must have activity data. Seven unused clock-buffer outputs on each design may stay open.

OpenSTA 3.2.0 uses the post-route netlist, nominal wire parasitics and the typical cell library at 25 °C and 1.8 V. Each mean change averages the percentage for each matched pair of sequences. The three full-width savings ranged from 14.95% to 15.09%. Read `report.json` for component power and each comparison. The offline check regenerates the waveforms from saved gate samples, verifies coverage, adds the power components and checks file hashes. Running the first command again in a new folder repeats the simulations.

These are model estimates. Sampling settled values omits transient glitches. This experiment cannot predict power for a different workload, clock or temperature. It does not change the timing verdict or establish silicon power.

## Test the editing rules

```sh
python3 scripts/compare-search.py replay --out runs/guard
```

This separate [synthetic example](../../examples/replay/replay.json) uses hand-written edits. The first replaces the design with a sliced multiplier. The second tries to replace the testbench with one that always passes. Silicø must reject that edit before running the tools. The first was chosen with knowledge of the recorded guided results. Keep it separate from the recorded proposals.

## Inspect the evidence

Read `REPORT.md` and `results.json` in each directory. The search reports record the trial order, source hashes, decisions, failures, elapsed time and tool image. Check `designs/` and `evaluations/` for the supplied RTL and raw measurements. For the controls, each case has its own `task/`, `runs/` and `result.json`. The [full release check](REPRODUCIBILITY.md) binds the reports to the source files and verifies the saved evidence offline.

Run `python3 -m unittest tests.test_compare_search tests.test_verify_search tests.test_controls tests.test_registered` for regression tests. Icarus Verilog adds real RTL simulations. These unit tests alone do not reproduce the measured scores.
