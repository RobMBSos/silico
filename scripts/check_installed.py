#!/usr/bin/env python3
"""Use the installed Silicø package for the release check, including each child process.

Run with the installation's python -I -B, from the folder printed by chip workspace.
The ordinary release-check.py deliberately puts the local source tree first.
"""

import hashlib
import runpy
import sys
import zipfile
from pathlib import Path

PREFIX = "Installed Silico | "
STAGES = {
    "scripts/benchmark.py", "examples/rtl/run.py", "scripts/compare-search.py",
    "scripts/controls.py", "scripts/registered.py", "scripts/compare-ota.py",
}


def engine(root, installation):
    """Compare every installed package file with the copy in the source bundle."""
    bundle = installation.BUNDLE
    root = root.resolve()
    if not bundle or not bundle.is_file() or bundle.is_symlink():
        raise ValueError("Use the installed Python and the folder printed by chip workspace.")
    bundle = bundle.resolve()
    if bundle.parent == root / "harness" or installation.directory().resolve() != root:
        raise ValueError("Use the installed Python and the folder printed by chip workspace.")
    with zipfile.ZipFile(bundle) as archive:
        manifest = archive.read("Silico/MANIFEST.sha256")
        if manifest != (root / "MANIFEST.sha256").read_bytes():
            raise ValueError("The installed source manifest and the workspace differ.")
        expected = {name.removeprefix("Silico/harness/") for name in archive.namelist()
                    if name.startswith("Silico/harness/")}
        actual = {p.relative_to(bundle.parent).as_posix() for p in bundle.parent.rglob("*")
                  if p != bundle and p.is_file() and "__pycache__" not in p.parts}
        if expected != actual or not {"__init__.py", "cli.py", "flows/verilog/run.py"} <= actual:
            raise ValueError("The installed file list differs from the release.")
        for name in sorted(expected):
            file = bundle.parent / name
            if file.resolve() != file or file.read_bytes() != archive.read("Silico/harness/" + name):
                raise ValueError("The installed package differs from the release.")
    return {"mode": "installed", "manifest_sha256": hashlib.sha256(manifest).hexdigest(),
            "package_files": len(expected)}


def stamp(record, program):
    return (f"{PREFIX}{record['manifest_sha256']} | "
            f"{record['package_files']} package files | {program}")


def main():
    if not sys.flags.isolated:
        raise SystemExit("Use python -I -B scripts/check_installed.py to exclude local import paths.")
    # Load the regular package before the scripts add their own workspace to
    # sys.path. Python then resolves harness.* within this installation.
    try:
        from harness import installation
    except ImportError:
        raise SystemExit("Silicø is missing from this Python installation.") from None
    root = Path(__file__).resolve().parents[1]
    try:
        record = engine(root, installation)
    except (OSError, KeyError, ValueError, zipfile.BadZipFile) as exc:
        raise SystemExit(f"Cannot verify the installation. {exc}") from None
    program = "scripts/release-check.py"
    if sys.argv[1:2] == ["--stage"]:
        if len(sys.argv) < 3 or sys.argv[2] not in STAGES:
            raise SystemExit("Unknown release check stage.")
        program = sys.argv[2]
        del sys.argv[1:3]
        print(stamp(record, program), flush=True)
    else:
        print(stamp(record, program), file=sys.stderr, flush=True)
    runpy.run_path(str(root / program), run_name="__main__")


if __name__ == "__main__":
    main()
