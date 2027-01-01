# Security and privacy

Silicø runs on your computer for one person. Studio serves its pages on the local loopback interface. Silicø has no hosted account or usage reporting. This page says what can leave the computer, what stays on it and where the protection ends. Checked against the source for Public Beta 1 on 1 January 2027.

## What leaves your computer

Opening a draft or changing the selected model does not check your account. Model setup, a sign-in check or preparing a model review can launch provider tools before you approve a design request.

| Action | What is sent | To whom |
| --- | --- | --- |
| Check sign-in, open Model setup or prepare a model review | Account or model availability requests, depending on the installed tool | Your provider or local model server |
| Start a run, a review or an assistant request with a hosted model | Task description, design and evaluator files, limits, selected notes and results of earlier trials | The providers you chose, through their own command line tools and under your account |
| Test the connection of a provider | One fixed sentence | That provider |
| **Search Crossref** | The search terms you see | Crossref. The DOIs of papers without an abstract then go to OpenAlex |
| Ask a model for search terms or a shortlist | The topic, or the topic and paper titles | The provider you chose |
| Set `DATABASE_URL` and pass `--postgres` to the command line loop | Metrics, hypotheses and design changes | Your Postgres server |
| Install a package or an image | A normal download request | GitHub, Codeberg, Docker Hub, PyPI or a Linux package mirror |

Guided trials, local sizing, simulations and layouts call no model. The containers that simulate and build designs have no network.

**Every hosted `chip loop` invocation needs `--allow-remote`, including resume.** Name the provider when starting. Without a positive USD limit and per-call estimate, opt in to a call count alone with `--calls-only`. The default batch is one proposal. A provider tool can issue several requests. Its own controls determine token usage and charges. The [spending guide](../START.md#spending-cap) explains interrupted calls, manual charges and the scope of each approval.

Resume reuses the saved settings and spending estimate. Silicø saves account fingerprints separately where the provider exposes them. It refuses detected account changes. Check the active account and provider defaults yourself. Database logging requires a separate `--postgres` on each command.

Resume Studio jobs in Studio. The CLI can show the saved estimate but cannot authorize a Studio resume. If a loop worker exits unexpectedly on macOS or Linux, a separate local process stops the provider tools in its process group. A request that reached a provider can still run and incur charges. Check your account before resuming.

Use `--agents local` for a model server on this computer, or use `chip tune` and `chip eval` without a model. The local client ignores proxies and redirects. It skips models tagged `cloud` and refuses them when selected explicitly. A server can forward a request under another name. Check its settings for forwarding and logging before you share a design.

## What stays on your computer

- Studio keeps projects, notes and runs in `~/.local/share/chip-harness/studio/`, or in the folder named by `SILICO_STUDIO_DATA`. Only your user can open that folder.
- Command line runs and downloaded tools go to `runs/` in the project folder.
- Silicø never asks for a password or an API key. Each provider tool keeps its own sign-in. Studio shows a shortened account name.
- From `.env` it reads one value, `DATABASE_URL`. Studio runs and provider tools do not receive it.

Nothing is deleted for you. To remove your data, delete those folders. What a provider keeps is set by its own terms and your account settings.

## Before you share a run

A run folder is a private working folder, not an export. It can hold your notes, your design, the replies of a model, folder names of your computer, your Git name and email in its local history, and a fingerprint of the provider account. Share the verified ZIP that Studio offers instead, and look through it first.

## Protection that is in place

- Studio listens on `127.0.0.1` only. It refuses requests with another host name, and changes from another web page. Its pages can load scripts only from itself.
- Inputs for a model are checked for likely credentials, first by Silicø and then by Gitleaks. Without Gitleaks no model run starts.
- A model works on a copy in a temporary folder. Silicø accepts changes only under `design/`. The test files are mounted read-only.
- The setup scripts check specific source revisions or file checksums for the external projects they name. See the dependency limits below.

## Limits to know

- **No sign-in protects Studio.** Any program or other user on the same computer that can reach the port can read and change what Studio shows. Do not use it on a shared machine, and do not forward its port or put it behind a proxy.
- **Provider tools run with your user rights.** A temporary folder is no security boundary. Codex receives `--ignore-user-config`. Other clients, including Claude, may load personal settings, instructions or hooks that Studio cannot show in its request preview. Check these settings before sharing any files. A multi-round approval can include subsequent requests with new trial results.
- **The credential check finds likely secrets, not confidential designs.** You decide what may be sent.
- **Containers limit mistakes, not attacks.** They have no network, but a hostile file could still target the simulator or Docker. Open netlists, Verilog and layouts only from people you trust.
- **The database connection may not be encrypted.** The default of the Postgres client falls back to an open connection. Add `?sslmode=verify-full` to `DATABASE_URL` for a remote server.
- **Some versions depend on installation time.** The full image defaults to the tag `2026.11`. Set `CHIP_IMAGE` to the repository and digest in [reference.json](reference.json) for the measured toolchain. The optional photonics image and SiliconForge setup can resolve unpinned packages. The source inventory covers locked Python dependencies and selected external project revisions. It does not inventory every library inside an image, PDK, build environment or optional lab installation.
- **A pass is a simulation result.** It is not a statement that a chip is safe to make or to use. The radar examples are not medical devices.

## Check a source archive

The [source selection](../../scripts/source-files.txt) is shared by the standalone archive and Python packages. A wheel seeds a versioned working copy under `~/.local/share/chip-harness/sources/`. The directory printed by `chip workspace` may contain local changes and run logs. Review those before sharing any files. Build a fresh archive from the reviewed list for distribution.

Keep the `.zip` and its `.sha256` file together, then run this in their folder:

```sh
shasum -a 256 -c Silico-source-*.zip.sha256
```

After unpacking, run this inside the `Silico` folder to check every file:

```sh
shasum -a 256 -c MANIFEST.sha256
```

A checksum shows that a file did not change. It does not show who made it, so take the `.sha256` file from the place where the release was announced. `sbom.cdx.json` lists the Python packages, optional tools and licenses in CycloneDX format.
