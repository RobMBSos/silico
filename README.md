# Silicø · Chip Harness

[Español](README.es.md) · [Setup](docs/START.md) · [Tutorial](docs/TUTORIAL.md) · [Known limits](docs/release/KNOWN_LIMITATIONS.md) · [Changes](CHANGELOG.md) · [Contributing](CONTRIBUTING.md)

**Public Beta 1 · 0.4.0b1**

Change a chip design, test it against fixed limits and see what the change cost.

Silicø is a workbench for chip design experiments that runs on your computer. It simulates the original circuit and every alternative under the same conditions. It keeps the source, the measurements and the reason for each decision together, including the attempts that failed. You can edit a circuit by hand, let a numerical search size it or ask a language model for proposals. The included examples need no AI account.

It is meant for students, engineers and researchers who want to check why one version of a circuit beat another. The results come from simulation and layout tools. Nothing here has been measured on a fabricated chip.

> [!WARNING]
> **Read this before you connect a model or rely on a result.**
>
> - **Spending.** Hosted models can use up your quota and charge your account. Silicø cannot see or limit your bill. Set a limit with your provider first, then read [how to control what you spend](#control-what-you-spend).
> - **Data.** A run with a hosted model sends design files, test files, selected notes and results to the providers you choose. Check [what leaves your computer](docs/release/SECURITY_AND_PRIVACY.md#what-leaves-your-computer).
> - **Verification.** A pass covers only the checks that ran. Verify a design independently before you depend on it. No result here is approval for fabrication.

## Try it without a model

You need Python 3.11 or newer. Download the source ZIP and its `.sha256` file from the release page, open a terminal in that folder and run

```sh
shasum -a 256 -c Silico-source-*.zip.sha256
unzip Silico-source-*.zip
cd Silico
python3 --version
```

The first line should end in `OK`. On a Mac, `python3` can be an older version such as 3.9. In that case install a newer one and use its name in the commands below, for example `python3.13`.

### Read a recorded result

```sh
python3 -m harness ui
```

Open `http://127.0.0.1:8765/#recorded`. Studio labels the page **Recorded example, not a live run** and shows four changes to a 16 × 16 multiplier. It may add that an older version measured them. You should find these scores.

| Trial | Change | Area–delay product | Decision |
| --- | --- | ---: | --- |
| 0 | Original | 62.4085 | Start |
| 1 | 6-bit slices | 57.5877 | Keep |
| 2 | 8-bit slices | 63.4483 | Discard |
| 3 | 10-bit slices | 54.2025 | Keep |
| 4 | 7-bit slices | 52.4036 | Keep |

Lower is better. The score multiplies cell area by the estimated minimum clock period before layout. The winner scores 16.03% lower. It also needs 11.76% more cell area and two clock cycles instead of one. Open each trial to read the change and its measurements.

Press Ctrl+C to stop Studio. If the port is busy, add `--port 8791` and open the address Studio prints.

### Run a real simulation

This exercise compiles two versions of a small data buffer and tests both on your computer. Install Icarus Verilog with `brew install icarus-verilog` on macOS or `sudo apt install iverilog` on Debian and Ubuntu. Then run

```sh
python3 -m harness demo
```

The output should include these lines.

```text
frame_guard_wrong.v · FAIL: 60 checks
frame_guard.v · SILICO_RESULT PASS 671/671
250 frames arrived intact, 419 were dropped and reset cleared 2 more.
```

The first version has a deliberate one-line fault. The same test must reject it and accept the correction. The command returns zero only when both happen. It calls no model and needs no Docker.

**A pass has limits.** In a separate check, a deliberately altered buffer passed all 671 checks and still accepted a bad checksum for one two-byte payload. This exercise does not cover gate timing, area or wiring. For your own design, [set a planned count](docs/release/RTL.md#write-a-testbench-verdict) so a test that ends early cannot pass, and see [which wrong outputs a test can miss](docs/release/RTL.md#does-the-bench-notice-a-wrong-output). [Read the exercise](docs/release/RTL.md) to see the fault, build the layout and [compare two simulators](docs/release/RTL.md#check-the-pins-with-two-simulators).

In Studio, choose **Simulate a buffer → Simulate both versions** for the same test. Choose **Explore a recorded layout** to see where the SKY130 tools placed the cells. Select **mem** or **crc** to find the cells that store the data or the checksum. The blue memory registers take up 41% of the cell area.

![Cell placement from the frame buffer run. Memory is blue, CRC registers orange, and the logic and buffers are gray.](docs/release/frame-guard.png)

Installed a local Python wheel instead? Use `chip ui` and `chip demo`. The first run unpacks the examples into a private folder, and `chip workspace` prints its path. See [Python distributions](docs/release/INSTALLATION_MATRIX.md#python-distributions).

## What the examples show

Each gain came with a cost or a condition. These figures were measured with 0.3.0rc1, before this beta.

| Example | What improved | What it cost |
| --- | --- | --- |
| Guided multiplier, two cycles | Area–delay product before layout fell by 16.03% | Cell area before layout rose by 11.76%. Latency doubled to two cycles. Worst hold slack fell from 2.274 to 0.105 ns |
| Registered multiplier, one cycle | Area–delay product before layout fell by 35.56%. Placed cell area fell by 20.68% and the die footprint by 25.04% | At the slow corner, setup slack fell from 3.000 to 2.035 ns and the worst input path took 9.04% longer |
| Amplifier with extracted layout | The worst figure of merit rose by 6.50% across seven checks at 1.8 V | Area grew by 65.57% and worst-case gain fell by 1.51 dB. With one added check at 1.62 V, it scored 4.02% below the original |
| Automatic sizing of three circuits | Over ten paired seeds, more proposals met the limits on each circuit | No consistent score advantage over random search. All three intervals for the benefit included zero |

Both one-cycle multipliers met a 20 ns clock with a 4 ns input delay. Both failed hold at all nine corners when the earliest input arrived at 0 ns. **These results establish no speedup.**

We ran two fresh installations of each package format on one ARM64 computer with the same tools image. All nine comparisons agreed under the documented rules, and the experiments called no model. Another person has yet to reproduce them on a second physical computer. You can [repeat the measurements](docs/release/REPRODUCIBILITY.md) or read [how the multiplier changed](docs/release/SEARCH.md#compare-designs-with-the-same-output-registers) and [what happened to the amplifier](docs/release/BENCHMARKS.md#did-the-improvement-survive-layout).

## Help test the beta

A beta is for finding out what fails on computers and designs we have not tried. It carries no promise of correctness, a fix date or a stable release.

1. Run the two exercises above.
2. Choose one path from [the table below](#pick-your-path) and follow it.
3. Report the first point where something fails, looks wrong or is hard to understand.

Nobody has yet completed the full chip tools setup on a physical Linux computer, an Intel Mac or Windows with WSL 2. Docker Desktop and Colima are also untested. A report from any of them helps, even if everything worked. The [installation matrix](docs/release/INSTALLATION_MATRIX.md) lists what was tried.

### Write a useful report

Silicø has no usage reporting. We learn only what you choose to write. On the GitHub page, open **Issues → New issue** and choose a form.

| What you found | Where to report it |
| --- | --- |
| Something fails, stops or shows the wrong thing | **Bug** |
| A bad design passes, a good one fails or a number is wrong | **Wrong pass or measurement** |
| An idea for an example or a change | **Proposal** |
| Everything worked on an untested system | Open a blank issue with your system and the exercises you completed |
| A problem that could expose data or a computer | Follow the [security policy](SECURITY.md). Keep the details out of public issues |

**Include** the output of `python3 -m harness --version`, your operating system, processor and Docker app, the exact command and the first line that differed from what you expected. Say whether it happens again with an included example such as `mul16`.

**Leave out** passwords, tokens, account names, email addresses, home folder names, private designs and anything covered by a foundry or employer agreement. Issues are public. Check screenshots and logs before you paste them, and never attach a whole run folder. If the problem appears only in a private design, reproduce it with an included or invented one.

## Control what you spend

Everything above runs without a model. If you decide to use a hosted one, take these steps first.

1. Set a spending limit in your provider account. Only the provider can enforce it.
2. Estimate the cost of a **whole proposal or review**. Either can make several requests. Enter that figure as the cost of one call and set a budget above zero.
3. Read the list of files and providers before you approve. One approval can cover several rounds and send new results each time.
4. Start with one proposal, then compare the estimate with your provider's usage page.

**The budget is an estimate.** Silicø counts each hosted proposal or review before it starts and multiplies the count by the figure you enter. Failed and interrupted attempts count, because they can still cost money. The estimate leaves out connection tests, assistant requests, design advice and paper suggestions. For each trial, a larger charge you enter in Studio takes precedence over the estimate. A new job starts its own count.

**Before you resume a run**, check your provider's usage. A resumed run keeps the providers and limits you approved and asks for permission to share again. On the command line, add `--allow-remote` each time. To change a provider or raise a limit, start a new run.

To keep a design on your computer, use [a local model](#local-model) or a [sizing search](#sizing-search) without a model.

## Pick your path

| Goal | Start here | What you need |
| --- | --- | --- |
| Measure a design yourself | **Guided trials** in Studio or the [reference experiments](docs/release/REPRODUCIBILITY.md) | Full chip tools in Docker. Studio trials also use Git and Gitleaks |
| Compare ways to search | [Multiplier proposals](docs/release/SEARCH.md) or [amplifier sizing](docs/release/OTA_SEARCH.md) | Docker. The multiplier comparison also uses Gitleaks |
| Question the evidence | [Compare RTL and gates](docs/release/RTL.md#check-the-mapped-logic) or [two analog simulators](docs/release/OTA_SEARCH.md#check-two-simulators) | Full chip tools for new results. Python alone for saved checks |
| Lay out your own Verilog | [The buffer exercise](docs/release/RTL.md), then **Tools → Digital circuits** | Icarus for simulation. Full chip tools for layout |
| Describe a design or ask a model to improve one | **+ New project** in Studio | A [local model](#local-model) or a [provider account](#provider-setup) |
| Read papers | `bash scripts/start.sh --research` | Python 3.11 or newer, or uv. Importing local text works offline |
| Add a circuit | [Create a task](#adding-a-task) | Python and the matching Docker image |

Further down you will find the [command line](#cli), the [included tasks](#tasks), [whole dies](#whole-die-build), [shuttle tiles](#shared-shuttle-export) and [guard rings](#guard-rings).

## The five steps

1. **Source.** Start with an included circuit or open compatible Verilog or SPICE.
2. **Limits.** Choose what to improve and the conditions a result must meet.
3. **Run.** Simulate the original and each proposal with the same evaluator. The container has no network.
4. **Results.** Compare measurements and costs. A design that passes beats one that fails. Among passing designs, the better score wins.
5. **Layout.** For supported designs, build the selected version, inspect the checks and export the files with their recipe.

The **Guide** in Studio explains terms such as PDK, DRC and LVS.

## Set up the full tools

New measurements and layouts need Git, [uv](https://docs.astral.sh/uv/), Docker and [Gitleaks](https://github.com/gitleaks/gitleaks) 8.24 or newer. Give Docker at least four CPUs and 8 GB of memory. This check lists what is missing and installs nothing.

```sh
bash scripts/start.sh --check
```

If only the simulation image is missing, the check ends with **Almost ready** and exits with code 1. If the image is installed, it ends with **Ready**. In either case, run `bash scripts/start.sh`. Choose all chip tools for digital work and layout. That image takes 11.5 GB. For analog and RF circuits without layout, a 0.5 GB image is enough. You can change your mind later in **Tools → Packages**. On macOS, `Start Silico.command` does the same. It is not signed, so macOS may refuse to open it. Use the terminal command in that case.

With the full image installed, measure the two reference designs without opening Studio. Use a new output folder each time.

```sh
python3 scripts/benchmark.py --out runs/first
python3 scripts/benchmark.py --verify runs/first
```

Read `runs/first/report.md`. On the reference tools, the multiplier goes from 62.4085 to 52.4036, the same scores as the recorded result. Your image, processor and tool versions can change the numbers. [Compare them with the documented tolerances](docs/release/REPRODUCIBILITY.md#comparing-results).

The SKY130 multiplier, the SKY130 amplifier and the Verilog exercise are the main paths to test in this beta. RF, photonics, system studies, whole dies and shuttle tiles are experimental. Read the [known limits](docs/release/KNOWN_LIMITATIONS.md) before you use them.

Run the commands in this README from the source folder. `uv run chip` is the installed command. For the standard features you can write `python3 -m harness` instead.

### Optional tools

**Photonics.** Install the image with `uv run chip packages install photonics`, then choose **Guided trials → Photonics MZI** or **WDM4 chip**. You can compare spectra, inspect the GDS and use **Simulation → Simulate light** on a passing checkpoint. See [silicon photonics](docs/START.md#silicon-photonics).

**Layout of a SKY130 checkpoint.** Choose **Runs → Build layout**. The amplifier path includes matched layout, extraction, simulation before and after layout, a mismatch screen and a 3-bit flash ADC reference. The multiplier path includes routed timing and gate simulation. Both end in a layout view and a checked ZIP.

**Check a saved layout offline.** Run `python3 -m harness verify-export design.zip` and add `--sha256` with a checksum you trust. To compare a rerun, follow `README.txt` from the ZIP in a new folder and add `--rerun out`. For a Verilog layout use `--rerun out-layout`. Read [what the check proves](docs/release/REPRODUCIBILITY.md#verify-one-layout-export) and how to [recalculate the timing](docs/release/REPRODUCIBILITY.md#recalculate-verilog-timing).

**Design lab.** Run `bash scripts/start.sh --lab` for the separate IHP examples and schematic tools. The installer uses Git, curl, shasum and Python 3.12 managed by uv. It downloads to `runs/deps/`. The aispice binary supports macOS and Linux x86-64. The browser viewer needs WebGL 2.

Run only projects and files you trust. Keep Studio on this computer and never expose its port. It has no sign-in.

## Design lab

In Studio the tools are under **Tools** and the fixed flows under **Examples → Reference flows**. None of them calls a model.

- **Digital layout** builds the original 16 × 16 multiplier on IHP SG13G2 with a 20 ns clock. SymbiYosys proves the one-cycle RTL contract. ChipLeap runs synthesis, placement and routing. You can inspect the GDSII, timing, KLayout DRC and Netgen LVS. The lab also runs the IHP antenna rules on the final GDS. These checks cover one block. They include neither full-chip signoff nor gate-level equivalence.
- **Layout viewer** opens a GDSII or OASIS file from your computer with [Tiny Tapeout Explorer](https://github.com/znah/tiny_explorer) by Alexander Mordvintsev.
- **Die shot, cut and 3D page** draw a verified layout with [LithoView](https://github.com/AuroralDiffraction/LithoView-GDS-Renderer) by AuroralDiffraction. On macOS Silicø gives it no network and none of your files.
- **S-parameter viewer** reads a Touchstone file with one to four ports. It shows every curve in dB, markers, the 3 dB bandwidth, a Smith chart and a second file to compare.
- **Spiral inductor calculator** sizes a planar spiral for a wanted inductance.
- **Circuit simulator** runs your own SPICE netlist or xschem drawing with SKY130, IHP or GF180MCU transistors and draws its schematic.
- **Inductor simulation** runs two IHP reference inductors. Inspect the openEMS sweep and download Touchstone data, or run a two-port check in Palace at 5.8 GHz. The port definitions and substrate models differ. Check the mesh warnings and convergence before you use the results.
- **RF schematics** draws supported SPICE circuits with aispice. The preview shows nominal inductors. The original netlist drives the simulation. **Draw schematic** does the same for other analog and RF netlists.

The lab runs one recipe at a time and saves its files under `runs/lab/<recipe>/<run-id>/`. It uses the examples in this checkout, even when a private project is selected.

## Provider setup

Read [Control what you spend](#control-what-you-spend) first. Model experiments also need Gitleaks 8.24 or newer.

Open **Model setup** in Studio. Run the sign-in command it shows in a terminal, finish in the browser and refresh the status. Install only the official clients you plan to use.

| Client | Sign in | Check status | Name for `--agents` |
| --- | --- | --- | --- |
| [Codex](https://developers.openai.com/codex/cli/) | `codex login` | `codex login status` | `codex` |
| [Claude Code](https://code.claude.com/docs/en/authentication) | `claude auth login` | `claude auth status` | `claude` |
| [Gemini via Antigravity](https://antigravity.google/docs/install/?tab=cli) | `agy login` | `agy login --status` | `antigravity` |

The optional connection test sends a real prompt and may use quota. Opening **Model setup** can also make the provider's tool check your account.

On macOS, `brew install --cask antigravity-cli` installs the Google client. Silicø asks `agy models` what is available and prefers a medium Gemini model. Set `CHIP_GEMINI_MODEL` to choose another.

Each client manages your sign-in under the provider's own terms and limits. To change accounts, sign out and sign in again, for example with `agy logout` and `agy login`. On macOS, **Switch account** in **Model setup** opens Terminal with both commands. Then choose **Refresh status**.

### Local model

To use a model on this computer, first verify that the server keeps requests local. Before using `chip loop`, prepare a [clean Git checkout](docs/START.md#run-a-model-loop-from-the-terminal). Start `ollama serve` if it is not running. In another terminal, replace the example name with a model that fits your computer. The first download needs internet access.

    export CHIP_LOCAL_MODEL='your-model-name'
    ollama pull "$CHIP_LOCAL_MODEL"
    uv run chip loop ota --agents local --iters 3

Silicø uses an OpenAI-compatible address, by default Ollama at `http://127.0.0.1:11434/v1`. Set `CHIP_LOCAL_URL` for another local server such as LM Studio or llama.cpp. In Studio choose **Local model · this computer**.

Local mode accepts only addresses on this computer and refuses proxies, redirects and models tagged `cloud`. Your local server may still forward requests or keep logs. Check its settings.

A local model has no tools. It receives the brief with the design and evaluator files and returns the full text of each file it changes under `design/`. The same checks and the same keep or discard rule apply. Add `--tune` to let a numerical search refine each proposal.

## Protect your work

- **Review before you share.** Silicø checks text for likely credentials and requires a clean Gitleaks scan before it sends a task. Neither can recognize a confidential design. You decide what may leave.
- **Provider tools run with your user rights.** Each starts in a temporary folder with a copy of the task and no Git history. It may still reach other files, tools and the network. Check its settings and data policy before you use confidential or third-party work.
- **A private project is separate storage, not isolation.** Starting a model run shares its design files with the providers you select.
- **Install the Git checks in each clone** with `sh scripts/protect-git.sh`. They scan staged files and outgoing history. The installer stops if it finds an existing pre-commit or pre-push hook. The checks can be bypassed and cannot find every secret.

Read [Security and privacy](docs/release/SECURITY_AND_PRIVACY.md) before you use `--allow-remote`.

## Experiment loop

Each iteration proposes one design change. A fixed evaluator scores it and Git keeps the improvements. The idea comes from [autoresearch](https://github.com/karpathy/autoresearch) by Andrej Karpathy.

| autoresearch | Silicø |
| --- | --- |
| `train.py`, edited by the agent | `tasks/<domain>/<task>/design/` |
| `prepare.py`, fixed | `tasks/<domain>/<task>/eval/` and `task.toml` |
| `program.md`, written by a person | `program.md` for all tasks and `spec.md` for each task |
| `val_bpb` | The task's objective, after its limits are met |
| `results.tsv` | `runs/experiments.jsonl`, with an optional PostgreSQL log |

### CLI

These commands show separate workflows. A model loop needs a clean Git checkout and may create local branches and commits. The source ZIP has no Git history. It can run the reference experiments, `eval` and Studio trials as it is.

    uv run chip doctor                   # is this computer ready
    uv run chip tasks                    # every task with its PDK, objective and limits
    uv run chip eval ota                 # score the current design
    uv run chip loop ota --agents local --iters 3
    uv run chip loop ota --agents local --resume --iters 2
    uv run chip loop ota5t --agents local --iters 3 --tune 12
    uv run chip log ota
    uv run chip audit ota                # specs the score does not cover, advisory only
    uv run chip die mul16                # pad ring, seal ring, fill and whole-die checks
    uv run chip shuttle crc32            # a Tiny Tapeout project, tile built and prechecked
    uv run chip ring ota                 # guard rings around the analog layout, DRC and LVS
    uv run chip compare                  # kept trials, gain, time and cost for each model
    uv run chip new-task analog/bias     # start your own task
    uv run chip tune bias --evals 24     # size the numbers in design/tune.json, no model
    uv run chip --help                   # the same workflow in short

`eval`, `log`, `tasks`, `doctor`, `tune`, `compare`, `audit`, `die`, `shuttle` and `ring` take `--json` for scripts and CI. `eval --json` prints the whole result with the path of its log.

A loop makes one proposal unless you set `--iters`. Name the provider with `--agents`. Use a separate clean workspace for a different run of the same task, including the hosted OTA example below.

**The next two examples send files to a provider and can cost money.** Hosted models need `--allow-remote` each time. Supply a positive `--budget` and `--call-cost` unless the task sets both. Use `--calls-only` instead to limit the number of calls without a USD estimate. Sign in first and choose only providers you authorize. The commands assume USD 0.40 per call. Replace that figure with your own estimate. Your actual bill can be higher than the budget.

    uv run chip loop ota --allow-remote --agents claude,codex --iters 1 --budget 0.40 --call-cost 0.40
    uv run chip loop mul16 --allow-remote --agents claude:opus --iters 1 --budget 0.40 --call-cost 0.40

The default image is `hpretl/iic-osic-tools:2026.11`. It includes ngspice, Xyce, Yosys, OpenROAD, OpenSTA, LibreLane, Magic, KLayout, Netgen, Verilator and Icarus with the SKY130, GF180MCU and IHP SG13G2 kits. Evaluations run without a network and can only read the task.

**Optional database log.** Set `DATABASE_URL` in the environment or a private `.env`, then run `uv run --extra postgres chip loop ota --agents local --postgres`. This sends metrics, hypotheses and design changes to that server. The first write creates the table in `db/schema.sql`. Studio does not use this connection.

## How an iteration works

1. The model gets `program.md`, the task's specification and limits, the best metrics so far and a summary of past experiments. Its access to tools depends on the client.
2. Silicø rejects linked files, deleted sources and changes outside `design/`.
3. The evaluator runs in the container and writes `metrics.json`.
4. A passing design beats any failing one. Passing designs compare by the objective. Failing designs compare by how far they miss the limits.
5. The loop commits an improvement to the `auto/<task>` branch and discards the rest.

## Tasks

- `digital/mul16` is a 16 × 16 multiplier with RTL simulation, Yosys synthesis and OpenSTA timing.
- `analog/ota` is a SKY130 amplifier measured with ngspice under seven conditions, with optional layout checks.
- `photonics/mzi` uses SiEPIC EBeam components, GDSFactory routing, SAX simulation and a 2D splitter check in Meep.
- `photonics/wdm4` routes four wavelengths through three interferometers and includes two reference paths for testing.
- `rf/lna10` and `rf/pa10` are 10 GHz radar amplifiers on IHP SG13G2. `rf/lna24` is a 24 GHz low-noise amplifier with bipolar transistors. Their coils are assumed and they have no layout. See [the RF check](docs/START.md#reproduce-the-rf-check).
- Eight smaller SKY130 circuits each have their own fixed evaluator.

  | Task | Circuit | Objective |
  | --- | --- | --- |
  | `analog/ota5t` | Five-transistor OTA | Bandwidth per bias current |
  | `analog/miller` | Two-stage Miller op-amp | Bandwidth per bias current |
  | `analog/comparator` | StrongARM clocked comparator | Energy per decision |
  | `analog/ringosc` | Current-starved ring oscillator | Supply power |
  | `analog/iref` | Beta-multiplier current reference | Output change over the supply range |
  | `analog/ldo` | Low-dropout regulator, 1.2 V at 10 mA | Quiescent current |
  | `digital/popcount32` | [Count the set bits in a 32-bit word](docs/release/RTL.md#compare-five-one-cycle-counters) | Area times delay |
  | `digital/crc32` | CRC-32 register, one byte per clock | Area times delay |

The six analog circuits run ngspice under seven conditions and report the worst case. They have no layout step yet. Each includes a search space for `chip tune` and **Size locally**. The LDO test also moves its input to measure line regulation and dropout.

The two digital circuits can be placed, routed and checked like the multiplier. **Try known structures** measures four ways to build each one without a model.

The radar plan also tests a 10 GHz oscillator and mixer, a baseband amplifier and a dual-slope converter. These are circuit simulations. They are not evidence that a radar works.

## Audits

A task's evaluator measures only what its objective and limits name, so a design can win while missing a spec nobody checks.
An audit measures a few of those specs on the current design and compares each with an advisory bound.

    uv run chip audit mul16    # timing at the slow and fast corners
    uv run chip audit ota      # noise, slew rate, supply rejection and output swing

- An audit never changes which design a run keeps, and nothing is recorded in the experiment history.
- It runs in the same container as an evaluation, with no network and a read-only task.
- The files live in `audits/<domain>/<task>/`, outside the task folder, so adding a check never changes what a saved run was scored against.
- `audit.toml` lists each check with a `min` or `max`, a unit and a `why`. `[[info]]` rows report a value without a bound.
- The command exits with status 1 when a check misses, so a script can gate on it.

The included OTA misses two of its four advisory checks as shipped, supply rejection and output swing. Its score alone would not tell you.

## Whole-die build

A layout from **Build & verify** is a block. A foundry takes a die with protected pads, power and ground pads, a core power ring, a seal ring around the edge and fill on every layer.
`chip die` builds that around the current design of a digital task and checks the whole die. This path is experimental. It targets one [wafer.space](https://wafer.space/) slot on GF180MCU.

    uv run chip packages install ring   # once: fetch the wafer.space project template
    uv run chip die mul16 --plan        # pad plan and wrapper simulation, under a minute
    uv run chip die mul16               # the whole die, about 20 minutes depending on the machine
    uv run chip die crc32 --slot 1x1 --plan    # the pad plan on the largest slot

What it does

1. Reads the ports of the design's top module, which is named after the task. `clk` and `rst` or `rst_n` go to the clock and reset pads.
2. Plans the pads. A design that fits gets one pad for each port bit. A wider one gets a byte bus with eight data-in pads, eight data-out pads, a write strobe `we`, a commit strobe `go` and an address. A commit moves every input byte to the design on one clock, and inputs then hold until the next commit.
3. Writes the wrapper and simulates it against the bare design for 4,000 clocks. It drives all ones and all zeros as well as pseudorandom inputs. On a byte bus, an output counts as changed only when its byte is selected and the pin changes. A mismatch stops the build. Silicø also checks the circuit against its synthesized logic with register start values removed. Check the reported clock, reset polarity and any outputs that stayed constant. The simulation cannot confirm routing for a bit that never changed. Use a separate testbench for the design’s function.
4. Runs the LibreLane Chip flow in the container with networking off. It adds the pad ring, core power ring, seal ring and fill, then places and routes the cells.
5. Checks design rules in Magic and KLayout, metal density, antenna, layout against schematic, and setup and hold timing. Every one of these counts must be zero. Electrical limits are reported separately.
6. Runs the same pin test on the routed cells with the kit’s pad models. All 4,000 comparisons must agree. Review the pins without timing constraints and any electrical warnings separately.

The pin test needs known outputs from its first comparison. At least one output must change between clocks 8 and 2,000, even on a design without a reset. A narrow address decoder or a deep pipeline can miss these conditions. Test such designs with a dedicated bench before using the pad plan.

Studio includes the pin testbench and its transcript in the handoff as `reports/tb.v` and `reports/tb.txt`. Changing a transcript, physical report or netlist invalidates the saved approval. Older approvals without these files require a new run. Choose **Verify this package offline** for the [standalone checker](docs/release/REPRODUCIBILITY.md#verify-a-die-or-shuttle-package) and the ZIP’s SHA-256.

The multiplier on the smallest slot uses the external clock pin as its timing reference.

| | |
| --- | --- |
| Die | 1.936 mm by 2.531 mm, 56 pads, 21 signal pads spare |
| Pads | Byte bus, 5 input bytes and 5 output bytes |
| Timing at 40 ns | The clock starts at `clk_PAD` and includes the pad delay |
| Before use | Check the electrical warnings and [interface assumptions](docs/release/REPRODUCIBILITY.md#verify-a-die-or-shuttle-package) |

Rebuild dies timed from `clk_pad/Y`. That reference omits the clock receiver delay and can hide hold violations.

Results go to `runs/<task>/die-<id>/`. `die.json` holds the pad map, the checks and a SHA-256 of the GDSII. The final views are under `chip/final/` and the timing and physical reports under `reports/`.

Limits to know

- **The die is GF180MCU.** A SKY130 task is synthesized again with GF180MCU cells, so its score and timing do not carry over.
- **Digital only.** Analog and RF tasks are refused. Analog pads exist in the slot and are left unconnected.
- **It is a local rehearsal, not a submission.** The shuttle's own precheck has not been run, and the pad map has not been checked against a package or board.
- **Only the smallest slot has been built.** The pad plan and wrapper simulation pass on all four slots. The full flow has run on `0p5x0p5` only, and `--clock` only at its default of 40 ns.
- **Both example dies need electrical review.** In the 0.3.0rc1 study, the multiplier had up to 83 capacitance, 23 slew and 2 fanout violations. The population counter had up to 82 capacitance and 20 fanout violations. Their reports listed 40 and 42 unconstrained endpoints, which the timing margins do not cover. Each design also lacked input delays for four analog pads.
- **Review electrical limits even when a package passes.** Studio shows the pin, measured value, limit and corner for the largest excess in transition time, fanout and load. A pad can exceed a limit intended for internal nets. Inspect the affected pins in `reports/reports/timing-*.rpt` before using the layout.
- **The byte bus changes cycle timing.** A design that must see a new input on every clock, such as a streaming enable, needs one pad for each bit.

The slot definitions, pad ring and identification cells come from the wafer.space project template under Apache-2.0. It is fetched at a pinned revision into `runs/deps/` and is not part of this repository. See [credits](THIRD_PARTY.md#whole-die-builds).

## Fabrication in Studio

The whole-die build, the shuttle export and the guard rings also have buttons. In Studio, pick an example under **Examples** and open its **Fabrication** tab.
The multiplier, the CRC-32 register and the population count show **Your own die** and **Shared shuttle**. The OTA shows **Guard rings**.

- **Plan pads** and **Write project** run the fast part, which covers the pin plan, the wrapper and its simulation.
- **Build die**, **Build tile** and **Add guard rings** run the whole step. The section shows the tool step, the time and the end of the log, and **Stop** ends it.
- A finished step shows the verdict, the measured numbers, the check table, the pad map, an image of the layout when one was drawn, and the folder with the files.
- A tile that does not fit offers the next larger size as a button.

Limits to know

- **The steps use the source in the Source tab.** A die can also be built from a design that a Studio run kept and verified. Choose it under **Design**. The shuttle export and the guard ring still use the Source tab. Private projects have no Fabrication tab.
- **One step runs at a time**, and not while a run, an assistant run or a system test is active.
- **The setup scripts still run in Terminal.** Until then the section shows the command to run.
- Results go to the same `runs/<task>/` folders as the commands. Studio keeps its own notes under `runs/fab/`.

## Shared shuttle export

A shared shuttle supplies the pads, the power and the seal ring. You deliver a block that fits a tile and uses a fixed pin list.
`chip shuttle` turns the current design of a digital task into a [Tiny Tapeout](https://tinytapeout.com/) project, builds its tile locally and runs Tiny Tapeout's own precheck on the result. This path is experimental.

    uv run chip packages install shuttle           # once: fetch Tiny Tapeout's templates and tools
    uv run chip shuttle crc32 --plan               # the project folder and its simulations, seconds
    uv run chip shuttle crc32                      # also build the tile and run the precheck
    uv run chip shuttle mul16 --tiles 2x2          # more room for the multiplier
    uv run chip shuttle popcount32 --pdk gf180mcuD --clock 40
    uv run chip shuttle crc32 --name tt_um_yourname_crc32

What it does

1. Reads the ports of the design's top module and plans Tiny Tapeout's 24 pins, with eight inputs `ui`, eight outputs `uo` and eight two-way pins `uio`. The clock and reset use the shuttle's own `clk` and `rst_n`. A design that fits gets one pin for each port bit. A wider one gets the same byte bus as a whole-die build.
2. Writes the `tt_um_` wrapper and simulates it against the bare design for 4,000 clocks. It drives all ones and all zeros as well as pseudorandom inputs. On a byte bus, Silicø checks each bit only when its byte is selected. After the first 200 clocks it can request a byte to catch a rare change. A mismatch stops the export. The bare circuit must also match its synthesized logic without initial register values. Verify the clock and reset assumptions, then review any outputs that stayed constant. The simulation cannot confirm routing for a bit that never changed. Test the design’s function separately.
3. Copies Tiny Tapeout's project template and fills it in. The wrapper and the design go under `src/`. The title, tile size, top module, source list and pinout go in `info.yaml`, with a description in `docs/info.md`. A cocotb test in `test/test.py` replays 200 recorded clocks and checks every output pin. It runs with the template's own Makefile.
4. Builds the tile with LibreLane in the container, with networking off, using Tiny Tapeout's configuration for the tile size.
5. Checks design rules in Magic, antenna, layout against schematic, illegal overlaps, and setup and hold timing. Every one of these counts must be zero.
6. Runs Tiny Tapeout's precheck on the layout, with 19 checks on SKY130, 10 on IHP SG13G2 and 13 on GF180MCU. They include the design rule decks, the pins and boundary against the tile template, and the power pins.
7. Repeats the 4,000-clock comparison on the routed cells. The recorded result goes in `reports/routed.txt`. You can [run the simulation again](docs/release/REPRODUCIBILITY.md#replay-a-trusted-pin-test) on your own package with the same local image. This checks pin behavior with functional cell models. Check the timing reports separately.

**Try one byte on CRC32.** The bus keeps its inputs active between commits. Leaving `en` high makes the circuit process the same byte on every clock, including reads. Follow the eight edges in the generated `docs/info.md`. A single byte `31` in hex should give `B7 EF DC 83` in address order. Rebuild older projects to update the instructions.

For a supported original example, add [`--example` to the Studio handoff replay](docs/release/REPRODUCIBILITY.md#check-the-function-at-the-pins). A second simulation compares the routed pins with a separate model and checks whether the test detects seven deliberate faults.

These builds were measured on 14 December 2026 on an Apple silicon laptop, before 0.3.0rc1. Treat them as history, not as expected results for this beta.

| Design | Process and tiles | Cells | Tile filled | Setup and hold slack | Result | Time |
| --- | --- | --- | --- | --- | --- | --- |
| `crc32` | SKY130, 1x1 | 601 | 26% | 13.42 ns and 0.11 ns at 20 ns | 6 checks and 19 precheck checks pass | 1 min 53 s |
| `popcount32` | SKY130, 1x1 | 899 | 39% | 8.89 ns and 0.12 ns at 20 ns | 6 checks and 19 precheck checks pass | 4 min 10 s |
| `mul16` | SKY130, 1x1 | | needs 106% | | Does not fit. The command says so and lists the larger tiles | 11 s |
| `mul16` | SKY130, 1x2 | 2,814 | 52% | 3.48 ns and 0.12 ns at 20 ns | 6 checks and 19 precheck checks pass | 3 min 5 s |
| `popcount32` | IHP SG13G2, 1x1 | 827 | 42% | 12.20 ns and 0.12 ns at 20 ns | 6 checks and 10 precheck checks pass | 1 min 53 s |
| `popcount32` | GF180MCU, 1x1 | 1,185 | 44% | -14.36 ns and 0.52 ns at 20 ns | Layout and 13 precheck checks pass. 18 setup violations fail it | 1 min 48 s |
| `popcount32` | GF180MCU, 1x1, `--clock 40` | 1,177 | 42% | 4.19 ns and 0.52 ns at 40 ns | 6 checks and 13 precheck checks pass | 1 min 39 s |

The times include other work on the same computer. All three designs need the byte bus, because each has more than 24 port bits.

Resolve compiler warnings and remove simulation messages such as `$display` from the design before building. Only the bench should print. The pin test requires known outputs from the first comparison and at least one transition between clocks 8 and 2,000. Compiler warnings and extra messages stop the build before layout.

Studio checks the pin transcript `tb.txt` and the project replay transcript `test.txt` before packing them under `reports/`. Review both before sharing a handoff. A passing replay checks the recorded vectors only. Before offering the ZIP, Studio runs the [offline package check](docs/release/REPRODUCIBILITY.md#verify-a-die-or-shuttle-package). It compares the saved source, clock settings, netlists, GDS cell counts, tool reports and measurements. Keep the SHA-256 separately so a recipient can check the same file.

Results go to `runs/<task>/shuttle-<id>/`. `project/` is the folder to publish. `final/` holds the layout and the other views of the local build, `precheck/` holds Tiny Tapeout's report, and `shuttle.json` holds the pin map, the checks and a SHA-256 of the GDSII.

To submit, create a repository from Tiny Tapeout's template for your process, copy the contents of `project/` into it, fill in the author in `info.yaml` and push. Tiny Tapeout builds the project again in GitHub Actions. Their site explains how to submit that build to a shuttle.

Limits to know

- **The local build is a rehearsal.** The container has other tool versions than Tiny Tapeout's build, for example KLayout 0.30.14 and Magic 8.3.706 where their precheck names 0.30.4 and 8.3.568. Their GitHub Actions build decides.
- **Digital only.** Analog pins and mixed-signal tiles are not supported.
- **Pick your own top module name.** The default is `tt_um_silico_<task>`. Tiny Tapeout asks for a unique name with your GitHub user name in it, which `--name` sets. The author is left blank for you.
- **Only the builds in the table were run.** Tile sizes above 1x2 pass the pin plan and the size check only.
- **The byte bus changes cycle timing**, as it does on a whole die.
- **Timing is checked at Tiny Tapeout's 20 ns clock** unless you pass `--clock`. `info.yaml` asks the demo board for 10 MHz, or less when the period you pass is longer than 100 ns.
- **Review electrical limits on each build.** The two-tile multiplier can pass the template checks with a slow transition or an overloaded clock buffer. Studio shows the largest excess per category. Check the per-corner reports before using the tile.
- **Shuttle dates are not tracked here.** Fabrication lists three services with the price each one published and the day it was read. Check [tinytapeout.com](https://tinytapeout.com/) for the open shuttle on each process.

The project templates, the tile sizes and pin positions, the build configuration and the precheck are Tiny Tapeout's, under Apache-2.0. They are fetched at pinned revisions into `runs/deps/` and are not part of this repository. See [credits](THIRD_PARTY.md#shared-shuttle-export).

## Guard rings

The OTA layout from **Build & verify** has three body contacts. A block that sits beside other circuits also wants a closed ring of contacts around each device group. The rings collect stray substrate current before it reaches the devices and lower the risk of latch-up.

    uv run chip ring ota

`chip ring` draws the task's own layout from its current design and adds a p+ ring on the substrate around the NMOS devices and an n+ ring in a widened well around the PMOS devices.
Each ring is tied to its supply where a metal-1 drop of that supply already crosses it. Then the task's own Magic and Netgen checks run on the ringed layout. The task's files are not changed.

The shipped OTA was measured on 14 December 2026, before 0.3.0rc1.

| | Bare | Ringed |
| --- | --- | --- |
| Size | 39 um by 30.5 um | 40.835 um by 31.58 um |
| Design rule violations | 0 | 0 |
| Extracted capacitance | 67.6 fF | 73.2 fF |
| Layout against schematic | match | match |

The ring around the NMOS devices has 192 contacts and is tied to `vss` in 4 places. The ring around the PMOS devices has 86 contacts and is tied to `vdd` in 3 places. The step takes about 2 seconds.

The same step was run on 47 other sizings across the allowed width and length range. The rings added no violation in any of them.
In 21 of them the bare layout breaks the latch-up rule that every diffusion must be within 15 um of a body contact, because the body contacts do not grow with the devices. The ringed layout is clean in all 21.
In 16 of them the bare layout already breaks contact or via width rules, which happens for some lengths that are on the 5 nm grid but not on a 10 nm grid. The rings do not change that.

Results go to `runs/<task>/ring-<id>/`. The ringed layout is `ota.gds`, the bare one is `bare.gds` and the image is `ring.png`. The folder also holds the extracted netlists, the Magic and Netgen logs, and `ring.json` with both rings and the comparison.

Limits to know

- **Only the OTA task has a layout to ring.** The six smaller analog tasks are schematic only.
- **Performance is not measured again.** The ringed layout is checked for design rules and against the schematic. Its extracted netlist is written but not simulated.
- **Build & verify still uses the bare layout.** The rings are a separate result and do not enter a score, a checkpoint or a downloaded package.
- **SKY130 only**, with one ring per device type. Deep n-well isolation, double rings and rings around single devices are not drawn.
- **No analog pads.** Bringing an analog block to a pad still needs a custom die or an analog shuttle tile, which Silicø does not build.

## Adding a task

    uv run chip new-task analog/bias     # ngspice starter on SKY130
    uv run chip new-task digital/fifo    # Verilog starter with Icarus, Yosys and OpenSTA
    uv run chip eval bias                # the starter measures as written

The command writes `tasks/<domain>/<name>/` and never overwrites a task. Task names are unique across domains.
The `digital` domain gets the Verilog starter and every other domain the SPICE one. Use `--template rtl` or `--template spice` to choose.

| File | Purpose |
| --- | --- |
| `task.toml` | PDK, evaluator command and timeout, the objective and the limits. Also the names Studio shows in `title`, `short` and `hint`, a `[metrics]` table of plain metric names and a `[goals]` table of other objectives a run may pick. Each field is commented |
| `spec.md` | The brief a model reads, with the interface, the test conditions and what it may change |
| `design/` | The starting design. A run edits only this folder |
| `design/tune.json` | Optional. The numbers a sizing search may change, with their ranges. The SPICE starter ships one |
| `eval/` | The fixed evaluator. It runs in the container with the task mounted read-only at `/task` and writes `/out/metrics.json` |

`metrics.json` is a JSON object. The objective and every limit must be finite numbers in it. A missing one makes the trial invalid.
The RTL starter tests all 65,536 pairs on an 8-bit adder and repeats the test on synthesized gates. It rejects simulator calls in the design. The SPICE starter measures one corner, limits input current and accepts only its listed devices and dimensions. Review the interface, allowed parts, units and ranges in `eval/run.py` before adapting it. Existing tasks keep their original evaluator.
Replace the design, the testbench and the limits with your own, commit the task, then run `uv run chip loop <name> --agents local`.
Studio lists the task under **Examples** with **Check locally** and model runs. Guided trials and the layout flow cover the included examples only.
`uv run chip tasks --json` prints the same listing for scripts. A `task.toml` with a mistake is left out of Studio, and `chip tasks` names the field to fix.

### Sizing search

A sizing search tests numerical parameters within the ranges you specify. It runs without a model.
Name the numbers in `design/tune.json`.

```json
{"parameters": [
  {"name": "w1", "file": "bias.spice", "min": 0.5, "max": 20, "step": 0.05, "log": true},
  {"name": "wp", "key": "w", "on": ["XM3", "XM4"], "file": "bias.spice", "min": 1, "max": 40}
]}
```

- `name` must be assigned a number exactly once in that file, as in `.param w1=2` or `"w1": 2` in a JSON source.
- `key` with `on` ties matched devices. Each line that starts with a listed instance name gets the same value for that key.
- `step` puts values on a grid. `log` spreads them evenly by ratio, which suits widths and currents. Up to 12 parameters.
- In SPICE, pick parameter names the transistor models do not use. `lp` and `wl`, for example, break a SKY130 netlist.

`uv run chip tune <name> --evals 24` measures the starting design, sweeps the ranges, then searches around the best point. Candidates run side by side in separate containers, up to three at a time, one for every four CPU cores.
It prints the best values and the diff. It saves a report in `runs/<name>/tune-*.json` with the tool image ID, input hashes, limits, candidate values, failed checks and run IDs. Each ID identifies the directory with its log and measured metrics. The command leaves Git alone.

To repeat a search, keep the same files, image, `--evals` and `--seed`. Each batch proposes up to three candidates before getting feedback, even on a single worker. Use `--space <file>` for an external search space. Keep that file for the next run too.

Only `--apply` changes the design. It checks for edits to the task and sizing space before writing a better, passing design. If no design meets every limit, the search keeps the report, exits with status 1 and leaves the design unchanged.

[Compare against random sizing](docs/release/REPRODUCIBILITY.md#optional-follow-up-experiments) on three circuits using identical limits and budgets. Every failed attempt counts.

`uv run chip loop <name> --agents local --tune 12` sizes each model proposal with up to 12 evaluations before the keep or discard decision. The model may edit `tune.json` to change what is searched. A broken search space skips sizing for that trial and is noted in the history.
In Studio, a task with a search space shows **Size locally** beside **Check locally**, and **Run settings** gains **Sizing evaluations per trial**.

## Local workspace

Run `uv run chip ui` in the source folder and open `http://127.0.0.1:8765`.

**Files.** Add UTF-8 notes, data or text-based PDF excerpts that you trust. PDF import needs `pdftotext`. A folder name such as RF/References groups them. The library stores the extracted text only, up to 80 KB per file. Selected files, the prompt and `program.md` share a limit of 90 KB. The checkboxes decide what goes into the prompt. They do not restrict what a model's own tools can read.

**Limits.** The **Limits** tab adds required checks to that run. For the LNA and PA, `l_min_nh` measures the smallest inductor declared in the testbench. A required minimum fails if none is declared. This checks the schematic only.

**Requests.** Write your request in **Overview**. Drafts stay separate for each workspace and task while the page is open. **Run settings → Save profile** saves the prompt, selected files, limits, objective, providers, review policy and stop conditions on your computer. Read the full review before you start a model run. Later rounds also send new simulation results and history.

**Private projects.** Choose **+ Private project** for a separate library, profiles, starting designs and run history. The **Source** tab accepts one compatible netlist or RTL file up to 250 KB. The existing task interface and fixed evaluator still apply.

| What | Where it is stored |
| --- | --- |
| Private projects | `~/.local/share/chip-harness/studio/projects/<name>/` |
| Examples | `~/.local/share/chip-harness/studio/examples/` |
| Optional header artwork | `silico.png` and `nucleo.png` in `~/.local/share/chip-harness/branding/` |

Set `SILICO_STUDIO_DATA` to keep projects and examples in another folder, for example to try a new version on a copy. Provider sign-ins stay those of your own account. Older `runs/studio/` folders stay where they are.

### Checkpoints

Studio keeps a local Git repository for each job. After every completed evaluation or attempt, the loop saves a journal and updates `runs/<task>/HANDOFF.md` and `checkpoint.json` in that job. Studio jobs do not change this checkout.

Choose **Runs → Refresh → Review & resume** to check the saved revision, sources, rules, PDK, evaluator image, journal and handoff. A mismatch blocks the resume. Check the original inputs or start a fresh run.

**Read the providers, trial count and budget again before you resume.** Resume Studio jobs in Studio. A resumed run measures the saved design again and keeps the approved providers and limits. On the command line, use `--resume` on the same task and add `--allow-remote` again for hosted models. See [Control what you spend](#control-what-you-spend).

Use `uv run chip loop ota --resume --show-plan` to see the saved providers and remaining estimate without contacting them. Each approval adds up to the original batch size. Pass a smaller `--iters` to reduce it. Time and no-improvement counters restart. The estimate carries over. Check the active account and any provider defaults in the provider tool. If the account changes or the checkpoint predates these controls, start a new reviewed job.

The prompt includes up to 15 recent trials and 32 earlier rejected ideas. It skips repeated baselines, interrupted attempts and unavailable providers. Only the last 2,000 characters of an evaluator log can enter the next proposal. The checkpoint covers saved files. A provider may manage its own memory.

To test Silicø itself, install Gitleaks and Icarus and run `python3 -m unittest discover -s tests`. [Contributing](CONTRIBUTING.md) covers the optional simulation and layout suites and how to read skipped tests.

## Language

Silicø is written in English and has a Spanish option.

- In Studio, **Español** in the header shows the screens in Spanish and **English** switches back. The browser remembers the choice.
- On the command line, add `--lang es` anywhere on the line or set `SILICO_LANG=es`. Help, reports and messages are then in Spanish.
- The [README](README.es.md), [setup guide](docs/START.es.md) and [tutorial](docs/TUTORIAL.es.md) have Spanish copies. The task descriptions are in `docs/es/tasks/`.

Source files, logs, `--json` output and everything sent to a model stay in English, so a run measures the same in both languages.
In Spanish, a task description opens in Spanish with a button for the English text the model receives.
The phrases are in `harness/locale/es.json`, one file for Studio and the command line. Text with no entry stays in English.
`uv run python scripts/i18n-check.py` lists command-line text with no Spanish entry. `silicoUntranslated()` in the browser console lists what a Studio page left in English.

## Releases

Public Beta 1 is version 0.4.0b1. It is the first public beta and follows the private release candidate 0.3.0rc1. Studio shows the version beside its name, and `uv run chip --version` prints it. The [changelog](CHANGELOG.md) lists what changed. The [roadmap](docs/release/ROADMAP.md) lists ideas without dates.

To build a source archive, run `python3 scripts/package-source.py --check` and then `python3 scripts/package-source.py`. The ZIP and its SHA-256 file go to `runs/release/`.

If you use Silicø in research, use the [software citation](CITATION.cff). Record the version, archive checksum, task and evaluator hashes, image digest, seeds and [test protocol](docs/release/REPRODUCIBILITY.md).

## License and credits

Copyright 2026 Roberto Medina and Silicø contributors. Chip Harness is licensed under the
[Apache License, Version 2.0](LICENSE). See [third-party credits](THIRD_PARTY.md)
for the authors, upstream projects, pinned revisions and applicable terms.
The license for Chip Harness does not relicense external tools, PDKs or libraries.
