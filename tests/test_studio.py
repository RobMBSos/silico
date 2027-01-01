import io
import json
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from harness import studio as ui


class StudioTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        folders = patch.object(ui, "HOME", root)
        folders.start()
        self.addCleanup(folders.stop)
        ui.initialize()
        self.data = dict(
            task="lna10",
            files=["Method/Physical realism.md"],
            agents="codex",
            iters=1,
            limits=[dict(metric="l_min_nh", bound="min", value=0.3)],
        )

    def test_readiness_uses_the_selected_task_and_layout(self):
        with (
            patch.object(
                ui.cli,
                "has_image",
                side_effect=lambda image: image == ui.cli.ANALOG_IMAGE,
            ),
            patch.object(ui.doctor, "succeeds", return_value=True),
        ):
            for name, physical, ready in (
                ("lna", False, True),
                ("ota", False, True),
                ("ota", True, False),
                ("mul16", False, False),
            ):
                rows = ui.api(dict(op="doctor", task=name, physical=physical))
                row = next(r for r in rows if r[0] == "EDA image")
                self.assertEqual(row[1], ready, (name, physical))
                if not ready:
                    self.assertIn("install tools", row[2])

    def test_import_preserves_last_valid_source_on_interface_error(self):
        ui.api(dict(op="create", name="Mine"))
        for task, wrong in (
            ("ota5t", [("vinp vinn", "vinn vinp"), (".subckt ota5t", ".subckt miller")]),
            ("lna10", [("rfin rfout", "rfout rfin"), (".subckt lna", ".subckt other")]),
            ("lna24", [("rfin rfout", "rfout rfin"), (".subckt lna", ".subckt other")]),
            ("pa10", [("rfin rfout", "rfout rfin"), (".subckt pa", ".subckt other")]),
            ("mul16", [("[15:0] a", "[14:0] a"), ("clk,", "en,")]),
        ):
            req = dict(project="Mine", task=task)
            (path,) = (p for p in (ui.tasks()[task]["dir"] / "design").iterdir() if p.name != "tune.json")
            source = path.read_text()
            ui.api(dict(req, op="import-design", body=source))
            for bad in [
                "module wrong; endmodule",
                *(source.replace(a, b) for a, b in wrong),
            ]:
                with self.assertRaises(ValueError):
                    ui.api(dict(req, op="import-design", body=bad))
                self.assertIn(source, ui.api(dict(req, op="read", name="design/")))

    def test_profile(self):
        ui.api(dict(op="save", name="RF", data=self.data))
        self.assertEqual(ui.api(dict(op="state"))["profiles"]["RF"], self.data)
        text, token = ui.api(dict(op="review", data=self.data))
        self.assertIn("parasitics", text)
        self.assertNotIn("Digital/Timing.md", text)
        self.data["files"] = []
        with self.assertRaises(ValueError):
            ui.launch(self.data, token)

    def test_invalid(self):
        with self.assertRaises(ValueError):
            ui.library_path("../program.md")
        self.data["limits"].append(dict(metric="pdc_mw", bound="min", value=3))
        with self.assertRaises(ValueError):
            ui.prepare(self.data)

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
    def test_loop_with_stub_agent(self):
        stub = ui.HOME / "codex"
        stub.write_text("""#!/bin/sh
set -e
if [ "$1" = login ]; then exit 0; fi
brief=$(cat)
echo "$brief" | grep -q 'parasitics'
echo "$brief" | grep -q 'l_min_nh'
echo '* trial' >> design/lna10.spice
echo 'HYPOTHESIS: test discard'
""")
        stub.chmod(0o700)
        with patch.dict(
            os.environ, PATH=str(stub.parent) + os.pathsep + os.environ["PATH"]
        ):
            job = (
                ui.workspace("")
                / "jobs"
                / ui.launch(self.data, ui.prepare(self.data)[-1])
            )
            status = ui.PROCESS.wait(timeout=180)
        log = (job / "runs/output.log").read_text()
        self.assertEqual(status, 0, log)
        rows = [
            json.loads(line)
            for line in (job / "runs/experiments.jsonl").read_text().splitlines()
        ]
        self.assertEqual(rows[0]["metrics"]["l_min_nh"], 0.01, log)
        self.assertIn("l_min_nh=0.01 violates min 0.3", rows[0]["failed"])
        self.assertIn("nf_db", rows[0]["metrics"])
        self.assertEqual(rows[1]["status"], "discard", log)
        self.assertNotIn("* trial", (job / "tasks/rf/lna10/design/lna10.spice").read_text())
        # Resume takes a new baseline and never changes the reviewed selection.
        request = {"op": "resume-review", "id": job.name}
        check = ui.api(request)
        self.assertIn("l_min_nh", check["text"])
        self.assertEqual(
            ui.api({"op": "runs", "task": "lna10"})["jobs"][0]["checkpoint"], "Verified"
        )
        resume = dict(request, op="resume", token=check["token"], accounts=check["accounts"])
        with patch.dict(
            os.environ, PATH=str(stub.parent) + os.pathsep + os.environ["PATH"]
        ):
            self.assertEqual(ui.api(resume), job.name)
            self.assertEqual(
                ui.PROCESS.wait(timeout=180), 0, (job / "runs/output.log").read_text()
            )
        self.assertEqual(
            len((job / "runs/experiments.jsonl").read_text().splitlines()), 4
        )
        with self.assertRaisesRegex(ValueError, "changed"):
            ui.api(resume)
        (job / "program.md").write_text("different constraints")
        with self.assertRaisesRegex(ValueError, "mismatch"):
            ui.api(request)

    def test_project_keeps_the_chosen_provider_across_a_fresh_catalog_read(self):
        def catalog():
            return {i["name"]: i["design_provider"] for i in ui.api({"op": "state"})["catalog"]["items"]}

        with self.assertRaisesRegex(ValueError, "supported provider"):
            ui.api({"op": "create", "name": "Bad", "design_provider": "unknown"})
        self.assertNotIn("Bad", catalog())
        for choice in ("codex", "claude", "antigravity"):
            ui.api({"op": "create", "name": choice, "brief": "An SPI controller",
                    "choice": "verilog", "design_provider": choice})
            self.assertEqual(catalog()[choice], choice)
        ui.api({"op": "create", "name": "Legacy"})
        self.assertEqual(catalog()["Legacy"], "")
        self.assertEqual(catalog()["claude"], "claude")

    def test_a_project_can_be_renamed_copied_deleted_and_restored(self):
        made = ui.api({"op": "create", "name": "Amp", "brief": "A two-stage op amp with 60 dB of gain"})
        key, names = made["block"], lambda: [(i["name"], i["title"], i["count"]) for i in ui.api({"op": "state"})["catalog"]["items"]]
        # A title takes any character. The folder keeps its name, so that saved systems still find it.
        ui.api({"op": "project-rename", "project": "Amp", "name": "Amplificador á/β 🧪"})
        self.assertEqual(names(), [("Amp", "Amplificador á/β 🧪", 1)])
        self.assertEqual(ui.owner(ui.workspace(("Amp", key))), "Two-stage op amp with 60 dB of gain (Amplificador á/β 🧪)")
        with self.assertRaisesRegex(ValueError, "already exists"):
            ui.api({"op": "create", "name": "amp", "brief": "Another"})
        copy = ui.api({"op": "project-copy", "project": "Amp", "name": "Second"})
        self.assertEqual(names(), [("Amp", "Amplificador á/β 🧪", 1), ("Second", "Second", 1)])
        with self.assertRaisesRegex(ValueError, "already exists"):
            ui.api({"op": "project-rename", "project": copy, "name": "amplificador á/β 🧪"})
        # Work in progress keeps its folder.
        with patch.dict(ui.assistant.ACTIVE, {ui.workspace((copy, key)): ("x", None)}):
            with self.assertRaisesRegex(ValueError, "still running in this project: .* \\(Second\\)"):
                ui.api({"op": "project-delete", "project": copy})
            with self.assertRaisesRegex(ValueError, "still running in this design"):
                ui.api({"op": "remove-block", "project": copy, "key": key})
        ui.api({"op": "project-delete", "project": "Amp"})
        self.assertEqual([n for n, *_ in names()], ["Second"])
        ui.api({"op": "create", "name": "Amp"})
        gone = ui.api({"op": "project-deleted"})
        self.assertEqual([(g["title"], g["count"]) for g in gone], [("Amplificador á/β 🧪", 1)])
        self.assertEqual(ui.api({"op": "project-restore", "id": gone[0]["id"]}), "Amp 2")
        self.assertIn(("Amp 2", "Amplificador á/β 🧪", 1), names())
        self.assertEqual(ui.api({"op": "project-deleted"}), [])
        with self.assertRaisesRegex(ValueError, "not among"):
            ui.api({"op": "project-restore", "id": "../Amp"})

    def test_copies_in_another_tab_cannot_reuse_an_archived_design_address(self):
        source = ui.api({"op": "create", "name": "Source", "brief": "Make a shift register", "choice": "verilog"})
        first = ui.api({"op": "project-copy", "project": "Source", "name": "Try"})
        ui.api({"op": "project-delete", "project": first})
        archived, = ui.api({"op": "project-deleted"})
        second = ui.api({"op": "project-copy", "project": "Source", "name": "try"})
        self.assertNotEqual(first.casefold(), second.casefold())
        self.assertTrue(ui.workspace((second, source["block"])).is_dir())
        restored = ui.api({"op": "project-restore", "id": archived["id"]})
        self.assertEqual(restored, first)
        self.assertTrue(ui.workspace((restored, source["block"])).is_dir())

    def test_project_identity_survives_restore_but_never_transfers_to_a_new_brief(self):
        def identity(name):
            items = ui.api({"op": "state"})["catalog"]["items"]
            return next(row["project_id"] for row in items if row["name"] == name)

        name = ui.api({"op": "create", "name": "Buffer"})
        first = identity(name)
        self.assertRegex(first, r"^[a-f0-9]{32}$")
        copied = ui.api({"op": "project-copy", "project": name, "name": "Copy"})
        self.assertNotEqual(identity(copied), first)
        ui.api({"op": "project-delete", "project": name})
        archived, = ui.api({"op": "project-deleted"})
        fresh = ui.api({"op": "create", "name": name})
        self.assertNotIn(identity(fresh), [first, identity(copied)])
        # A stale page cannot attach its work to the replacement, even if
        # the previous project was created before IDs were introduced.
        for stale in (first, None, identity(copied)):
            with self.assertRaisesRegex(ValueError, "project was replaced"):
                ui.api({"op": "new-block", "project": fresh, "project_id": stale, "brief": "Old brief"})
        self.assertEqual(ui.api({"op": "state", "project": fresh, "project_id": identity(fresh)})["blocks"], [])
        restored = ui.api({"op": "project-restore", "id": archived["id"]})
        self.assertEqual(identity(restored), first)

    def test_a_copy_leaves_out_the_pictures_and_keeps_every_other_folder(self):
        key = ui.api({"op": "create", "name": "Amp", "brief": "An op amp with 60 dB of gain"})["block"]
        root, block = ui.workspace("Amp"), Path("blocks") / key
        run = block / "verilog/runs/20261231-090000-abcdef"
        pictures = [run / "layout/litho/0.2.0/cut-x-100.svg.part", block / "builds/one/litho/0.2.0/shot.png", Path("builds/two/litho/0.2.0/shot.png")]
        kept = [Path("library/litho/notes.md"), block / "designs/litho/a.v", block / "builds/one/results/litho/a.txt", run / "litho/a.txt",
                run / "layout/gds/litho/a.txt", block / "builds/litho/build.json"]  # fmt: skip
        for path in pictures + kept:
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text("x")
        made = ui.workspace(ui.api({"op": "project-copy", "project": "Amp", "name": "Second"}))
        self.assertEqual([p for p in kept if not (made / p).is_file()], [])
        self.assertEqual([p for p in pictures if (made / p).exists() or not (root / p).is_file()], [])
        self.assertFalse(list(ui.HOME.glob(".copy-*")))

    def test_a_copy_that_fails_never_enters_the_catalog(self):
        ui.api({"op": "create", "name": "Amp", "brief": "An op amp with 60 dB of gain"})
        titles = lambda: [i["title"] for i in ui.api({"op": "state"})["catalog"]["items"]]
        seen = []

        def half(source, target, **more):
            Path(target).mkdir()
            (Path(target) / "workspace.json").write_text((Path(source) / "workspace.json").read_text())
            seen.append(titles())
            raise shutil.Error([(source, target, "gone")])

        def full(*args):
            seen.append(titles())
            raise OSError("No space left")

        for owner, name, trouble in ((shutil, "copytree", half), (ui.projects.context, "save", full), (os, "rename", full)):
            with self.subTest(name=name):
                with patch.object(owner, name, trouble), self.assertRaisesRegex(ValueError, "Nothing was added"):
                    ui.api({"op": "project-copy", "project": "Amp", "name": "Second"})
                self.assertEqual(seen.pop(), ["Amp"])
                self.assertEqual(titles(), ["Amp"])
                self.assertEqual([p.name for p in (ui.HOME / "projects").iterdir()], ["Amp"])
                self.assertFalse(list(ui.HOME.glob(".copy-*")))
        self.assertEqual(ui.api({"op": "project-copy", "project": "Amp", "name": "Second"}), "Second")

    def test_a_question_to_a_model_keeps_its_project_and_design(self):
        key = ui.api({"op": "create", "name": "Amp", "brief": "A counter in Verilog"})["block"]
        ui.api({"op": "create", "name": "Other"})
        folder = ui.workspace(("Amp", key)).resolve() / "verilog"
        with patch.object(ui.verilog, "ASKING", {folder}):
            self.assertIn("Amp", ui.working(ui.workspace("Amp")))
            self.assertEqual(ui.working(ui.workspace("Other")), "")
            for op in ("project-copy", "project-delete"):
                with self.assertRaisesRegex(ValueError, "still running in this project"):
                    ui.api({"op": op, "project": "Amp", "name": "Second"})
            with self.assertRaisesRegex(ValueError, "still running in this design"):
                ui.api({"op": "remove-block", "project": "Amp", "key": key})
        self.assertEqual(ui.working(ui.workspace("Amp")), "")

    def post(self, op):
        """One request through the handler, without a server. Returns its thread and what it answered."""
        body = json.dumps({"op": op}).encode()
        handler = Mock(path="/api", rfile=io.BytesIO(body), headers={
            "Origin": "http://127.0.0.1:8000", "Host": "127.0.0.1:8000",
            "Content-Length": str(len(body)), "Content-Type": "application/json",
        })  # fmt: skip
        handler.server.server_port = 8000
        worker = threading.Thread(target=ui.Handler.do_POST, args=(handler,), daemon=True)
        worker.start()
        return worker, handler.send_body

    def test_pictures_wait_in_their_own_slots_and_are_drawn_one_by_one(self):
        entered, finish, guard, now, most = threading.Event(), threading.Event(), threading.Lock(), [0], [0]

        def api(req):
            if "litho" not in req["op"]:
                return {}
            with guard:
                now[0] += 1
                most[0] = max(most[0], now[0])
            entered.set()
            finish.wait(5)
            with guard:
                now[0] -= 1
            return {}

        slots = threading.BoundedSemaphore(4)
        with patch.object(ui, "api", api), patch.object(ui, "DRAWING_SLOTS", slots):
            waiting = [self.post(op) for op in ("hdl-litho", "build-litho") * 2]
            try:
                self.assertTrue(entered.wait(2))
                # All four have a slot once a fifth one is refused.
                for _ in range(200):
                    if slots._value == 0:
                        break
                    threading.Event().wait(0.01)
                worker, answer = self.post("build-litho")
                worker.join(2)
                self.assertEqual(answer.call_args.args[2], 400)
                self.assertIn(b"Other pictures are being drawn", answer.call_args.args[0])
                # Models, checks and the state of the page go on meanwhile.
                for op in ("doctor", "hdl-ask", "runs"):
                    worker, answer = self.post(op)
                    worker.join(2)
                    answer.assert_called_once_with(b"{}", "application/json")
            finally:
                finish.set()
                for worker, _ in waiting:
                    worker.join(3)
            for _, answer in waiting:
                answer.assert_called_once_with(b"{}", "application/json")
            self.assertEqual((most[0], slots._value), (1, 4))
            with patch.object(ui, "api", side_effect=ValueError("no")):
                worker, answer = self.post("hdl-litho")
                worker.join(2)
            self.assertEqual((answer.call_args.args[2], slots._value, ui.DRAWING_LOCK.locked()), (400, 4, False))

    def test_a_design_can_be_deleted_and_restored_with_its_parts(self):
        ui.api({"op": "create", "name": "red"})
        add = lambda text, parent="": ui.api({"op": "new-block", "project": "red", "brief": text, "parent": parent})
        blocks = lambda: [b["name"] for b in ui.api({"op": "state", "project": "red"})["blocks"]]
        whole = add("An op amp")
        part = add("An op amp", whole)
        # Two designs never share a name.
        self.assertEqual(len(set(blocks())), 2)
        ui.api({"op": "remove-block", "project": "red", "key": whole})
        self.assertEqual(blocks(), [])
        self.assertEqual([r["id"] for r in ui.api({"op": "state", "project": "red"})["removed"]], [whole])
        ui.api({"op": "restore-block", "project": "red", "key": whole})
        self.assertEqual(len(blocks()), 2)
        (ui.workspace("red") / "plan.json").write_text(json.dumps({"designs": {"lna": part}}))
        with self.assertRaisesRegex(ValueError, "system of this project uses"):
            ui.api({"op": "remove-block", "project": "red", "key": whole})

    def test_project_boundary(self):
        self.data.update(task="ota5t", limits=[])
        for name in ("red", "blue"):
            ui.api({"op": "create", "name": name})
        with self.assertRaises(ValueError):
            ui.api({"op": "state", "project": "../red"})
        ui.api({"op": "save", "name": "Limits", "project": "red", "data": self.data})
        name = ui.api(
            {
                "op": "import-design",
                "project": "red",
                "task": "ota5t",
                "body": "* test input\n.subckt ota5t vinp vinn vout vdd vss ibias\n.ends ota5t",
            }
        )
        self.assertEqual(name, "ota5t.spice")
        req = {"op": "read", "name": "design/", "task": "ota5t"}
        self.assertIn("* test input", ui.api(dict(req, project="red")))
        for other in ("", "blue"):
            self.assertNotIn("* test input", ui.api(dict(req, project=other)))
            self.assertFalse(ui.api({"op": "state", "project": other})["profiles"])
        token = ui.prepare(self.data, "red")[-1]
        with self.assertRaisesRegex(ValueError, "changed"):
            ui.launch(self.data, token, "blue")
        ui.api(
            {
                "op": "import-design",
                "project": "red",
                "task": "ota5t",
                "body": "* replacement\n.subckt ota5t vinp vinn vout vdd vss ibias\n.ends ota5t",
            }
        )
        with self.assertRaisesRegex(ValueError, "changed"):
            ui.launch(self.data, token, "red")

    def test_a_deliberate_stop_survives_reload_and_is_distinct_from_a_crash(self):
        job = ui.HOME / "examples/jobs/20261230-020304-189fed"
        report = job / "runs/mul16/REPORT.md"
        report.parent.mkdir(parents=True)
        (job / "selection.json").write_text(json.dumps(ui.DEMO))
        (job / "runs/STOP").write_text("stop")
        def status():
            return ui.api({"op": "runs", "task": "mul16"})["jobs"][0]

        with patch.object(ui, "ACTIVE_JOB", job), patch.object(ui, "PROCESS") as process:
            process.poll.return_value = None
            self.assertTrue(status()["stopping"])
            self.assertFalse(status()["stopped"])
        report.write_text("# mul16 experiment\n\nStopped by user\n")
        saved = status()
        self.assertTrue(saved["stopped"])
        self.assertFalse(saved["interrupted"] or saved["stopping"])
        report.write_text("# mul16 experiment\n\nIteration limit reached\n\nStopped by user\n")
        self.assertFalse(status()["stopped"])

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
    def test_round_robin_and_recorded_costs(self):
        for binary in ("claude", "codex", "agy"):
            tool = ui.HOME / binary
            tool.write_text("""#!/bin/sh
case "$1" in
 auth) echo '{"loggedIn":true}'; exit 0 ;;
 login) exit 0 ;;
 models) echo gemini-example-medium; exit 0 ;;
esac
cat >/dev/null
echo 'HYPOTHESIS: no changes'
""")
            tool.chmod(0o700)
        data = dict(
            self.data,
            task="mul16",
            agents="claude,codex,antigravity",
            iters=3,
            limits=[],
            files=[],
        )
        with patch.dict(
            os.environ,
            PATH=str(ui.HOME) + os.pathsep + os.environ["PATH"],
            CHIP_GEMINI_MODEL="gemini-example-medium",
        ):
            job_id = ui.launch(data, ui.prepare(data)[-1])
            self.assertEqual(ui.PROCESS.wait(timeout=120), 0)

        def results():
            return ui.api(dict(op="runs", task="mul16"))["jobs"][0]["records"]

        self.assertEqual(
            [r["agent"] for r in results()],
            ["-", "claude", "codex", "antigravity:gemini-example-medium"],
        )
        self.assertIsNone(results()[1]["cost_usd"])
        ui.api(dict(op="charge", id=job_id, amount=0.25, index=1))
        self.assertEqual(results()[1]["cost_usd"], 0.25)
        for v in (-1, float("nan"), True):
            with self.assertRaises(ValueError):
                ui.api(dict(op="charge", id=job_id, amount=v, index=1))
