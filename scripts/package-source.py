"""Build the public source archive from an explicit list. Python 3.11 or later, standard library only.

    python3 scripts/package-source.py --check          look, write nothing
    python3 scripts/package-source.py                  write runs/release/Silico-source-<version>.zip
    python3 scripts/package-source.py --verify FILE    check the adjacent checksum and internal manifest
    python3 scripts/package-source.py --export-tree DIR   copy only the public sources, without Git
    python3 scripts/package-source.py --check-tree DIR    verify that clean copy, including hidden files

scripts/source-files.txt decides every file. `+ path` ships it, `- path  # reason` keeps it out.
A file with no line stops the build, so nothing is published or forgotten by accident.
The same files always give the same bytes. Nothing is uploaded.
"""

import argparse
import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from datetime import date
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
LIST = "scripts/source-files.txt"
TOP = "Silico"
MANIFEST = "MANIFEST.sha256"
SBOM = "sbom.cdx.json"
MAX_FILE = 1_000_000
# Only reviewed screenshots of the public exercise. Never accept arbitrary images
# or new metadata just because a file has the same name.
SCREENSHOTS = {
    "docs/release/frame-guard.png": "2e5fed9aff51fb747b34f8d7754bae5bbf25a3f0f41999a59ee62f1c3e4db0a4",
    "docs/release/frame-guard.es.png": "e30940036a123516299ad940cfd41e83e1527e50b9ebc636b4f2a09433ac2ad0",
}
HISTORY = "<!-- Earlier private releases -->"
# A second barrier: these never ship, even when a line in the list asks for them.
FOLDERS = {
    ".git", ".venv", ".claude", ".codex", ".gemini", ".antigravity", ".gstack", ".ruff_cache",
    "__pycache__", "node_modules", "private", "runs", "secrets",
}  # fmt: skip
NAMES = {".DS_Store", ".env", "AGENTS.md", "CLAUDE.md", "HANDOFF.md", "private-5g8.json", MANIFEST, SBOM}
SUFFIXES = {
    ".db", ".gds", ".gz", ".jks", ".jsonl", ".kdbx", ".key", ".log", ".oas", ".p12", ".pem", ".pfx",
    ".pyc", ".s1p", ".s2p", ".sqlite", ".sqlite3", ".tar", ".zip",
}  # fmt: skip
# The usage guides name the application's standard directories. No user-specific suffixes.
HOME_PATH = re.compile(
    r"(?:/Users/|/home/|\b[A-Za-z]:\\+Users\\+|/var/folders/|/private/tmp/|/Volumes/|/root/"
    r"|~/(?!\.local/share/chip-harness/(?:branding|sources|studio(?:/(?:examples|projects))?)/(?=[^\w./-]|$)))"
    r"[A-Za-z0-9._-]+"
)
EMAIL = re.compile(r"[\w.+-]+@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})\b")
# Domains reserved for examples and local networks. No person has an address there.
SAMPLE_DOMAINS = re.compile(r"(?:.*\.)?(?:example\.(?:com|org|net)|example|invalid|local|localhost|test)", re.IGNORECASE)
LINK = re.compile(r"\]\(<?([^)>\s]+)>?\)")

# License of each package in uv.lock. A package missing here stops the build.
PYTHON = {
    "psycopg": ("LGPL-3.0-only", "Declared in pyproject.toml"),
    "psycopg-binary": ("LGPL-3.0-only", "From the binary extra of psycopg. Its wheels carry libpq, OpenSSL, Kerberos and OpenLDAP"),
    "typing-extensions": ("PSF-2.0", "Needed by psycopg before Python 3.13"),
    "tzdata": ("Apache-2.0", "Needed by psycopg on Windows"),
}
MIXED = "Several licenses, see the notices of the project"
# Tools that a setup script, a Dockerfile or the user fetches. None of them is in the archive.
# Name, version or revision, license, package URL, and the file that pins it.
TOOLS = (
    ("IIC-OSIC-TOOLS", "2026.11", MIXED, "pkg:docker/hpretl/iic-osic-tools@{}", "harness/cli.py"),
    ("Hatchling", "1.33.0", "MIT", "pkg:pypi/hatchling@{}", "pyproject.toml"),
    ("Tiny Tapeout Explorer", "ccb2b282bf64bcfd2522192d9a52385aafb5845d", "Apache-2.0", "pkg:github/znah/tiny_explorer@{}", "scripts/setup-lab.sh"),
    ("ChipLeap", "b2898e0b6aca929bc5003bf3b7bfd90603ec8ed0", "MIT", "pkg:github/danieltyukov/chipleap@{}", "scripts/setup-lab.sh"),
    ("SiliconForge", "280ac748097c22c37554253d8fc5172d8c3b7cee", "AGPL-3.0-or-later", "pkg:github/pundarikakshntripathi/silicon-forge@{}", "scripts/setup-lab.sh"),
    ("LithoView", "v0.2.0", "Apache-2.0", "pkg:github/auroraldiffraction/lithoview-gds-renderer@{}", "scripts/setup-lab.sh"),
    ("aispice", "v0.3.0", "MIT", "pkg:github/danieltyukov/aispice@{}", "scripts/setup-lab.sh"),
    ("wafer.space GF180MCU project template", "64d27127cdd64d12468e866a831aa6714f2be50a", "Apache-2.0", "pkg:github/wafer-space/gf180mcu-project-template@{}", "scripts/setup-die.sh"),
    ("tt-support-tools", "a329b99ef7e38e8c7953c06e2a02fb94bf67dbdd", "Apache-2.0", "pkg:github/tinytapeout/tt-support-tools@{}", "scripts/setup-shuttle.sh"),
    ("ttsky-verilog-template", "9b7c4c5441c83268b3e53596b471a4e92a3e2ab5", "Apache-2.0", "pkg:github/tinytapeout/ttsky-verilog-template@{}", "scripts/setup-shuttle.sh"),
    ("ttihp-verilog-template", "3b87b05b738e62103995470f655c4d218d6407fb", "Apache-2.0", "pkg:github/tinytapeout/ttihp-verilog-template@{}", "scripts/setup-shuttle.sh"),
    ("ttgf-verilog-template", "e0d770f2c5683019858465324f6a4c36e94504db", "Apache-2.0", "pkg:github/tinytapeout/ttgf-verilog-template@{}", "scripts/setup-shuttle.sh"),
    ("OpenVAF", "aec936732691cd9e5e2cbe371547f6ab718b933f", "GPL version 3", "pkg:github/arpadbuermen/openvaf@{}", "docker/analog.Dockerfile"),
    ("ngspice", "a80f6e3e95d51534905b1f23410a951802666656", MIXED, "pkg:github/ngspice/ngspice@{}", "docker/analog.Dockerfile"),
    ("xschem", "f36d748b25c2892bd2ad7629c016984a08441e1f", "GPL-2.0-or-later", "pkg:github/stefanschippers/xschem@{}", "docker/analog.Dockerfile"),
    ("IHP Open PDK", "63b8b4c493f8822b3fd3c1797a21e2768e7a1ad5", "Apache-2.0", "pkg:github/iic-jku/ihp-open-pdk@{}", "docker/analog.Dockerfile"),
    ("VACASK, one configuration excerpt", "2a432c7ce8f1ace6a709c6090dcd3efa7e9a9491", "AGPL version 3", "pkg:generic/vacask@{}", "docker/analog.Dockerfile"),
    ("open_pdks", "1689ac3f2dc763876eaf967227c7dfe831b031ae", MIXED, "pkg:github/rtimothyedwards/open_pdks@{}", "docker/analog.Dockerfile"),
    ("GDSFactory", "9.51.0", "MIT", "pkg:pypi/gdsfactory@{}", "docker/photonic.Dockerfile"),
    ("UBC PDK", "3.3.5", "MIT", "pkg:pypi/ubcpdk@{}", "docker/photonic.Dockerfile"),
    ("SAX", "0.18.2", "Apache-2.0", "pkg:pypi/sax@{}", "docker/photonic.Dockerfile"),
    ("uv (photonics)", "0.9.26", "MIT OR Apache-2.0", "pkg:pypi/uv@{}", "docker/photonic.Dockerfile"),
    ("jsondiff", "2.2.1", "MIT", "pkg:pypi/jsondiff@{}", "docker/photonic.Dockerfile"),
    ("pytz", "2026.6", "MIT", "pkg:pypi/pytz@{}", "docker/photonic.Dockerfile"),
)  # fmt: skip

PHOTONIC_DEBIAN = {"python3-meep": ("Meep", "GPL-2.0-or-later"),
                   "python3-matplotlib": ("Matplotlib", MIXED), "python3-h5py": ("h5py", MIXED)}

# These are inputs to the optional local circuit image. The Ciel archives contain selected PDK
# files. Their hashes identify the downloads, not the contents of a resulting installation.
ANALOG_ASSETS = (
    ("Ubuntu", "24.04", "pkg:docker/ubuntu", "24.04@sha256:", "562111b88caa79c71391c0c4d3c2114a7d5c35915c20561fd893cb1e07929e6b"),
    ("Rust", "1.90-slim-bookworm", "pkg:docker/rust", "1.90-slim-bookworm@sha256:", "64232e656c058f4468e8d024e990acff04f0fd5a5c0a88a574dc37773d7325c9"),
    ("SKY130 common", "sky130", "pkg:generic/ciel-releases/sky130-common", "fetch_kit sky130 common ", "92e3deed352b9a1aa53d47bc8f3de75e40dec013809c109d36ed4e8d13f74036"),
    ("SKY130 device models", "sky130", "pkg:generic/ciel-releases/sky130_fd_pr", "fetch_kit sky130 sky130_fd_pr ", "79ac105aa2710acf358572aa3762b065bcdd9ed408dc64f3c32d9fb71cdd287e"),
    ("GF180MCU common", "gf180mcu", "pkg:generic/ciel-releases/gf180mcu-common", "fetch_kit gf180mcu common ", "256586ecaea68886ce57942d83a86f82e6e1bc081badf6c9c9b70755f3456a41"),
)  # fmt: skip


def decisions(root):
    """The files to ship, and what stays out with its reason. An entry that ends in / is a folder."""
    ship, keep = [], {}
    for number, line in enumerate((root / LIST).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        sign, _, rest = line.partition(" ")
        name, _, reason = (part.strip() for part in rest.partition("  # "))
        path = PurePosixPath(name)
        if (sign not in ("+", "-") or not path.parts or path.is_absolute() or ".." in path.parts
                or any(c in name for c in "\\*:") or name.removesuffix("/") != str(path)):
            raise ValueError(f"{LIST}:{number} is not a valid entry")
        if name in ship or name in keep:
            raise ValueError(f"{LIST}:{number} repeats {name}")
        if sign == "+":
            if name.endswith("/"):
                raise ValueError(f"{LIST}:{number} ships a folder. List each file")
            ship.append(name)
        elif not reason:
            raise ValueError(f"{LIST}:{number} keeps {name} out without a reason")
        else:
            keep[name] = reason
    both = [n for n in ship if any(k.endswith("/") and n.startswith(k) for k in keep)]
    if both:
        raise ValueError("Listed both ways: " + ", ".join(both))
    return sorted(ship), keep


def undecided(root, ship, keep):
    """Files of this checkout that have no line. Empty outside a checkout, as in an unpacked archive."""
    if not (root / ".git").exists():
        return []
    if not shutil.which("git"):
        raise ValueError("Install Git to check which files belong to this checkout")
    found = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=root, check=True, capture_output=True, text=True,
    ).stdout.split("\0")  # fmt: skip
    folders = tuple(k for k in keep if k.endswith("/"))
    return sorted(
        {n for n in found if n and (root / n).exists() and n not in ship and n not in keep and not n.startswith(folders)}
    )


def blocked(name):
    path = PurePosixPath(name)
    return (
        bool(FOLDERS & set(path.parts))
        or path.name in NAMES
        or path.suffix.lower() in SUFFIXES
        or (path.name.startswith(".env") and path.name != ".env.example")
    )


def read(root, name):
    source = root / name
    if blocked(name):
        raise ValueError(f"{name} is a private or generated kind of file")
    if source.is_symlink() or source.resolve() != source or not source.is_file() or source.stat().st_nlink != 1:
        raise ValueError(f"{name} is missing or is a link")
    data = source.read_bytes()
    if len(data) > MAX_FILE:
        raise ValueError(f"{name} is larger than {MAX_FILE} bytes")
    if name in SCREENSHOTS:
        if digest(data) != SCREENSHOTS[name]:
            raise ValueError(f"{name} differs from the reviewed screenshot")
        return data, ""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = "\0"
    if "\0" in text:
        raise ValueError(f"{name} is not a text file")
    return data, text


def private_text(text):
    """Line numbers that show a home folder or a real email. The text itself is never repeated."""
    for number, line in enumerate(text.splitlines(), 1):
        if HOME_PATH.search(line):
            yield number, "a home folder path"
        if any(not SAMPLE_DOMAINS.fullmatch(m[1]) for m in EMAIL.finditer(line)):
            yield number, "an email address"


def imports(name, text, root):
    """Files of this project that a Python file imports."""
    wanted = set()
    for node in ast.walk(ast.parse(text, name)):
        if isinstance(node, ast.Import):
            modules = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                package = PurePosixPath(name).parts[: -node.level]
                base = ".".join([*package, *filter(None, [base])])
            modules = [base, *(f"{base}.{a.name}" for a in node.names)]
        else:
            continue
        for module in modules:
            path = module.replace(".", "/") + ".py"
            if module.startswith("harness") and (root / path).is_file():
                wanted.add(path)
    return wanted


def links(name, text):
    """Files that a Markdown page links to inside the project."""
    for target in LINK.findall(text):
        target = target.partition("#")[0]
        if target and not re.match(r"[a-z][a-z0-9+.-]*:", target, re.IGNORECASE):
            yield os.path.normpath(PurePosixPath(name).parent / target).replace(os.sep, "/")


def checked_selection(root):
    ship, keep = decisions(root)
    if new := undecided(root, ship, keep):
        lines = "\n".join(f"  {n}" for n in new)
        raise ValueError(f"Decide these files in {LIST}, with `+ path` or `- path  # reason`:\n{lines}")
    return ship, keep


def collect(root):
    """Every listed file as bytes, after the checks that need no other tool."""
    ship, keep = decisions(root)
    problems, files, texts = [], {}, {}
    for name in ship:
        try:
            files[name], texts[name] = read(root, name)
            if name == LIST:
                # No local exclusions, reviewer notes or paths in the published project.
                intro = "# Public source files. Add one + line for each new file.\n"
                texts[name] = intro + "".join(f"+ {path}\n" for path in ship)
                files[name] = texts[name].encode()
            elif name == "CHANGELOG.md":
                # The public archive starts with the first preview. Keep older entries in the checkout.
                texts[name] = texts[name].partition(HISTORY)[0].rstrip() + "\n"
                if re.search(r"^## 0\.2\.0b\d+", texts[name], re.M):
                    raise ValueError("Restore the private history boundary in CHANGELOG.md")
                files[name] = texts[name].encode()
        except ValueError as error:
            problems.append(str(error))
    for name, text in texts.items():
        problems += [f"{name}:{number} shows {what}" for number, what in private_text(text)]
        if name.endswith(".py"):
            problems += [f"{name} imports {n}, which is not listed" for n in sorted(imports(name, text, root) - set(ship))]
        if name.endswith(".md"):
            problems += [f"{name} links to {n}, which is not listed" for n in sorted(set(links(name, text)) - set(ship))]
    for name in ("LICENSE", "THIRD_PARTY.md", "README.md", "CHANGELOG.md", "pyproject.toml", "uv.lock", LIST):
        if name not in ship:
            problems.append(f"{name} has to ship")
    if problems:
        raise ValueError("\n".join(problems))
    return files


def packages(files, project):
    """The locked Python packages, after checking where they come from."""
    locked = {p["name"]: p for p in tomllib.loads(files["uv.lock"].decode())["package"]}
    own = locked.pop(project["name"], {})
    declared = {re.match(r"[\w.-]+", d)[0].lower() for d in project.get("dependencies", [])}
    optional = {k: {re.match(r"[\w.-]+", d)[0].lower() for d in deps}
                for k, deps in project.get("optional-dependencies", {}).items()}
    locked_optional = {k: {d["name"] for d in deps} for k, deps in own.get("optional-dependencies", {}).items()}
    if (own.get("version") != project["version"] or optional != locked_optional
            or declared != {d["name"] for d in own.get("dependencies", [])}):
        raise ValueError("uv.lock is older than pyproject.toml. Run uv lock")
    if new := sorted(set(locked) - set(PYTHON)):
        raise ValueError("Add the license of these packages to package-source.py: " + ", ".join(new))
    for name, item in locked.items():
        held = [*item.get("wheels", []), *([item["sdist"]] if "sdist" in item else [])]
        if (
            item["source"] != {"registry": "https://pypi.org/simple"}
            or not held
            or not all(h["url"].startswith("https://files.pythonhosted.org/") and h.get("hash", "").startswith("sha256:") for h in held)
        ):
            raise ValueError(f"uv.lock does not take {name} from PyPI with a hash")
    return locked, declared.union(*optional.values())


def sbom(files):
    """A CycloneDX list of what the project needs. Without a date or a random number, to stay repeatable."""
    config = tomllib.loads(files["pyproject.toml"].decode())
    project = config["project"]
    locked, declared = packages(files, project)
    purl = {n: f"pkg:pypi/{n}@{p['version']}" for n, p in locked.items()}

    def terms(value):
        # SPDX identifiers have no spaces. Anything else is a plain description.
        return [{"license": {"name" if " " in value else "id": value}}]

    def note(**values):
        return [{"name": f"silico:{k}", "value": v} for k, v in sorted(values.items())]

    components, graph = [], []
    for name in sorted(locked):
        license_id, why = PYTHON[name]
        components.append(
            {
                "type": "library", "bom-ref": purl[name], "name": name, "version": locked[name]["version"],
                "purl": purl[name], "scope": "required" if project.get("dependencies") else "optional", "licenses": terms(license_id),
                "properties": note(bundled="no", pinned_in="uv.lock", why=why),
            }
        )  # fmt: skip
        needs = [*locked[name].get("dependencies", []), *sum(locked[name].get("optional-dependencies", {}).values(), [])]
        graph.append({"ref": purl[name], "dependsOn": sorted({purl[n["name"]] for n in needs})})
    for name, version, license_id, url, source in TOOLS:
        if source not in files:
            continue
        if name == "Hatchling":
            if "build-system" not in config:
                continue
            if config["build-system"].get("requires") != [f"hatchling=={version}"]:
                raise ValueError("Review the build backend pin in pyproject.toml")
        if version.encode() not in files[source]:
            raise ValueError(f"{source} no longer pins {name} at {version}. Review it and update package-source.py")
        url = url.format(version)
        components.append(
            {
                "type": "container" if url.startswith("pkg:docker") else "application", "bom-ref": url, "name": name,
                "version": version, "purl": url, "scope": "optional", "licenses": terms(license_id),
                "properties": note(bundled="no", pinned_in=source),
            }
        )  # fmt: skip
    analog = "docker/analog.Dockerfile"
    if analog in files:
        revision = next(c["version"] for c in components if c["name"] == "open_pdks")
        for name, tag, package, marker, sha in ANALOG_ASSETS:
            if (marker + sha).encode() not in files[analog]:
                raise ValueError(f"{analog} no longer pins the reviewed digest of {name}")
            container = package.startswith("pkg:docker/")
            version = tag if container else f"{tag}-{revision}"
            url = f"{package}@{version}"
            components.append({
                "type": "container" if container else "library", "name": name, "version": version,
                "purl": url, "bom-ref": url, "scope": "optional", "licenses": terms(MIXED),
                "hashes": [{"alg": "SHA-256", "content": sha}], "properties": note(bundled="no", pinned_in=analog),
            })
    photonic = "docker/photonic.Dockerfile"
    if photonic in files:
        recipe = files[photonic].decode()
        if not recipe.startswith("FROM python:3.12-slim-bookworm\n"):
            raise ValueError("Review the base image of the photonics recipe")
        url = "pkg:docker/python@3.12-slim-bookworm"
        components.append({
            "type": "container", "name": "Python (photonics)", "version": "3.12-slim-bookworm", "purl": url,
            "bom-ref": url, "scope": "optional", "licenses": terms(MIXED),
            "properties": note(bundled="no", installed_by=photonic, version="tag without a fixed digest"),
        })
        for package, (name, terms_id) in PHOTONIC_DEBIAN.items():
            if package not in recipe.split():
                raise ValueError(f"Review the {name} installation in the photonics image")
            url = f"pkg:deb/debian/{package}"
            components.append({
                "type": "library", "name": name, "purl": url, "bom-ref": url, "scope": "optional",
                "licenses": terms(terms_id),
                "properties": note(bundled="no", installed_by=photonic, version="unpinned Debian package"),
            })
    main = f"pkg:generic/{project['name']}@{project['version']}"
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "version": 1,
        "metadata": {
            "component": {
                "type": "application", "bom-ref": main, "name": project["name"], "version": project["version"],
                "purl": main, "licenses": terms(project["license"]),
            }
        },
        "components": components,
        "dependencies": [{"ref": main, "dependsOn": sorted(purl[n] for n in declared)}, *graph],
    }  # fmt: skip


def released(files):
    """The version, and the date of its changelog entry as the time of every file."""
    version = tomllib.loads(files["pyproject.toml"].decode())["project"]["version"]
    header = next((ln for ln in files["CHANGELOG.md"].decode().splitlines() if ln.startswith("## ")), "")
    prefix = f"## {version} · "
    if not header.startswith(prefix):
        raise ValueError(f"The newest changelog entry is not {version}")
    return version, date.fromisoformat(header.removeprefix(prefix).strip()).timetuple()[:6]


def scan(files):
    """Look for credentials in a copy. Gitleaks runs on this computer."""
    scanner = shutil.which("gitleaks")
    if not scanner:
        raise ValueError("Install Gitleaks 8.24 or newer. The archive is not built without the credential check")
    with tempfile.TemporaryDirectory(prefix="silico-source-") as work:
        for name, data in files.items():
            target = Path(work) / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        found = subprocess.run([scanner, "dir", "--no-banner", "--redact=100", work], capture_output=True, text=True)
    if found.returncode:
        raise ValueError("Gitleaks stopped the build:\n" + (found.stdout + found.stderr).replace(work, TOP))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def inventoried(files):
    """Identical inventories for the source ZIP and the source distribution."""
    files = dict(files)
    files[SBOM] = (json.dumps(sbom(files), indent=1, ensure_ascii=False) + "\n").encode()
    files[MANIFEST] = "".join(f"{digest(files[n])}  {n}\n" for n in sorted(files)).encode()
    return files


def permissions(name):
    return 0o755 if name.endswith((".sh", ".command")) else 0o644


def public_tree(files, target, *, create=False):
    """Make or check an isolated, history-free set for a first publication.
    Never infer publishable files from Git's index or from ignore patterns."""
    if target.is_symlink():
        raise ValueError("Choose a directory without a link")
    target = target.resolve()
    for parent in (target, *target.parents):
        git = parent / ".git"
        if git.exists() or git.is_symlink() or ((parent / "HEAD").exists() and (parent / "objects").exists()):
            raise ValueError("Choose a directory outside every Git repository")
    if create:
        target.mkdir(mode=0o700, exist_ok=False)
        for name, data in files.items():
            path = target / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(data)
            path.chmod(permissions(name))
    expected = {target / name for name in files}
    directories = {p for path in expected for p in path.parents if p.is_relative_to(target)}
    seen = set()

    def visit(folder):
        for path in folder.iterdir():
            if path.is_symlink():
                raise ValueError("Unexpected link in the public tree")
            if path in directories and path.is_dir():
                visit(path)
                continue
            if path not in expected or not path.is_file() or path.stat().st_nlink != 1:
                raise ValueError("Unexpected file or directory in the public tree")
            name = path.relative_to(target).as_posix()
            if (path.stat().st_size != len(files[name]) or path.read_bytes() != files[name]
                    or (os.name == "posix" and path.stat().st_mode & 0o777 != permissions(name))):
                raise ValueError(f"{name} differs from the reviewed public source")
            seen.add(path)

    visit(target)
    if seen != expected:
        raise ValueError("Missing files in the public tree")
    return len(seen)


def pack(files, target, stamp):
    """Stored without compression, because the compressed bytes depend on the zlib of each Python."""
    files = inventoried(files)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_STORED) as z:
        for name in sorted(files):
            entry = zipfile.ZipInfo(f"{TOP}/{name}", stamp)
            entry.create_system = 3
            entry.external_attr = (0o100000 | permissions(name)) << 16
            z.writestr(entry, files[name], zipfile.ZIP_STORED)
    return len(files)


def verify(archive, *, require_checksum=False):
    """Compare an archive with its checksum file and its manifest. Nothing is unpacked."""
    archive = Path(archive)
    note = archive.with_name(archive.name + ".sha256")
    if require_checksum and not note.is_file():
        raise ValueError("The adjacent .sha256 file is missing")
    if note.is_file():
        with archive.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        if note.read_text().strip() != f"{checksum}  {archive.name}":
            raise ValueError("The archive does not match its .sha256 file")
    with zipfile.ZipFile(archive) as z:
        entries = z.infolist()
        names = [e.filename for e in entries]
        if len({n.casefold() for n in names}) != len(names):
            raise ValueError("The archive repeats a file")
        for entry in entries:
            path = PurePosixPath(entry.filename)
            name = entry.filename.removeprefix(TOP + "/")
            if (path.parts[:1] != (TOP,) or len(path.parts) < 2 or ".." in path.parts
                    or any(c in name for c in "\\:") or str(path) != entry.filename
                    or (name not in (MANIFEST, SBOM) and blocked(name))
                    or entry.file_size > MAX_FILE or entry.compress_type != zipfile.ZIP_STORED
                    or (entry.external_attr >> 16) not in (0o100644, 0o100755)):
                raise ValueError("The archive holds an unexpected kind of entry")
        listed = {}
        if f"{TOP}/{MANIFEST}" not in names:
            raise ValueError("The archive has no manifest")
        for line in z.read(f"{TOP}/{MANIFEST}").decode().splitlines():
            value, _, name = line.partition("  ")
            if not name or name == MANIFEST or f"{TOP}/{name}" in listed or not re.fullmatch(r"[a-f0-9]{64}", value):
                raise ValueError("Invalid or repeated line in the manifest")
            listed[f"{TOP}/{name}"] = value
        if set(names) != {*listed, f"{TOP}/{MANIFEST}"}:
            raise ValueError("The archive and its manifest list different files")
        if wrong := [n for n, value in listed.items() if digest(z.read(n)) != value]:
            raise ValueError("Changed after the build: " + ", ".join(wrong))
    return len(names)


def build(root, folder, *, legacy_filename=False):
    """Write the archive and its checksum. A different archive of the same version is never replaced."""
    files = collect(root)
    version, stamp = released(files)
    scan(files)
    folder.mkdir(parents=True, exist_ok=True)
    prefix = "Silico" if legacy_filename else "Silico-source"
    output = folder / f"{prefix}-{version}.zip"
    note = output.with_name(output.name + ".sha256")
    if output.is_symlink() or note.is_symlink() or (note.exists() and note.stat().st_nlink != 1):
        raise ValueError("Choose an output without links")
    with tempfile.TemporaryDirectory(prefix=".silico-", dir=folder) as work:
        made = Path(work) / output.name
        count = pack(files, made, stamp)
        verify(made)
        if output.exists() and output.read_bytes() != made.read_bytes():
            raise ValueError(f"{output.name} exists with other contents. Raise the version or choose another --output")
        made.replace(output)
    note.write_text(f"{digest(output.read_bytes())}  {output.name}\n")
    return output, count


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build the public source archive from scripts/source-files.txt.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="run every check and write nothing")
    mode.add_argument("--verify", metavar="FILE", help="check a finished archive")
    mode.add_argument("--export-tree", type=Path, metavar="DIR", help="write the public source files to a new folder outside Git")
    mode.add_argument("--check-tree", type=Path, metavar="DIR", help="compare a history-free folder with the reviewed files")
    parser.add_argument("--output", type=Path, default=ROOT / "runs/release", help="folder for the archive")
    args = parser.parse_args(argv)
    try:
        if args.verify:
            print(f"Intact · {verify(args.verify, require_checksum=True)} files")
            return 0
        ship, keep = checked_selection(ROOT)
        if args.check or args.export_tree or args.check_tree:
            files = collect(ROOT)
            released(files)
            sbom(files)
            scan(files)
            if args.export_tree or args.check_tree:
                count = public_tree(files, args.export_tree or args.check_tree, create=bool(args.export_tree))
                print(f"Public tree verified · {count} files without Git history")
            else:
                print(f"Ready · {len(files)} files, {len(keep)} entries kept out")
            return 0
        output, count = build(ROOT, args.output.resolve())
        print(f"{output}\n{count} files · sha256 {digest(output.read_bytes())}")
        return 0
    except (OSError, ValueError, zipfile.BadZipFile, subprocess.SubprocessError) as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main())
