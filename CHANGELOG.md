# Silicø releases

## 0.4.0b1 · 2027-01-01

Silicø Public Beta 1

- Start with a local experiment. The [quick start](README.md) and [Spanish guide](README.es.md) explain what to expect, how to check the results and what to leave out of a public issue.
- The CLI starts with one proposal. Choose the provider explicitly. Hosted runs also need `--allow-remote` and either a positive pair of USD estimates or `--calls-only` for a limit on invocations alone.
- Each approval covers one batch. Resume keeps the selected providers and limits. It needs fresh sharing permission. Older checkpoints remain available for inspection and verified exports. Start a new reviewed job to continue from an older design.
- Count each hosted proposal or review before dispatch. Interrupted and failed attempts count. A larger charge entered in Studio counts toward the estimate. A tool invocation can use several requests. Set a limit with your provider because Silicø cannot enforce a token or billing limit.
- A second worker cannot resume a running job. Resume Studio jobs in Studio. Stop prevents a pending independent review from starting. On macOS and Linux, exiting the worker also stops its local provider process group. Providers may bill requests they already received.
- Local mode refuses cloud-tagged models. Check that the local server keeps requests on this computer before you share a design.

## 0.3.0rc1 · 2026-12-30

Local release candidate for the first public preview.

- Time GF180MCU whole dies from the external `clk_PAD` pin. The previous clock origin skipped the input receiver and could hide hold violations. Rebuild earlier dies before interpreting their timing or exporting a package.

- Refresh a provider's model list immediately in **Model setup**. A new project keeps your choice of provider when you open Verilog, plan a system or start from its parts. Retrying a copy to a project after a lost reply reuses the saved design.

- Require a [structured testbench verdict](docs/release/RTL.md#write-a-testbench-verdict) on RTL and gates. A plain `PASS` no longer authorizes layout. Set a planned count independently in Studio to detect early exits.
- Repeat the testbench with five initial states and check for missed output inversions at startup and partway through the test. Apply the identified reset to the affected bits. Studio names missed bits and flags a testbench helper that implicitly drops bits from a directly connected output. A single comparison can still miss later errors.
- Recheck the selected layout, files and simulator records before reporting a pass. Reject extra fields on passing records, even with updated checksums. Withhold reset advice when the supporting record has changed. Older results stay readable with their original recipe.
- Compare GDS placements, both netlists and their wiring, port and clock constraints, extracted wires and each delay view before accepting a Verilog layout. Keep the [full output load](docs/release/RTL.md#repeat-timing-with-the-original-output-load) for timing replay.
- [Repeat Verilog timing](docs/release/REPRODUCIBILITY.md#recalculate-verilog-timing) with standalone OpenSTA and check the recording offline. If routing and clock loading both fail, the single retry can now try more space and closer clock buffers together.
- Read full-precision setup and hold slack at slow clocks. Show the register paths a port can hide, and include recovery and removal checks when a register controls a reset.
- Keep the previous layout visible after cancelling a retry. Preserve focus in module menus during autosave, keep unsent briefs separate when a project name is reused, and warn before a stale tab can overwrite another Verilog edit.
- Keep Research and System drafts with their original project when a name is reused. Carry the selected model into Assistant. Open the project overview if the last design is gone.
- Check the saved draft after a lost reply. Resume typing if the files, settings and goal still match. Show Stop if that test started.
- Keep failed saves visible in Studio. Unsaved Verilog edits stay in the current page until a save succeeds. Save before closing or reloading. A late Stop keeps recorded test failures and layout diagnostics. Moving a picture slider ignores late drawings.
- Keep just-finished tests on Stop and check the recorded kit, clock and plan when restoring a draft. Keep Stop available during drawing and model requests. Protect newer proposals from stale decisions.
- Isolate damaged run settings in Studio history. Keep older results available and require a new test before starting a layout when the latest record is unreadable.
- Include the frame buffer's typical and slow timing libraries in the release evidence index so an independent replay can verify the cell definitions it reads.
- Compare routed netlists as well as GDS and measurements. Check the raw reports in each rerun. Use `release-check.py --verify first --compare second` to compare two completed runs offline.
- Run `python -I -B scripts/check_installed.py` with the release options to check the installed package in each process. The report records whether the installation or the workspace supplied the Python code.
- Compare frame-buffer port traces in Icarus and Verilator, including every one-byte payload and CRC pair. Replay the saved traces with Python alone.
- Record the circuit files used by die and shuttle builds. Compare pin routing against the original and synthesized circuit. Save and verify the pin transcripts before handing off a package. Keep functional coverage separate.
- Studio runs `scripts/check_handoff.py` before offering a die or shuttle ZIP. The same offline command checks the two netlists against the layout’s cell counts, the clock constraints and extracted wiring, the raw measurements and the tool reports. Studio shows the command, package SHA-256 and process kit revision when available.
- Test all-ones and all-zeros inputs in the first 200 pin vectors. Catch compiler warnings and extra simulation output before building a layout.
- Repeat the 4,000-clock pin test on routed die and shuttle cells. Use `scripts/replay_handoff.py` to [repeat the comparison](docs/release/REPRODUCIBILITY.md#replay-a-trusted-pin-test) with your trusted package and local image.
- Add [`--example`](docs/release/REPRODUCIBILITY.md#check-the-function-at-the-pins) to compare the routed pins with a separate model on six bundled configurations. Require detection of seven deliberate faults.
- Check saved timing estimates, repair choices and electrical counts against the clock and corner reports. Compare the output-bit tests with the actual routed ports. Explain how to recover if layout timing rejects a signed port.
- Read the final Verilog constraints, netlists and GDS when checking a result. Require all timing and electrical corners for the kit and check the underlying violations before accepting a clean summary.
- Preserve earlier layouts when retrying a damaged run. Keep Stop available while a model is working, and check restored files against the inputs the tools actually tested.
- Correct the shuttle byte bus instructions. The generated guide shows how to send one CRC byte without repeating it on each read. Studio flags older projects and shows the expected bytes for the original design.
- Check the saved period in OpenSTA, including paths longer than 1,000 ns. Round requested periods and estimated frequencies down. Show measured setup slack after routing and label any suggested faster clock as untested. Omit the frequency for empty or incomplete timing paths in Studio, downloads and model requests. Keep completed simulation results after an interrupted timing check.
- Refuse a pin check with no output activity before layout. Preserve a reported failure if the RTL or pin test times out. Flag unconfirmed routing for constant outputs. Count changes at the selected pins and allow one extra read per bit to test rare transitions. Check GDS references and extracted driver directions. Recount Netgen nodes, parallel devices and fanout loads and check clipped GF180 cell counts against the layout.
- Keep a passed test available after stopping a layout. Verify timing exports when an empty register group has zero violations and the tool reports positive infinity.
- Match extracted pins, LVS cell counts, setup paths and clock edges to the design. Show the largest electrical limit excess for each category. Keep measurements and the reason if a package check fails, and withhold the package.
- Create a task only after all its files have been written. If the disk fills up, free space and retry the same `chip new-task` command. Concurrent creators check the task name again before saving.
- Check how input data changes estimated power on two routed designs at 50 MHz. The [switching example](docs/release/SEARCH.md#how-much-does-input-activity-matter) compares the same inputs and checks every connected pin. Studio explains the layout tool's activity assumption.
- Compare six fixed RTL designs with their synthesized gates. Check the original logic and two deliberate changes per circuit.
- Compare five one-cycle counters with `scripts/check_counter.py`. Check every 32-bit input symbolically on the synthesized gates. Show a wrong word when a design passes both simulations but gives an incorrect count.
- Use the routed verdict for completed Verilog layouts. Keep the earlier timing estimate available for comparison even when the final result differs.
- Cross-check the OTA at its typical corner with Xyce and ngspice. Compare adaptive sizing with uniform sampling on three further circuits, including infeasible trials.
- Run `python3 -m harness demo` or choose **Simulate a buffer** for a live RTL simulation with Icarus Verilog. Check the known failure and correction without Docker or model credentials.
- Compare all five OTA layouts using `--all-ota-layouts`. The offline verifier checks simulator output against each drawing, extracted device list and ADC sweep.
- Repeat local sizing with the same batch sequence on different CPU counts. Each search keeps the tool and input hashes. `--apply` checks for edits and requires a passing improvement.
- Retry a clocked SKY130 layout at the same frequency using slow and fast device models. Review the earlier margins alongside the retry.
- Distinguish an advisory mismatch sample from a required pass rate in Studio and the exported checks.
- Check that CRC-32 ignores reset pulses between rising edges and that every population count bit holds the sampled result. Read back the digital and OTA archives before offering a verified download.
- Reproduce the SKY130 multiplier and OTA experiments from source with no model account. Compare the raw measurements with the [reference results](docs/release/BENCHMARKS.md), build the winning layouts and check the exported files.
- Compare four search methods under the same evaluation budget. A separate scripted replay shows how a proposed change to the testbench is rejected.
- Replay four recorded multiplier proposals locally, check every unsigned pair on the selected RTL and compare both routed layouts. A separate timing control demonstrates why a better pre-layout score can still fail.
- Try a frame buffer with a deliberate fault in a separate Studio exercise. Compare both clock-buffer attempts, their electrical checks and their estimated power. Completed layouts remain available after a retry.
- Block missing or stale measurements, incomplete clock coverage and electrical violations. Include current from the amplifier input source in the power check and reject invalid corner and sample data.
- Run the full release check from a fresh source copy and verify saved evidence offline. The standard library can launch Studio without a Python package download.
- Guided trials distinguish a bundled recording from a fresh measurement. The chart and trial list explain which changes were kept and why.
- The source archive includes a software inventory and file hashes. Use `chip verify-export` to check a layout ZIP offline or compare another run. The report distinguishes GDS date fields from changed design data.
