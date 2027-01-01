import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from harness import build, studio


class CircuitTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = patch.object(studio, "HOME", Path(tmp.name))
        home.start()
        self.addCleanup(home.stop)
        studio.initialize()
        self.req = {"op": "ota-circuit", "task": "ota"}

    def test_device_pins_and_archive(self):
        devices = studio.api(self.req)
        self.assertEqual(len(devices), 6)
        self.assertEqual(devices["xm1"]["nets"], ["n1", "vinp", "tail", "vss"])
        self.assertEqual(devices["xm1"]["width"], 20)
        text = studio.snapshot(studio.tasks()["ota"], "")["design/ota.spice"]
        folder = studio.workspace("").resolve() / "builds" / "example"
        folder.mkdir(parents=True)
        path = folder / "verified.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("task/design/ota.spice", text.replace("w=20", "w=32"))
        info = {"task": "ota", "passed": True, "archive": build.sha(path)}
        (folder / "build.json").write_text(json.dumps(info))
        self.assertEqual(studio.api(dict(self.req, id="example"))["xm1"]["width"], 32)
        path.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            studio.api(dict(self.req, id="example"))

    def test_incompatible_source(self):
        with patch.object(
            studio, "snapshot", return_value={"design/ota.spice": "* incompatible"}
        ):
            with self.assertRaises(ValueError):
                studio.api(self.req)
        with self.assertRaises(ValueError):
            studio.api(dict(self.req, task="mul16"))
