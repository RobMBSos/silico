# Credits and dependencies

Chip Harness follows the fixed-evaluator experiment loop described in Andrej Karpathy’s [autoresearch](https://github.com/karpathy/autoresearch). The engineering tasks, experiment history and design lab are specific to this project.

The SRAM teaching example takes its comparison format from [@Dr_happymouse’s 6T SRAM post](https://x.com/Dr_happymouse/status/2132055363667317039). The vector drawings and hypothetical dimensions are original to this project.

## Python packages

The source ZIP and installed core use the Python standard library. Building a Python package uses Hatchling 1.33.0. The optional build and installation commands use uv. Neither build tool ships in the Silicø wheel.

The optional Postgres log uses the packages below. `uv run --extra postgres chip loop` installs them from PyPI at the versions in [uv.lock](uv.lock). The source archive does not contain them. Only `--postgres` enables the database connection to `DATABASE_URL`.

| Package | Terms | Why it is installed |
|---|---|---|
| [Psycopg](https://www.psycopg.org/) and its `psycopg-binary` wheels | [LGPL-3.0](https://github.com/psycopg/psycopg/blob/master/LICENSE.txt) | Optional experiment log in Postgres. The wheels also carry compiled libraries with their own terms, such as libpq, OpenSSL, Kerberos and OpenLDAP. |
| [typing_extensions](https://github.com/python/typing_extensions) | PSF-2.0 | Needed by Psycopg before Python 3.13. |
| [tzdata](https://github.com/python/tzdata) | Apache-2.0 | Needed by Psycopg on Windows. |

If you pass on an installed environment, a container or an installer that includes these packages, include their license texts too.

## Optional integrations

The [installer](scripts/setup-lab.sh) retrieves these tools separately under the ignored `runs/deps/` directory. They retain their respective copyrights, license files and dependency notices. The source repository does not bundle their code, binaries or PDK assets.

| Project and version | Credit and terms | How it is used |
|---|---|---|
| [Tiny Tapeout Explorer](https://github.com/znah/tiny_explorer/tree/ccb2b282bf64bcfd2522192d9a52385aafb5845d) | Alexander Mordvintsev, [Apache-2.0](https://github.com/znah/tiny_explorer/blob/ccb2b282bf64bcfd2522192d9a52385aafb5845d/LICENSE) | Local browser application for GDSII and OASIS, including its WebAssembly parser and WebGL viewer. See upstream for gdstk, miniz, Brotli and WASI dependencies. |
| [aispice v0.3.0](https://github.com/danieltyukov/aispice/releases/tag/v0.3.0) | Copyright 2026 Daniel Tyukov, [MIT](https://github.com/danieltyukov/aispice/blob/v0.3.0/LICENSE) | CLI schematic drawing and PNG rendering. |
| [LithoView v0.2.0](https://github.com/AuroralDiffraction/LithoView-GDS-Renderer/releases/tag/v0.2.0) | Copyright 2026 AuroralDiffraction, [Apache-2.0](https://github.com/AuroralDiffraction/LithoView-GDS-Renderer/blob/v0.2.0/LICENSE) | Unmodified command line program that draws a verified layout as a die shot, a cross section and one HTML page. The page embeds three.js (MIT). See the THIRD-PARTY-LICENSES.txt that comes with it. |
| [ChipLeap](https://github.com/danieltyukov/chipleap/tree/b2898e0b6aca929bc5003bf3b7bfd90603ec8ed0) | Copyright 2026 Daniel Tyukov, [MIT](https://github.com/danieltyukov/chipleap/blob/b2898e0b6aca929bc5003bf3b7bfd90603ec8ed0/LICENSE) | CLI for lint, synthesis and physical implementation. |
| [SiliconForge](https://github.com/PundarikakshNTripathi/silicon-forge/tree/280ac748097c22c37554253d8fc5172d8c3b7cee) | SiliconForge contributors, [AGPL-3.0-or-later](https://github.com/PundarikakshNTripathi/silicon-forge/blob/280ac748097c22c37554253d8fc5172d8c3b7cee/LICENSE) | Separate, unmodified local CLI for project initialization and input checks. [Upstream notices](https://github.com/PundarikakshNTripathi/silicon-forge/blob/280ac748097c22c37554253d8fc5172d8c3b7cee/THIRD_PARTY_NOTICES.md). |

## Whole-die builds

`chip die` uses the [wafer.space GF180MCU project template](https://github.com/wafer-space/gf180mcu-project-template/tree/64d27127cdd64d12468e866a831aa6714f2be50a) by Leo Moser and the project template contributors, [Apache-2.0](https://github.com/wafer-space/gf180mcu-project-template/blob/64d27127cdd64d12468e866a831aa6714f2be50a/LICENSE). [scripts/setup-die.sh](scripts/setup-die.sh) fetches it at that revision into the ignored `runs/deps/` directory. Each build works on a copy: it replaces the core module with a generated wrapper and removes the memory macros and their power grid. The slot definitions, pad ring, power grid script and the logo, marker and identification cells are theirs and are not bundled in this repository.

## Shared shuttle export

`chip shuttle` uses three [Tiny Tapeout](https://tinytapeout.com/) repositories by the Tiny Tapeout contributors, all Apache-2.0: the support tools [tt-support-tools](https://github.com/TinyTapeout/tt-support-tools/tree/a329b99ef7e38e8c7953c06e2a02fb94bf67dbdd) and the project templates for [SKY130](https://github.com/TinyTapeout/ttsky-verilog-template/tree/9b7c4c5441c83268b3e53596b471a4e92a3e2ab5), [IHP SG13G2](https://github.com/TinyTapeout/ttihp-verilog-template/tree/3b87b05b738e62103995470f655c4d218d6407fb) and [GF180MCU](https://github.com/TinyTapeout/ttgf-verilog-template/tree/e0d770f2c5683019858465324f6a4c36e94504db). [scripts/setup-shuttle.sh](scripts/setup-shuttle.sh) fetches them at those revisions into the ignored `runs/deps/` directory. Each export works on a copy of a template: it replaces the example module, test and description with generated ones and fills in `info.yaml`. The tile sizes, pin positions, build configuration and precheck are theirs, run unchanged from the fetched copy, and are not bundled in this repository. A project you publish from an export keeps their Apache-2.0 license file.

## Local development tools

[Hatchling](https://github.com/pypa/hatch) 1.33.0 (MIT) builds the optional Python distributions. The source ZIP, source distribution and source tree embedded in the wheel contain the same software inventory and file hashes. The wheel also installs this notice beside the license.

- [Gitleaks](https://github.com/gitleaks/gitleaks) by Zachary Rice and contributors, [MIT](https://github.com/gitleaks/gitleaks/blob/master/LICENSE), performs local credential checks. Install it separately.
- [OpenAI Codex](https://developers.openai.com/codex/cli/), [Anthropic Claude Code](https://code.claude.com/docs/en/authentication) and [Google Antigravity CLI](https://antigravity.google/docs/install/?tab=cli) are separate, user-installed clients. Each provider handles sign-in and billing under its own terms.

## Process kits, simulation and verification

The [analog image recipe](docker/analog.Dockerfile) uses [open_pdks](https://github.com/RTimothyEdwards/open_pdks) by Tim Edwards and contributors. It retrieves the SKY130 common files and device models and the GF180MCU common files from [Ciel releases](https://github.com/fossi-foundation/ciel-releases) by the FOSSi Foundation. The recipe selects ngspice and xschem files. The source inventory records the revision and the SHA-256 digest of each input archive. Consult the corresponding PDK and model notices before redistributing any of those files.

The analog image also uses Ubuntu 24.04 and the Rust 1.90 toolchain. The inventory records both image digests. It covers the named inputs, with no attempt to list every operating system package, indirect dependency or file inside the images.

- [IIC-OSIC-TOOLS](https://github.com/iic-jku/IIC-OSIC-TOOLS) by Harald Pretl and contributors supplies the Docker environment. Its constituent packages have individual licenses. See [IHP Open PDK](https://github.com/IHP-GmbH/IHP-Open-PDK), [SkyWater SKY130](https://github.com/google/skywater-pdk) and [GF180MCU](https://github.com/google/gf180mcu-pdk) for process-specific files and terms.
- The optional [circuit simulation image](docker/analog.Dockerfile) is built on your computer from pinned sources: [ngspice](https://ngspice.sourceforge.io/), [xschem](https://github.com/StefanSchippers/xschem) by Stefan Schippers, device models compiled with [OpenVAF](https://github.com/arpadbuermen/OpenVAF), and the SKY130, GF180MCU and IHP SG13G2 kits. ngspice is mostly under a BSD license with some parts under other terms, xschem is GPL-2.0-or-later, OpenVAF is GPL version 3 and the three kits are Apache-2.0. The recipe also copies a few configuration lines from [VACASK](https://codeberg.org/arpadbuermen/VACASK), AGPL version 3, into the image. License files of the simulator, the schematic editor and the kits are inside the image under `/foss/licenses`. Those of OpenVAF and VACASK are not, so read the note on redistribution below before you share the image.
- The RF examples use IHP SG13G2 layouts, stackups and workflows by Volker Muehlhaus and IHP PDK authors, [gds2openEMS](https://github.com/VolkerMuehlhaus/gds2openEMS) and [gds2palace](https://github.com/VolkerMuehlhaus/gds2palace_ihp_sg13g2). The recipe changes temporary copies of the example scripts, GPL version 3, inside the container. This repository holds only the commands that change them. Solvers are [openEMS](https://github.com/thliebig/openEMS) and [Palace](https://github.com/awslabs/palace), with [Gmsh](https://gmsh.info/) for FEM meshing.
- [gdstk](https://github.com/heitzmann/gdstk) by Lucas H. Gabrielli and contributors supplies GDSII generation and geometry reading inside the EDA image. The built-in 2D inspection canvas uses that geometry.
- Circuit and RTL simulation use [ngspice](https://ngspice.sourceforge.io/) and [Icarus Verilog](https://github.com/steveicarus/iverilog). The digital flow uses [Verilator](https://verilator.org/), [slang](https://github.com/MikePopoloski/slang), [SymbiYosys](https://github.com/YosysHQ/sby), [ABC](https://github.com/berkeley-abc/abc), [Yosys](https://github.com/YosysHQ/yosys), [LibreLane](https://github.com/librelane/librelane), [OpenROAD](https://github.com/The-OpenROAD-Project/OpenROAD), [OpenSTA](https://github.com/The-OpenROAD-Project/OpenSTA), [Magic](https://github.com/RTimothyEdwards/magic), [Netgen](https://github.com/RTimothyEdwards/netgen) and [KLayout](https://github.com/KLayout/klayout).
- Optional text extraction uses Poppler’s [pdftotext](https://poppler.freedesktop.org/). The model loop calls separately installed provider CLIs under the user’s own accounts and terms.

Before redistributing a bundled installer, container, layout library or generated design, review the applicable upstream notices and the licenses for the actual files you include. No upstream endorsement is implied.

## Optional photonics environment

The base image uses the Python 3.12 slim Bookworm tag. The recipe uses uv 0.9.26, jsondiff 2.2.1 and pytz 2026.6. It installs Meep, Matplotlib and h5py from Debian. The image tag and Debian packages can change. Their inventory entries identify this limitation. The local rehearsal used Python 3.12.16 on Debian 12.15 with python3-meep 1.25.0-2, python3-matplotlib 3.6.3-1+b1 and python3-h5py 3.7.0-8. For the individual terms, see the installed packages' license files and the Debian copyright notices under `/usr/share/doc`.

The [Docker recipe](docker/photonic.Dockerfile) installs a separate environment. The source distribution excludes the image and PDK assets. Check the upstream license and cell-specific terms before redistributing generated layouts or sending them to a fabrication service.

- [GDSFactory 9.51.0](https://github.com/gdsfactory/gdsfactory) by the GDSFactory contributors (MIT) assembles the interferometer and extracts the circuit netlist. [KLayout](https://www.klayout.de/) by Matthias Köfferlein and contributors (GPL-3.0-or-later) reads back the GDS.
- [UBC PDK 3.3.5](https://github.com/gdsfactory/ubc) (MIT) adapts the [SiEPIC EBeam PDK](https://github.com/SiEPIC/SiEPIC_EBeam_PDK) from the University of British Columbia and SiEPIC contributors. The MZI and WDM4 examples use its Y junction, strip waveguides and compact models. WDM4 also uses 2×2 MMIs and TE grating couplers.
- [SAX 0.18.2](https://github.com/flaport/sax) by Floris Laporte and contributors (Apache-2.0) evaluates the optical network with [JAX](https://github.com/jax-ml/jax) and [NumPy](https://numpy.org/).
- [Meep](https://meep.readthedocs.io/en/latest/) by MIT and contributors (GPL-2.0-or-later) runs as a separate Debian Python process for 2D Y junction and MMI simulations and the WDM4 example’s short 3D waveguide. Its [MPB](https://mpb.readthedocs.io/) interface provides the guided mode and group velocity.

## Optional literature lookup

**Search Crossref** queries the [Crossref REST API](https://api.crossref.org/) for bibliographic metadata and available abstracts. Original publishers and authors retain applicable rights in their content. DOI links lead to external sites. When a record has no abstract, Studio asks the [OpenAlex API](https://api.openalex.org/) for it by DOI. The beta includes no collection of papers.
