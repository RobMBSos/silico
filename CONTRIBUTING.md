# Contributing to Silicø

Useful contributions include a new example block, a stronger evaluator, a bug fix, clearer documentation or a careful report of a wrong result. Silicø is a beta with one maintainer, so small changes are the easiest to review.

- **Bug or wrong measurement.** [Prepare a safe report](#report-a-problem-safely), then open an issue with the matching form.
- **Security problem.** Follow [SECURITY.md](SECURITY.md). Do not put the details in an issue, a pull request or a public branch.
- **Large change.** Open an issue first and describe the problem. This covers a new PDK, a new provider, a layout flow or a change to how designs are ranked.

Everyone taking part follows the [code of conduct](CODE_OF_CONDUCT.md).

## Report a problem safely

Issues are public. A useful report needs a public example and a few facts, never your own project.

1. Repeat the problem on an unchanged example, such as `mul16`, `ota` or `chip demo`. Then make the smallest change that shows it.
2. If it only happens in a private design, rebuild the fault in an example with invented names and values. Renaming the nets of a real circuit is not enough. If you cannot rebuild it, describe the failing check in general terms and say that you have no public case.
3. Name the check that is wrong. Give the verdict you expected, the verdict you got and how you know.
4. Add the output of `uv run chip --version`, and the SHA-256 of your ZIP or wheel from `shasum -a 256 FILE`. For a clone, give the public commit.
5. Read every line and picture before you post it.

This command prints the verdict, the measurements and the ID of the tool image. It leaves out the log path and the raw log lines that `--json` also returns.

```sh
uv run chip eval mul16 --json | python3 -c '
import json, sys
result = json.load(sys.stdin)
keep = ("task", "passed", "failed", "score", "metrics", "image_id")
print(json.dumps({name: result.get(name) for name in keep}, indent=1))'
```

With the installed wheel, use `chip` in place of `uv run chip`. From an unpacked ZIP, use `python3 -m harness`. For the RTL demo, `chip demo --json` gives the simulator version, source hashes and both outcomes.

| Share | Keep private |
| --- | --- |
| Name of the public example and your change to it | Your own, an employer's or a customer's design |
| Metric names, values and limits of that example | Foundry files and numbers covered by an agreement |
| Silicø version, checksum and tool versions | Credentials, `.env`, account and workspace names, emails |
| Operating system and processor type | Computer name, home folder paths, private server or registry addresses |
| The few error lines you have read | Raw logs, run folders, Studio projects and model replies |

If you posted something private, revoke any exposed credential first. Then remove the text. Earlier versions and copies may remain, so treat it as disclosed.

## Set up

Run these commands from a Git clone on macOS or Linux. You need [uv](https://docs.astral.sh/uv/), Docker and Gitleaks 8.24 or newer. No model account is needed. If you unpacked the source ZIP, you can run the examples without Git. Skip the hook installer until you [create a local repository](docs/START.md#run-a-model-loop-from-the-terminal).

```sh
bash scripts/start.sh --check      # lists what is missing, installs nothing
uv sync
sh scripts/protect-git.sh          # checks commits and pushes for likely credentials
uv run chip packages install tools # 11.5 GB: analog, RF, digital and layout tools
uv run chip doctor
uv run chip eval mul16
```

For analog and RF circuits without layout, `uv run chip packages install analog` builds a 0.5 GB image instead. Check it with `uv run chip eval ota`.

To keep your own Studio projects out of the way while you develop, use another data folder and port:

```sh
SILICO_STUDIO_DATA="$(mktemp -d)" uv run chip ui --port 8790
```

## Check a change

The standard checks need Git, Gitleaks, Node.js and Python 3.11 or newer. Install Icarus Verilog to run the real RTL and negative-control tests included in CI. These checks use no Docker image or model account.

```sh
uv run python -m unittest discover -s tests
node tests/client.mjs
for f in harness/*.js; do node --check "$f"; done
for f in scripts/*.sh harness/flows/*.sh; do bash -n "$f"; done
python3 scripts/i18n-check.py --strict
python3 scripts/package-source.py --check
```

Build in a fresh directory. The source ZIP, Python source distribution and installable wheel use the same reviewed list. The checker verifies membership, exported bytes, package metadata and the embedded archive.

```sh
dest="$(mktemp -d)"
python3 scripts/package-source.py --output "$dest"
uv build --out-dir "$dest"
python3 scripts/check-distributions.py "$dest"
```

**Container-based tests are opt-in.** If you change an evaluator, simulator or layout flow, run the matching tests with the chip tools installed. Report any skipped tests and why they were skipped.

```sh
TEST_EDA=1 TEST_PHYSICAL=1 uv run python -m unittest discover -s tests -v
```

Photonics tests use `TEST_PHOTONICS=1` and the photonics image. Whole-die and shuttle tests use `TEST_DIE=1` and `TEST_SHUTTLE=1` with the corresponding local templates.

The [manual benchmark workflow](.github/workflows/benchmarks.yml) tests the population-count fault controls, compares five counter structures, checks mapped logic, compares two OTA simulators, then runs the [full reference comparison](docs/release/REPRODUCIBILITY.md). It needs a disposable Linux ARM64 runner with Python 3.11 or newer, Git, Gitleaks, Docker and the pinned tools image already installed. Use reviewed default-branch code only. Keep the runner isolated from provider credentials, private projects and untrusted pull requests. The job writes a summary and uploads no artifacts.

For a first public copy of a private checkout, create a **new folder outside every Git repository**. Use a parent folder you control. The following commands write the reviewed files and check the whole folder, including hidden files. They create no Git history and send nothing.

```sh
python3 scripts/package-source.py --export-tree ../Silico-clean
python3 scripts/package-source.py --check-tree ../Silico-clean
```

Inspect the contents before any publication. Never mirror a private repository or change its visibility to release this folder. The source ZIP separately includes the manifest and software bill of materials.

## Add an example block

### 1. Start from a template

```sh
uv run chip new-task digital/gray8     # Verilog. Any other domain gets the SPICE starter
uv run chip eval gray8                 # the starter passes as written
```

The files are described in [Adding a task](README.md#adding-a-task). Replace the design, the testbench, `spec.md` and the limits with your own. A design file can be up to 2 MB of text. Links and hidden files are refused.

You can also try a numerical search from an unpacked source ZIP. Use a disposable copy with the full chip tools image. This example needs neither a Git repository nor a model.

```sh
python3 -m harness new-task analog/smallamp
python3 -m harness eval smallamp
python3 -m harness tune smallamp --evals 8 --seed 0 --json
```

In the [reference environment](docs/release/REPRODUCIBILITY.md#toolchain-identity), the best measured gain went from 7.346 to 9.917 dB. Power rose from 6.70 to 9.10 µW. Both passed the starter limits. Inspect `runs/smallamp/tune-*.json` and follow each run ID to its measurements. To test the selected design in place, repeat the last command with `--apply` and run `python3 -m harness eval smallamp` again. The reported metrics should match the saved best result.

### 2. Make the evaluator hard to fool

The starters show how to reject an ideal voltage source or a Verilog design that prints its own pass message. Each new circuit needs tests for its own failure modes. Check what happens if a proposal ignores reset, swaps two pins or leaves one output disconnected.

- **SPICE.** Reject everything except devices of the PDK, and report it as `illegal_lines` with a limit of 0. Copy the approach of `check_netlist` in [ota5t/eval/spice.py](tasks/analog/ota5t/eval/spice.py). Measure several corners and report the worst one.
- **Verilog.** Run the testbench again on the synthesized netlist, as [crc32/eval/run.py](tasks/digital/crc32/eval/run.py) does. Sample outputs well after the clock edge. The cell models add a unit delay, so a check 1 ns after the edge can fail a correct design.
- **Missing results.** Leave out a metric that could not be measured. Never write a default value. A missing limit makes the trial invalid, which is correct.

Then try to break it. Run `chip eval` on at least one design that is wrong and one that cheats, and confirm that both fail. Put the three results in the pull request.

### 3. Register the example

A task in your own checkout works without this step. A task in the repository also needs these entries, or the tests fail:

| Where | What to add |
| --- | --- |
| `harness/conditions.py`, `FIXED` | The supply, load, temperature and other conditions that the test holds fixed |
| `harness/cli.py`, `CIRCUIT_TASKS` | The task name, for the `analog` and `rf` domains only |
| `docs/es/tasks/<name>.md` | `spec.md` in Spanish, with the same terms in backticks |
| `harness/locale/es.json` | Spanish for any new text in the Python code. `uv run python scripts/i18n-check.py` lists what is missing |
| `scripts/source-files.txt` | One line for each new file, so that the release archive includes it |

Ask for translation help in the pull request if you need it.

### 4. Try the loop

Commit the task first, because the loop needs a clean checkout.

```sh
uv run chip loop gray8 --agents local --iters 3
```

`local` uses a [model server on your computer](README.md#local-model). Choose a provider explicitly with `--agents`. Hosted runs need `--allow-remote` for each approval and a [spending or call limit](README.md#control-what-you-spend). They can share files and use account quota. Improvements are committed to the branch `auto/gray8`. Do not include that branch in the pull request.

## Code and text

- Python 3.11 or newer with the standard library. The only package is the Postgres client for the optional log. Discuss a new dependency first.
- Browser code is plain JavaScript with no build step.
- Follow the style of the file you edit. There is no automatic formatter, so do not reformat lines you do not change.
- Changing what an evaluator measures makes older scores incomparable. Say so in the pull request and give the score of the starting design before and after.
- Text on screen is short and plain, in English and Spanish. Say what was simulated and what was not measured.

## Rights and origin

Read section 5 of the [Apache License 2.0](LICENSE) before contributing.

- Send only work that you may publish. **Never include files or numbers covered by a foundry agreement**, an employer's designs or a PDK that is not open.
- Name the source and license of anything you adapted, and add it to [THIRD_PARTY.md](THIRD_PARTY.md).
- Include the checks you ran, the results and any remaining uncertainty.
- Quote only the log lines that matter, after you remove [private details](#report-a-problem-safely). Do not attach a raw log or a run folder.

## Send a pull request

Branch from `main` and keep one topic per pull request. The form asks what changed, how you checked it and what you did not check. Report simulation as simulation. A pass here is not a foundry signoff or a measurement on silicon.

A push publishes each commit with its message, author name and email, even if a later commit removes a file. Before the first push, look at what would become public. Replace `origin/main` if your clone uses another name for this repository.

```sh
git log --format='%h %an <%ae> %s' origin/main..HEAD
git diff --stat origin/main...HEAD
```

The credential check finds likely secrets. It cannot recognize a confidential design, a customer name or a private path, so read the diff yourself.

For a first change, try adding a case that a circuit must reject. The [RTL example](docs/release/RTL.md) has both a working version and one with a known fault.
