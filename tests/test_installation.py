"""A wheel must supply its own public task data without touching site-packages or an earlier workspace."""

import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from harness import installation


class WheelTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.bundle = self.home / "sample.zip"
        self.enterContext(patch.object(installation, "BUNDLE", self.bundle))
        self.enterContext(patch.object(installation.Path, "home", return_value=self.home))
        self.task = "tasks/digital/mul16/task.toml"
        self.files = {"program.md": b"guide", "harness/cli.py": b"code", self.task: b"original",
                      "scripts/start.sh": b"#!/bin/bash\n"}

    def make(self, bad=False):
        with zipfile.ZipFile(self.bundle, "w") as archive:
            lines = []
            for name, data in self.files.items():
                lines.append(hashlib.sha256(data).hexdigest() + "  " + name)
                archive.writestr("Silico/" + name, b"wrong" if bad else data)
            archive.writestr("Silico/MANIFEST.sha256", "\n".join(lines))
        return installation.directory()

    def test_workspace_is_complete_private_and_never_resets_a_task(self):
        root = self.make()
        self.assertFalse(root.exists())
        self.assertTrue(installation.prepare(root))
        self.assertEqual(installation.other_workspaces(root), [])
        self.assertEqual(root.stat().st_mode & 0o777, 0o700)
        self.assertTrue((root / "scripts/start.sh").stat().st_mode & 0o100)
        self.assertEqual((root / self.task).read_bytes(), b"original")
        (root / self.task).write_bytes(b"local edit")
        self.assertFalse(installation.prepare(root))
        self.assertEqual((root / self.task).read_bytes(), b"local edit")
        self.files[self.task] = b"upgrade"
        new = self.make()
        self.assertNotEqual(root, new)
        self.assertTrue(installation.prepare(new))
        (new.parent / "unrelated").mkdir()
        (new.parent / "9.0.0-1234567890123456").symlink_to(root)
        self.assertEqual(installation.other_workspaces(new), [root])
        self.assertEqual((new / self.task).read_bytes(), b"upgrade")
        self.assertEqual((root / self.task).read_bytes(), b"local edit")

    def test_neither_a_link_nor_an_unrelated_folder_is_a_workspace(self):
        root = self.make()
        root.parent.mkdir(parents=True)
        other = self.home / "data"
        other.mkdir()
        root.symlink_to(other)
        with self.assertRaises(ValueError):
            installation.prepare(root)
        with self.assertRaises(ValueError):
            installation.prepare(other)
        self.assertEqual(list(other.iterdir()), [])

    def test_damaged_or_unsafe_files_are_never_installed(self):
        root = self.make(bad=True)
        with self.assertRaises(ValueError):
            installation.prepare(root)
        self.assertFalse(root.exists())
        for name in ("../outside", "/absolute", "nested\\file", "dir/../out", "D:/path", "harness//another"):
            self.files[name] = b"no"
            root = self.make()
            with self.assertRaises(ValueError):
                installation.prepare(root)
            self.assertFalse(root.exists())
            self.files.pop(name)

    def test_source_installation_needs_no_copy(self):
        with patch.object(installation, "BUNDLE", None):
            self.assertEqual(installation.directory(), installation.SOURCE)
            installation.prepare(installation.SOURCE)
        self.assertFalse(any(self.home.iterdir()))
