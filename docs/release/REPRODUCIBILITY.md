# Reproduce the measurements

Start from an unpacked source archive in a new directory. Use Python 3.11 or newer. The commands below run from the project root and use the standard library. The [installation guide](../START.md) explains how to set up Docker and install the full chip tools image. The small analog image cannot run the complete benchmark. No model login, Git repository, Postgres or prior Studio project is needed for these two experiments.

## First check

```sh
python3 scripts/benchmark.py --task mul16 --out runs/my-first-test
python3 scripts/benchmark.py --verify runs/my-first-test
```

The first command measures the starting circuit and four alternatives. It should keep the 6-bit split, discard the 8-bit split, then keep the 10-bit and 7-bit splits. The second command rechecks the saved inputs, log hashes, raw metrics, objective, limits and keep decisions offline. It cannot certify who created a report. A fresh simulation is the independent check.

## Both guided experiments with layout

```sh
python3 scripts/benchmark.py --layout --repeat 3 --out runs/my-reproduction
python3 scripts/benchmark.py --verify runs/my-reproduction
```

Each repetition starts both experiments from the supplied source and runs each design in a fresh container with networking disabled. Each simulation is limited to four CPUs and 8 GiB. Three repetitions used about 1 GiB of result storage on the reference machine, in addition to the tools and temporary files. Use a new output directory for each command that runs tools. An existing output directory is refused. A lost Docker connection, a rejected design, drift beyond tolerance or a damaged archive gives a nonzero exit. A half-written report is not a pass.

- Read `report.md` first. The expected winners and trade-offs are in [Benchmarks](BENCHMARKS.md).
- `report.json` includes the image ID, registry digests, tool versions, host, per-trial settings, hashes, durations and all reported metrics. Each row's `run_id` identifies its evidence.
- Under `run-1/mul16/trial-0/` look at `task/`, `result.json` and `runs/mul16/<run_id>/`. The latter contains the tool log and raw `metrics.json`. Trial 0 is the original. Trial 4 is the selected design in this reference.
- Each physical run also has a `layout/verified.zip`. Its manifest covers the files, including GDSII and instructions to rerun Docker independently of Studio. A verified block still requires integration and foundry checks.
- Review your local files before sharing. Publish a source checksum, the command and its toolchain and report together. Raw logs can contain local paths. Never attach a private project to an issue.

## Compare all five OTA layouts

```sh
python3 -B scripts/benchmark.py --task ota --all-ota-layouts --require-reference --out runs/ota-layouts
python3 -B scripts/benchmark.py --verify runs/ota-layouts
```

The five schematic evaluations select a design before any layout runs. The command then extracts the original and the three alternatives in `run-1/ota/layout-0/` through `layout-3/`. The winner is in `run-1/ota/layout/`. The summary gives the area and electrical trade-offs. Every layout has its own checked ZIP. The offline verifier compares the original test decks and log measurements with the report, reads the geometry in GDSII, checks extracted devices and capacitances and recalculates the ADC codes from voltages. These checks detect inconsistent records. They cannot prove who produced a consistent set of files.

## Check the entire preview

The full check also needs Git and Gitleaks 8.24 or newer. It runs from an unpacked ZIP without Git history, uv, model clients or sign-in. Have Docker running and the exact ARM64 image below already installed. An installed tag is sufficient if it resolves to the same image and digest. Use a new directory and allow several GiB for local evidence.

```sh
export CHIP_IMAGE=hpretl/iic-osic-tools@sha256:bc8a36ad88a3c9a8edf24cb4fa97141aaa570e1243be50b28eb90f980498e380
python3 -B scripts/release-check.py --out runs/preview --repeat 3 --search
python3 -B scripts/release-check.py --verify runs/preview
```

The first command prints a log name at each step and updates `runs/preview/report.md` and `report.json`. To rehearse once, omit `--repeat 3 --search`. The output directory must be new even after an interrupted run.

**Planning a full run.** An [extended rehearsal](BENCHMARKS.md#what-was-repeated) of the commands above took 2 hours 28 minutes and retained about 5.4 GiB of evidence. Its 208 profiled jobs used 3.84 CPU-hours. Peak memory in any one container reached 1.94 GiB. Docker had 14 CPUs and 31.4 GiB available. Each trial had a 4-CPU, 8 GiB limit. Leave room for intermediate files, other processes and the tool image (11.49 GB locally). These observations exclude downloads and do not establish a minimum configuration.

| Output | Acceptance rule |
| --- | --- |
| `guided/` | The [two guided experiments](BENCHMARKS.md) and their selected layouts match the pinned reference on every repetition. With `--search`, all five OTA layouts are checked each time |
| `rtl-N/` | The [faulty frame buffer](RTL.md) fails 60 checks. RTL, mapped gates, five startup cases and routed gates each report 671/671 for the correction. The bench must detect all 19 output inversions from startup and again with inversions disabled during active reset. The layout must pass physical checks |
| `guard-N/` | An allowed design change is kept. An attempt to change the testbench is blocked |
| `recorded-N/` | Four frozen proposals produce the recorded decisions. The winner passes all unsigned pairs on RTL. The original and selected layouts both pass at 20 ns |
| `controls/` with `--search` | All [paired source checks](SEARCH.md) reproduce. The registered comparison design is **rejected** for missing setup |
| `registered/` with `--search` | The original and all four follow-up designs have 33 registered outputs. The two known failures, chosen layout, 20 ns target and exhaustive check must reproduce |
| `search-0/` through `search-2/` and `sizing/` with `--search` | The four-trial multiplier and [amplifier](OTA_SEARCH.md) comparisons run once per prescribed seed. Failed constraints remain visible |
| `interfaces/` with `--search` | A separate OpenSTA replay reproduces the routed paths, then measures [minimum delays by input group](SEARCH.md#how-early-can-inputs-arrive) and output arrival windows. Check the same-corner margins with the stated skew assumption |
| `profiles/` | Per-container CPU time and peak memory for the evaluations, arithmetic sweeps, Verilog builds and interface checks |

A matching failure is required for each negative control. A crash, missing tool or incomplete run fails the check. The optional comparisons run once per invocation. Repeating the four main workflows does not add more seeds or turn that comparison into a statistical study.

For each layout, the checker reads the resolved constraints and both OpenROAD reports at each of nine corners. It compares arrival, required time and worst slack to within 0.000003 ns, one unit for each independently rounded time in the six-decimal reports. This tolerance only checks consistency. A negative setup or hold slack still fails the original design check. Independent replay reads the 33.442 fF load from the reviewed configuration because the exported SDC rounds it to 0.0334 pF. Timing models omit physical-only filler and tap cells. The checker rejects other black-box warnings.

The release command measures resource use inside each job. CPU time counts child processes. Peak resident memory describes the largest process. A cgroup v2 peak includes other workers and cache if the engine supplies that counter. Neither measures the memory of the entire host. Wall time includes container startup and inspection. Standalone commands run without the measurement wrapper.

Use the same unpacked sources for `--verify`. Every completed step records file hashes before the next step starts. Verification compares them again, checks each shipped file against the source manifest when present, and checks both task definitions against pinned digests. It recomputes scores and choices, checks the specific reason for the refused edit, and reads back the exported files and printed results without starting Docker. The top-level `SHA256SUMS` covers both reports. `report.json` contains the evidence hashes. Changing a report and replacing its matching checksums can defeat a simple integrity check. Keep an independent copy of the archive and trusted checksums. The evidence folder contains machine-specific paths, logs and tool output. Review it before sharing.

### Check an installed wheel or source distribution

A script run from a source folder normally imports that folder’s `harness` package. To exercise the installed package, activate its environment and use the isolated launcher. Use a fresh workspace for each installation.

```sh
cd "$(chip workspace)"
python -I -B scripts/check_installed.py --out runs/installed --repeat 3 --search
python -I -B scripts/check_installed.py --verify runs/installed
```

The launcher checks the installed files against the embedded ZIP, requires that workspace’s manifest and loads the package before the scripts can add local folders to Python’s search path. It repeats these checks in each stage. The first line of each stage log records the manifest digest, number of package files and program. Look for `engine.mode` in `report.json`. A run from the source ZIP records `workspace`. A run through the isolated launcher records `installed`. Each report must match its own launch method and log headers. The comparison allows the two methods to differ when the source manifests match. Use either verified copy of the same release.

### Compare two completed runs offline

Use two new output directories with the same source archive, tool image, repeat count and search settings. For example, after running the release check in two installations, point the original source at both results.

```sh
python3 -B scripts/release-check.py --verify runs/first --compare runs/second
```

The command verifies each run first. It then compares measurements, decisions, timing paths, layout files and exports exactly. It reports the first differences with their locations. It refuses to compare two copies with the same run IDs. Run names, elapsed times, resource usage and host details can differ. The comparison ignores validated date fields in GDS, SPEF, SDF and Icarus VCD headers. It compares the rest of the waveform and the routed netlists byte for byte. The tool image ID and versions must match. Extra registry aliases for that same image can differ. If two Docker installations report different image IDs, comparison stops even when the registry digest matches. Use the same distribution for both runs. A Git checkout can lack the source manifest included in an archive.

In a frame run, `test.log` keeps the original simulator output and `log.txt` records both layout attempts. The reader checks the simulator commands, each unmodified pass and both rounds of 19 expected failures against the original transcript. The evidence index also covers the port waveform, cell libraries, timing and physical reports and final GDS files. Each installation still needs a trusted source and tool image. Matching results on the same host do not demonstrate portability to another machine.

## Optional follow-up experiments

The [frame trace comparison](RTL.md#check-the-pins-with-two-simulators) runs a separate port driver in Icarus and Verilator. `python3 scripts/check_frame.py --out runs/frame-traces` saves both traces, stimulus, versions and source hashes. `python3 scripts/check_frame.py --verify runs/frame-traces` checks the same evidence without Docker. This is separate from the repeated 671-check release exercise.

The [mapped logic check](RTL.md#check-the-mapped-logic) synthesizes six fixed circuits and checks every output and next-state bit. Each case must also expose two deliberate errors. The [OTA cross-check](OTA_SEARCH.md#check-two-simulators) repeats a single nominal operating point and frequency sweep with a second simulator. Both commands have a separate offline verification mode.

The [counter comparison](RTL.md#compare-five-one-cycle-counters) checks five one-cycle implementations against the specified count for every 32-bit input. Add `--layout` for five physical builds at the same clock target.

The [connected multiplier](SEARCH.md#route-two-multipliers-together) runs separately from the release command. It adds four physical builds. First reproduce two known timing failures. Then change only the optimization corners and verify both repairs against the earlier results. The [optional switching experiment](SEARCH.md#how-much-does-input-activity-matter) reuses the successful pair. It checks all 16 traces, including steady and alternating inputs. It does not require another layout.

The [paired sizing study](TUNING_PROTOCOL.md) reports [results for ten seeds](OTA_SEARCH.md#compare-sizing-on-three-other-circuits) and compares `chip tune` with random sampling on three other circuits. For a short check run one task and seed. Omit `--task ota5t --seeds 0` for all 1,443 simulations. Use a new directory each time.

```sh
python3 -B scripts/tuning_study.py --task ota5t --seeds 0 --out runs/sizing-one
python3 -B scripts/tuning_study.py --verify runs/sizing-one
```

Read `comparison.json` for the scores and paired outcomes. `traces/` records decisions, parameters and hashes. Each run ID points to a folder under `raw/<task>/` with the decks, ngspice readings and summary. The offline check regenerates each candidate in order, recalculates the reported geometry and seven-corner measurements and checks the decisions. To check a second repetition of the same experiment, add `--compare path/to/second-run` to the verification command. The source hashes, tool image, proposals, measurements and choices must match.

## Verify one layout export

After a successful layout, use **Download verified ZIP** or **Save everything** in Studio. For a supported export from the current flow, Studio shows a command with the expected SHA-256. Keep a copy of that command separately from the ZIP. A browser without SHA-256 support might omit it. You can still check the contents with the first command below.

Use the matching Silicø version and the original ZIP. The command reads files without extracting them, executing the saved code, contacting a model or starting Docker. It accepts completed layout exports from this preview for `mul16`, `crc32`, `popcount32`, `ota` and the Verilog workspace. Other ZIPs, partial runs and historical formats need their own checks. Use `scripts/package-source.py --verify` for a Silicø source archive.

```sh
python3 -m harness verify-export design.zip
python3 -m harness verify-export design.zip --sha256 "$EXPECTED_SHA256" --json
python3 -m harness verify-export design.zip --compare second.zip
```

Set `EXPECTED_SHA256` to the original archive checksum obtained through a trusted channel. Keep the checksum separately. Without it, a coordinated change to the files and their index could go undetected. A match establishes identity with those bytes, not who produced them.

Verilog downloads use a fixed ZIP entry date of 1 January 1980. This keeps repeated downloads of one run on the same installation stable. The files inside retain their original bytes. Compare independent runs with `--compare`, since embedded dates and compression can differ.

- The reader checks the file list and hashes, the recorded image ID and the installed evaluator or Verilog recipe. It reapplies project and built-in limits. It compares timing and violation counts against the routing report and checks the routed testbench log for digital tasks. The OTA check recalculates the worst corners, power, FOM and mismatch count. A minimum mismatch pass rate of zero is explicitly advisory. The Verilog check requires five startup results and the bench’s responses to individual output inversions. These checks do not reinterpret waveforms or establish testbench coverage.
- For Verilog, missing startup probes, synthesis, clock coverage or clocked corner measurements leave the report incomplete. A slow pre-layout estimate can be superseded by a clean routed result. The checker reports that distinction. See [the frame-buffer results](RTL.md#read-the-result) for the limit of register-specific timing summaries.
- A Verilog export must carry the clock and port constraints for this recipe, including each bit’s delay, drive or load. The reader checks the GDS top cell, placement origins within the die and number of placements per cell type, the signal connections of both netlists, the supply pins, the LEF outline, pin rectangles and directions, and the clock, [original output load](RTL.md#repeat-timing-with-the-original-output-load) and check count in the README. It requires the complete set of timing and electrical reports for the selected kit, including all nine SKY130 views or all three IHP views. Rebuilding the checksum list alone cannot repair a missing corner or a change from 20 ns to 40 ns.
- The verifier follows the resistance paths in each SPEF file, checks the loads and both ends of each coupling, and matches the terminals to the routed netlist. It compares the SDF interconnect arcs to those wires, checks the library voltage and temperature, and matches the timed cell names, types and arc endpoints. The LEF rectangles must fit the outline. Their exact positions and layers are not compared with GDS. The recipe saves `spef_sum_pf` and `sdf_sum_ns` per view to catch swapped files. The first adds the loads of individual nets and can count couplings twice. The second keeps separate sums of wire delays, cell delays and timing constraints, each over unrelated arcs. Neither is a performance metric. A self-consistent set of altered files can still pass. This check does not extract the GDS, rerun timing or prove every delay value.
- These consistency checks use the recorded output. They cannot establish that the layout implements the circuit, recompute parasitics from the polygons or prove what an untrusted simulator did. Keep the original ZIP digest separately and compare a fresh run from trusted inputs. Use independent timing analysis and physical verification before making a manufacturing decision.
- Find the Silicø version and image ID in `README.txt`. A public tool image also includes its registry digest and platform when available. Run only a trusted recipe. The checker uses the measured local image ID for exact comparisons and never pulls an image.
- `--compare` requires identical source inputs, settings, evaluator and recorded image ID. It compares all reported measurements exactly, with no numerical tolerance. For Verilog the per-file hash lists and the selected layout record are checked separately within each ZIP. Routed Verilog netlists must agree after ignoring comments and whitespace. Text output including SDF and SPEF may carry dates.
- The two GDS hashes distinguish byte identity from identity after replacing the two dates in each BGNLIB and BGNSTR record with zeros. Every other byte counts, including the record order. This conservative comparison can reject equivalent geometry written in another order. It does not replace DRC, LVS or a physical review.

Only run a design and recipe you trust. To repeat the measurement, follow `README.txt` from the export in a new directory with the original Docker image already installed. Leave the ZIP unchanged. Point Silicø to the output directory from those commands.

```sh
python3 -m harness verify-export design.zip --rerun /path/to/out
python3 -m harness verify-export verilog.zip --rerun /path/to/out-layout
```

`--rerun` reads the new measurements, GDS and any routed Verilog netlist. It cross-checks the routed report for digital designs and the saved test and layout records for custom Verilog. For built-in tasks it also reads the gate log and counter proof where applicable, or the extracted amplifier circuit and LVS log. Keep the whole output directory. A raw output folder alone cannot identify the inputs or tool image. Both comparison options return a nonzero exit status for changed measurements, a routed netlist change beyond comments and spacing, or any GDS difference beyond dates. The full release check also compares repeated exports within the same run and reports the GDS hashes in `report.json`.

## Recalculate Verilog timing

Use this extra check for a **completed, clean Verilog layout** from the same
release. It runs standalone OpenSTA against the routed cell netlist and the
extracted wires in the ZIP. It regenerates the clock and port constraints
from the job, including the [original output load](RTL.md#repeat-timing-with-the-original-output-load).
The layout engine and the replay share OpenSTA technology and process libraries.

Use a ZIP and an installed local tool image you trust. Keep the ZIP checksum
from the original export separately. Set `ZIP_SHA` to those 64 hex digits.
Set `IMAGE_ID` to your independently approved local image ID, including
`sha256:`. The recorded and local IDs must agree. Neither command pulls an image.

```sh
python3 -IBS scripts/check_rtl_timing.py design.zip --sha256 "$ZIP_SHA" \
  --expect-image "$IMAGE_ID" --out timing-run
python3 -IBS scripts/check_rtl_timing.py design.zip --sha256 "$ZIP_SHA" \
  --verify timing-run
```

The first command requires local Docker and a new output directory. It checks
the ZIP before starting a container with no network or host mounts. It passes
the netlist, extracted wires and newly written constraints and commands. The
second command rechecks the recording against the same ZIP without Docker.

- Look for **9 matching delay files** on SKY130 or **3** on IHP. Each view must
  have nonnegative setup and hold slack within 0.000002 ns of the reported
  margins. The replay reads full precision from OpenSTA. At slow clocks,
  rounding the usual text report alone can exceed this tolerance.
  The delay files must match byte for byte after omitting the writer
  date and version. Differences in a pin, conditional arc, wire or timing
  check fail the comparison.
- For a real clock, `timing-run/timing.json` also shows two register searches
  for setup and hold in each view. `endpoint_register_ns` repeats the layout
  tool's selection. It keeps the worst path to each endpoint and then
  excludes paths that start or end at a port. A slower input path can hide
  a register path. The direct search in `register_paths_ns` starts with
  register paths and can find a smaller margin. A `null` means that search
  found no path. A virtual clock supplies an input-to-output budget only.
- `register_groups` lists the pin and margin for each direct path group.
  When a register controls an asynchronous reset, recovery and removal can
  form a separate group. The direct search takes the minimum across groups
  for each check. The original ZIP has no separate direct measurement.
  Offline verification checks these rows against the timing pins, their
  arithmetic and the overall and endpoint margins. For a flip-flop pin with
  both checks, look for its path group in both reports. The worst pin can
  differ. This extra check skips gated clocks and views with latches.
  A hand-gated clock can leave the endpoint and direct searches with
  different sets of paths. Treat a disagreement as a reason to inspect
  the reports. Use `--out` to measure again if someone could have rewritten
  both the log and its summary.
- Compare `endpoint_register_delta_ns` with zero. Only this extra statistic
  allows a difference up to 0.000020 ns (0.020 ps). We measured up to
  0.000012 ns in the minimum-RC views of the SKY130 frame buffer with
  matching delay files. The overall setup and hold tolerance stays at
  0.000002 ns. A negative margin or a missing recorded path fails the check.
- `timing-run/opensta.log` includes the path reports and regenerated SDF files.
  Unconnected pins, such as the unused output of a clock load, can appear as
  unannotated drivers. A partly annotated wire, an unannotated driver with a
  load or a reported electrical violation stops the check.

This tests the delay calculation with the supplied wiring. It does not
extract parasitics from GDS, establish that the wiring matches the polygons,
or prove the authenticity of a saved log. Keep the inputs and recordings
private if they contain your design.

## Verify a die or shuttle package

**Rebuild earlier GF180MCU dies.** The previous clock started at `clk_pad/Y`, after the input receiver. This can hide hold violations at the pins. The die checker now requires `clock_reference` to be `clk_PAD`, checks that the propagated clock starts at `[get_ports {clk_PAD}]` and checks the receiver delay in reported register paths. Changing a label on an old package cannot repair the physical timing.

At the default 40 ns period the template assumes 0 ns minimum and 8 ns maximum input delay, 8 ns output delay for both checks, 0.25 ns clock uncertainty and 0.0729 pF pin load. The positive 8 ns minimum output delay allows data to change 8 ns **before** the reference edge. The propagated timing reports for the examples show zero input slew at the external clock pin. Check the real clock edge, board delays, receiving device and loads before using the margins. The pin replay tests logic without delays. A passing replay and positive setup and hold slack still leave electrical warnings and the shuttle precheck to review.

After a full build, open **Fabrication → Verify this package offline** in Studio. Keep the SHA-256 separately from the ZIP. A colleague can check a copy using Python alone, without installing Silicø, Docker or a process kit. From the source folder, replace both values below with the path and the 64-character hash shown in Studio.

```sh
python3 -I -B -S scripts/check_handoff.py path/to/handoff.zip --sha256 EXPECTED_HASH
```

Add `--json` for a machine-readable verdict. Exit code 0 means the records agree. Exit code 1 means a check failed. Without `--sha256`, the checker can still find an inconsistent package but cannot tell whether this is the copy the sender intended.

Studio runs this same reader on the completed ZIP before offering it. If the check refuses the ZIP or times out, Studio retains the reported measurements and shows the reason. It withholds the layout, image and package. Review the reason before running the build again. Missing or changed evidence withdraws the saved approval. Older packages may need a fresh build. The reader checks the ZIP in memory and never runs code from it.

- It compares every file with the index and recomputes the source digest. The 4,000-clock wrapper and routed pin tests must report identical results, with the routed result in the build log after layout. The reader maps the activity bitmap back to the ports in the testbench and compares the names of the bits that stayed constant. The shuttle transcripts also contain 200 vectors. The reader compares them, checks that changes seen at selected pins after the first eight clocks appear in the activity bitmap and reads the precheck XML and log.
- It compares the build log, effective LibreLane settings and final clock constraint with the recorded design, library and period. For a shuttle it checks the LEF outline against the tile dimensions.
- It matches each extracted SPEF net to the cell types, pins and ports of the unpowered netlist. It checks that each routed net has one driver, that the directions of the same cell pins agree, that resistances connect the terminals and that capacitances add up. The minimum, nominal and maximum models, when present, must cover the same nets with increasing total capacitance. A single terminal on a GF180 pad can have no routed wire. The reader reports those exceptions.
- It parses the powered and unpowered netlists. Signal ports, wires, assignments, instance names, types and signal connections must agree. It compares instance and pin totals with the raw metrics and counts references to each netlist cell type in the top-level GDS. Extra layout structures can represent vias, fill and the seal ring. Every reference in the GDS must name an existing structure.
- It checks the top-level Netgen pin list, device counts and the two reported net totals. It groups parallel cells by their pin connections. For example, three antenna diodes protecting two distinct nets reduce to two devices. It accounts for four physical-only cell types omitted by the GF180 extraction deck. It also reads the design-rule and antenna reports.
- It compares setup path pins, nets, cell types and clock edges with the netlist and period. A GF180MCU **whole die** also includes `timing-hold-<corner>.rpt` for every corner. The reader checks the reported hold paths, the clock receiver on each internal launch or capture and the worst hold slack against the raw metrics. For a **shuttle tile** the timing summary supplies hold slack. A report without any timed path cannot confirm a period.
- It recalculates slack from the printed arrival and required times. It also checks the time at the external clock port and adds the wire and receiver delays at the GF180 clock pad. Other cell delays are not individually summed. For each three-term check, the rounding allowance in ns is `0.0000015 + 2⁻²³ × (|a| + |b| + |c|)`, with a floor of 0.00001 for slack and 0.0000031 for the pad. OpenSTA converts single-precision times and prints six decimals. At long periods a displayed zero can therefore hide a small discrepancy, up to about 2.4 ps for two times near 10,000 ns. Negative slack still fails, and the reader separately compares the worst slack with the raw metrics.

The checker recounts the nets used in the top-level Netgen comparison. It reads the cell pin lists and the powered netlist, resolves aliases and counts each connected net once. An unused cell pin has its own node. Each pin in the Netgen interface must have a text label in its own GDS cell. A label check cannot verify a physical connection. A top-level input without a cell connection adds none. Both Netgen totals must match the recount.

In large GF180 dies, Netgen can cut off the arrow after a five-digit count of parallel fill capacitors or the last characters of a reduced antenna diode count. The reader reconstructs the row from the netlist and GDS and compares both 42-character columns. It also checks for signal pins and verifies the reduced device total. Netgen can also shorten a long module name to 31 characters in a table. Its final comparison must name the full module.

For every reported fanout violation the reader counts terminals on the net, including ports, and checks driver direction against the extracted wiring. The driver, limit and count must agree across timing corners. A cell can have a stricter limit than the design. A single driver over the design limit must appear in the report. OpenSTA sometimes leaves fanout slack blank. The reader accepts this only for exactly one extra load. It cannot independently derive the library limits, load or transition times from this package.

**A package can pass with electrical warnings.** Look at `largest_excess` for the affected pin, limit, value and corners for transition time, fanout and load. For example, a clock buffer can drive 16 pins against a limit of 10 even with positive setup and hold slack. Review `outputs_still` as well. The current bench counts changes between samples of each pin after startup and before the second reset. On a byte bus it compares only samples with the same byte selected. After the first 200 clocks it can request one extra read per output bit to catch a rare transition. This limit keeps a signal such as a forwarded clock from displacing the regular reads and writes. Older benches could count changes inside the design without observing them on a pin. Rebuild those packages before relying on activity. If a bit remains quiet, add stimuli that exercise it or explain the constant value.

Look in `reports/checks.json` for the process, clock, image ID, results and file hashes. `reports/pdk.txt` identifies the installed kit and its revision when provided. `reports/reports/resolved.json` records the effective flow settings and LibreLane version. Paths such as `/work` and `/foss/pdks` refer to the layout container. Review the detailed reports in the same folder. The logs and design files can reveal project details. Inspect them before sharing a ZIP.

The raw metrics and netlists sit under `reports/chip/final/` for a die or `reports/final/` for a shuttle. The folder also contains clock constraints (`sdc/`) and extracted interconnect (`spef/`). The reference IHP kit uses one nominal wiring model across three timing corners. SKY130 and GF180 use minimum, nominal and maximum models across nine timing corners. A shuttle package includes its outline under `lef/`.

This check runs no design tools. It targets the reference tool formats, a single clock and single-domain supplies. A new report format, a multicycle path or a different clock waveform may require a matching reader. The reader cannot check the shapes in the GDS or repeat extraction and layout-versus-schematic verification. Consistent changes to every saved view can go undetected. Some clean reports carry no unique layout identifier. Agreement between a wrapper and its own circuit does not establish that the circuit meets its specification. Keep a separate functional test and compare the measurements with a fresh build. These checks cover full Studio digital packages only. For a Verilog block, use [verify-export](#verify-one-layout-export).

### Replay a trusted pin test

Only run this on a package you built or whose design and testbench you trust. The static check above reads the ZIP as data. This next command compiles and executes the included Verilog. Use an independently saved ZIP hash and choose a trusted local image. The image ID starts with `sha256:` and is different from the registry digest.

```sh
expected_sha=REPLACE_WITH_THE_SAVED_ZIP_HASH
local_image=$(docker image inspect --format '{{.Id}}' hpretl/iic-osic-tools:2026.11)
python3 -I -B -S scripts/replay_handoff.py path/to/handoff.zip \
  --sha256 "$expected_sha" --expect-image "$local_image" --json
```

The 4,000-clock sequence includes an all-ones word and an all-zeros word. For `popcount32`, a count of 32 sets the top output bit. Pseudorandom inputs alone are unlikely to exercise that bit. A shuttle stores the first 200 vectors for the project test, including these two words. On a byte-wide bus, the bench writes each byte, commits the word and reads back the result. Both the original and the routed pin test require a clean compile. Remove extra simulation output from the design before building.

Every output must be known from the first comparison. One or more bits must change after clock 8 and by clock 2,000. The test stops early in the workflow if every output stays constant. A rarely selected decoder may need a targeted bench. A pipeline without reset may still have unknown values when sampling begins. Review `outputs_still` even when the comparison passes.

The command first runs the static check and requires the image ID used to build the package. It runs Docker locally with networking off, no image pull and no host directories mounted. It compares the design with its routed netlist at the same pins on all 4,000 clocks, using the kit's functional cell models. The die test connects the digital pads and represents four pinless layout markers with empty modules. The new transcript must match `reports/routed.txt` byte for byte.

Look for `"status": "pass"` and exit code 0. A `mismatch` means the bench reported a difference or its output changed. A refused package, missing tool, compiler diagnostic, simulation error or timeout leaves the comparison unconfirmed. On failure, `expected_sha256` and `expected_image_id` identify what you requested. These two values can appear before the script has verified either one. Keep the JSON with the original ZIP. The JSON omits raw simulator messages and private paths.

This simulation does not apply extracted delays. Check setup and hold in each timing corner separately. Review pins without constraints and any load, fanout or transition warnings even when the simulation passes. Use a separate functional bench to test the specification. Assembly, foundry approval and silicon measurements remain outside this check.

### Check the function at the pins

The replay above compares two implementations of the same design. A mistake shared by both can pass. For the original examples below, add `--example` to test the routed pins against a separate Python model as well. Use the same trusted Studio ZIP, hash and local image as above.

```sh
python3 -I -B -S scripts/replay_handoff.py path/to/handoff.zip \
  --sha256 "$expected_sha" --expect-image "$local_image" --example --json
```

| Bundled design | Shuttle process | Whole die process | What the model checks |
| --- | --- | --- | --- |
| `crc32` | SKY130A | None | CRC-32 of `123456789`, all 256 one-byte messages and longer streams |
| `mul16` | SKY130A | GF180MCU D | Unsigned products, one-cycle latency and the valid bit. The schedule reads all five result bytes for 4,772 operand pairs. |
| `popcount32` | IHP SG13G2 or GF180MCU D | GF180MCU D | Number of ones in a 32-bit word, including all 33 possible counts |

Use the standard top name and pin plan. A changed design, additional source, unsupported process or different pin map is refused before simulation. The one-cycle assumption belongs to the bundled multiplier. A different implementation can meet the task specification with a different latency.

The second simulation receives the routed netlist, a new bench and a schedule of external inputs. Expected answers stay on the host. The test samples before the rising edge, after it and again after changing data and reset while the clock is high. On the count die, it changes 31 inputs at once. Flipping all 32 would leave the parity of the count unchanged and could hide a transparent latch on the low bit. On a tile, the unused inputs vary independently of the payload and `ena` stays high, as it does when powered.

Look for exit code 0, `"function_checked": true`, `example.differences` equal to zero and seven entries under `example.detected`. Each control must produce a known wrong output bit within 256 clocks. The first four hold a data bit low, swap two output bits, hold `go` low (or bit 31 on the direct count input) and invert the clock.

Three more controls each alter one output only at a particular sample. The reader must catch each at the right moment, before the edge, just after the edge or after inputs change while the clock is high. On the multiplier, the after-edge control forces the lowest product bit to zero while keeping the valid bit. The first operands are both 65,535 so a correct result must have that bit set. Unknown bits alone cannot satisfy a control. The trace hash covers the full test and all seven controls. Each phase control targets one output bit. The intact run compares every specified bit at each applicable sample. The controls do not test every individual sampler.

Read `example.compared_output_bits.total` for the number of individual bit comparisons in the unmodified run. It excludes undefined startup bits and ignores the product while its valid bit is low. `example.pad_checks.total` counts checks of a group of pads at three points per clock. Neither total is a count of distinct operations. Clock counts include setup, reads, repeats and resets.

The test samples a finite set of digital inputs. Counting ones cannot establish the order of the input bits. Swapping two inputs or two byte addresses can leave the count unchanged. Check their order against the static pin plan and layout. It does not check all possible faults, analog pad characteristics, timing or the fabricated chip. Review the [electrical warnings](#verify-a-die-or-shuttle-package) separately.

## Toolchain identity

The [reference](reference.json) records the inputs and measurements taken from the starting revision before tightening the evaluators. The candidate runs the updated checks against those same targets. Do not update the reference to make a failure disappear. A scoring or model change requires a new comparison with the previous inputs retained.

The reference tag was `hpretl/iic-osic-tools:2026.11`. Tags can move. To request the same registry object on ARM64, install it once, then require both the digest and platform to match.

```sh
export CHIP_IMAGE=hpretl/iic-osic-tools@sha256:bc8a36ad88a3c9a8edf24cb4fa97141aaa570e1243be50b28eb90f980498e380
docker pull "$CHIP_IMAGE"
python3 scripts/benchmark.py --require-reference --layout --repeat 3 --out runs/pinned
python3 scripts/benchmark.py --verify runs/pinned
```

Only the pull needs network access. Both modes require the original designs, testbenches and evaluator files. A strict comparison also checks every file in the release manifest. Use a fresh copy if you edited those files. The script inspects the installed image and uses its content ID for every simulation. Without `--require-reference` it reports a different image or architecture and compares measurements only. Passing on another platform does not establish a byte-identical environment.

| Component | Reference |
| --- | --- |
| Tools platform | Linux arm64, Docker 29.8.2 |
| Open PDKs | `1689ac3f2dc763876eaf967227c7dfe831b031ae` |
| Icarus Verilog | 14.0 development, `s20260301-1280-g587c0339-dirty` |
| Yosys | 0.71, `b4c586fd3` |
| OpenSTA | 3.2.0 |
| ngspice | 47 |
| LibreLane | 3.1.0.dev6 |
| OpenROAD | `26Q4-2518-g7b26270095` |

The multiplier uses fixed vector and reset seeds 20261208 and 7. The OTA uses tt, ss, ff, sf and fs at 27 °C, then tt at −40 and 125 °C. Its mismatch samples use seeds 101 through 108. Exact GDS and ZIP hashes identify the files of a particular run. Timestamps, names and file order can vary between runs.

## Comparing results

The task's own hard limits always apply without tolerance. A negative hold slack or a missed gain limit fails even when the value is near the reference. The following bands are conservative regression thresholds for this example, not estimates of manufacturing variation.

| Measurement | Acceptance band and reason |
| --- | --- |
| Trial decisions, design hashes, latency, error counts, gate result, target clock, device gate area and sample pass percentage | Exact. A different choice, failed check or device size changes the experiment. |
| Schematic and synthesis measurements | 0.1% relative. Allows small numerical rounding. Even the closest OTA contenders are about 0.2% apart, and the winner and every trial decision must also match. |
| Layout width and height, footprint | 1% in each dimension and 2% in area to flag a changed floorplan while allowing small grid differences. |
| Setup and hold slack | 0.25 ns setup and 0.025 ns hold around the positive reference, with a separate nonnegative requirement. These thresholds are below the observed margins. The separate rejected control has its own negative setup reference. |

The full experiment checks both gate simulations, the reference corners, the mismatch sample count and seed set, and the checksums of the layout files against the bytes read from the archive and the original output. The release check compares Studio's recorded multiplier results and placement example with the fresh measurements. Deliberately changing a result, a kept decision or a log should make `--verify` fail. Run `python3 -m unittest tests.test_benchmark tests.test_release_check` to exercise these failures on small fixtures.
