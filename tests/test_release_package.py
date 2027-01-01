"""The public source archive, built from small made-up projects in temporary folders."""

import importlib.util
import io
import json
import os
import re
import runpy
import shutil
import subprocess
import tarfile
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("package_source", ROOT / "scripts/package-source.py")
source = importlib.util.module_from_spec(spec)
spec.loader.exec_module(source)
distributions = runpy.run_path(str(ROOT / "scripts/check-distributions.py"))

# Built from parts, so that this file passes the check that it tests.
HOME = "/Us" + "ers/someone/project"
MAIL = "someone" + "@" + "notexample.com"
PYPI = 'source = { registry = "https://pypi.org/simple" }\n'
WHEEL = 'wheels = [{ url = "https://files.pythonhosted.org/a.whl", hash = "sha256:00" }]\n'
LOCK = (
    '[[package]]\nname = "sample"\nversion = "1.0"\nsource = { editable = "." }\ndependencies = [{ name = "psycopg" }]\n'
    f'[[package]]\nname = "psycopg"\nversion = "3.3"\n{PYPI}{WHEEL}dependencies = [{{ name = "tzdata" }}]\n'
    f'[[package]]\nname = "tzdata"\nversion = "2026.1"\n{PYPI}{WHEEL}'
)
PROJECT = {
    "LICENSE": "Apache License\n",
    "THIRD_PARTY.md": "# Credits\n",
    "README.md": "# Sample\n\nSee the [credits](THIRD_PARTY.md) and [web](https://example.com/a).\n",
    "CHANGELOG.md": "# Changes\n\n## 1.0 · 2026-01-02\n\n- First.\n\n## 0.9 · 2026-01-01\n",
    "pyproject.toml": '[project]\nname = "sample"\nversion = "1.0"\nlicense = "Apache-2.0"\n'
    'dependencies = ["psycopg[binary]>=3.2"]\n',
    "uv.lock": LOCK,
    "harness/one.py": "from harness import two\n",
    "harness/two.py": "VALUE = 2\n",
    "scripts/start.sh": "echo start\n",
}


class PackageTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name).resolve()
        self.root = self.work / "project"
        self.lines = [f"+ {n}" for n in (*PROJECT, source.LIST)]
        for name, text in PROJECT.items():
            self.write(name, text)
        self.save()

    def write(self, name, text, root=None):
        path = (root or self.root) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode())
        return path

    def save(self, *extra):
        self.write(source.LIST, "# Sample list\n\n" + "\n".join([*self.lines, *extra]) + "\n")

    def add(self, name, text):
        self.write(name, text)
        self.lines.append(f"+ {name}")
        self.save()

    def build(self, out="out", root=None):
        with patch.object(source, "scan"):
            return source.build(root or self.root, self.work / out)[0]

    def refuse(self, words):
        with self.assertRaisesRegex(ValueError, words) as caught:
            source.collect(self.root)
        return str(caught.exception)

    def test_same_files_give_the_same_bytes(self):
        first = self.build("a")
        for path in self.root.rglob("*"):
            os.utime(path, (1, 1))
            path.chmod(0o700)
        second = self.build("b")
        self.assertEqual(first.read_bytes(), second.read_bytes())
        self.assertEqual(first.name, "Silico-source-1.0.zip")
        note = (first.parent / (first.name + ".sha256")).read_text()
        self.assertEqual(note, f"{source.digest(first.read_bytes())}  {first.name}\n")
        with zipfile.ZipFile(first) as z:
            entries = {e.filename: e for e in z.infolist()}
            listed = z.read("Silico/MANIFEST.sha256").decode()
        self.assertEqual({e.date_time for e in entries.values()}, {(2026, 1, 2, 0, 0, 0)})
        self.assertEqual(entries["Silico/scripts/start.sh"].external_attr >> 16, 0o100755)
        self.assertEqual(entries["Silico/README.md"].external_attr >> 16, 0o100644)
        self.assertEqual(
            {ln.split("  ", 1)[1] for ln in listed.splitlines()},
            {n.removeprefix("Silico/") for n in entries} - {"MANIFEST.sha256"},
        )
        self.assertEqual(source.verify(first), len(entries))

    def test_public_tree_matches_only_reviewed_files_and_has_no_history(self):
        self.save("- notes/  # Private")
        self.write("notes/hidden.md", "internal")
        self.write("CHANGELOG.md", PROJECT["CHANGELOG.md"] + source.HISTORY + "\n\nInternal\n")
        files = source.collect(self.root)
        tree = self.work / "public"
        self.assertEqual(source.public_tree(files, tree, create=True), len(files))
        self.assertEqual(files, source.collect(tree))
        self.assertFalse((tree / "notes").exists())
        self.assertNotIn("Internal", (tree / "CHANGELOG.md").read_text())
        self.assertNotIn("notes/", (tree / source.LIST).read_text())
        with self.assertRaises(FileExistsError):
            source.public_tree(files, tree, create=True)
        self.write("harness/.local", "private", tree)
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            source.public_tree(files, tree)

    def test_public_tree_rejects_parent_git_links_and_modified_files(self):
        files = source.collect(self.root)
        (self.root / ".git").mkdir()
        with self.assertRaisesRegex(ValueError, "outside every Git"):
            source.public_tree(files, self.root / "output", create=True)
        self.assertFalse((self.root / "output").exists())
        tree = self.work / "clean"
        source.public_tree(files, tree, create=True)
        self.write("README.md", "unexpected", tree)
        with self.assertRaisesRegex(ValueError, "differs"):
            source.public_tree(files, tree)
        self.write("README.md", files["README.md"], tree)
        (tree / "more").symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "link"):
            source.public_tree(files, tree)

    def test_an_unpacked_archive_builds_itself_again(self):
        self.save("- notes/  # Private")
        self.write("notes/private.md", "private")
        self.write("CHANGELOG.md", PROJECT["CHANGELOG.md"] + source.HISTORY + "\n\nPrivate examples\n")
        first = self.build("a")
        with zipfile.ZipFile(first) as z:
            self.assertFalse([n for n in z.namelist() if "notes" in n])
            self.assertNotIn(b"notes/", z.read("Silico/" + source.LIST))
            self.assertNotIn(b"Private examples", z.read("Silico/CHANGELOG.md"))
            z.extractall(self.work / "copy")
        copy = self.work / "copy/Silico"
        self.assertEqual(source.undecided(copy, *source.decisions(copy)), [])
        self.assertEqual(self.build("b", copy).read_bytes(), first.read_bytes())

    def test_local_checkout_needs_git_and_no_links(self):
        (self.root / ".git").mkdir()
        with patch.object(shutil, "which", return_value=None), self.assertRaisesRegex(ValueError, "Install Git"):
            source.undecided(self.root, *source.decisions(self.root))
        (self.root / "other.md").hardlink_to(self.root / "README.md")
        self.refuse("missing or is a link")

    def test_unmarked_earlier_history_stops_the_build(self):
        self.write("CHANGELOG.md", PROJECT["CHANGELOG.md"] + "## 0.2.0b1 · 2022-01-01\n")
        self.refuse("history boundary")

    @unittest.skipUnless(shutil.which("git"), "Git is not installed")
    def test_a_file_without_a_decision_is_named(self):
        self.write(".gitignore", "ignored/\n")
        self.write("ignored/a.txt", "a")
        self.write("notes/b.md", "b")
        self.write("harness/new.py", "")
        subprocess.run(["git", "init", "-q", str(self.root)], check=True, capture_output=True)
        found = source.undecided(self.root, *source.decisions(self.root))
        self.assertEqual(found, [".gitignore", "harness/new.py", "notes/b.md"])
        self.save("- notes/  # Private", "- .gitignore  # Sample")
        found = source.undecided(self.root, *source.decisions(self.root))
        self.assertEqual(found, ["harness/new.py"])
        errors = io.StringIO()
        with patch.object(source, "ROOT", self.root), redirect_stderr(errors), redirect_stdout(io.StringIO()):
            self.assertEqual(source.main(["--output", str(self.work / "none")]), 1)
        self.assertIn("harness/new.py", errors.getvalue())
        self.assertFalse((self.work / "none").exists())

    def test_private_kinds_never_ship(self):
        for name in (
            ".env", ".env.local", "AGENTS.md", "docs/CLAUDE.md", "runs/a.txt", "a/private/b.md", "chip.gds",
            "coil.s2p", "server.key", "run.log", "experiments.jsonl", ".git/config", "HANDOFF.md",
        ):  # fmt: skip
            with self.subTest(name=name):
                self.assertTrue(source.blocked(name))
        for name in (".env.example", ".gitignore", "Start Silico.command", "docs/START.md"):
            self.assertFalse(source.blocked(name))
        self.add("runs/result.json", "{}")
        self.refuse("runs/result.json is a private or generated kind")

    def test_links_binaries_and_missing_files_are_refused(self):
        (self.root / "docs").mkdir()
        (self.root / "docs/a.md").symlink_to(self.root / "README.md")
        self.write("docs/b.md", b"\xff\x00")
        self.save("+ docs/a.md", "+ docs/b.md", "+ docs/c.md")
        message = self.refuse("docs/a.md is missing or is a link")
        self.assertIn("docs/b.md is not a text file", message)
        self.assertIn("docs/c.md is missing", message)

    def test_sdist_rejects_repeated_members_private_files_links_and_different_bytes(self):
        test = self.work / "sample.tar.gz"
        def pack(*pairs):
            with tarfile.open(test, "w:gz") as archive:
                for name, value in [("PKG-INFO", b"info"), *pairs]:
                    info = tarfile.TarInfo("sample/" + name)
                    if value is None:
                        info.type = tarfile.SYMTYPE
                        info.linkname = "PKG-INFO"
                        archive.addfile(info)
                    else:
                        info.size = len(value)
                        archive.addfile(info, io.BytesIO(value))

        wanted = ("license", b"public")
        verify = distributions["check_sdist"]
        pack(wanted)
        self.assertEqual(verify(test, "sample", dict([wanted])), b"info")
        for pairs in [(wanted, wanted), (wanted, ("private", b"x")), (("license", None),), (("license", b"edited"),)]:
            with self.subTest(pairs=pairs), self.assertRaises(ValueError):
                pack(*pairs)
                verify(test, "sample", dict([wanted]))

    def test_wheel_embeds_the_entire_public_source_and_refuses_unlisted_files(self):
        files = source.collect(self.root)
        stamp = source.released(files)[1]
        wheel = distributions["contents"](files, stamp)
        path = self.work / "sample.whl"
        self.assertEqual(wheel["harness/_source.zip"], self.build().read_bytes())
        self.assertEqual(set(wheel), {"harness/one.py", "harness/two.py", "harness/_source.zip"})
        with zipfile.ZipFile(path, "w") as archive:
            for name, data in wheel.items():
                archive.writestr(name, data)
            archive.writestr("private/data.txt", "unexpected")
        with self.assertRaisesRegex(ValueError, "unreviewed"):
            distributions["check_wheel"](path, "sample", files, b"info", stamp)

    def test_a_replacement_picture_or_extra_metadata_requires_review(self):
        for name in source.SCREENSHOTS:
            data, text = source.read(ROOT, name)
            self.assertEqual(text, "")
            self.assertTrue(data.startswith(b"\x89PNG"))
            self.write(name, data + b"hidden data")
            with self.assertRaisesRegex(ValueError, "reviewed screenshot"):
                source.read(self.root, name)

    def test_private_text_is_reported_without_repeating_it(self):
        self.add("docs/a.md", f"one\n{HOME}\n{MAIL}\nyou@example.com me@laptop.local\n")
        message = self.refuse("docs/a.md:2 shows a home folder path")
        self.assertIn("docs/a.md:3 shows an email address", message)
        self.assertNotIn("docs/a.md:4", message)
        self.assertNotIn("someone", message)

    def test_machine_paths_and_personal_studio_folders_are_excluded(self):
        studio = "~" + "/.local/share/chip-harness/studio/projects/"
        for root in ("/private/" + "tmp/", "/Vol" + "umes/", "/ro" + "ot/", "~" + "/", studio):
            with self.subTest(root=root):
                self.write("README.md", "Sample at " + root + "demo-owner/chip\n")
                message = self.refuse("README.md:1 shows a home folder path")
                self.assertNotIn("demo-owner", message)
        self.write("README.md", "Projects live in " + studio + "\n")
        self.save()

    def test_an_import_or_a_link_to_a_missing_file_stops(self):
        self.lines.remove("+ harness/two.py")
        self.save("- harness/two.py  # Sample")
        self.refuse("harness/one.py imports harness/two.py")
        self.lines.append("+ harness/two.py")
        self.write("README.md", "[a](docs/none.md#part)\n")
        self.save()
        self.refuse("README.md links to docs/none.md")

    def test_wrong_lists(self):
        for line, words in (
            ("+ README.md", "repeats"),
            ("+ harness/*.py", "not a valid"),
            ("+ ../secret", "not a valid"),
            ("+ /etc/hosts", "not a valid"),
            ("+ docs/", "ships a folder"),
            ("- notes/", "without a reason"),
            ("? notes", "not a valid"),
            ("- harness/  # Sample", "both ways"),
        ):
            with self.subTest(line=line):
                self.save(line)
                with self.assertRaisesRegex(ValueError, words):
                    source.decisions(self.root)
        self.lines.remove("+ LICENSE")
        self.save()
        self.refuse("LICENSE has to ship")

    def test_the_bill_of_materials_follows_the_sources(self):
        files = source.collect(self.root)
        made = source.sbom(files)
        self.assertEqual(made["metadata"]["component"]["licenses"], [{"license": {"id": "Apache-2.0"}}])
        self.assertEqual([c["purl"] for c in made["components"]], ["pkg:pypi/psycopg@3.3", "pkg:pypi/tzdata@2026.1"])
        self.assertEqual(
            {d["ref"]: d["dependsOn"] for d in made["dependencies"]},
            {
                "pkg:generic/sample@1.0": ["pkg:pypi/psycopg@3.3"],
                "pkg:pypi/psycopg@3.3": ["pkg:pypi/tzdata@2026.1"],
                "pkg:pypi/tzdata@2026.1": [],
            },
        )
        self.assertNotIn("timestamp", json.dumps(made))
        self.assertNotIn("serialNumber", made)
        extra = f'[[package]]\nname = "unknown-package"\nversion = "1"\n{PYPI}{WHEEL}'
        for name, old, new, words in (
            ("uv.lock", 'name = "sample"\nversion = "1.0"', 'name = "sample"\nversion = "0.9"', "older than pyproject"),
            ("pyproject.toml", '"psycopg[binary]>=3.2"', '"psycopg", "other"', "older than pyproject"),
            ("uv.lock", LOCK, LOCK + extra, "unknown-package"),
            ("uv.lock", "https://pypi.org/simple", "https://mirror.example.com/simple", "from PyPI with a hash"),
            ("uv.lock", "files.pythonhosted.org", "files.example.com", "from PyPI with a hash"),
            ("uv.lock", ', hash = "sha256:00"', "", "from PyPI with a hash"),
        ):
            with self.subTest(words=words, new=new[:40]), self.assertRaisesRegex(ValueError, words):
                source.sbom({**files, name: files[name].decode().replace(old, new).encode()})
        with self.assertRaisesRegex(ValueError, "no longer pins wafer.space"):
            source.sbom({**files, "scripts/setup-die.sh": b"rev=other\n"})

    def test_a_changed_archive_is_noticed(self):
        good = self.build()
        with zipfile.ZipFile(good) as z:
            files = {n: z.read(n) for n in z.namelist()}

        def remake(changes):
            path = self.work / "changed.zip"
            with zipfile.ZipFile(path, "w") as z:
                for name, data in {**files, **changes}.items():
                    entry = zipfile.ZipInfo(name)
                    entry.external_attr = 0o100644 << 16
                    z.writestr(entry, data)
            return path

        self.assertEqual(source.verify(remake({})), len(files))
        with self.assertRaisesRegex(ValueError, "sha256 file is missing"):
            source.verify(remake({}), require_checksum=True)
        manifest = "Silico/" + source.MANIFEST
        for changes, words in (
            ({"Silico/README.md": b"other"}, "Changed after the build: Silico/README.md"),
            ({"Silico/extra.txt": b"x"}, "list different files"),
            ({"Silico/../out.txt": b"x"}, "unexpected kind"),
            ({"other/a.txt": b"x"}, "unexpected kind"),
            ({"Silico//other.txt": b"x"}, "unexpected kind"),
            ({"Silico/a\\b.txt": b"x"}, "unexpected kind"),
            ({"Silico/runs/hello": b"private"}, "unexpected kind"),
            ({"Silico/extra.txt": b"x" * (source.MAX_FILE + 1)}, "unexpected kind"),
            ({"Silico/readme.md": b"other"}, "repeats a file"),
            ({manifest: files[manifest] * 2}, "repeated line"),
        ):
            with self.subTest(words=words), self.assertRaisesRegex(ValueError, words):
                source.verify(remake(changes))
        good.with_name(good.name + ".sha256").write_text("0" * 64 + "  x\n")
        with self.assertRaisesRegex(ValueError, "sha256 file"):
            source.verify(good)

    def test_a_released_version_is_not_replaced(self):
        first = self.build()
        kept = first.read_bytes()
        self.build()
        self.write("harness/two.py", "VALUE = 3\n")
        with self.assertRaisesRegex(ValueError, "exists with other contents"):
            self.build()
        self.assertEqual(first.read_bytes(), kept)
        self.assertEqual(sorted(p.name for p in first.parent.iterdir()), [first.name, first.name + ".sha256"])
        self.write("CHANGELOG.md", "## 0.9 · 2026-01-01\n")
        with self.assertRaisesRegex(ValueError, "newest changelog entry is not 1.0"):
            self.build("c")

    def test_the_credential_check_is_required(self):
        with patch.object(source.shutil, "which", return_value=None):
            with self.assertRaisesRegex(ValueError, "Install Gitleaks"):
                source.scan({})
        with (
            patch.object(source.shutil, "which", return_value="gitleaks"),
            patch.object(source.subprocess, "run") as run,
        ):
            run.return_value.returncode, run.return_value.stdout, run.return_value.stderr = 1, "found", ""
            with self.assertRaisesRegex(ValueError, "Gitleaks stopped"):
                source.scan({"a.txt": b"a"})
            self.assertIn("--redact=100", run.call_args.args[0])
            run.return_value.returncode = 0
            source.scan({"a.txt": b"a"})


class ProjectListTest(unittest.TestCase):
    """The real list of this project, only read."""

    def test_readme_commands_use_shipped_designs(self):
        files = source.collect(ROOT)
        for path in ("README.md", "README.es.md"):
            text = files[path].decode()
            examples = re.findall(r"\bchip (audit|eval) ([a-z0-9_]+)", text)
            self.assertIn(("audit", "mul16"), examples)
            for verb, name in examples:
                if verb == "eval" and f"new-task analog/{name}" in text:
                    continue
                directory = "audits" if verb == "audit" else "tasks"
                with self.subTest(path=path, verb=verb, name=name):
                    self.assertTrue(any(re.match(f"^{directory}/[^/]+/{name}/", f) for f in files))

    def test_the_list_holds_a_complete_and_clean_project(self):
        files = source.collect(ROOT)
        source.released(files)
        made = source.sbom(files)
        parts = {c["name"]: c for c in made["components"]}
        self.assertEqual(len(parts), len(source.PYTHON) + len(source.TOOLS) + len(source.ANALOG_ASSETS)
                         + len(source.PHOTONIC_DEBIAN) + 1)
        for name in ("Meep", "Matplotlib", "h5py"):
            self.assertNotIn("version", parts[name])
        self.assertEqual(parts["Hatchling"]["version"], "1.33.0")
        self.assertEqual(len({c["bom-ref"] for c in made["components"]}), len(parts))
        for name, _, _, _, sha in source.ANALOG_ASSETS:
            self.assertEqual(parts[name]["hashes"], [{"alg": "SHA-256", "content": sha}])
            recipe = "docker/analog.Dockerfile"
            with self.assertRaisesRegex(ValueError, "digest"):
                source.sbom({**files, recipe: files[recipe].replace(sha.encode(), b"0" * 64)})
        for name in ("scripts/package-source.py", "tests/test_release_package.py", source.LIST):
            self.assertIn(name, files)

    def test_private_examples_stay_out(self):
        ship, keep = source.decisions(ROOT)
        private = ("tasks/rf/lna/", "tasks/rf/pa/", "tasks/rf/spdt/", "audits/rf/lna/")
        self.assertFalse([n for n in ship if n.startswith(private)])
        if (ROOT / private[0]).exists():
            self.assertLessEqual(set(private), set(keep))


if __name__ == "__main__":
    unittest.main()
