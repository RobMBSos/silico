# Installation matrix

What was run on each system, and what was not. Checked on 30 and 31 December 2026 with the 0.3.0rc1 source.
"Not run" means nobody has tried it for this release. It does not mean that it fails.

For a live first result on a machine without Docker, install Icarus Verilog and run `python3 -m harness demo`. This [small simulation](RTL.md#start-without-docker) requires only Python 3.11 or newer, `iverilog` and `vvp`. To inspect saved measurements without any simulator, open the recorded run in Studio.

## Systems

| System | Readiness check | Unit tests | Studio starts | Tests in Docker |
| --- | --- | --- | --- | --- |
| macOS 27.3 on Apple silicon, OrbStack | Run | Clean archive on Python 3.11.15 and 3.13.18 | Recorded demo, guided trials, Verilog, layout and export | [Reference results](BENCHMARKS.md), local chip and photonics tests |
| macOS on Apple silicon, Docker Desktop or Colima | Not run | No separate test | Not run | Not run |
| macOS on Intel | Not run | Not run | Not run | Not run |
| Debian, x86-64, emulated Linux container | Checked missing prerequisites | Clean archive on Python 3.11.18 with the scanner installed | Loopback tests, no browser | No nested Docker |
| Ubuntu, ARM64 Linux container | Checked archive inventory | Clean archive on Python 3.12.3 with the scanner and Icarus installed | Loopback tests, no browser | No nested Docker |
| Ubuntu 24.04, x86-64, GitHub Actions | Not run | Workflow prepared locally | Not run | Not run |
| Linux on a real computer with its own Docker | Not run | Not run | Not run | Not run |
| Windows with WSL 2 | Not run | Not run | Not run | Not run |
| Windows without WSL | Refused with a message | Not supported | Not supported | Not supported |

All tests above ran on one physical Mac. The two Linux runs used isolated containers with no network or access to the Docker socket. They exercise the command line, package, loopback and local software tests. They do not prove that the entire engineering flow works on a native Linux host, on another architecture or with another Docker engine.

## Python distributions

The two Linux containers also installed the wheel and source distribution in separate unprivileged environments using local build dependencies. The wheel installed without a scanner. Building from the source distribution required Gitleaks. After adding Gitleaks 8.24.3, both installations matched the source manifest and listed the same 15 tasks. The ARM64 container ran the frame demo. The x86-64 container had no Icarus and returned the installation instructions.

The source ZIP works directly with Python 3.11 or newer. An editable installation also works in the source folder. Both use the same local `tasks/` and `runs/`. The core requires no third-party Python packages. Postgres is optional.

To try a local wheel in a new directory, supply its path and choose an empty environment.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install --no-index /path/to/chip_harness-0.4.0b1-py3-none-any.whl
.venv/bin/chip workspace
.venv/bin/chip workspace --all
.venv/bin/chip tasks
.venv/bin/chip ui
```

The wheel contains the public code and an exact copy of the source ZIP. The first command that needs a workspace verifies the embedded files as it creates a private directory under `~/.local/share/chip-harness/sources/`. The directory name includes the version and the first 16 digits of the ZIP's SHA-256. Running again preserves your changes. A different package gets its own directory and prints the earlier paths on first use. Later, `chip workspace --all` lists the active folder first, followed by earlier versions. Keep your old directory to retain local tasks and runs. Copy selected changes into a new workspace deliberately. Studio projects live separately and use the same data directory across versions.

Run reproduction commands from the directory printed by `chip workspace` with that environment's Python. Use an untouched copy for the release checks. To verify the installed Python package through all stages, follow [Check an installed wheel or source distribution](REPRODUCIBILITY.md#check-an-installed-wheel-or-source-distribution). Building a wheel or source distribution needs the pinned build backend and Gitleaks. See [Contributing](../../CONTRIBUTING.md#check-a-change) for the checks.

On the reference Mac, a clean Python 3.13 environment installed a locally built wheel with no index. The test listed tasks, created a new example, opened Studio on a separate port, and measured the original multiplier at ADP 62.4085 using the installed chip image. The test used the local cache. No Python package registry was used.

Two other installations used pip inside network-disabled Linux containers. Both loaded all 15 examples, matched the source manifest, added a sixteenth task and refused to overwrite it. On Ubuntu ARM64 the Icarus demo caught the injected fault and passed the corrected design. On Debian x86-64 the same command stopped with instructions to install Icarus. The containers could not use the host's Docker socket.

A separate test installed the source distribution using an offline build cache on the Mac. It checked the source manifest, ran the live demo and added an analog task. Another test upgraded between local wheel builds, found both workspaces and verified that an earlier task remained in the original one.

## First run of a downloaded copy

In a timed rehearsal on the Apple silicon host, unzipping the local source took 0.04 s. The first `python3 -m harness demo` invocation took 0.80 s. An alternative install into an empty home with Python 3.11 took 0.03 s to create the environment, 0.05 s to install the local wheel using uv with no index, and 1.00 s to unpack its workspace and run `chip demo`. These numbers include process startup. Python, uv and Icarus were already present. They exclude downloads, the installation of system tools and time spent reading instructions. The wheel test created a new task and verified that a reinstall kept the edits.

Each row used a copy without Git history, in a folder with a space and an `ø` in its name, and an empty home folder.
No row had a connection for uv, and no image or package was downloaded.

| Situation | What happens | How it was checked |
| --- | --- | --- |
| Everything is installed | `--check` ends with **Ready** and writes no file | Real tools on macOS |
| No connection, Python 3.11 or newer | uv fails, setup says so and Studio starts from the source | Real tools on macOS with an empty uv cache |
| Packages already in the uv cache | The environment is built and Studio starts. `uv.lock` does not change | Real tools on macOS, Python 3.12 |
| No connection and no recent Python | Setup stops and names both ways on | Stand-in tools |
| No Git name set, and Git can guess one | Ready, marked **guessed** | Real Git on macOS |
| No Git name set, and Git cannot guess one | Missing, with the two commands | Real Git on Debian |
| Git name given only in `GIT_AUTHOR_NAME` | Missing, because the runs do not receive it | Stand-in tools |
| New Mac without the command line tools of Apple | `git` is missing. The installer window does not open | Stand-in tools |
| Gitleaks older than 8.24 | Missing, with the upgrade command | Stand-in tools |
| Docker not answering | Missing, with what to open | Real client with a wrong address |
| Docker with fewer than 4 CPUs | Missing. Docker refuses such a test | Stand-in tools. The refusal was seen with a real engine |
| Only the small circuit image | Studio starts. A note says what digital designs need | Stand-in tools |
| Port in use | Setup stops before installing and offers another port | Real ports on macOS |
| No answer to the menu, or another answer | Setup stops and nothing is installed | Stand-in tools |
| Download or build of the tools fails | Setup stops and says how to retry or go on without them | Stand-in tools |

"Stand-in tools" are small scripts that answer in place of the real ones. `tests/test_release_install.py` repeats those rows.

## Known limits

- **Linux ownership.** On a native, non-remapped Docker engine, an ordinary user other than UID 1000 runs the tools as their own UID and GID with a temporary home. Otherwise the images keep their default UID. Root, rootless Docker and user namespace remapping can prevent writes. Review the warning from `--check`. Keep result folders private. A native Linux host still needs a complete trial.
- **Python 3.11.** Stable summation fixed a radar rounding difference observed across Python versions. The affected test now passes on 3.11.
- **`chip loop` needs a Git checkout.** It checks for a clean, dedicated repository and explains how to set one up from the ZIP. Studio makes its own local repositories. The recorded demo only requires Python.
- **`Start Silico.command` is not signed.** A copy marked as downloaded is rejected by the signature check of macOS (`spctl`). The window that a person sees was not looked at. `bash scripts/start.sh` in Terminal avoids it.
- **Memory.** Below 7 GB for Docker the check prints a note. No test was run with less.
- **First downloads.** Fetching the 11.5 GB image, building the small image and the first `uv sync` from the Internet were not repeated in this rehearsal.
- **Optional tools.** `--lab` and the photonics, pad ring and Tiny Tapeout packages were not installed again. By their scripts, the schematic and layout viewers have releases for macOS and for Linux on x86-64 only.

## Repeat the check

```sh
bash scripts/start.sh --check
python3 -m unittest tests.test_release_install
```

The second line needs Python 3.11 or newer. It uses no connection, no Docker and no fixed port.
To try a first run without touching your own projects, give it another data folder and port.

```sh
SILICO_STUDIO_DATA="$(mktemp -d)" SILICO_PORT=8865 bash scripts/start.sh
```
