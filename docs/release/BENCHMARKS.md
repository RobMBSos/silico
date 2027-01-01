# What a change buys

Two small SKY130 examples show how to compare proposals under fixed limits. They run locally without a model, a database or access to a private design. All results on this page are simulations. Nothing was fabricated. Follow [Reproduce the measurements](REPRODUCIBILITY.md) for the commands, tool versions and tolerances.

## 16 × 16 unsigned multiplier

The input accepts a new pair every cycle. The objective is cell area in µm² times the minimum clock period in ns, divided by 1,000. Lower is better. The fixed evaluator requires correct output and a latency no greater than eight cycles. Read [the specification](../../tasks/digital/mul16/spec.md) before choosing an architecture.

| Trial | Change | ADP | Decision |
| --- | --- | ---: | --- |
| 0 | Registered product | 62.4085 | Start |
| 1 | 6-bit slices | 57.5877 | Keep |
| 2 | 8-bit slices | 63.4483 | Discard |
| 3 | 10-bit slices | 54.2025 | Keep |
| 4 | 7-bit slices | 52.4036 | Keep |

The 7-bit split reduces ADP by **16.03%**. The design accepts a new pair each cycle as before. The first result takes two cycles instead of one. If your interface requires a result after one cycle, set that limit before running the search.

| Cost or benefit | Starting circuit | Selected circuit |
| --- | ---: | ---: |
| Standard cell area, µm² | 9,062.44 | 10,128.46 |
| Minimum pre-layout clock period, ns | 6.8865 | 5.1739 |
| Latency, cycles | 1 | 2 |

The [registered-output comparison](SEARCH.md#compare-designs-with-the-same-output-registers) keeps the original one-cycle latency and output registers. It also retains two layouts that fail despite a better score.

These periods come from typical cells at 25 °C and 1.8 V without wire parasitics. For the physical run we asked for a **20 ns** clock. The routed block measures 196.685 × 207.405 µm. Worst setup slack was +3.2242 ns and hold slack +0.10473 ns. Magic and KLayout design rule counts, LVS differences, routing, antenna, slew, fanout, capacitance and other required error counts were zero. The testbench passed on the routed gates. Wire delays enter the timing analysis. Gate simulation uses zero delay. The 5.1739 ns estimate is not a verified post-layout clock.

**We found no routed speedup at this target.** At the 20 ns target, both the original and the guided design had a 7.522 ns worst input path under typical conditions, after subtracting the specified 4 ns input delay. At the slow corner the paths were 14.241 and 14.239 ns. The flow resynthesizes each design for layout. A tighter target could change both results.

The reported slack assumes 4 ns input and output delays and 0.25 ns clock uncertainty. The guided setup minimum came from `max_ss_100C_1v60` and the hold minimum from `min_ff_n40C_1v95`. In a [separate timing replay](SEARCH.md#how-early-can-inputs-arrive), the guided design needed reset stable for **1.902 ns after the ideal rising clock edge, before the assumed port drivers**. The clock itself took 2.139 ns to reach the register on that path. The operand and valid requirements were 1.605 ns and 1.816 ns. Check the real source and receiver timing before integrating this block.

**Can two multipliers run together?** In a separate experiment both first attempts missed the same 20 ns clock. Optimizing over several corners made both pass without relaxing the final constraints. The registered pair then used 15.05% less die area and had 0.11 ns less hold margin than the original pair. [Repeat the failures and the repairs](SEARCH.md#route-two-multipliers-together).

## Operational transconductance amplifier

The [OTA](../../tasks/analog/ota/spec.md) drives 2 pF at 1.8 V. For each corner, multiply unity-gain bandwidth in MHz by load in pF and divide by total current in mA. Include current from VDD and any positive DC current from the input. Count the power from each source at its own voltage. The objective is the lowest figure of merit (FOM) across the seven corners. Higher is better. A gain under 40 dB, bandwidth under 2 MHz, phase margin under 60°, power above 100 µW or gate area above 400 µm² disqualifies a proposal.

| Trial | Input pair W/L, µm | Mirror W/L, µm | FOM | Decision |
| --- | --- | --- | ---: | --- |
| 0 | 20/1 | 8/2 | 839.1170 | Start |
| 1 | 32/1 | 8/2 | 881.4091 | Keep |
| 2 | 40/1 | 6/2 | 891.0719 | Keep |
| 3 | 32/0.8 | 6/2 | 889.2697 | Discard |
| 4 | 40/0.8 | 8/2 | 906.2121 | Keep |

| Metric | Start | Selected schematic | Selected with extracted capacitance |
| --- | ---: | ---: | ---: |
| Gain, dB | 43.3752 | 41.8610 | 41.8609 |
| Unity-gain bandwidth, MHz | 12.4204 | 13.5418 | 13.0616 |
| Phase margin, degrees | 82.0414 | 80.4033 | 78.5762 |
| Power, µW | 53.2863 | 53.7959 | 53.8018 |
| Largest DC supply current, µA | 29.6035 | 29.8866 | 29.8899 |
| Gate area, µm² | 78 | 102 | 102 |
| FOM | 839.1170 | 906.2121 | 873.9808 |

Sizing improved the schematic FOM by **8.00%** at the expense of gain, phase margin, power and gate area. Each row gives the worst case for that metric. The worst gain, power and FOM need not occur at the same corner. The extracted FOM is 3.56% below the selected schematic.

### Did the improvement survive layout?

**Which score will I see in Studio?** The OTA guided trials start with **Score extracted layouts** checked. Studio scores the five physical designs below. Trial 3 beats trial 2 and is kept. Clear that option before starting to see the schematic sequence above, where trial 3 is discarded. The command-line benchmark selects the schematic winner first, then checks it after extraction. The full `--all-ota-layouts` comparison also measures the other four layouts.

At 1.8 V the extracted worst-case FOM improved by **6.50%** from trial 0 to trial 4. The layout took **65.57% more space**, DC power rose by 0.96% and gain fell by 1.51 dB. The selection was fixed before layout. Every trial used the same layout generator, extraction settings, load and measurement limits.

A separate sensitivity study added five typical conditions at 1.8 V (−20, 0, 50, 85 and 100 °C) and one at 1.62 V and 27 °C. The common-mode input stayed at 0.9 V. Across those 13 conditions, trial 4 scored 787.68 after extraction, 4.02% below the original design’s 820.65. Only one condition used the lower supply. The seven-condition benchmark below uses 1.8 V throughout.

| Trial | Size, µm | Footprint, µm² | Extracted FOM | Gain, dB | Power, µW |
| --- | ---: | ---: | ---: | ---: | ---: |
| 0 | 39 × 30.5 | 1,189.5 | 820.6531 | 43.3752 | 53.2894 |
| 1 | 39 × 42.5 | 1,657.5 | 855.0206 | 43.2037 | 53.6265 |
| 2 | 39 × 50.5 | 1,969.5 | 859.2824 | 42.8214 | 53.7476 |
| 3 | 39 × 42.5 | 1,657.5 | 862.5093 | 41.7737 | 53.6764 |
| 4 | 39 × 50.5 | 1,969.5 | 873.9808 | 41.8609 | 53.8018 |

**Trial 3 is worth keeping in the log.** It lost to trial 2 on the schematic and overtook it after extraction. Against trial 4, it sacrifices 1.31% of extracted FOM for a 15.84% smaller footprint. An area limit could change which design an engineer chooses.

Magic reported zero design-rule violations and Netgen matched all five layouts. Each `extracted.spice` contains 28 pairwise capacitances across eight nets. Their sum rose from 67.57 to 78.71 fF. The sum of the terms touching `vout` rose from 12.57 to 16.09 fF against an external load of 2,000 fF. These sums describe the extracted network. They are not effective output loads. Extraction includes device junction geometry and wiring capacitance, and omits wire resistance. The experiment does not isolate a cause for the FOM loss.

The seven cases are five process corners at 27 °C and the typical process at −40 and 125 °C. All use 1.8 V and an ideal 10 µA bias. The lowest FOM occurred at the typical process at 125 °C in all five layouts. No combined slow-process, high-temperature case was tested here. Each layout passed the eight fixed mismatch samples at 27 °C and the 161-point ADC transfer check. These regression cases cannot establish production yield. The layout generator expects the supplied topology. Run the [five-layout comparison](REPRODUCIBILITY.md#compare-all-five-ota-layouts) to examine each case.

## What was repeated

The first 0.3.0rc1 rehearsal on Apple silicon measured ten designs and built two layouts per repetition. All six selections and all six layout checks across three repetitions agreed with the [reference data](reference.json). The slowest multiplier sequence took 29.4 seconds for five evaluations plus 290.1 seconds to lay out the winner. For the OTA the longest evaluation sequence took 119.9 seconds and the longest layout and extraction took 71.1 seconds. All three repetitions together took 1,384.4 seconds.

An extended rehearsal included all five OTA layouts plus the guided multiplier layout on **each** repetition. The six guided experiments and 18 exports took 2,209 seconds. The complete [19-step check](REPRODUCIBILITY.md#check-the-entire-preview) also ran the buffer, replay, exhaustive multiplication, negative controls and search comparisons. It took 2 hours 28 minutes. These times describe an earlier build of this candidate. The same host ran other work during the tests. The chip tools were already installed.

The results establish that the included alternatives can improve the stated objectives. They do not measure the time an engineer saves or the advantage of a model. Compare [digital searches](SEARCH.md), [analog sizing](OTA_SEARCH.md) and [a separate RTL design with a deliberate fault](RTL.md). All three keep negative results.
