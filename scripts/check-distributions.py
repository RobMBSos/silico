#!/usr/bin/env python3
"""Compare the sdist and wheel in a release folder with the reviewed source list. Never extract either."""

import argparse
import base64
import csv
import hashlib
import io
import runpy
import stat
import sys
import tarfile
import tomllib
import zipfile
from email.parser import BytesParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
source = runpy.run_path(str(ROOT / "scripts/package-source.py"))


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def contents(files, stamp):
    """The embedded source must be byte-identical to the downloadable ZIP, down to its inventory."""
    packed = io.BytesIO()
    source["pack"](files, packed, stamp)
    return {n: b for n, b in files.items() if n.startswith("harness/")} | {"harness/_source.zip": packed.getvalue()}


def check_sdist(path, prefix, files):
    expected = {prefix + "/" + name: data for name, data in files.items()}
    info = prefix + "/PKG-INFO"
    with tarfile.open(path, "r:gz") as src:
        entries = src.getmembers()
        require(len(entries) == len(expected) + 1 and {e.name for e in entries} == {*expected, info},
                "The Python source distribution has different files from the public source list")
        for entry in entries:
            require(entry.isreg() and not entry.issparse() and not (entry.uid or entry.gid or entry.uname or entry.gname),
                    f"Unexpected tar entry or owner for {entry.name}")
            if entry.name == info:
                require(entry.size < 100_000, "Oversized PKG-INFO")
                continue
            data = expected[entry.name]
            require(entry.size == len(data) and src.extractfile(entry).read() == data, f"Changed source in {entry.name}")
        return src.extractfile(info).read()


def check_wheel(path, prefix, files, metadata, stamp):
    info = prefix + ".dist-info/"
    expected = contents(files, stamp)
    expected[info + "METADATA"] = metadata
    expected[info + "entry_points.txt"] = b"[console_scripts]\nchip = harness.cli:main\n"
    expected[info + "licenses/LICENSE"] = files["LICENSE"]
    expected[info + "licenses/THIRD_PARTY.md"] = files["THIRD_PARTY.md"]
    expected[info + "WHEEL"] = (b"Wheel-Version: 1.0\nGenerator: hatchling 1.33.0\n"
                                b"Root-Is-Purelib: true\nTag: py3-none-any\n")
    record = info + "RECORD"
    with zipfile.ZipFile(path) as wheel:
        names = wheel.namelist()
        require(len(names) == len(expected) + 1 and set(names) == {*expected, record},
                "The wheel has missing or unreviewed members")
        # Metadata entries carry only permissions. The payload also carries a file type.
        require(all(stat.S_IFMT(e.external_attr >> 16) in (0, stat.S_IFREG) for e in wheel.infolist()),
                "Unexpected link in wheel")
        rows = {record: ("", "")}
        for name, data in expected.items():
            require(wheel.getinfo(name).file_size == len(data) and wheel.read(name) == data, f"Changed member in {name}")
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
            rows[name] = ("sha256=" + digest, str(len(data)))
        require(wheel.getinfo(record).file_size < 1_000_000, "Oversized RECORD")
        for name, digest, size in csv.reader(io.StringIO(wheel.read(record).decode())):
            require(rows.pop(name, None) == (digest, size), f"Invalid wheel RECORD row for {name}")
        require(not rows, "Incomplete wheel RECORD")


def check(directory, root=ROOT):
    files = source["collect"](root)
    version, stamp = source["released"](files)
    prefix = "chip_harness-" + version
    project = tomllib.loads(files["pyproject.toml"].decode())["project"]
    sdist = directory / (prefix + ".tar.gz")
    wheel = directory / (prefix + "-py3-none-any.whl")
    require(all(p.is_file() and not p.is_symlink() for p in (sdist, wheel)), "Missing distribution or unexpected link")
    metadata = check_sdist(sdist, prefix, source["inventoried"](files))
    message = BytesParser().parsebytes(metadata)
    require(message.get_all("Name") == [project["name"]] and message.get_all("Version") == [version]
            and message.get_all("Summary") == [project["description"]]
            and message.get_all("License-Expression") == [project["license"]]
            and message.get_all("Requires-Python") == [project["requires-python"]]
            and message.get_all("License-File") == ["LICENSE", "THIRD_PARTY.md"]
            and message.get_all("Provides-Extra") == ["postgres"]
            and message.get_all("Requires-Dist") == [project["optional-dependencies"]["postgres"][0] + "; extra == 'postgres'"]
            and message.get_all("Metadata-Version") == ["2.5"] and len(message) == 11
            and message.get_all("Description-Content-Type") == ["text/markdown"]
            and message.get_payload(decode=True) == files["README.md"]
            and not message.defects, "Unexpected metadata in PKG-INFO")
    check_wheel(wheel, prefix, files, metadata, stamp)
    return sdist, wheel


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="directory with the output of uv build")
    try:
        for path in check(parser.parse_args().directory):
            with path.open("rb") as stream:
                print(hashlib.file_digest(stream, "sha256").hexdigest(), " " + path.name)
    except (OSError, KeyError, TypeError, ValueError, tarfile.TarError, csv.Error, zipfile.BadZipFile) as exc:
        print(f"Distribution check failed. {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
