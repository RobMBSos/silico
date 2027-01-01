# Silicø · first experiment

[Español](START.es.md)

On macOS, open **Start Silico.command** in the extracted folder. Alternatively, run this from the extracted folder or the project root.

```sh
bash scripts/start.sh
```

Setup checks Git, uv, Docker and Gitleaks first. It then prepares the local Python environment, offers the missing simulation tools and opens Studio on your own computer only. When no tools are installed it asks which ones you want.

| Choice | Size | What it covers |
| --- | --- | --- |
| **1** All chip tools | 11.5 GB, downloaded | Digital, analog and RF designs, and every layout |
| **2** Circuit simulation only | 0.5 GB, built on your computer in a few minutes | Analog and RF without layout |
| **3** Later | No simulation tools | Projects, the recorded run and the guide. Add tools from **Tools → Packages** |

For unattended setup with all chip tools use `bash scripts/start.sh --yes`. It downloads the 11.5 GB without asking. When Studio is ready, open [Getting started](http://127.0.0.1:8765/#welcome) or open a new project. Use a machine with at least four CPUs and 8 GB available to Docker.

The tested host is macOS on Apple silicon. On Linux only the unit tests, the client tests and the readiness check have run. A Linux host driving Docker, an Intel Mac and Windows with WSL 2 are not tested yet. The [installation matrix](release/INSTALLATION_MATRIX.md) lists what was run on each system and what was not. Use a trusted machine and trusted inputs.

If macOS refuses to open **Start Silico.command** because it cannot check the developer, use the command above in Terminal. The file is not signed.

## Contents

- [Choose how to start](#choose-how-to-start)
- [Prerequisites](#prerequisites)
- [Find your way in Studio](#find-your-way-in-studio)
- [Start with a design request](#start-with-a-design-request)
- [Projects and designs](#projects-and-designs)
- [Start from a design](#start-from-a-design)
- [Research a design](#research-a-design)
- [Run without a provider](#run-without-a-provider)
- [Set a physical limit](#set-a-physical-limit)
- [Silicon photonics](#silicon-photonics)
- [From the selected design to GDSII](#from-the-selected-design-to-gdsii)
- [Use your own provider accounts](#use-your-own-provider-accounts)
- [Reproduce the RF check](#reproduce-the-rf-check)
- [Use the command line](#use-the-command-line)
- [If something goes wrong](#if-something-goes-wrong)

New here? [From zero to a verified layout](TUTORIAL.md) walks through one complete example on a single page.

## Choose how to start

| Way in | What happens | What you need | Cost |
| --- | --- | --- | --- |
| Recorded run | Shows four multiplier trials measured earlier. Nothing is simulated | Python 3.11 or newer | None |
| Guided trials | Measures four predefined changes on your computer. No model takes part | Git, Docker, Gitleaks and the tools | No provider charges |
| Local model | A model on your computer proposes changes and the same tests measure them | The same, plus a local model server | No provider charges |
| Hosted model | A provider's model proposes changes. Your design files go to that provider | The same, plus a signed-in provider CLI | Uses your account quota and may be billed |

To read the recorded run first, start Studio from the source. This needs no Git, uv, Docker or Gitleaks and downloads nothing.

```sh
python3 -m harness ui
```

Open [Getting started](http://127.0.0.1:8765/#welcome) and choose **Read a recorded run**. Studio labels it **Recorded example, not a live run** and shows its date and tool version. A recording cannot be built or downloaded. A run measured on your computer is labeled **Live run**. If your `python3` is older than 3.11, use a newer one by name, for example `python3.11`. Press Ctrl+C in Terminal to stop Studio.

A hosted model never starts by itself. Studio shows what will be sent and waits for your approval, and the command line asks for `--allow-remote`. [Security and privacy](release/SECURITY_AND_PRIVACY.md) lists everything that can leave your computer.

**This is a preview.** The multiplier and the OTA are the two examples repeated from start to finish for this release. [Benchmarks](release/BENCHMARKS.md) has their numbers and trade-offs. Treat the RF amplifiers, photonics, radar plan, your own Verilog, whole dies and shuttle tiles as experimental. Every result is a simulation or a check of a layout file. Nothing here was measured on a fabricated chip.

## Prerequisites

- Install [Git](https://git-scm.com/), [uv](https://docs.astral.sh/uv/), [Docker](https://www.docker.com/) and [Gitleaks](https://github.com/gitleaks/gitleaks) 8.24 or newer. On a Mac with Homebrew, use `brew install git uv gitleaks` and start Docker Desktop.
- Configure your own Git name and email so Git can record accepted changes in isolated local repositories. Studio needs a Git identity available outside the source checkout. Set it with `git config --global`. A name given only in `GIT_AUTHOR_NAME` does not reach the runs. When none is set, Git may guess one from the account and name of your computer. The check then says **guessed**, and the history of each run keeps it.
- Give Docker at least four CPUs. Each test asks for four, and Docker refuses to start it with fewer. On native Linux with a regular Docker engine, Silicø runs the tools as your account so you can keep the files private. With rootless Docker, user mapping or a root account you may see a warning about write access. See the [installation matrix](release/INSTALLATION_MATRIX.md).
- Run `bash scripts/start.sh --check` to check prerequisites without installing packages or downloading images. It prints one line per tool, ready or missing, with the exact command that fixes each missing one. A missing image gives a nonzero result and names the choices of the setup. After setup, `uv run chip doctor` repeats the check and adds the optional tools. On a new Mac, `git` counts as missing until the command line tools of Apple or another Git are installed. To include optional lab tools, run `bash scripts/start.sh --lab`. These downloads have separate terms listed in [the credits](../THIRD_PARTY.md).
- The first setup needs a connection for the Python environment and the tools. Without one, and with Python 3.11 or newer on the computer, choose **3** and Studio starts straight from the source. Saved projects, the recorded run and the guide work. Simulations need the tools. Silicø itself needs only Python, so `python3 -m harness doctor` can replace `uv run chip doctor`, and the same goes for the other commands.
- Studio uses port 8765 and literature review uses 8766. If another program has the port, setup says so before it installs anything. Choose another one with `SILICO_PORT=8865 bash scripts/start.sh`, or with `python3 -m harness ui --port 8865`. The addresses in this guide then change too.

## Find your way in Studio

**Simulate a buffer → Simulate both versions** runs the bundled files directly with Icarus Verilog, without Docker, Git or a model. From the source root, `python3 -m harness demo --json` gives the simulator version, source hashes and both measured outcomes. Your own Verilog and the full steps below run in the chip tools container.

Try [the frame buffer](http://127.0.0.1:8765/#frame) to see a test catch a bug. Choose **Load faulty buffer → Test it**, then **Load corrected buffer → Test it**. The first run fails 60 checks. The corrected buffer delivers 250 frames, rejects 419 and clears two during resets. Look for 671/671 checks, five starting states and 19 output bits checked twice. Each inversion tests whether the bench catches a wrong bit. With the full tools installed, choose **Build the layout** at 50 MHz. This exercise keeps its own draft and history. **Back to my Verilog** returns to yours. See [the complete exercise](release/RTL.md) for what the timing and electrical checks mean.

- **Guide** in the header opens four short pages. **Start here** offers the ways to begin, with and without an account. **The five steps** explains the loop and where each step lives. **Glossary** defines terms such as PDK, DRC, LVS and corner, with a search box. **What is shared** lists what stays on this computer and what a model run sends.
- Open the guide directly at [http://127.0.0.1:8765/#how](http://127.0.0.1:8765/#how). It is static text. Opening it never calls a model or a simulator.
- Example designs show a numbered strip under the tabs with Source, Limits, Run, Results and Layout. RF examples end with Export. The current step is highlighted and **Next** moves on. A tick on Run means a run is saved. A tick on Results means the run has a passing design.
- In **Runs**, each row reads **Kept**, **Discarded** or **Starting design**. Hover the word for the reason. The chart marks kept trials with a mint circle and the rest with an amber diamond. A dashed line shows the starting design. A finished run ends with a box that says what it reached and the one step that follows. If a limit was missed, it says by how much and names the closest trial.
- In **Limits**, each row shows the metric code and its plain name, for example `pm_deg` and Phase margin.
- Private projects keep their own hints in place of the strip.
- **Español** in the header shows Studio in Spanish and **English** switches back. A task description then opens in Spanish, with a button for the English text the model receives.

## Start with a design request

Open **New project** and describe your goal in your own words. Try “Design a 10 GHz VCO. Compare two bias currents and explain the tuning range.” Project name is optional. A name alone creates an empty project. You can change the model or open setup without losing your text.

1. Studio checks your words against its installed experiments locally. **Change** shows compatible tests grouped by domain. A project category only organizes the **Projects** page. It does not choose a simulator. Numbers in your words become limits of the test. “16-bit multiplier at 250 MHz” asks for a clock period of at most 4 ns. The page shows how it read each number and names those that the test does not measure.
2. **Help me write this** asks what is still open before you send anything. It names the circuit, lists each number that its test can check with what it means, and points at words such as “low power” that have no number. An empty box keeps the limit that is there. **What matters most?** sets the objective, so the best version is chosen by that number. You see the request it will write and choose **Use this request**. No model is asked. If the goal is vague, you can also add the missing function, target or process in the clarification field and click **Add**. For a PLL and VCO, select the block to test first or choose **Concepts only** for a system proposal. If a target is outside the template, such as a 2.4 GHz VCO, Studio explains the mismatch. It can still propose concepts without measurements. A circuit with no test of its own, such as an ADC, a temperature sensor or a bandgap, offers **Start from its parts**, with one design for each part. Those with a test can be simulated at once. The others start as briefs, and the test of each part does not prove the whole circuit.
3. Choose **Continue** to save the project locally. In **Assistant**, **Attach** selects project files, uploads documents, creates notes or copies a file from another project. **Copy & attach** includes the copy in the current selection. Remove a chip to exclude it from the request. A child created from a proposal can include its parent request and selected option. Remove the parent chip to leave that context out.
4. Choose **Review request** or **Review concepts**. Check the experiment, provider, optional evidence and complete message. The matching rules can miss unfamiliar wording and complex specifications. Confirm the test actually covers your goal. Close to edit without sending. **Simulate the installed circuit now** needs no model and no review. It tests the installed circuit with its starting numbers, and once more with one input moved, on this computer. An oscillator or a mixer starts the same way when the request names one frequency.
5. **Design and test** requests two alternatives, validates numeric controls, runs compatible local tests and returns summaries to the provider for interpretation. **Generate concepts** requests two untested alternatives. Calls use your account quota. **Stop after this step** lets the current step finish. A track shows the steps of the request, which are to design two options, test A, test B and compare. Keep Studio running. The report is saved privately under the design.

The assistant varies parameters within existing templates. The available tasks depend on the installation. Unsupported requests get concepts and suggested experiments without a simulated result. Local checks use the evaluator’s actual limits and the numbers read from your request. **Limits** lists both, and you can change yours there. A request can also choose some test conditions, such as the load of the two op-amps and the current of the reference. **Where it stands** shows each condition of the request next to the one that the test used. Your limits and objective stay with the design after a reload. No proposal replaces your starting source.

### Model setup

Choose **Model setup** in the assistant and expand a provider. Studio reuses a list for up to three minutes. After updating a CLI or installing a local model, choose **Refresh models** to read the list again immediately. After changing accounts, choose **Refresh status** first. Refreshing a list does not install software, download weights or send your design.

The project remembers the provider you chose when you created it. You can switch providers for a design in this tab. The browser remembers the model and reasoning setting for each provider. If a saved choice disappears, select another or choose **Reset**. A resumed optimization keeps its saved settings. Provider defaults and aliases can change upstream. Record the exact model ID when available, the tool version and the saved design for a repeatable comparison.

- **Codex** uses the model catalog reported by your local CLI. Studio offers supported reasoning levels from Low through Max, including High and Extra high.
- **Claude Code** shows examples from the installed CLI's model option and its listed effort levels. Your account may offer different models.
- **Gemini** lists the variants returned by Antigravity. Pick the variant with the desired effort.

The assistant time limit is per model call. The default is 2½ minutes. Increase it to 5, 10 or 15 minutes for longer reasoning if needed. When a call runs out of time, the page offers to send the same request again with the next longer time. Higher effort may use more quota. Check the selection in the review before starting.

### Read a saved report

Choose the design in the sidebar. **Where it stands** opens first and explains the design in plain words. It covers what you want, how many versions were tested, what was found, what each input does, what is not known yet and one thing to do now. It is worked out from the saved tests of the design, without a model. When a design meets every limit, it lists what the test does not see, such as other supplies, noise or transistors that differ. The limits and the circuit of your last test judge every version, also the older ones, and versions of another circuit are counted apart. When the last run failed, **Test again** repeats it with the same numbers. The request, recommendation and next draft stay next to the circuit or proposed stages on a wide screen. On a phone, use **See design**. The report menu switches between saved runs. You can inspect older runs while a test continues. **View active run** returns to the ongoing test. In-progress draft text and the last design you visited in each project stay in this tab until reload. In a project, a strip under the tabs says where the design stands. It counts the requests made and the points tested, says whether one meets every limit, and shows the layout stages when the design has them.

Choose A or B. **Ask about A** or **Ask about B** uses a separate reviewed question without starting a design run. For another iteration, type into **Next request**. The selector shows which option to include, both options together or no prior report. **Ask for a change to A** and **Ask for a change to B** fill in a suggested request. An experiment that the model suggested is at the foot of **Where it stands**. It is optional, and the page says so when those values were already tested.

### Choose what to do with a result

Open **Summary** and select A or B. **Compare options side by side** shows changed inputs and the first few available measurements. The earlier report link takes you back to the selected parent when the report records one. The report selector retains all saved rounds.

- **Ask for a change to A** or **Ask for a change to B** opens an editable draft with the selected option and its available test summary. Review the request before starting a new model call.
- **Simulation** or **Results** shows the local test. An interpolated value is an estimate between simulated samples. Block checks cover only their listed conditions. For the LNA and the PA, **Frequency response** sweeps the option at the nominal corner, with the other option dashed. The sweep runs from 0.5 to 12 GHz for the 10 GHz circuits and from 1 to 41 GHz for the 24 GHz amplifier. A measurement with a limit sits on a scale with the limit, the allowed range and the other option's value, and reads **Passed** or **Failed** as the evaluator decided.
- **Change numbers and test** retests the selected inputs and your edits under the same conditions in a new local report. This comparison uses no provider. For the VCO, keep the target fixed and change the capacitor or tail current. For the 10 GHz LNA you can change the three inductors, the two transistor widths, the bias resistor and the output capacitor. The 24 GHz LNA uses emitter counts in place of widths and adds its load resistor. For the PA you can change three inductors, the two transistor widths, the bias resistor and two capacitors. A point already tested on the same setup keeps its saved measurement and is not simulated again. **Manual simulation** opens the separate study workbench.
- **Search locally** tests 24, 48 or 96 points on this computer with the same fixed test and no model call. It sweeps the allowed ranges, steps around the best point and then changes one input at a time. Most of those steps go where the points already tested say that the missed limits are met. The result says whether the limits can be met with these inputs, how close the best point comes and what each input moves. Points already tested are not tested again. A search is not a proof. For each missed limit it also gives the best value reached with every other limit met, which is the limit a tested point could pass. **Tested points against two limits** draws every point on two measurements of your choice, with the corner where both limits are met shaded. Click a point to keep its inputs on screen.
- **The verified example** · When an LNA or PA option misses a limit and the example of that test meets them all, **Summary** puts both circuits side by side. It shows the missed measurements, the parts that differ and which of them the inputs here cannot change. **Start a design from the example** opens a new design with that circuit, ready to check here or to give to a model that can edit all of it. Your design stays as it is.
- Under **Results**, **Start from the transistor** simulates the input transistor of the 10 GHz LNA or PA on its own. It gives gm, gm/Id, current density and fT at the current the option draws, and in narrower and wider devices at the current the power limit allows. It is advisory and changes no test. The model receives these figures with the next request. The library notes **Method/Start from the device** and **RF/Amplifier from one transistor** ask a model to reason this way when you select them. It also gives, at the middle of the band, the lowest noise figure any source impedance can give (NFmin), the source impedance that gives it and the most gain of the transistor alone, and draws fT, gm/Id, NFmin and gain against current density. A cascode can give more gain than the single transistor, and inductor loss takes some away.
- **Chip to chip**, under **Results** for the LNA and the PA and on **RF results** of a verified build, simulates 200 chips with the statistical models of the IHP kit, where transistors, resistors and capacitors vary together. It says how many chips meet every limit, the spread of each measurement, the kind of part that moves it most and the corner that set the fixed result. For the LNA it also says which part makes the noise. It runs at 27 °C and the nominal supply, keeps the coils exact and leaves out differences between two devices of one chip. It is advisory, and the fixed test still decides. The model receives the result with the next request from that option. For the analog circuits on SKY130, such as the LDO, the comparator or the op-amps, it simulates 100 chips where equal transistors differ a little, which the fixed test does not do. When too many of those chips miss a limit, **Search locally** offers **Leave room for the differences between chips**. The search then aims inside that limit by twice the spread that the chips showed, and the fixed test still decides what passes. When clearly more chips of the version it found pass, the page carries on with that one. **Coils on the chip**, on **RF results** of a verified LNA or PA, replaces the assumed coils by shapes of the IHP kit. openEMS solves the fields of each one, at 5 to 20 minutes the first time, and the same fixed test runs again with the result. When a limit is missed, a local search sizes the parts and the coils again, aims a little inside each limit, and the new coils are solved too. The saved ZIP holds the circuit, each coil, the S-parameters of the whole amplifier at each corner and the test ready to repeat. Coils under 0.1 nH are short wires that the layout sets, so they stay as assumed. Coupling between coils and the wires between parts are not included.
- Work that runs on this computer shows a card with a bar, a percentage, the time so far against earlier runs, the steps and the log. This covers **Build & verify**, the **Fabrication** steps, a running request and the chip check. The percentage comes from how long the same work took before, so the first run of a kind shows time and steps only. **Stop** ends a build.
- In the request review, **How far Studio goes on its own** adds a local search after the two options are tested when neither meets the limits, and lets one approval cover up to three rounds. From round 2 the request is the model's own suggestion, sent without a second review. The rounds stop when a point meets every limit.
- **Summary** warns when no tested point meets every limit after four different points on the same setup. It lists each limit with the best value seen, names the inputs that were never changed, and says so when every input was changed and a measurement barely moved. The model receives the same list with the next request, so it does not repeat a tested point.
- **Break into blocks** turns a concept's proposed signal path into editable child briefs. Check the names and remove any that are just signal labels. These new designs still need implementation and testing.
- **Use in system** adds the selected version to the current project's draft. It does not launch a test or contact a model.

### Compare designs on one sheet

- **Examples → Reference flows → [SRAM cell concepts](http://127.0.0.1:8765/#sheets)** compares planar, FinFET, GAA and CFET concepts for a 6T SRAM. Toggle routing and labels. Dimensions are illustrative and carry no process or density claims.
- **Assistant → Design sheet** compares the options in a saved report. The VCO uses the circuit and simulated sweep. The LNA and PA use the circuit and their measurements. Other designs show proposed stages and available measurements or calculated curves. An untested concept has no measurement trace.
- **Layout → Design sheet** opens a build with saved GDS preview geometry. Pick another build of this design for comparison. Move **Detail X** or **Cut Y** to position the magnified window. The dashed line intersects the polygon layers at the same relative height in each build. The layer chart shows lateral coverage, including annotations. It gives no material thickness or electrical connectivity information.
- **Layout → Look at the chip** shows a verified OTA or digital layout, also one of the Verilog page, three ways. You can open a die shot, a cut through its layers along a line you move, or a 3D page with the layers pulled apart. [LithoView](https://github.com/AuroralDiffraction/LithoView-GDS-Renderer) draws them on this computer. They are renderings, not photographs, and they check nothing. The 3D page saves as one file that opens without Silicø. LithoView comes with the package of drawing and 3D viewers.

Zoom in for detail or use **Fit** to compare rows. **SVG** and **PNG** save the complete drawing locally, including the displayed settings, identifiers and results. Check the contents before sharing.

### Open a file of your own

- **Tools → [S-parameter viewer](http://127.0.0.1:8765/#sparameters)** opens a Touchstone file with one to four ports. Every curve shares one dB axis. Move over the chart to read all of them, click to leave a marker, drag to zoom. Type the band to shade it. For two ports it reads the gain peak, the 3 dB bandwidth and where each port stays below −10 dB. A Smith chart shows the reflection at each port, with the impedance and the series coil or capacitor at the frequency under the pointer. **Compare with** adds a second file as dashed curves, with a table of the largest and the average difference per curve.
- **Tools → [Spiral inductor calculator](http://127.0.0.1:8765/#inductor-calculator)** gives the inductance of a square, hexagonal or octagonal spiral from its turns, diameter, track and spacing, or lists the coils that give the inductance you want. It uses the modified Wheeler expression. The Q counts only the track resistance, so check a chosen coil with a field solver.
- **Tools → [Circuit simulator](http://127.0.0.1:8765/#netlist)** simulates a circuit of your own. Paste a SPICE netlist, open a netlist or an xschem drawing (`.sch`), or start from an example. Choose the kit (SKY130, IHP SG13G2, GF180MCU or ideal parts only), the corner or all five, and the temperature. It runs the operating point, a DC sweep, the AC response, a transient or noise with ngspice, in a container without network. The result has the curves, gain and bandwidth, and the current, gm, fT and state of each transistor. **Corners and mismatch** runs the same circuit at 45 conditions (five corners, three supplies, three temperatures) or as 100 chips with random variation. SKY130 describes the spread from chip to chip only for some exact transistor sizes. With any other size, only the transistors of one chip differ from each other, and the page says so. It checks your limits and marks the worst case. **Save to a project** keeps the circuit, its settings and its results as a design. **Draw schematic** draws the netlist with the optional aispice tool. Nothing is uploaded and no model is called.
- **Tools → [Transistor explorer](http://127.0.0.1:8765/#transistor-explorer)** sweeps the gate voltage of one transistor for up to six lengths and draws gm/Id, intrinsic gain, fT and current density. Enter two of gm, gm/Id and current to get the width, and **Check this size** simulates it. **Keep for AI requests** adds that transistor, with its numbers, to the next request for a design on the same kit.
- **Tools → [Packages](http://127.0.0.1:8765/#tools)** installs and removes the large tools one by one. The list has chip tools (11.5 GB), circuit simulation (0.5 GB, enough for analog and RF without layout), photonics (2.3 GB), drawing and 3D viewers, pad ring and Tiny Tapeout. In Terminal, `uv run chip packages` lists them, and `install` or `remove` with a name does the same. Projects and results stay.
- **Tools → [Layout viewer](http://127.0.0.1:8765/#layout-viewer)** turns a GDSII or OASIS file from your computer in 3D.

A file opened under Tools stays in the browser. It is not uploaded and joins no project. The fixed demonstrations are under **Examples → Reference flows**.

### Explore a schematic

In **Assistant**, open an option and choose **Circuit** or **Design**. Select a symbol in the VCO, LNA or PA diagram or a stage in the proposed signal path. On these three, the arrows and component menu also work, and changing options keeps the same part in view. These diagrams are fixed drawings of the circuit the test uses, filled with the values of the option. **Draw schematic** draws any analog or RF netlist exactly as written, with the optional aispice tool and no model. Find it on **Source** for the starting design, on **Runs** for the design a run kept, and beside a candidate's source in **Assistant**. Use it when a model has rewired the circuit. Under the LNA and PA drawings, **Signal path** shows the way the signal travels as moving dots. Values in amber differ from the other option. With reduced motion set in the system, nothing moves and numbers change at once. The OTA schematic has selectable transistors. In **System**, click either endpoint of a connection to inspect its block.

Selecting a part displays local information without calling a model. New signal paths can include model-proposed explanations. Use **Ask about this part** to enter a question or choose an example. **Review question** shows the exact message, including any selected measurements, the limits and the description of the test. Only **Send question** uses provider quota. Questions do not run simulations or edit designs. You can include the last exchange in a follow-up. Reloading or closing the tab clears this temporary conversation. On a tested option, a part that owns an input shows its value in a box. Change it and choose **Simulate this change** to test the option and the edited one with the same local test, with no model call.

For a completed Assistant option, **Draft this check** turns a suggested verification step into an editable request. Review it separately before sending. A suggestion may require tools beyond the current testbench.

### Assemble and verify a system

Open **System** from the project sidebar. Describe the goal, then choose **Add block** to select a version from this project, another project or the available RF example builds. **Add project designs** fills empty slots, preferring a verified build, then a tested option or experiment, then a concept or brief. Check the versions before saving. Use **Add block** again to replace an individual selection.

Connect a source and destination and name the signal. Click either end of a connection to inspect the selected version. For digital buses, expand **Compare digital bus widths** to enter both widths before connecting. For example, a 64-bit scheduler output and a 32-bit shader input will produce a mismatch. This check compares declared values only. A complete GPU still needs RTL, protocol tests and timing verification.

**Save version & check** records a local snapshot of the goal, connections, block identifiers and summaries in the destination project. Unsaved drafts last for this page session. Each save creates a new version. **Verification** lists untested links and available checks. **Run local checks** runs only the named checks. Referenced source artifacts must still be available and unchanged.

- **PLL → VCO** uses the **Tune** link. Select one simulated PLL and one simulated VCO. Studio checks the sampled locked-loop step, including overshoot and the final target, against the VCO tuning sweep. It estimates the corresponding voltages by interpolation. This does not establish lock acquisition, jitter or closed-loop stability.
- **Connected RF** has no test in this release. It would need the 5.8 GHz amplifiers and antenna switch, which the public source does not include. You can place the 10 and 24 GHz amplifiers in a system, but the links between them are plans.
- Other links are plans. No netlist is generated from arbitrary signal names. Neither a saved diagram nor successful individual checks imply a complete system simulation.

Use **Ask assistant** on a saved version to review interfaces, identify missing blocks and propose additional links. Review the exact goal, summaries, connections and available results before sending. The call uses the selected provider's quota. Suggested links require a separate action to add to your draft. Save again to check the revised system.

### Plan a whole system from one sentence

Write on the start page what the system must do, for example “Model a continuous-wave radar that separates a heartbeat from breathing in a simulated signal.” When Studio recognizes the request it offers **Plan the system**. **Examples → Heartbeat radar** writes that request for you. Today it recognizes one system, a continuous-wave radar that reads breathing and heartbeat. The plan is experimental. No model is called and nothing is sent.

The **Plan** tab of the project holds the specs, which you can change, a comparison of frequencies, the blocks with the limits that each one must reach, and a full test. A block takes the measured values of the newest tested design in the project, or of the verified example. A block without a transistor test is taken at its limit, and the page says which. **Design this block** opens a design with those limits already written in the request and shown on its **Limits** page. You can ask that design for more than the plan needs. A tighter number in a later request becomes a limit too. The oscillator is tested for its tuning range and its phase noise. Name the frequency and try “10 GHz radar for heart and lungs”. Without one, the plan starts at 5.8 GHz, where this release has no amplifier test and holds both amplifiers at their limits. At 10 GHz the plan uses amplifier sweeps from 9.925 to 10.075 GHz. Power and mixer readings apply only at the tested carrier. At 5.8 and 10 GHz the mixer is tested for its conversion loss and for an upper bound on its flicker corner. At any frequency the baseband amplifier is tested for its gain and its noise at 1 Hz, and the converter for its useful bits. When a design has several versions, the plan uses the one its own page recommends and names it. A saved test keeps the list of versions it used and says when the plan has moved to another one. When a design of another project already passes the test of a block, **Use a copy** brings it here with its results. If you change the frequency later, the plan offers a new design for it and keeps the old one. The plan also lists any number in your sentence that it could not use.

**Test with 100 simulated people** follows the echo through every block, with its noise, channel errors and converter, and reads the two rates from the result. It also repeats the test with a perfect receiver, so you can see whether better blocks would help. The people sit still and alone. The simulated people are adults at rest. When the request names a baby, they are babies at rest, with 30 to 60 breaths and 100 to 160 beats per minute, and **Who is measured** in the specs changes it. The chest motions start from values measured on adults, so check them for a baby. It is a design check and not a medical validation. At 10 GHz every block of the plan has a transistor test. Studio draws no layout for the RF blocks yet.

## Projects and designs

- **Organize** · The sidebar shows one level at a time. At the start it lists **Projects**, **Examples**, **Tools** and your recent projects. Inside a project it shows only that project. **← All projects** goes back and the menu under it switches project. **Projects** shows every project as a card. Search by name or category, or pick a category. Use the **•••** menu of a project to rename, duplicate or delete it, move it, add a favorite or return to automatic grouping. A deleted project waits under **Deleted projects** at the end of the page, where **Restore** brings it back. Use **Categories** to create or rename a custom category. Automatic grouping uses the name first, then the first recognizable design. Moving a project changes its label only. The project's own page lists its designs with how far each one got and what comes next. A project that started as a plan opens on the plan.
- **Designs** · Add several designs or use **+** beside one to add a child block. Its **•••** menu renames or deletes a design, and **Deleted designs** brings it back. Project files are shared. Each design keeps its own source overrides, profiles, runs and builds. **Earlier runs & sources** opens project data from before named designs. The **Examples** section and reference tools remain separate.
- **Experiments** · Check the stated conditions before selecting a testbench. This binds the design to that experiment. For a different testbench add another design. A brief with no matching simulator can still hold research, references and sub-blocks. The research-only launcher does not run experiments.
- **Reusable settings** · In a supported circuit design choose files and apply limits, then open **Run settings → Use files and limits for new designs**. Only future designs bound to that testbench in the same project start with those selections. Review every selection before sharing. Numerical checks come from **Limits**. Files and prompts are guidance.

### Guided and Free modes

Both modes open a design in **Assistant**. **Guided** keeps the main tools visible. You can still go directly to Manual simulation for a local experiment without a provider. **Free** shows all available tabs, including source and layout tools for supported model experiments. Switching keeps your current work in place. The browser remembers the mode.

Saved papers appear under **Papers** (Research in Free mode) and **Files** throughout the project. Choose **Reuse saved files** to copy a document from Examples or another project without uploading again. Copies stay local. Model experiments remember checked files separately for each design. Check the selection before sharing. Manual local simulations use numerical inputs alone. Assistant requests use the evidence you check.

### Four local studies

Try “Design a 10 GHz VCO” and choose **Run VCO sweep**. The test covers 4.5 to 7.5 GHz and the band around 10 GHz. The first successful simulation attaches the experiment to the design. Check the target in GHz. A single frequency in GHz or MHz can prefill it. Editing the target estimates tank capacitance for a 1 nH inductor and roughly 256 fF of device capacitance per side. You can override this estimate. From 9.925 to 10.075 GHz the tank uses 0.65 nH per side, a 24 µm pair with six fingers each and a varactor with five sections. Start at 225 fF and 1 mA. At 10 GHz this gives 9.820 to 10.247 GHz and −88.25 dBc/Hz at 100 kHz.

The cross-coupled pair and varactor use IHP SG13G2 models in ngspice. At 27 °C and the typical corner, the circuit has a 0.9 V supply, lumped inductors with 3 Ω series resistance, ideal fixed capacitors and an ideal tail current. Nine transients sweep 0–1.2 V control. A short pulse excites each tank. Rising differential zero crossings during the last 4 ns give the frequency. The target voltage is interpolated between samples. Use the chart menu for the differential waveform at each voltage. When the target is inside the range, Studio also measures the **phase noise** 100 kHz from the carrier at the target. It pushes the running oscillator with small pulses at 24 moments of its cycle, reads how much each one shifts the phase, and combines that with the noise of the transistors, the coils and the varactor. The ideal tail current adds none, so a real one will be noisier. For one noise source, a simulation with random current gave the same result within 0.3 dB. This experiment omits unassisted startup, layout parasitics and corner verification.

Try “Sweep an NMOS transistor” and open **Manual simulation**. Set width, length and drain voltage, then **Run DC sweep**. The Docker EDA image provides ngspice and the IHP SG13G2 LV NMOS model. The TT sweep at 27 °C grounds source and body and steps the gate voltage from 0 to 1.2 V. Inspect drain current, numerical transconductance or gm/Id. The ratio is omitted below 1 pA.

Try “Design a 10 GHz passive mixer” and choose **Test mixer**. Four IHP SG13G2 NMOS switches compare a 5.8 or 10 GHz echo with the carrier. The test sends small pulses at 48 moments of a carrier cycle and reads how much of each one reaches the output. That gives the conversion loss, the output noise from 0.1 Hz and an upper bound on the flicker corner. It simulates one channel at 27 °C and the typical corner, with a 50 Ω source and a 10 kΩ load on each side. Noise of the carrier, carrier leakage, mismatch and wiring are outside the test.

At 10 GHz, use 24 µm switches, 1 V peak to peak, 0.65 V bias and 1 pF. A 0.5 ps step, 1 ps pulse and 48 phases give 2.9375 dB loss and a 2.0641 kHz flicker bound. We halved the step, halved the pulse width around the same center and doubled the phases, first separately and then together. The combined run gave 2.9343 dB and 2.0447 kHz. All changes stayed below 0.0032 dB and 1% in the bound.

Try “Design a baseband amplifier” and choose **Test amplifier**. The test is the first stage after the mixer. It has a pair of IHP SG13G2 PMOS transistors with two load resistors, fed from 120 Ω a side like the mixer output. One run gives the gain, the noise at 1 Hz, where the chest moves, and the noise at 100 kHz. The stage after it, the removal of the fixed level and mismatch are outside the test. Try “Design a dual-slope converter” and choose **Test converter**. The test converts seventeen steady levels on transistors, adds the noise of the amplifier, the comparator and the resistors, and gives the useful bits at 50 samples a second. The logic and the references are ideal. It takes up to a minute.

Try “Study a 2.4 GHz PLL” and open **Manual simulation**. The defaults use a 40 MHz reference and a divide-by-60 feedback path. **Simulate step** evaluates the linear, locked type-II second-order response with a PI zero. It reports sampled 2% settling after a small frequency step. It cannot predict acquisition, transistor behavior, jitter or phase noise. **Add five PLL blocks** creates individual briefs. These do not drive the behavioral model.

These studies take inputs from their parameter fields. They save results locally per design and offer CSV and JSON downloads. None invokes a provider. Studio also includes circuit templates such as the fixed-band 10 GHz LNA. A different band or technology needs its own compatible testbench.

## Start from a design

Choose a workspace and design. On a phone, open the design menu just below the logos. **Overview** shows your current objective, a prompt box and the latest run. A prior result can use different settings. **View run** opens the saved settings and trial history.

- **Source** shows the starting design, and its selector opens the version that each run kept. **Files** adds optional reference notes. **Limits** sets the objective and mandatory checks. Choose **Set up run** to return to the prompt.
- Write a request of up to 8,000 characters, then select the model and iteration count. **Review & run** shows the instructions and inputs before you authorize **Start run**. Every iteration receives the request. This is a design experiment, so use **Limits** for numerical requirements that must hold.
- **Run settings** contains saved profiles, stopping rules and independent review. Prompt drafts live in the current page. Saving a profile or starting a model run stores the prompt locally. A model run shares the selected context and task with its providers. Keep credentials out of prompts and files.
- **Check locally** tests the current source with its limits. **Guided trials** runs predefined examples with their own settings. Both ignore model prompts and selected notes.

## Research a design

For literature review alone, open **Silico Research.command** on macOS or run `bash scripts/start.sh --research`. This uses Python 3.11+ or uv and skips Git, Docker and simulation downloads. Install Gitleaks 8.24+ for online searches and AI assistance. Local text import works without it. Research opens on port 8766. Use Ctrl+C in Terminal to stop it.

1. Open **Find papers**. Pick a circuit and its technology. For a different process or an unsupported circuit, select **Other circuit or technology · research only**. Independent studies have no evaluator. Their selections stay separate from the simulation draft.
2. Describe the targets, test conditions and what to compare. For example, choose the 10 GHz power amplifier on IHP SG13G2 and ask to compare output matching networks at 1.2 V. Use **Limits** for measurable pass criteria such as minimum output power. The text of a study cannot change a testbench, enable a new PDK or enforce a numerical limit.
3. Edit the search box. **Copy brief to search** copies the brief locally. **Search Crossref** sends the visible terms to Crossref for up to eight journal and conference records. Use public terms only. No account is needed for this search. **Suggest keywords with AI** sends the displayed topic and a keyword instruction to the first selected provider after confirmation. This uses quota. You can edit the suggestion before searching. When a record comes back without an abstract, Studio asks OpenAlex for it by DOI and labels it. Only the DOIs are sent. A reference saved as a citation only shows **Look for an abstract** when you open it. Only its DOI is sent to OpenAlex, and the result is saved as a new reference after you review it.
4. Optionally choose **Shortlist with AI** to rank up to three matches from the actual results. This sends only the displayed query, titles and ranking instruction to the selected provider and uses quota. Open the DOI to verify each source. A citation alone establishes no circuit performance. When supplied, an abstract is labeled and limited to 3,200 characters. **Review & add** lets you trim it or add notes. No publisher PDF is fetched automatically. Observe any applicable sharing restrictions. A paper you have saved shows **Added to your references** in the results and offers **View saved reference** in place of adding it again.
5. For your own document choose **Add PDF or text**. Studio extracts text locally with Poppler (`brew install poppler` on macOS), or accepts pasted text. Import reads the first 100 PDF pages, up to 11 MB of input and 1 MB of extracted text. Check symbols, units and tables against the original. Add the page number, select a passage and choose **Keep highlighted text**. Save up to 80 KB per reference. Allow 90 KB total for the program, instructions and all selected material.
6. **Save study as text** downloads the current brief and selected references locally. Unsaved study drafts last for this page session. Saved references remain in the workspace library. On a supported task choose **Use as design request**, then review the model inputs. Saved profiles remember file selections. In Files, deselect anything you do not want sent. Local checks and guided trials ignore references.
7. Runs identify sources by number in the instructions and report. The model is asked to cite influences in its hypothesis. Check its reasoning and the simulation results yourself. A model may overlook a source or misread a paper.

## Run without a provider

1. Open [your first experiment](http://127.0.0.1:8765/#demo), or choose **Run four trials here** on the start page. The introduction checks the environment before enabling **Run four trials**.
2. Follow the SKY130 multiplier through simulation, synthesis, a second simulation of the synthesized gates and static timing. The four local variants register partial products in 6, 8, 10 and 7 bit slices. They are predefined. The tools measure each result on your machine.
3. The trace shows the selected design and rejected proposals. Expand a trial to inspect the metrics and source diff. The score is cell area in µm² times estimated period in ns divided by 1,000. Lower is better. The reference went from 62.41 to 52.40. The better design uses more cell area and takes two clock cycles instead of one, so check area and latency separately. [Benchmarks](release/BENCHMARKS.md) has the full comparison.
   No Docker yet? The same dialog always offers **See a recorded run**. Those four trials were measured earlier and come with Silicø. Nothing runs on your computer.
4. **Download best design** exports the circuit after the checkpoint verifies and the design passes. The ZIP also holds the test, its limits, the measurements with their log, a report of each change tried with its reason, and the command that repeats the test without Studio. It excludes the prompt, the answers of the model and the Git history. Read the files before sharing them.

## Set a physical limit

In **Limits** for MUL16, OTA, MZI or WDM4, optionally select **1 mm × 1 mm** or enter dimensions, then **Apply footprint**. Width and height are independent maxima in millimetres. An optional area cap uses mm². These constraints become part of the reviewed task and saved profile. They apply to reviewed runs, not the fixed first experiment.

With a physical limit, the multiplier evaluator routes each valid SKY130 candidate using LibreLane and OpenROAD and reads the rectangular DIEAREA from the routed DEF. It checks the fixed orientation. An over-limit candidate fails the specification. An absent or failed route cannot pass. The default floorplan is sized automatically at 40% core utilization. A 1 mm square is a ceiling, not a request to fill the whole square. Routing can take minutes and produce large intermediate files.

The boundary covers the routed block. It excludes any extra pad ring, package, scribe lanes or clearance you might need. This is not tapeout signoff. The separate IHP lab layout describes a different implementation. Synthesized cell area (`area_um2`) and OTA gate area are only estimates of component area. The matched OTA uses the GDS bounding box. The RF amplifiers have no automated fit check.

## Silicon photonics

1. Install the optional image with `uv run chip packages install photonics`. The Docker build sends only its recipe. Evaluations use a separate container with networking disabled. Rebuilding the image can change its ID and invalidate older checkpoints.
2. Choose **Guided trials → Photonics MZI → Run four trials**. Each trial changes the difference in path length between the two arms of a Mach–Zehnder interferometer. This guided run uses fixed inputs and no provider.
3. For a custom run, use **MZI → Limits**. Set pass and stop wavelengths between 1500 and 1600 nm, at least 0.25 nm apart. Set path tolerance from 0 to 100 nm. Return to **Overview → Check locally**. A footprint cap, if applied, covers the complete GDS bounds including recognition layers.
4. **Runs** plots nominal transmission. SAX evaluates the GDSFactory circuit netlist with UBC models at 0.25 nm intervals and at both exact targets. Scoring uses minimum contrast and maximum pass loss across the nominal length and two path offsets. This three-point check is not a continuous tolerance guarantee.
5. For a passing checkpoint choose **Build layout → Build & verify**. Inspect the mask and download the GDS, circuit netlist, spectrum CSV, splitter outline, flux results and manifest. KLayout reads back the mask and checks the waveguide loop. Meep checks forward flux on both outputs of one Y junction at 20 and 30 pixels/µm. The displayed percentages divide each output by their sum at the finer grid.

Meep samples the exported polygon on a 2D grid without subpixel averaging, using a Gaussian Hz excitation and assumed core and cladding indices of 2.8 and 1.444. This is a relative split check. It cannot determine absolute insertion loss or validate the complete device. The spectrum is a compact-model prediction. Foundry DRC, optical LVS, 3D electromagnetic validation and fabrication qualification remain outside this example.

### WDM4 · Four-channel passive chip

After installing the photonics image, select **Examples → WDM4 → Guided trials → Run four trials**. Studio evaluates a baseline and four predefined combinations of three arm differences. Select **Build layout** on the passing checkpoint and then **Build & verify**. Open the [WDM4 view](http://127.0.0.1:8765/#wdm4) to return to the local result. This link never starts a run.

The 900 × 740 µm outline is specific to this example. An optional width, height or area cap rejects a die that does not fit. The input feeds three cascaded interferometers arranged as a two-stage tree. The right edge has a short reference, CH1, CH3, CH2, CH4 and a long reference from top to bottom. Reference paths are separate circuits for estimating propagation loss. Labels refer to the waveguide ends of the gratings. Fiber placement requires additional alignment information.

Select a channel or move the wavelength slider to read all four nominal outputs. The plot spans 1540–1560 nm in 0.05 nm steps. It clips at −50 dB while the numeric readouts retain deeper nulls. **Fiber to fiber** includes the two UBC TE grating models. **On chip** divides out their modeled transmission. Isolation compares the intended output to the strongest other output at the same input wavelength.

The headline results use 108 samples. Each of four channels is evaluated at center and ±0.1 nm, at the nominal design and eight combinations of ±10 nm errors in the three path differences. The export includes both netlists, GDS, port map, nominal sweeps and the individual samples in `corners.csv`. The GDS readback checks the outline, clearance, connected port groups and loop counts. The circuit uses SAX compact models. Full-chip electromagnetic simulation, fabrication rules, optical LVS, thermal drift and yield are outside this test.

### WDM4 · Simulate light

Open **Simulation** on a passing WDM4 checkpoint and choose **Simulate light**. This optional local build uses the same photonics image and needs no model login. The [simulation view](http://127.0.0.1:8765/#light) opens saved results. Expand **New simulation** to select another checkpoint or rerun. Ordinary layout builds skip the field solves.

- **Full circuit** shows nominal on-chip transmission. Select **All four** to follow each carrier to its intended port, or select a single wavelength and compare all outputs. **Replay** animates the direction of travel with illustrative timing. Bends connect layout ports schematically. Brightness follows modeled amplitude. Δφ is the lower arm phase relative to the upper arm at each combiner. A separate cascade of the same PDK models must agree with the SAX network at every output across all 401 wavelengths within 0.0001 dB.
- **Y splitter** and **MMI coupler** show 2D Meep simulations of individual polygons read from the GDS. The assumed core and cladding indices are 2.8 and 1.444. Only the upper MMI input is driven. The percentages divide the flux through each output monitor by the sum of both outputs. They measure relative balance and cannot establish absolute transmission.
- **3D waveguide** and **Mode profile** show horizontal and transverse slices from a 3D Meep simulation of a straight 5 µm test section. The 500 × 220 nm silicon strip uses constant indices of 3.48 in silicon and 1.444 in oxide. MPB solves the fundamental TE-like mode at each carrier. These mode indices describe the test section only. The circuit still uses the PDK models.
- Select a carrier to view its signed field over an optical cycle or the normalized squared magnitude of that field component. Each map has its own scale. The simulation ZIP adds the component outlines in `optics.json`, circuit paths in `routing.json` and complex Fourier samples in `fields.json`. These exploratory component studies do not establish mesh convergence or full-chip performance.

The compact model normalizes the MMI response over the supplied wavelength grid. All tolerance samples now use the same 1540–1560 nm sweep as the nominal plot, so insertion losses can differ slightly from older builds.

## From the selected design to GDSII

1. Choose **Guided trials → Analog OTA**. The default experiment tries four matched input and mirror sizes. No footprint is applied by default. Each candidate must stay at or below 60 µW and deliver at least 12 MHz unity-gain bandwidth alongside the baseline checks. Clear the checkbox for schematic evaluation only. In the reference comparison, which scored schematics, the figure of merit rose from 839.1 to 906.2 and gain and phase margin fell. With the extracted capacitance of the layout it was 874.0.
2. For your own design, use **Source** to import compatible source into a private project. Set the objective and limits, then choose **Overview → Check locally** for one evaluation without sending files to a provider. The original task rules still apply. The selected notes are guidance for provider runs. Only the evaluator can establish pass or fail.
3. Choose **Runs → Build layout** on a passing checkpoint. Verify the source ID. The build rechecks that checkpoint, copies its design and uses the installed evaluator in a fresh container with networking disabled. It retains the saved limits and adds any extra limits currently selected. A changed design, invalid checkpoint or failed verification blocks export.
4. Inspect the result under **Layout**. Select layers, click a device or cell, drag to pan, and use **Measure** to pick two points in micrometres. Choose a previous build to overlay it in pink at the same origin. Red rectangles show available DRC markers. Digital previews show top-level routing and cell extents. Use the complete GDS for cell internals. When a build fails, **Download the files, not verified** gives what it left, with its log, to find the cause.
5. **Download verified ZIP** includes the task snapshot, selected physical outputs and a manifest of measurements and SHA-256 hashes. The archive excludes the context library, provider responses, Git history and private settings outside the task. Review your own sources and applicable PDK terms before sharing. Builds stay under the workspace's local `builds/` directory. Budget several hundred MB per digital implementation.
6. To check a saved digital or OTA layout offline, keep the command Studio shows after the download. It includes the ZIP’s SHA-256. Run it from your Silicø source folder. The [verification guide](release/REPRODUCIBILITY.md#verify-one-layout-export) also explains how to compare two runs.

### Analog and mixed-signal checks

Open [OTA → Circuit](http://127.0.0.1:8765/#ota) to inspect the six devices including the bias reference. Select a transistor for its width, length and pin connections. Choose the starting netlist or a verified build. Other imported topologies remain readable under **Source**.

[3D layout](http://127.0.0.1:8765/#ota-3d) uses the selected verified GDS geometry or the latest available verified build. Check the build selector to see which version is displayed. Drag to rotate, toggle layers and adjust the spacing. The vertical scale and thicknesses are illustrative. Use **Layout** for two-dimensional measurements and the full mask list.

The layout generator handles the supplied six-device topology, including bias, with mirrored input and load pairs. Use the original names and connectivity, simple numeric widths from 1 to 48 µm and lengths from 0.5 to 2 µm on a 5 nm grid. Both devices in a pair must have equal dimensions. Magic checks the generated GDS and extracts device geometry and capacitances. Netgen checks connectivity, device properties and pin agreement. The extracted netlist omits routing resistance. GDS fit alone cannot establish electrical performance.

AC scoring uses the worst result across five process corners at 27 °C and two additional TT temperatures, all at 1.8 V. Add up to eight TT temperatures and an optional TT supply point at 27 °C between 1.6 V and 1.8 V exclusive of the upper bound. These extra checks supplement the fixed tests. The final build compares schematic and extracted responses under the same conditions.

Choose 2–100 mismatch samples. Each uses an independent ngspice process with a reproducible seed from 101 upward, the TT mismatch model at 27 °C and 1.8 V. The observed fraction checks the electrical limits. Set a minimum pass percentage to enforce it. Zero leaves it advisory. The interval assumes independent Bernoulli trials and describes this simulation model. Small runs cannot establish production yield.

The 3-bit flash test drives seven instances of the extracted OTA with ideal reference voltages at TT, 27 °C and 1.8 V. ngspice sweeps 820–980 mV in 1 mV increments. Icarus Verilog checks thermometer words and encodes them. All eight codes must occur monotonically. This static, one-way test omits sampling dynamics, comparator timing, noise and the layout of the complete ADC.

### Digital checks

The multiplier, the CRC register and the population count have this layout. For the multiplier, an optional clock target in **Limits** enables full implementation during the search. With only dimensions specified, trials stop after detailed routing. **Build layout** runs the full flow in either case. The period defaults to 20 ns and cannot exceed a saved clock limit. The benchmark score still uses synthesis estimates. The physical checks use the routed design, parasitic extraction and timing across process and interconnect corners.

The flow requires clean Magic and KLayout DRC, Netgen LVS, routing, antenna, fanout, slew and capacitance checks, nonnegative setup and hold slack and matching RTL and gate testbench latency. Gate simulation uses functional cells with zero delay. Static timing uses SPEF. These block checks do not certify a complete chip for fabrication. **Tools → [Digital circuits](http://127.0.0.1:8765/#verilog)** does the same for a circuit of your own. It is experimental. Paste or open its Verilog and a testbench that [reports completed and planned checks](release/RTL.md#write-a-testbench-verdict) on one line such as `SILICO_RESULT PASS 40/40`. Set **Planned checks** to catch an early finish with a smaller total. Then choose the clock and SKY130 or IHP SG13G2, and **Test it** simulates it, turns it into gates, simulates the gates and measures the fastest clock before layout. **Build the layout** places and wires it and runs the physical checks and the testbench again. When the first layout has errors it can try one repair. It keeps the better layout and the results of both. The finished layout says in plain words what it means and what you can do next. **Look at the chip** shows a map of where your registers, the logic and the buffers sit, and the die shot, the cut and the 3D page. You can see the signals over time, go back to an earlier version and save everything with a README. **Ask a model to write it** uses one call, shows the message first, and never replaces your files until you take the new ones. When the last test passed, the same button reads **Ask a model to check it** and asks for mistakes that the testbench does not catch. A PASS is worth what the testbench checks. [From RTL to a checked layout](release/RTL.md) has an example with a deliberate fault. A request such as “SPI slave with four registers” offers this page.

## Use your own provider accounts

Choose **Model setup**. The panel links each official CLI, shows its login command and checks local sign-in. On macOS choose **Sign in with Terminal** or copy the displayed command into your own terminal. Complete sign-in there, then refresh. Never paste passwords or access tokens into Studio. Use **Use this provider** for a single account. An optional connection test uses quota. Choose **Alternate all three** to rotate Claude Code, Codex and Gemini through Antigravity, or select a single provider. Set the number of proposals. Review the selected context, task and limits before starting. To use a different account, open a signed-in provider in **Model setup** and choose **Switch account**. Terminal signs out with the official tool and starts its sign-in again, where you pick the other account. Then choose **Refresh status**. Without Terminal, run the two displayed commands yourself, for example `agy logout` and `agy login`. Switching waits until no run is active.

Private projects live under `~/.local/share/chip-harness/studio/`. Starting a model run sends the task sources, evaluator, selected notes and incremental context to the selected providers under their respective accounts. The CLIs run with local user access. Use only inputs and tools you trust. Never attach credentials or confidential material without authorization. Gitleaks looks for likely credentials before anything is sent, but it cannot recognize a confidential design. The local demo uses no provider. Studio does not need a database or API key file.

The time per trial includes the proposal and evaluation. Provider amounts remain unknown until you enter them from your account under the trial details. Enter USD charges for every attempt to see a total. Recorded charges are local annotations, never sent to the model. The fixed demo incurs no provider charges. CPU or electricity costs are excluded.

New runs start with a single proposal. Account checks read the official tools’ local status. When the Claude tool supplies an email and workspace, Studio shows a masked identity and stores a local fingerprint for comparison at resume. Other tools may expose no identity. Verify the account and billing arrangement in the provider tool. Unknown quota and price remain unknown. Three proposals with independent review can invoke the provider tools up to six times. Each invocation may involve multiple requests.

A provider failure pauses new proposals. Studio classifies common usage, rate and sign-in errors without recording the diagnostic text. If review is unavailable the proposed change stays unaccepted. Resolve the cause and choose **Runs → Review & resume**. A passing starting design can coexist with zero completed AI proposals. Resume requests one more batch. It does not retry the pending candidate or reset the spending estimate.

### Longer experiments

Use **Stopping rules & review** to bound a run by 1–500 iterations, elapsed time up to 1,440 minutes, a passing objective target or a number of trials without improvement. Use **Stop after this trial** to finish the current attempt. Resume checks the saved design again. The clock and the no-improvement counter restart. The CLI and container timeouts respect the remaining time. Setup and cleanup can add time. Keep Docker and the computer running.

With two or three providers, independent review sends the candidate, diff, instructions and results to the next provider. Only an explicit approval permits promotion. Rejection, timeout or unavailable review leaves the selected design unchanged. Additional calls consume quota. The **Runs** tab provides a downloadable experiment report with measured results, remaining failures and the decision history. Resumed runs retain the same context and recent decisions.

### Spending cap

Open **Run settings → Stopping rules & review**. Choose **Estimated USD limit for this run** and **Estimated USD per proposal or review**, or leave both at zero to limit only the call count. One proposal is the default. The approval button shows the maximum number of hosted calls for this batch.

**One call means one launch of a provider tool.** It may make several requests and consume many tokens. Set a limit with the provider. Silicø cannot check the price, remaining quota or actual bill. A local model uses no hosted calls. Assistant requests, connection tests and other tools are separate.

A proposal with independent review starts only when the estimate covers both calls. A review counts only if attempted. The run reserves each call before dispatch, so failures and interruptions still count. Under **Runs**, enter the actual total for a trial if you know it. The higher of the estimate and that entry counts toward the limit. A new job has its own count.

**Review & resume** shows the amount counted and the remaining estimate. The same providers, explicit model settings, review rules and spending limit apply. Check your account in the provider tool, especially if it does not expose an identity. A provider's default model may change. A detected account change requires a new job. Older checkpoints without saved permissions support inspection and verified exports. Use a fresh reviewed run to continue from them.

### Use a local model

Choose **Local model · this computer** to use a server on this machine. Install [Ollama](https://ollama.com/download), run `ollama serve`, pull a local chat model, then open **Model setup** and refresh. Silicø rejects models tagged `cloud`. A server can forward other requests or keep logs. Check its settings and the selected model before sharing a design.
A local model has no tools, so Studio sends it the design and evaluator files in the request and applies the files it returns under `design/`. Expect weaker proposals than from the hosted models. See [Local model](../README.md#local-model) for other servers.

## Reproduce the RF check

The RF examples are experimental. In Examples, choose the low-noise or power amplifier at 10 GHz, or the low-noise amplifier at 24 GHz. This release has no 5.8 GHz amplifiers or antenna switch. The oscillator and mixer studies and the reference inductors can still use that frequency. The coils assume a peak Q near 10 for comparison. With X equal to the reactance at the design frequency, the series loss is X/20 and the parallel resistance is 20X. Q falls above the band. Layout and coil extraction are still needed.

Both 10 GHz starting circuits pass all five fixed corners. In **Chip to chip** at 27 °C, 149 of 200 LNAs and 162 of 200 PAs passed. The LNA usually missed gain or DC power. The PA missed output power or DC power. These simulations include process variation in the transistors, resistors and capacitors. They keep the coils fixed and omit mismatch between devices on one chip. The 24 GHz LNA uses bipolar transistors and a 2.0 V supply. Its worst corner measures 20.5 dB of gain and 2.34 dB of noise figure, and 200 of 200 chips passed.

1. Choose **Guided trials** and select the LNA at 10 or 24 GHz or the PA at 10 GHz. The starting design and four trials use the same local testbench. The first trial repeats the tuned circuit and the others change one element each. No provider account is required.
2. Open **RF results → Recheck & export** on a passing checkpoint. **Frequency response** sweeps the design from 0.5 to 12 GHz, or from 1 to 41 GHz for the 24 GHz amplifier, at the nominal corner and reads the gain peak, the 3 dB bandwidth and where each port stays below −10 dB. Move over the chart to read every curve, click to leave a marker and drag to zoom. **Inside the band, by corner** shows the 61 scored frequencies from 9.925 to 10.075 GHz, or 101 from 24.0 to 24.25 GHz, for the corner you pick. The table shows each corner’s worst values, which can occur at different frequencies. At 10 GHz the LNA must reach 15 dB gain at no more than 3 dB noise figure and 2 mW. The PA must deliver 0 dBm from −10 dBm of input with no more than 3 mW. At 24 GHz the LNA must reach 18 dB at no more than 3 dB and 20 mW.
3. **Download verified ZIP** includes the circuit, evaluator, manifest, CSV and 50 Ω Touchstone files. The amplifiers include a small-signal stability sweep of 1,991 points, or 1,000 points up to 100 GHz at 24 GHz. PA power and efficiency use the final 20 cycles at 10 GHz with −10 dBm available input.

These examples have no RF layout, extracted passives, DRC or LVS. The coils are assumed until you solve real shapes with **Coils on the chip**.

The inductor study is separate from the amplifiers and needs all chip tools. Choose **Inductor simulation → Run mesh study** or run `uv run python -m harness.mesh`. It simulates two IHP reference inductors. The output under `runs/mesh/` includes the solver files, logs and a report. It compares the final two of three meshes per solver at 5.8 GHz. The initial screening thresholds are 2% for openEMS L, R and Q and 0.1 dB for Palace S magnitudes. Solver warnings or missing measurements require review. The solvers use different reference structures and port definitions. Neither result represents measurements on fabricated silicon.

## Use the command line

The commands below run from the project folder. After setup use `uv run chip`. With Python 3.11 or newer and no Python environment, `python3 -m harness` takes the same commands. Simulations still need Docker and the tools.

```sh
uv run chip doctor                             # ready or missing, with the fix for each item
uv run chip tasks                              # every task with its PDK, objective and limits
uv run chip eval mul16                         # measure the current design, no model
uv run chip loop ota --agents local --iters 5  # a model on this computer proposes changes
uv run chip log ota                            # the experiment history
uv run chip audit ota                          # specs the score does not cover, advisory only
uv run chip die mul16                          # pad ring, seal ring, fill and whole-die checks
uv run chip shuttle crc32                      # a Tiny Tapeout project, tile built and prechecked
uv run chip ring ota                           # guard rings around the analog layout, DRC and LVS
uv run chip compare                            # models side by side: kept trials, gain, time, cost
uv run chip new-task analog/bias               # start your own task from a working template
uv run chip tune bias --evals 24               # size the numbers in design/tune.json, no model
```

`uv run chip --help` prints this workflow. `eval`, `tune`, `audit`, `die`, `shuttle` and `ring` call no model.

### Run a model loop from the terminal

`chip loop` asks a model for changes and commits improvements to the `auto/<task>` branch. It needs Gitleaks, a Git checkout of its own and no uncommitted changes. The downloaded ZIP has no Git history, so create a local repository once. Studio does not need this step.

```sh
git init
git add .
git commit -m "Start from the Silico source"
```

Choose **one** of these examples in a clean checkout. Use a separate workspace for a different run of the same task.

```sh
uv run chip loop ota --agents local --iters 5
uv run chip loop ota --agents claude --allow-remote --iters 3 --budget 1 --call-cost 0.40
```

The first command stays on this computer if the local server does not forward requests. The second shares source, evaluator and earlier trial results with the selected provider. With a 1 USD estimate at 0.40 USD per invocation it stops before the third call. Your bill may differ. Without a positive pair of estimates on the command or in the task, hosted runs require `--calls-only`. That option limits calls per approval without a USD limit. Never use `--budget 0`.

Read the terms without contacting a provider with `uv run chip loop ota --resume --show-plan`. Resume the local job with `uv run chip loop ota --resume`. For the hosted job, review what you are sharing and add `--allow-remote` again. Omitted settings come from the checkpoint. Each approval adds at most the original number of proposals. A smaller `--iters` applies to just that batch. The remaining spending estimate carries over. Changing providers, price or cap requires a new reviewed job. The optional database also needs `--postgres` each time.

Resume a Studio job from **Runs → Review & resume** in Studio. If a terminal run stops after a source change, inspect `git status` and `git log -1`. The last commit can contain a trial that the journal did not save. Keep the original folder. For a fresh run, unpack the verified source ZIP into another empty folder, copy only the design changes you have reviewed and repeat the local Git setup above. Leave `runs/` in the old folder.

The history of a loop is saved in `runs/experiments.jsonl`. A copy in Postgres is optional. Set `DATABASE_URL` in your environment or in `.env`, install the extra and add `--postgres`. This sends metrics, hypotheses and design changes to that server. For a remote server add `?sslmode=verify-full` to the address.

```sh
uv run --extra postgres chip loop ota --agents local --postgres --iters 5
```

### More commands

**Examples** also lists eight smaller SKY130 circuits, from a five-transistor OTA to a CRC-32 register. They offer **Check locally**, model runs, **Size locally** for the analog ones and **Try known structures** for the population count and the CRC. See [Tasks](../README.md#tasks).
A new task appears in Studio under **Examples** after a page reload. See [Adding a task](../README.md#adding-a-task) for the files it contains.

- `chip tune` tries values for the numbers a task names in `design/tune.json` and reports the set that measures best. It calls no model and writes nothing unless you add `--apply`. In Studio the same search is the **Size locally** button, shown for tasks that ship a search space. See [Sizing search](../README.md#sizing-search).
- `chip audit` measures specs a task does not score, such as slow-corner timing for the multiplier and noise and supply rejection for the OTA. The result is advisory and never changes which design a run keeps. See [Audits](../README.md#audits).
- `chip die` is experimental. It puts a digital design inside a pad ring, a seal ring and fill for one wafer.space GF180MCU slot and checks the whole die. Run `uv run chip packages install ring` once first. A full build takes about 16 minutes, and `--plan` shows the pad plan in under a minute. See [Whole-die build](../README.md#whole-die-build).
- `chip shuttle` is experimental. It writes a Tiny Tapeout project for a digital design, builds its tile and runs Tiny Tapeout's precheck on it. Run `uv run chip packages install shuttle` once first. A tile takes two to four minutes, and `--plan` writes the project in seconds. See [Shared shuttle export](../README.md#shared-shuttle-export).
- `chip ring ota` is experimental. It adds guard rings around the NMOS and PMOS devices of the OTA layout and runs design rules and layout against schematic on the result, in about 2 seconds. See [Guard rings](../README.md#guard-rings).

After a digital die or tile build, open **Verify this package offline**. Keep the SHA-256 separately. The [first command](release/REPRODUCIBILITY.md#verify-a-die-or-shuttle-package) reads the reports with Python alone. The [second](release/REPRODUCIBILITY.md#replay-a-trusted-pin-test) runs the pin test again in the original local Docker image. Use it only with Verilog you trust.

None of the three fabrication commands submits anything. A shuttle or foundry runs its own checks, and those decide. In Studio the same steps are buttons on the **Fabrication** tab of an example. See [Fabrication in Studio](../README.md#fabrication-in-studio).
Add `--json` to `eval`, `log`, `tasks`, `doctor`, `tune`, `compare`, `audit`, `die`, `shuttle` or `ring` to read the result from a script. Add `--lang es` anywhere on the line, or set `SILICO_LANG=es`, for help, reports and messages in Spanish. `--json` output is the same in both languages.

## If something goes wrong

| What you see | What to do |
| --- | --- |
| Setup lists a tool as `missing` | Run the command after **Fix**, then `bash scripts/start.sh --check` again |
| The tool download or build stops | Run `bash scripts/start.sh` again. Choose **3** to open Studio without the tools |
| The port is already in use | Studio may already be open there. If not, run `SILICO_PORT=8865 bash scripts/start.sh` |
| Docker is not ready | Start Docker, give it at least four CPUs, then choose **Check again** |
| A digital design or a layout asks for an image | The small package has no digital tools. Run `uv run chip packages install tools` |
| **The run stopped before it finished** | Read the local log on the run page, check the setup and start it again |
| **The saved design cannot be confirmed** | Start Docker and refresh. If the message stays, the files, the test or the tools changed. Start a new run |
| A build fails its checks | Choose **Download the files, not verified** and read the log. Only a passing build offers a verified ZIP |
| A provider fails or its quota ends | Solve the cause, then choose **Runs → Review & resume**. The saved design stays |
| `chip loop` names the selected models and stops | Review the files, then add `--allow-remote` or use `--agents local` |
| `chip loop` asks for its own Git checkout | Create the repository shown in [Run a model loop from the terminal](#run-a-model-loop-from-the-terminal), or use Studio |
| `chip loop` asks for a clean working tree | Commit or put aside your changes. Do not discard work you want to keep |

Your projects and runs stay in place when you repeat the setup. A failed check never counts as a pass.
