# From zero to a verified layout

[Español](TUTORIAL.es.md)

This page takes you from an empty computer to a routed, checked chip block with a GDSII file.
You need no model account and no chip design experience. The trials and the layout are measured on your computer with simulation tools. Nothing is fabricated.

The block is a 16 by 16 bit multiplier on the open SkyWater SKY130 process.
You will run four design trials, keep the best one, build its layout and download a verified archive.

| | |
| --- | --- |
| Time | About six minutes of computing on an Apple silicon computer once the tools are installed. The first download depends on your connection |
| Disk | 11.5 GB for the tool image, plus about 0.4 GB for the run and the build |
| Computer | Four CPUs and 8 GB of memory for Docker. Tested on macOS with Apple silicon |
| Cost | No provider is called, so there are no provider charges. The download uses your connection |
| Result | A ZIP with the design, the routed GDSII, the reports and a manifest of hashes |

New to the words? In Studio, **Guide → Glossary** defines PDK, DRC, LVS, GDS and the rest.

## Look at a recorded run first

With Python 3.11 or newer you can see the same four trials before you install anything else. Run this from the project folder.

```sh
python3 -m harness ui
```

Open http://127.0.0.1:8765/#welcome and choose **Read a recorded run**. These numbers were measured earlier and come with Silicø. Nothing is simulated on your computer, and a recording cannot be built or downloaded. If `python3` is too old, use a newer one by name, such as `python3.11`. Press Ctrl+C in Terminal before you go on, because Studio uses the same port in step 2.

### Optional first simulation without Docker

If you have Icarus Verilog, run `python3 -m harness demo` from the same folder. It compiles two small frame buffers and uses one testbench for both. The faulty buffer should fail 60 checks. The corrected buffer delivers 250 frames, rejects 419 and clears two during resets. You can also choose **Simulate a buffer → Simulate both versions** in Studio. [See the source and explanation](release/RTL.md). The multiplier exercise below uses separate tools.

## 1. Install four tools

| Tool | Why | macOS | Linux |
| --- | --- | --- | --- |
| [Git](https://git-scm.com/) | Records each kept change | `brew install git` | `sudo apt install git` |
| [uv](https://docs.astral.sh/uv/) | Runs the Python side | `brew install uv` | See the uv page |
| [Docker](https://www.docker.com/) | Runs the chip tools in a container | Docker Desktop | [Docker Engine](https://docs.docker.com/engine/install/) |
| [Gitleaks](https://github.com/gitleaks/gitleaks) 8.24+ | Stops secrets from reaching a model | `brew install gitleaks` | See the Gitleaks page |

Tell Git who you are. You only do this once.

```sh
git config --global user.name "Your Name"
git config --global user.email you@example.com
```

Then check the computer. This installs and downloads nothing.

```sh
bash scripts/start.sh --check
```

Each line reads `ready` or `missing`, with the command that fixes a missing one. Repeat until only the simulation image is missing. The check then ends with **Almost ready**.

## 2. Start Studio

```sh
bash scripts/start.sh
```

On macOS you can open **Start Silico.command** instead.
The first start asks which tools to install. Choose **1**, all chip tools. This tutorial needs them for synthesis and layout, and the smaller choice cannot run it. The download is 11.5 GB and holds the simulators, the synthesis and layout tools and the process kits. If it stops, run the same command again.
When the address appears, open http://127.0.0.1:8765/#welcome in a browser. Studio only listens on your own computer. If the port is in use, run `SILICO_PORT=8865 bash scripts/start.sh` and use that number in the address.

## 3. Run four trials

1. Choose **Run four trials here** on the start page. The **Guided trials** dialog opens with **Multiplier** selected.
2. The dialog checks Git, Docker, the image and Gitleaks. When every line is ready, choose **Run four trials**.

Studio measures the starting design, then four variants. Each variant splits the multiplication into slices of a different width and adds a register between the slices and the final sum.
Every design goes through the same fixed steps in a container with networking disabled. They are a testbench, synthesis to SKY130 cells, the same testbench on the synthesized gates and static timing.
The five measurements took about 30 seconds on the Apple silicon reference computer. The page marks them as **Live run**.

## 4. Read the result

The **Runs** tab shows one row per design.

| Design | Score | Verdict |
| --- | --- | --- |
| Starting design | 62.41 | Starting design |
| 6-bit slices | 57.59 | Kept |
| 8-bit slices | 63.45 | Discarded |
| 10-bit slices | 54.20 | Kept |
| 7-bit slices | 52.40 | Kept |

- The score is cell area in µm² times the shortest clock period in ns, divided by 1,000. Lower is better.
- A design must first pass the limits. The testbench has to pass and the result has to arrive within 8 clock cycles. A passing design always beats a failing one.
- **Kept** means the design passed and beat the best so far. **Discarded** means it measured worse. Hover the word for the reason.
- Open a row to see every measurement and the exact change to the source.

The better score has a price. The next table compares the starting design with the 7-bit one.

| Measurement | Starting design | 7-bit slices |
| --- | --- | --- |
| Cell area | 9,062 µm² | 10,128 µm² |
| Shortest clock period, before layout | 6.89 ns | 5.17 ns |
| Clock cycles until the result | 1 | 2 |

The score is 16% lower because the clock can be faster, while the area grows by 12% and the first result takes one more cycle. Both designs accept new numbers on every cycle. If you need the result after one cycle, set that limit first.

With the same tool image your scores should agree within 0.1%, with the same trials kept. Three repeated runs on the reference computer agreed. [Benchmarks](release/BENCHMARKS.md) has the full comparison, and [Reproduce the measurements](release/REPRODUCIBILITY.md) says how to check yours.

## 5. Build the layout

The trials used synthesis estimates. Now place and route the kept design for real.

1. In **Runs**, choose **Build layout**. The **Layout** tab opens with this run selected.
2. Keep the clock period of 20 ns and choose **Build & verify**.

The build re-measures the saved design first. A design that changed since the run cannot be built.
Then it places the cells, routes the wires, extracts the parasitics and runs the checks. They cover design rules (DRC) in Magic and KLayout, layout against schematic (LVS) in Netgen, antenna rules, and setup and hold timing across process corners with the extracted wires.
It also simulates the routed gates against the same testbench.
This took about five minutes on the reference computer.

If the build fails, **Download the files, not verified** gives you the log and what it left. No verified ZIP is offered.

## 6. Inspect it

The **Layout** tab shows the routed block.

- Drag to pan and use **+** and **−** to zoom. **Fit** returns to the whole block.
- Turn layers on and off. Click a cell to see its name.
- **Measure** gives the distance between two points in micrometres.
- Red rectangles mark design rule errors. A passing build has none.

The reference build of 30 December 2026 gave these results.

| Measurement | Value |
| --- | --- |
| Block size | 0.197 mm by 0.207 mm, 0.041 mm² |
| Design rule errors, Magic and KLayout | 0 |
| LVS, routing and antenna errors | 0 |
| Slew, fanout and capacitance errors | 0 |
| Setup slack at 20 ns | 3.22 ns |
| Hold slack | 0.105 ns |
| Verified ZIP | 17 files, 3.5 MB |

These figures come from one Apple silicon computer. Every error count must be zero on yours too, and both slacks must be positive. The slack figures have not been compared across machines.
The layout was built and checked for a clock of 20 ns. The 5.17 ns of step 4 is an estimate without wires, not a clock that this layout has shown.

## 7. Download the verified ZIP

Choose **Download verified ZIP**. It holds the design source, the fixed test, the routed GDSII, the results and `manifest.json` with the measurements and a SHA-256 hash of every other file. `README.txt` has the Docker command that repeats the test without Studio.
Studio only offers the download when every check passed and the files still match their hashes.

## What you have, and what you do not

You have a block that is placed, routed and clean under the open SKY130 rules, with timing checked on the extracted wires.

You do not have a chip ready for fabrication. This block has no pad ring, no seal ring, no package and no foundry signoff. `chip die` builds and checks a whole die around a digital design on GF180MCU, and `chip shuttle` writes and builds a Tiny Tapeout project for a shared shuttle. Both are experimental and submit nothing. See [Whole-die build](../README.md#whole-die-build) and [Shared shuttle export](../README.md#shared-shuttle-export). The gate simulation uses zero-delay cells. Power, heat and behavior on silicon were not measured. Treat the result as a checked block, and say so when you share it.

## Next steps

- **Change the design with a model.** Choose **Examples → Multiplier**, write a request, then **Review & run**. A hosted model receives the design files and uses your account quota, so read the review before you approve it. See [Use your own provider accounts](START.md#use-your-own-provider-accounts). To keep the design on this computer, use a [local model](START.md#use-a-local-model).
- **Set a size limit.** In **Limits**, apply a footprint such as 1 mm by 1 mm. Candidates that do not fit then fail. See [Set a physical limit](START.md#set-a-physical-limit).
- **Try an analog block.** **Guided trials → Analog OTA** follows the same steps for an amplifier, with a matched layout and extraction.
- **Bring your own block.** `uv run chip new-task analog/bias` writes a working starter. See [Adding a task](../README.md#adding-a-task).
- **Work from a terminal.** `uv run chip eval mul16` measures the current design. See [Use the command line](START.md#use-the-command-line).
- **Solve a problem.** The guide lists the usual messages and what to do. See [If something goes wrong](START.md#if-something-goes-wrong).
