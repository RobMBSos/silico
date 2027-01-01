"""A source checkout works in place. A wheel seeds a versioned, user-owned source tree once."""

import hashlib
import os
import re
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from harness.version import VERSION

SOURCE = Path(__file__).resolve().parents[1]
BUNDLE = Path(__file__).with_name("_source.zip") if not (SOURCE / "scripts/source-files.txt").is_file() else None


def directory():
    if BUNDLE is None or not BUNDLE.is_file():
        return SOURCE
    with BUNDLE.open("rb") as stream:
        identity = hashlib.file_digest(stream, "sha256").hexdigest()
    # A link above the workspace is the user's own, so follow it once here. The last name is kept as it is:
    # prepare() still refuses a workspace that is itself a link, and later checks see any link inside it.
    sources = os.path.realpath(Path.home() / ".local/share/chip-harness/sources")
    return Path(sources) / f"{VERSION}-{identity[:16]}"


def unpack(archive, target):
    """Read the embedded source ZIP into a new private folder, verifying each member as we go."""
    manifest = archive.read("Silico/MANIFEST.sha256")
    expected = {}
    for line in manifest.decode().splitlines():
        digest, _, name = line.partition("  ")
        path = PurePosixPath(name)
        if (not path.parts or path.is_absolute() or ".." in path.parts or path.as_posix() != name
                or "\\" in name or ":" in name or name in expected or name == "MANIFEST.sha256"):
            raise ValueError("Invalid source manifest in the installed package")
        expected[name] = digest
    names = archive.namelist()
    if (len(names) != len(expected) + 1 or set(names) != {"Silico/MANIFEST.sha256", *("Silico/" + n for n in expected)}
            or not {"program.md", "harness/cli.py", "tasks/digital/mul16/task.toml"} <= expected.keys()):
        raise ValueError("Incomplete source archive in the installed package")
    for name, digest in expected.items():
        data = archive.read("Silico/" + name)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("The installed source archive failed its checksum")
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(data)
        if name.endswith((".sh", ".command")):
            path.chmod(0o700)
    (target / "MANIFEST.sha256").write_bytes(manifest)


def prepare(root):
    """Leave local edits alone. Different package contents get a separate workspace."""
    if BUNDLE is None or root == SOURCE:
        return False
    created = False
    try:
        with zipfile.ZipFile(BUNDLE) as archive:
            if not root.exists() and not root.is_symlink():
                root.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                with tempfile.TemporaryDirectory(dir=root.parent, prefix=".setup-") as work:
                    target = Path(work) / "tree"
                    target.mkdir(mode=0o700)
                    unpack(archive, target)
                    try:
                        target.rename(root)
                        created = True
                    except OSError:
                        if not root.is_dir():
                            raise
            if (root.is_symlink() or (root / "MANIFEST.sha256").is_symlink() or not (root / "MANIFEST.sha256").is_file()
                    or (root / "MANIFEST.sha256").read_bytes() != archive.read("Silico/MANIFEST.sha256")):
                raise ValueError(f"Unexpected files in {root}. Move that folder aside before trying again.")
    except (KeyError, zipfile.BadZipFile) as exc:
        raise ValueError("Damaged Silicø installation. Reinstall the package or use the source archive.") from exc
    return created


def other_workspaces(root):
    """Find sibling wheel workspaces, without opening a task or importing anything from them."""
    if BUNDLE is None or root == SOURCE:
        return []
    return sorted(
        p for p in root.parent.iterdir()
        if p != root and re.fullmatch(r"[0-9][0-9A-Za-z.+_-]*-[0-9a-f]{16}", p.name)
        and not p.is_symlink() and (p / "MANIFEST.sha256").is_file()
        and not (p / "MANIFEST.sha256").is_symlink()
    )
