# Catch a faulty buffer and take the correction through layout

[Frame guard](../../examples/rtl/frame_guard/README.md) accepts frames of 1 to 16 data bytes plus a CRC-8 byte. It drops a bad frame and increments a counter. The exercise, design and independent testbench ship with Silicø under Apache-2.0. No model or account is needed.

## Inspect a recorded layout

From the source folder run `python3 -m harness ui` and choose **Simulate a buffer → Explore a recorded layout**. Select **mem** to highlight the 144 storage bits or **crc** for the eight checksum bits. Select the same name again to restore the full view. The placement comes from the corrected example at 50 MHz on SKY130. It shows where the cells are, without routing or layers. The first clock network exceeded both fanout and capacitance limits. The second cleared them at a cost in estimated power.

The [saved measurements and cell positions](../../harness/frame-sample.json) open with Python alone. No simulation runs when you view the recording. It is separate from tests of your own design.

## Start without Docker

Install Icarus Verilog with `brew install icarus-verilog` on macOS or `sudo apt install iverilog` on Debian or Ubuntu. From the source folder, run

```sh
python3 -m harness demo
python3 -m harness demo --json
```

Each command compiles both circuits from scratch. The first must fail 60 checks and the second must pass. If either outcome differs or the source hashes have changed, the command exits nonzero. JSON includes the simulator version, the first failure, each final verdict and the three source hashes. A wheel installation provides `chip demo`.

In Studio choose **Simulate a buffer → Simulate both versions**. The quick simulation reads only the bundled examples. It leaves the editor and history alone. A passing simulation says nothing about gate timing, area or wiring.

## Try it in Studio

1. Run `python3 -m harness ui`. Open the address it prints. Choose **Simulate a buffer**, or append `#frame` to that address. The full tests below use Docker and the chip tools image. If either is missing, Studio shows the next step. Choose **Check again** after setup. The exercise has its own draft and run history. **Back to my Verilog** returns to the regular editor.
2. Select **Load faulty buffer → Test it**. Look for **60 failed checks**. The design forgets to move its write pointer back when a frame is corrupt. Bytes leak into the next good frame. The correction restores `wr <= commit;`.
3. Choose **Load corrected buffer → Test it**. Look for `SILICO_RESULT PASS 671/671`. The 671 outcomes are 250 intact frames, 419 rejected frames and two frames cleared by reset. Check the gate result and the clock before layout.
4. Keep **SkyWater SKY130** at **50 MHz** and choose **Build the layout**. Inspect the map. Selecting a register in the legend highlights its cells. Review open checks, setup and hold and any clock repair. **Save everything** exports a ZIP. A saved run with failed checks is still a failure.

To test the ordinary import path, open **Tools → Digital circuits**. Use **Open a file** above each editor for [the circuit](../../examples/rtl/frame_guard/frame_guard.v) and [the testbench](../../examples/rtl/frame_guard/frame_guard_tb.v). These replace the contents of the two text boxes. Use the separate exercise if you have a draft to preserve. Editing the files or settings makes the last result stale. Test again before building.

### Keep your edits

Studio saves edits to the local draft. If a second tab saved different files
or a different goal, Studio keeps your edits on the page and marks them
**Not saved**. Choose **Save a local copy** to keep a text file with your goal,
settings and both Verilog files. Then reload the page to see the saved draft.
Compare the two before applying your changes and testing again.

When you load another version, **Back to my earlier files** and **Forward to my
later files** let you move between versions. This history lives in the tab.
It keeps up to 20 versions and asks before dropping the oldest. Reloading
clears that history. Tested versions stay in the local run history.

## Run the same case from a terminal

To inspect all messages manually, compile with Icarus Verilog from the source root. Both commands below may exit zero even when the circuit fails its testbench. Read the output.

```sh
work=$(mktemp -d)
src=examples/rtl/frame_guard
iverilog -g2012 -s frame_guard_tb -o "$work/right" "$src/frame_guard_tb.v" "$src/frame_guard.v" && vvp -N "$work/right"
iverilog -g2012 -s frame_guard_tb -o "$work/wrong" "$src/frame_guard_tb.v" "$src/frame_guard_wrong.v" && vvp -N "$work/wrong"
```

With the [chip tools image](REPRODUCIBILITY.md) installed locally, run the following separately. The second command should exit 1.

```sh
python3 examples/rtl/run.py
python3 examples/rtl/run.py --wrong
python3 examples/rtl/run.py --layout
python3 examples/rtl/run.py --kit ihp-sg13g2 --mhz 40 --layout
```

The runner uses the same recipe as Studio. It writes under `runs/rtl-examples`, or a root supplied with `--home`. It prints a fresh directory for each invocation. Read `summary.json` first. The ZIP includes inputs, recipe, results, commands and `SHA256SUMS`. The runner reopens it and checks the contents.

| Exit | Meaning |
| --- | --- |
| 0 | All requested checks passed, including every layout check when requested |
| 1 | The run finished and was rejected. With `--wrong` check for `FAIL: 60 checks` |
| 2 | Incomplete, invalid request or tool failure. This does not demonstrate a detected design fault |

## Read the result

The testbench uses only the ports. It computes the CRC by long division, checks the `123456789` value `F4` and compares every delivered byte to a queue. For the same reference message, it flips each of its 72 data bits in turn and tries all 255 wrong CRC bytes. Six reset pulses fall between rising clock edges. Four interrupt buffer activity and two separate the CRC checks. The counters record complete output frames and rejections across resets. Two other frames were released internally and then interrupted by a reset. The fixed stimulus also tests back pressure, bad lengths and buffer wrap. It runs on RTL, synthesized gates and the final gate netlist.

The reference runs on the pinned Linux ARM64 image gave the following results. Slack is the worst reported margin in nanoseconds. Both clocks are design targets.

| Process and clock | First layout | Final setup | Final hold | Estimated power, first → final |
| --- | --- | ---: | ---: | ---: |
| SKY130, 50 MHz | 1 fanout and 1 capacitance violation | +8.904 | +0.106 | 1.697 → 1.908 mW |
| IHP SG13G2, 40 MHz, additional example | 1 fanout violation | +15.004 | +0.116 | 1.403 → 1.426 mW |

For a clocked circuit with excessive capacitance or fanout, the recipe can try closer clock buffers once when time permits. If routing also failed, that same retry allows more space for wires. Review area and estimated power alongside any improvement in the checks. The result retains both sets of measurements and says which was selected. Both final examples cleared those violations. The extra buffers increased the layout tool's power estimate. The tool assumes how often signals switch. A different data stream can change the result, as the [connected multiplier comparison](SEARCH.md#how-much-does-input-activity-matter) shows. This repair can fail on another circuit.

The IHP report contained positive infinity for an auxiliary register-to-register timing summary. It is unavailable as a measurement. We replayed the routed netlist and parasitics directly in OpenSTA, restricting paths to the 185 registers. The smallest register-to-register setup and hold margins across three corners were +19.212 ns and +0.116 ns. An unrestricted replay matched the finite overall margins above. The [offline ZIP check](REPRODUCIBILITY.md#verify-one-layout-export) requires finite overall margins for a clocked layout. It allows this missing auxiliary summary and does not repeat the extra timing replay.

A clean layout requires the design-rule checks, layout versus schematic, routing, antennas, slew, capacitance, fanout, the final gate test and completion of the flow. A clocked design also needs covered clock paths and nonnegative setup and hold slack. **Electrical limits exceeded** and **open checks** both block acceptance. A missing measurement, a changed source, a changed recipe or a changed image requires investigation or a new test. New layouts record file hashes for the geometry, netlists, parasitics, timing files and reports. The [export check](REPRODUCIBILITY.md#verify-one-layout-export) matches cell counts to the GDS, compares signal and supply connections and follows the extracted wires through the delay files. Earlier runs may only have a GDS hash. Retrying a finished layout keeps the previous result accessible in **Versions you tested**. **Bring back** checks the saved files and settings against the tested version. If you press **Stop** just as a test finishes, Studio keeps its outcome, including a failure.

## Check the pins with two simulators

This second experiment runs the RTL without the example testbench. It uses Icarus and Verilator in the local [chip tools image](REPRODUCIBILITY.md). Choose a new output directory. The second command needs only the same sources and Python 3.11 or newer.

```sh
python3 scripts/check_frame.py --out runs/frame-traces
python3 scripts/check_frame.py --verify runs/frame-traces
```

[The driver](../../examples/rtl/frame_guard/frame_trace.v) writes one output word before each active clock edge. A [Python checker](../../scripts/check_frame.py) computes the CRC independently, tracks accepted bytes and compares output transfers with its own queue. It compares both simulators' traces byte for byte. Data bits are ignored when the output is invalid.

The faulty circuit must leak `0xDE` at clock 8 where the only valid frame ends in `0x42`. A compiler failure, timeout or different fault does not satisfy this control. For the corrected circuit, the test includes all 65,536 pairs of one data byte and one CRC byte, length boundaries, stalls and resets. The reference run covers 133,377 clock edges and 65,848 input frames. It delivers 281 frames, rejects 65,566 and clears one with a reset. The stimulus includes 25 cycles holding valid data at a blocked output, ten cycles blocking new input behind that output and 18 gaps within frames. Longer frames are sampled.

Look in `report.json` for tool versions and file hashes. Add `--expect-image sha256:…` to either command with the full image ID from a trusted record to catch a changed tool image. The verifier checks the simulator exit status and completion marker in each log. Each design has an `icarus` and a `verilator` directory with stimulus, trace, log and exact sources. Verification reads the traces again and recalculates the outcomes. This experiment exercises different inputs from the 671-check bench. It covers RTL behaviour, with no placement or timing model.

## Check the mapped logic

The testbench exercises specific input sequences. A separate check asks a different question. Given the same binary inputs and stored bits, do the RTL and the SKY130 gates produce the same outputs now and the same stored bits at the next rising edge?

Use the [reference tools image](REPRODUCIBILITY.md#toolchain-identity). Start with an unmodified source archive and a fresh output directory. The first command runs all six circuits. The second reads saved evidence without Docker. The third synthesizes again and checks that the netlists, tool image and conclusions match.

```sh
python3 -B scripts/check_logic.py --out runs/logic
python3 -B scripts/check_logic.py --verify runs/logic
python3 -B scripts/check_logic.py --out runs/logic-again --compare runs/logic
```

In one local run the six tests took 43 seconds in total, including synthesis and the regular simulation tests, plus tool discovery. The evidence occupied about 222 MiB. All six matched. For each design we also inverted one output bit on a copy, then one next-state bit on another copy. All twelve changes produced a counterexample on the altered bit.

| RTL compared with its own gates | Stored bits | Output and next-state bits checked | Solver |
| --- | ---: | ---: | --- |
| Original multiplier | 33 | 66 | ABC cec |
| Population count | 6 | 12 | Yosys SAT |
| CRC-32 | 32 | 64 | Yosys SAT |
| Corrected frame buffer | 185 | 204 | Yosys SAT |
| Guided 7-bit split | 98 | 131 | ABC cec |
| Registered proposal 3 | 33 | 66 | ABC cec |

Yosys reads the actual synthesized netlist with the cell functions from its Liberty file. The check pairs registers by name and bit number, checks the clock and reset connections, then treats the current register values as shared inputs and their next values as outputs. For the frame buffer it checks the asynchronous clear on 41 bits and leaves all 144 memory bits unconstrained. Each implementation is compared with **its own RTL**. The multiplier variants can have different latency.

An earlier direct Yosys comparison left the CRC state unresolved, could not handle the asynchronous frame reset and timed out on the multiplier. Mapping state explicitly and using ABC on the multipliers resolved these cases. Unknown primitives, unpaired state, an inconclusive solver response or a timeout still stop the current check.

Look in `report.json` for the register order and file hashes. Each `<case>/logic/` folder holds the two netlists, comparison scripts, solver logs and controls. The offline reader reconstructs the register mapping and deliberate changes, checks the simulation and the saved solver results and verifies the hashes. Only a fresh run repeats the proof.

This is a fixed check before layout. It assumes binary values and equal incoming state. It cannot establish the intended arithmetic, startup behaviour, reset timing, metastability, or timing after routing. A mistake shared by the RTL and its gates can still pass. Keep the functional tests and the independent arithmetic checks.

### A wrong answer that passed both simulations

The [population counter](../../tasks/digital/popcount32/spec.md) has a second check built into its evaluator. One intentionally faulty design toggled the lowest output bit for the single input `0x13579bdf`. RTL and synthesized gates agreed, and both passed the 4,104 simulation vectors. The correct answer for this word is 20. The faulty design returned 21.

The evaluator now asks whether **any** input can give a wrong count on the mapped netlist. It takes one step from arbitrary stored bits, allows the input to change after the rising edge, and compares the output with [the specified count](../../tasks/digital/popcount32/eval/obligation.v). Yosys constructs the logic and ABC reduces it using binary decision diagrams. A pass requires a constant zero mismatch and a solver result that no counterexample exists. If it finds a mismatch, a second query obtains an example and Python recounts the bits. The evaluator withholds the score if the check cannot finish.

The correct starter and four supplied alternatives passed for all 2³² binary words. The check rejected the single-word error and a variant that depended on an earlier state bit. To repeat both controls from the source with the full image installed, run

```sh
TEST_EDA=1 python3 -B -m unittest -v tests.test_count_proof
```

In an ordinary failing task run, inspect `log.txt` and `witness.json` for the input, next input, starting register bits and result. A passing layout ZIP contains the comparison circuit, reduced result and solver log. The all-input check covers the initial cell mapping. The routed netlist has a separate simulation with the fixed vectors.

### Compare five one-cycle counters

The starter counts set bits with a chain of additions. The four [alternative structures](../../harness/structures.py) change how the additions are grouped. Use the same input word, clock and one-cycle interface for every trial. The quick comparison synthesizes each design, tests RTL and gates, checks all binary words symbolically and ranks designs by area times delay. With `--layout` the script also routes **all five**, including the discarded trial, at 20 ns on SKY130.

```sh
python3 -B scripts/check_counter.py --out runs/count
python3 -B scripts/check_counter.py --layout --out runs/count-routed
python3 -B scripts/check_counter.py --verify runs/count-routed
```

| Structure | Cell area (µm²) | Period estimate (ns) | ADP | Die area (µm²) | Setup / hold slack (ns) |
|---|---:|---:|---:|---:|---:|
| Starter | 1,614.05 | 5.9596 | 9.6191 | 8,175 | +4.479 / +3.760 |
| 1. Four-bit lookup | 1,146.10 | 2.4927 | 2.8569 | 5,853 | +9.353 / +3.986 |
| 2. Groups of four | 1,076.03 | 3.5297 | 3.7981 | 6,747 | +8.306 / +3.962 |
| 3. Full adders in input order | 998.46 | 2.7256 | 2.7214 | 5,416 | +9.291 / +3.925 |
| 4. Full adders, earliest inputs first | 1,007.22 | 2.5423 | 2.5607 | 4,918 | +11.087 / +4.032 |

Trial 2 uses less cell area than trial 1 but has a longer path. Its area–delay product (ADP) increased, so the search discarded it. Trial 4 reduced ADP by **73.38%** from the starter. Its routed footprint was **39.84% smaller**. Trial 1 had the shortest estimated period and trial 3 the smallest pre-layout cell area. Choose the measure that matters to your design.

The first three measurements use the mapped netlist before routing. ADP is cell area times estimated period divided by 1,000. The last two columns come from routed layouts with the same clock target. All passed the routed simulator and physical checks. These are isolated blocks with the example's timing constraints. The slack does not establish a safe maximum frequency on a board.

The verifier reads `report.json`, recalculates scores from Yosys and OpenSTA logs, checks the proof outputs and compares every ZIP with its raw run. It uses the [same tolerances](REPRODUCIBILITY.md#comparing-results) as the guided examples. To require exact matches across runs, repeat the same command with a fresh `--out` and add `--compare runs/count-routed` for the routed version. This also compares mapped netlists and GDS geometry after removing date fields. Offline checks do not run the solver again.

## Retry a layout

If a clocked SKY130 design misses setup, hold, slew, capacitance or fanout, **Retry with slow and fast corners** lets you try the same sources and clock with different optimization settings. It appears when those are the only open checks on a completed, current test. A logic failure, missing clock coverage or DRC error needs attention first.

The retry uses the same tested files and installed image. It creates a new run and keeps the previous layout, even if the retry fails. Check the change in both timing margins, slow signals and estimated power. Open **Versions you tested** to download the earlier layout. The [connected multiplier example](SEARCH.md#retry-at-the-same-clock) shows the original failure, a successful retry and the price in estimated power. Other designs can still fail.

## Write a testbench verdict

In Studio, set **Planned checks** to the number of comparisons you intend to run. Silicø saves that number with the design and testbench. A bench that accidentally finishes at `39/39` fails a plan of 40. Leave the field blank to use only the count declared by the bench. The bundled SPI and frame examples set plans of 25 and 671. The SPI test reads back four registers, checks the LED pins and interrupts a write after three data bits.

Use a fixed plan and count the comparisons that actually ran. For example, this fragment belongs inside a testbench for an eight-bit combinational incrementer. Connect `x` and `y` to the input and output by name. Adjust the stimulus, reference calculation and time limit for your circuit.

```verilog
localparam integer PLANNED = 40;
integer i, checks, errors;
reg [7:0] x;
wire [7:0] y;
initial begin
    checks = 0;
    errors = 0;
    for (i = 0; i < PLANNED; i = i + 1) begin
        x = i;
        #1;
        if (y !== x + 8'd1) begin
            errors = errors + 1;
            $display("Mismatch at input %0d, got %h", x, y);
        end
        checks = checks + 1;
    end
    if (errors == 0 && checks == PLANNED)
        $display("SILICO_RESULT PASS %0d/%0d", checks, PLANNED);
    else
        $display("SILICO_RESULT FAIL");
    $finish;
end
initial begin
    #1000;
    $display("Timeout");
    $display("SILICO_RESULT FAIL");
    $finish;
end
```

For success, print exactly one line such as `SILICO_RESULT PASS 40/40`. Use matching positive decimal integers of at most 15 digits, with no leading zeros. Keep progress messages off stdout and stderr. On failure, print any diagnostics first. End with exactly one `SILICO_RESULT FAIL` and call `$finish`. This lets Silicø distinguish a detected fault from a simulation that crashed or timed out. A nonzero simulator exit, `$stop`, duplicate record, malformed count or other output blocks a pass. The runner recognises Icarus finish and waveform notices. If the bench reports a failure and then hangs, the result records the failure and the timeout. A run that times out can never certify a pass or count as a detected inversion. An old `PASS` line alone leaves the test unchecked. Earlier runs remain available as history.

The RTL, mapped gates, five generic startup cases and routed gates must each report the same count. Inspect `simulation`, `gates`, `gates.startup_results`, `gates.mixed` and `layout.gate_result` in `result.json`. A successful record contains exactly four fields, `lines` with the original line, `protocol` set to `SILICO_RESULT/1`, `verdict` set to `pass` and the integer `checks`. Only the mapped `gates` record adds `startup`, `startup_results`, `mixed`, `output_test` and `width_check`. Extra fields, including a timeout or exit code beside a pass, invalidate the record. The job stores `expected_checks` when you set it. Changes to the saved test, selected layout or measured outputs invalidate the current result. The hashes detect file changes. They cannot establish who ran a test or whether it checked the right behaviour.

Studio also records a checksum of the run settings in `info.json`. This covers the draft, tool image, recipe and requested checks. Only the two live progress counters are excluded. If the file is missing or inconsistent, Studio marks that entry **incomplete** and keeps the other versions accessible. Test the files again before starting a layout. Selecting an older version does not turn its pass into a result for a newer run.

### Does the bench notice a wrong output?

Silicø first runs the bench against a copy of the generic circuit with all its outputs intact. It then inverts one output bit per run, after the circuit’s internal feedback. A useful bench should notice each change. A multiplier bench can check all 32 bits at reset and then compare only the low 16 bits during normal operation. Such a bench can report 256/256 and still detect every inversion applied from startup.

To catch this case, Silicø counts input changes in the intact run, including clock changes. With four or more changes, it repeats each inversion after one quarter of that count. For every identified reset, `last_active` records the last input event observed outside reset in the reference run. The delay uses one quarter of that event number, rounded down, with a minimum of one event. This lets a bench finish one counter before it checks the next or hold reset for many clocks at the end. During the second round the affected outputs stay unchanged while their reset is asserted. Short runs with fewer than four changes have only the startup round.

Inspect `gates.output_test.resets` for the asserted levels and each trial’s `reset` for the affected bit. Silicø traces dedicated reset pins through buffers and inverters. When a synchronizer or a gate combines resets, a name such as `internal_reset_54` identifies an observation point in a copy of the synthesized circuit. The layout uses the original circuit. For constant bits it can use the reset of the other bits on that port. It also recognizes names such as `rst_n`, `PRESETn`, `HRESETn` and `rst_async_n`, using the cell polarity when visible.

Synthesis can combine a synchronous reset with data or a valid pulse. A pulse from an input or a free-running counter may end before the bench reads the output. In mixed logic the probe uses the identified reset inputs, so it can still invert a result after the pulse. If a bit has more than one such input, `also_reset` lists the others. All must be released for inversion. The delay uses the earliest of their last active events. Check the recorded assumptions carefully for gated resets, stretched resets and feedback loops.

For a pipeline register without its own reset, the probe can use the mask of an earlier stage when every data path leads to the same recognized reset and clock edge. This includes arithmetic between stages and a register with an enable. An enabled register may retain an earlier value. A mask only determines when to inject a fault. It cannot show that the register itself resets. Inputs from different domains, feedback and external data can leave the mask unknown. Check the recorded assumptions. Studio and the exported summary name the sampled bits without an identified reset. A reset check or a comparison just after release can still hide a weak test. If the second round misses a bit, compare the full output again later in normal operation.

A full-width comparison while idle can catch both inversions even when every working comparison is too narrow. Silicø also checks Verilator diagnostics against the direct output connections in Icarus. A task or function that implicitly truncates such a wire blocks layout. Look for `gates.width_check` in the run record. `checked` means the diagnostic ran. `truncated` blocks layout. A timeout or unavailable diagnostic leaves a warning in Studio and the exported summary. This diagnostic can miss aliases, expressions, explicit slices and benches Verilator cannot elaborate. Check every bit against a separate reference during normal operation.

Read `gates.output_test` in `result.json` for the width of each port, the reference result, `events` and the tested signals. Look for `outcome` and, on longer runs, `delayed`. The frame example checks all 19 bits twice. For wider designs the limit is 64 bits. Silicø samples each output port first and fills the largest gaps. With more than 64 ports, it samples one bit on each of 64 distinct ports spread across the list. Each trial has up to 15 seconds, with a 90-second limit per round. A pass on an inverted bit, an unrecognized result, a crash or a timeout blocks layout. Only a clear failure marker and a normal simulator exit count as detection. If your bench waits for a handshake, add a separate deadline in simulation time. Report `SILICO_RESULT FAIL` and call `$finish` when it expires.

After routing, the verifier compares the reported output widths and each sampled bit with the ports of the routed netlist. The tool can reorder ports. For unsampled ports, only their widths are checked. Internal reset taps belong to the simulation wrapper and may be absent from the physical design. The verifier checks that the sign of the estimated slack agrees with the period search at the requested clock, allowing for rounding. Without latches, the slack magnitude cannot exceed the gap between the two periods. For electrical limits, the reported slew, capacitance and fanout counts must match the worst corner. One pin can fail in several corners. A slow estimate can still become a passing layout after routing.

The final SDC file records the constraints to the precision of the writer. For a clocked circuit the verifier checks its port and period. For a combinational circuit it checks the virtual clock. Both use a fifth of the period for each input or output delay. The verifier checks every port bit, including the driving cells and output loads for the kit. It accepts the commands emitted by the pinned tool image. If you change those defaults, run and verify that experiment separately.

The final report covers nine combinations of wire and cell conditions on SKY130, or three on IHP. A passing result requires all applicable views. The reader compares the worst and total negative slack per view with the violation counts. It also checks individual LVS, antenna and power-grid results, even if a summary says zero. The routed netlists, layout and delay files must identify the same design. These file checks do not repeat routing, timing analysis, DRC or LVS.

Check each meaningful output with a known reference, including control and error signals. If an output is intentionally unused, expose only the required ports in a wrapper and test that wrapper. Detecting these inversions establishes sensitivity to the sampled faults. A test that reads all bits only once late in the run can still miss a fault earlier. Test each operation against an independent reference. The probes cannot establish full functional coverage or rule out a wrong reference.

### Repeat timing with the original output load

The SKY130 flow uses **33.442 fF** per output. The SDC writer prints only four decimal places in pF, so the file says `0.0334`. That rounding can change a cell delay in a fresh timing report. The exported `result.json` retains `layout.output_load_ff` and the README repeats the value.

For a separate OpenSTA run with the matching library and extracted wires, check that the capacitance unit is pF. After `read_sdc`, restore the load in that session before reporting slack or writing SDF. Leave the ZIP untouched.

```tcl
# SKY130 only, in pF
set_load -pin_load 0.033442 [all_outputs]
```

IHP uses **6 fF** per output. The exported value of `0.0060` pF already preserves that load. Use one matching set of cell library, extracted wires and constraints per timing view. The [timing replay command](REPRODUCIBILITY.md#recalculate-verilog-timing) repeats this for every view and compares all delay files.

On a clocked circuit, look at the direct register search as well as overall slack. LibreLane selects one worst path per endpoint before checking which paths connect registers. An input port can win that selection. The direct search can therefore show a tighter register margin or find paths the first selection missed. A missing measurement gives no timing guarantee.

## What to check on your own circuit

- Connect the design by port name, for example `.clk(clk)`. Routing can reorder the ports. Set top-level parameter values in the design or a wrapper so synthesis and the bench see the same circuit.
- Studio supplies the design and testbench. Keep vectors in the bench and check file operations explicitly. It does not import data files. Declare every wire and connect all inputs. An undeclared wire, a floating input or an invalid file descriptor can leave expected values unknown. The runner stops on matching Icarus diagnostics. It stops on missing or conflicting drivers reported by Yosys and on Verilator warnings about multiple combinational drivers, even if the bench ignores that bit. These diagnostics cannot establish that every bit is correct. Keep lint enabled and check every output.
- A passing bench only covers what it tests. Introduce a known fault at both ends of your input range and confirm that the bench catches each one. Instantiate the circuit in the active testbench. Use `!==` against a known reference to catch unknown bits and report `SILICO_RESULT FAIL` on a mismatch.
- The OpenSTA 3.1.0 parser used by the layout tools in the tested image can reject a `signed` declaration that the standalone 3.2.0 timing check accepts. If that happens, use unsigned ports of the same width. Convert operands explicitly with `$signed` inside the circuit where the operation requires signed arithmetic. Recheck negative operands, zero and both endpoints before trying layout again.
- Match each port width exactly. A four-bit wire connected to an eight-bit output can hide four wrong bits. Icarus port-width warnings at the testbench connection block the run. Leave out Verilog `` `line `` directives so that diagnostics can be matched to the files.
- A correct count alone cannot show whether a comparison ran. Keep the verdict in the bench and compare against an independent reference. The die and shuttle wrapper tests compare pin behaviour with the same circuit. They also compare its outputs against the synthesized logic without simulator start values for 4,000 clocks. A two-state register can start at zero in simulation and be unknown in the hardware. Initialize it using reset. Results report `function_checked: false` because the circuit and its synthesized copy can share a design error. Use a separate functional bench. Explicit synthesis directives such as `full_case` and `parallel_case` block the wrapper checks. Test unhandled and overlapping inputs explicitly when using SystemVerilog `unique` or `priority`. A short run can miss differences between how tools handle those cases.
- Silicø converts the requested frequency to a period and rounds down to the nearest 0.0001 ns. For example, 600 MHz uses 1.6666 ns. This keeps the check at least as demanding as the request. Retest a saved run if an earlier version rounded its period up.
- Before layout, OpenSTA checks the estimated period. Studio and the exported summary round the corresponding frequency down to six significant digits. After routing, use the actual setup and hold margins. A path between opposite clock edges can have only half a cycle. Subtracting its slack from a full period can give a misleading speed. When the timing check is incomplete, Silicø withholds the estimate in Studio, the download and the preview of an optional model request. The requested clock still appears as a target. A suggested faster clock is a new experiment. Test it and build a new layout.
- Gate simulation here excludes wire delays. Static timing uses extracted interconnect after routing. The recipe assumes one single-bit clock and input and output delays of one fifth of the period. For this check Silicø flattens submodules, including ones marked `keep_hierarchy`, and traces register clock pins after synthesis. A second source, a divider behind a bypass switch or logic in the clock path blocks layout even when the reported slack is positive. Use one direct or inverted clock with register enables. Multi-clock designs need separate constraints and analysis.
- Use `if (actual !== expected)` with a known expected value. In Verilog, `!=` can produce X and skip the failure branch. Apply reset and explicitly check for unknown outputs.
- The task requires a pass on the unmodified cell models. Five more simulations use the same testbench on the generic gates before mapping. Yosys removes register initial values, including those in declarations and `initial` blocks. It sets startup bits and undefined design values to all zeros, all ones and three mixed patterns with seeds 17, 73 and 211. The testbench itself stays unchanged. A failure blocks layout. These tests do not cover every mixed state. The routed simulation uses the unmodified cell models again. Earlier reports marked `start: known` need a new test.
- These are block-level checks and estimates. Full die integration, pads, electrostatic protection, power integrity limits, foundry approval and silicon measurements are outside this result. A layout map shows cell placement. The GDS contains the mask geometry.
- Built-in tasks have a different [verified export](BENCHMARKS.md). Always check the requested limits and the raw measurements. For the OTA, the general build can accept a low mismatch pass rate unless a minimum is specified.

Run `python3 -m unittest -v tests.test_structured_verdicts tests.test_release_layout tests.test_verilog_integrity tests.test_exports` to exercise the local safeguards. Some simulation tests require Icarus Verilog. To include the driver, clock and startup tests on both process kits, install the reference EDA image and prefix the command with `TEST_EDA=1`.
