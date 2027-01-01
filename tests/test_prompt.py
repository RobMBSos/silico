import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import studio


class PromptTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = patch.multiple(
            studio, HOME=Path(tmp.name), PROCESS=None, ACTIVE_JOB=None
        )
        home.start()
        self.addCleanup(home.stop)
        studio.initialize()
        self.data = dict(
            task="ota",
            files=[],
            limits=[],
            agents="codex",
            iters=2,
            prompt="Try wider input devices. Keep the mirror matched.",
        )

    def test_preview_and_identity(self):
        task, _, program, review, token = studio.prepare(self.data)
        self.assertIn(self.data["prompt"], review)
        self.assertIn(self.data["prompt"], program)
        self.assertNotIn(self.data["prompt"], str(task["snapshot"]))
        with self.assertRaisesRegex(ValueError, "Review again"):
            studio.launch(dict(self.data, prompt="Try a new size."), token)
        for text in ([], "x" * 8001, "password=notarealcredential", "bad\x00"):
            with self.assertRaises(ValueError):
                studio.prepare(dict(self.data, prompt=text))
        for mode in ("local-check", "local-demo"):
            with self.assertRaises(ValueError):
                studio.prepare(dict(self.data, agents=mode))
        studio.api(dict(op="save", name="Sizing", data=self.data))
        self.assertEqual(studio.api(dict(op="state"))["profiles"]["Sizing"], self.data)

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
    def test_prompt_in_each_iteration(self):
        stub = studio.HOME / "codex"
        stub.write_text("""#!/bin/sh
set -eu
if [ "$1" = login ]; then exit 0; fi
grep -Fq 'Try wider input devices. Keep the mirror matched.'
echo 'HYPOTHESIS: request received'
""")
        stub.chmod(0o700)
        with patch.dict(
            os.environ, PATH=str(stub.parent) + os.pathsep + os.environ["PATH"]
        ):
            studio.launch(self.data, studio.prepare(self.data)[-1])
            self.assertEqual(studio.PROCESS.wait(timeout=120), 0)
        rows = studio.api(dict(op="runs", task="ota"))["jobs"][0]["records"]
        self.assertEqual([r["hypothesis"] for r in rows[1:]], ["request received"] * 2)
