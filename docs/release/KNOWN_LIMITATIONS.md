# What the preview checks

| Path | Evidence you can inspect | Limits |
| --- | --- | --- |
| [SKY130 multiplier](BENCHMARKS.md) | RTL and synthesized gate tests, typical pre-layout delay, routed setup and hold, DRC, LVS, antenna, electrical checks, routed gates and GDSII | The score excludes wires. The guided winner adds a cycle. The routed clock target is 20 ns. Gate tests do not include interconnect delays. |
| [SKY130 OTA](BENCHMARKS.md) | Seven schematic and extracted corners, small-signal gain, bandwidth, phase margin, bias power, area, DRC, LVS, extracted capacitances, eight mismatch samples, static 3-bit transfer sweep | One supply, a fixed load and a restricted topology for layout. Eight samples cannot predict manufacturing yield. The transfer sweep does not measure ADC speed or dynamic accuracy. |
| [Verilog example](RTL.md) | A known defect, repeatable stimulus, timing, layout and exported files | Coverage depends on the testbench and a single clock. Supplied stimulus is finite. A passing test is no proof of all possible behaviour. |
| [Mapped logic](RTL.md#check-the-mapped-logic) | Combinational equivalence of outputs and next state for six fixed SKY130 exercises, with two deliberately corrupted copies of each | Requires the same incoming binary state, a known register mapping and a positive clock edge. This checks synthesis before layout. It cannot establish the correctness of the original specification. |
| [Recorded proposals](SEARCH.md) | Four frozen designs tested in order. Optional arithmetic check on the selected RTL and a separate routed test | The replay calls no model. It cannot reproduce the original conversation, its time or cost, or establish that a method is better on other designs. |
| [Sizing searches](OTA_SEARCH.md) | All four trials per method and seed, including rejected points | The guided lists are known in advance. Results depend on the example and trial budget. |

The [population-count proof](RTL.md#a-wrong-answer-that-passed-both-simulations) assumes synchronous rising-edge operation and defined binary values. It applies to the synthesized cells before routing. Other tasks have different tests. The generic Verilog path cannot infer an arbitrary circuit's intended function.

## Physical scope

The [connected multiplier experiment](SEARCH.md#route-two-multipliers-together) uses one placement and a shared clock tree. Its successful retries establish timing for those routed pairs under the declared input and output constraints. Separate hardened blocks or a different upstream driver need their own checks. Changing the optimization corners can increase power or reduce hold margin.

The default 0% mismatch threshold makes sampling advisory. Set a positive minimum before building to require passing samples. Even a simulation with all samples passing cannot predict manufacturing yield.

The recorded frame-buffer map contains standard-cell positions from one 50 MHz SKY130 run. It does not show wiring, the process stack or a die photograph. The live Icarus example checks RTL only. The full Verilog bench requires named top-level port connections and one clock. It flags saved results from a different or unidentified test flow even when the editor contents still match.

The structured verdict is a claim by the testbench. A planned count can catch early termination. Output inversions show which sampled changes the bench noticed. Neither establishes that the expected values are correct. A bench can check every bit at reset and miss a later error. Use independent reference values and deliberate failures during normal operation. See the [limits of these probes](RTL.md#does-the-bench-notice-a-wrong-output).

The [die and shuttle checker](REPRODUCIBILITY.md#verify-a-die-or-shuttle-package) reads saved evidence. It does not recompute cell limits, loads or transition times. A coordinated change to the reported values, slacks and hashes can escape detection without an independently saved archive hash. A valid archive can still contain warnings about load, slew or fanout. Review them before considering physical use. The checker cannot establish who built the package or reproduce the physical tool runs from hashes alone.

The [optional pin replay](REPRODUCIBILITY.md#replay-a-trusted-pin-test) runs Verilog from a trusted package. It compares the routed cells with the source in that package using 4,000 clocks of stimulus. It can miss a shared functional bug, an unexercised output or a fault that depends on interconnect delay. Read the list of constant outputs and the timing coverage before interpreting the result.

A clean block still needs system integration, pad and protection design, operating conditions, and the checks required by the intended fabrication service. Layout tools, models and design rules have their own versions and licenses. Check redistribution rights before sharing a generated artifact. No result here is a measurement of fabricated silicon.

## Experimental features

Other circuits have their own test conditions. The RF examples use simulation and assumptions about passives. Passive photonics includes compact models and selected two-dimensional field simulations. Neither establishes complete electromagnetic or fabricated performance. The radar and system views can combine estimates with simulations. Check the source of each value before using it. Other tool packages, complete dies and shuttle exports have separate dependencies and acceptance checks. A local rehearsal cannot establish acceptance by an external service.

## Installation and trust

Use an unpacked source tree with Python 3.11 or newer. Check the [installation matrix](INSTALLATION_MATRIX.md) before assuming platform support. The reference chip image is Linux ARM64. A matching image ID on a different run still leaves possible host and scheduling differences. An old result with a different evaluator, recipe or image may have to be run again.

Studio is a single-user local service. Keep it on loopback. Only evaluate trusted tasks. The evaluator is executable code. A container with networking disabled still has access to its mounted files. Model clients and local model servers run under your account. Understand [data sharing](SECURITY_AND_PRIVACY.md) before using any of them.

A checksum lets you compare files with a known copy. It does not establish who built the archive. Keep a trusted reference checksum and reproduce critical results yourself.
