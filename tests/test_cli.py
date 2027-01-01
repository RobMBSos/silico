import ast
import contextlib
import errno
import io
import json
import os
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import cli, context, doctor, scaffold, tune


def run(*argv):
    """Run the command line in-process and return (exit status, stdout)."""
    out = io.StringIO()
    status = 0
    with patch("sys.argv", ["chip", *argv]), contextlib.redirect_stdout(out):
        try:
            cli.main()
        except SystemExit as exc:
            status = exc.code
    return status, out.getvalue()


class ListingTest(unittest.TestCase):
    def test_empty_history_explains_the_absence_of_trials_and_preserves_json(self):
        with patch.object(cli, "history", return_value=[]):
            self.assertEqual(run("log", "ota"), (0, "No trials recorded for ota yet.\n"))
            self.assertEqual(run("log", "ota", "--json"), (0, "[]\n"))

    def test_from_source_the_printed_commands_explain_the_invocation(self):
        for flag in ([], ["--json"]):
            stdout = io.StringIO()
            with patch("sys.argv", ["harness/__main__.py", "tasks", *flag]), contextlib.redirect_stdout(stdout):
                if flag:
                    with self.assertRaises(SystemExit) as result:
                        cli.main()
                    self.assertEqual(result.exception.code, 0)
                else:
                    cli.main()
            if flag:
                self.assertTrue(json.loads(stdout.getvalue()))
            else:
                self.assertIn("python3 -m harness", stdout.getvalue().splitlines()[0])

    def test_table_names_every_task_with_its_rules(self):
        status, text = run("tasks")
        self.assertEqual(status, 0)
        lines = text.splitlines()
        self.assertEqual(
            lines[0].split(), ["TASK", "DOMAIN", "PDK", "OBJECTIVE", "LIMITS"]
        )
        row = next(line for line in lines if line.startswith("mul16"))
        self.assertIn("digital", row)
        self.assertIn("minimize adp", row)
        self.assertIn("tests_passed ≥ 1 · latency_cycles ≤ 8", row)
        names = {p.parent.name for p in (cli.ROOT / "tasks").glob("*/*/task.toml")}
        self.assertEqual(
            {line.split()[0] for line in lines[1:] if line and line[0] != "M"}, names
        )

    def test_every_bundled_task_is_complete(self):
        folders = sorted(p.parent for p in (cli.ROOT / "tasks").glob("*/*/task.toml"))
        self.assertGreaterEqual(len(folders), 15)
        for folder in folders:
            with self.subTest(task=folder.name):
                task = tomllib.loads((folder / "task.toml").read_text())
                self.assertEqual(scaffold.problems(task), [])
                files = context.inputs(folder)
                self.assertIn("spec.md", files)
                if tune.SPACE in files:
                    space = tune.parse(files)
                    self.assertEqual(
                        set(tune.read(files, space)), {p["name"] for p in space}
                    )

    def test_a_stray_file_is_named(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work) / "amp"
            (folder / "eval" / "__pycache__").mkdir(parents=True)
            (folder / "task.toml").write_text("")
            (folder / "eval" / "__pycache__" / "run.cpython-312.pyc").write_bytes(b"x")
            with self.assertRaisesRegex(
                ValueError, "eval/__pycache__/run.cpython-312.pyc"
            ):
                context.inputs(folder)

    def test_json_matches_the_task_files(self):
        status, text = run("tasks", "--json")
        self.assertEqual(status, 0)
        rows = {r["name"]: r for r in json.loads(text)}
        task = cli.load_task("ota")
        self.assertEqual(rows["ota"]["objective"], task["objective"])
        self.assertEqual(rows["ota"]["constraints"], task["constraints"])
        self.assertEqual(rows["ota"]["path"], "tasks/analog/ota")
        self.assertEqual(rows["ota"]["pdk"], "sky130A")

    def test_limit_text(self):
        self.assertEqual(
            scaffold.limit_text({"metric": "gain_db", "min": 40}), "gain_db ≥ 40"
        )
        self.assertEqual(
            scaffold.limit_text({"metric": "vout", "min": 0.4, "max": 1.2}),
            "vout ≥ 0.4 and ≤ 1.2",
        )

    def test_help_shows_the_workflow(self):
        status, text = run("--help")
        self.assertEqual(status, 0)
        self.assertIn("typical workflow", text)
        for command in (
            "chip doctor",
            "chip tasks",
            "chip eval",
            "chip loop",
            "chip new-task",
        ):
            self.assertIn(command, text)


class DoctorTest(unittest.TestCase):
    def report(self, required, optional=()):
        with (
            patch.object(doctor, "checks", return_value=list(required)),
            patch.object(doctor, "optional", return_value=list(optional)),
        ):
            return run("doctor")

    def test_ready(self):
        status, text = self.report(
            [("Docker", True, "Start Docker.")],
            [("PDF import", False, "Install Poppler.")],
        )
        self.assertEqual(status, 0)
        self.assertIn("ready    Docker", text)
        self.assertNotIn("Start Docker.", text)
        self.assertIn("absent   PDF import", text)
        self.assertIn("Install Poppler.", text)
        self.assertIn("Ready.", text)

    def test_missing_item_fails_with_its_fix(self):
        status, text = self.report(
            [("Docker", False, "Start Docker."), ("Gitleaks", True, "")]
        )
        self.assertEqual(status, 1)
        self.assertIn("missing  Docker", text)
        self.assertIn("Fix: Start Docker.", text)
        self.assertIn("ready    Gitleaks", text)
        self.assertNotIn("Ready.", text)

    def test_optional_checks_never_block(self):
        with (
            patch.object(doctor, "succeeds", return_value=False),
            patch("shutil.which", return_value=None),
        ):
            rows = doctor.optional()
        self.assertEqual(len(rows), 5)
        self.assertTrue(all(not ok and hint for _, ok, hint in rows))


class NewTaskTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        (self.root / "tasks/analog/ota").mkdir(parents=True)
        patcher = patch.object(cli, "ROOT", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_out_of_space_never_publishes_a_partial_task(self):
        write = Path.write_text
        for domain in ("digital", "analog"):
            for stage in ("spec.md", "task.toml"):
                with self.subTest(domain=domain, stage=stage):
                    name = domain + "_" + stage.split(".")[0]
                    target = domain + "/" + name
                    folder = self.root / "tasks" / target

                    def interrupt(path, data, *args, **kwargs):
                        if path.name == stage:
                            write(path, data[:10])
                            raise OSError(errno.ENOSPC, "No space left on device")
                        return write(path, data, *args, **kwargs)

                    with patch.object(Path, "write_text", interrupt):
                        status, output = run("new-task", target)
                    self.assertIn("No space left", str(status))
                    self.assertNotIn("Created", output)
                    self.assertFalse(folder.exists())
                    self.assertEqual(list(folder.parent.glob(".new-task-*")), [])
                    self.assertEqual(run("new-task", target)[0], 0)
                    self.assertFalse(next(r for r in scaffold.listing() if r["name"] == name)["problems"])

    def test_task_only_appears_after_the_last_write(self):
        write = Path.write_text
        seen = []

        def watch(path, *args, **kwargs):
            size = write(path, *args, **kwargs)
            if path.name == "task.toml":
                seen.extend(r["name"] for r in scaffold.listing())
                self.assertFalse((self.root / "tasks/digital/fifo").exists())
            return size

        with patch.object(Path, "write_text", watch):
            folder = scaffold.create("digital/fifo")
        self.assertNotIn("fifo", seen)
        self.assertTrue((folder / "task.toml").is_file())

    def test_recheck_the_name_if_another_domain_finished_first(self):
        write = Path.write_text
        earlier = self.root / "tasks/analog/fifo"

        def other_writer(path, *args, **kwargs):
            if path.name == "task.toml":
                earlier.mkdir()
                write(earlier / "spec.md", "already saved")
            return write(path, *args, **kwargs)

        with patch.object(Path, "write_text", other_writer):
            with self.assertRaisesRegex(ValueError, "already exists in tasks/analog"):
                scaffold.create("digital/fifo")
        self.assertEqual((earlier / "spec.md").read_text(), "already saved")
        self.assertEqual(list((self.root / "tasks/digital").iterdir()), [])

    def test_starters_are_complete_tasks(self):
        for target, kind, objective, sample in (
            (
                "digital/fifo",
                "rtl",
                "area_um2",
                dict(tests_passed=1, area_um2=385.4, delay_ns=2.7),
            ),
            (
                "analog/bias",
                "spice",
                "gain_db",
                dict(gain_db=7.3, power_uw=6.7, bandwidth_mhz=3.5),
            ),
            ("mixed/dac_8b", "spice", "gain_db", None),
        ):
            with self.subTest(target=target):
                status, text = run("new-task", target)
                self.assertEqual(status, 0)
                domain, name = target.split("/")
                folder = self.root / "tasks" / domain / name
                self.assertIn(f"Created tasks/{target}/", text)
                self.assertIn(str(folder.resolve()), text)
                self.assertNotIn("chip loop", text)
                self.assertIn(f"chip eval {name}", text)
                files = context.inputs(folder)
                source = f"design/{name}.{'v' if kind == 'rtl' else 'spice'}"
                bench = "eval/tb.v" if kind == "rtl" else "eval/tb.spice"
                self.assertEqual(
                    sorted(files),
                    sorted(
                        [source, "eval/run.py", bench, "spec.md", "task.toml"]
                        + ["design/tune.json"] * (kind == "spice")
                    ),
                )
                self.assertFalse(
                    any(
                        "@" + "NAME" in text or "@OBJECTIVE" in text
                        for text in files.values()
                    )
                )
                self.assertIn(name, files[source])
                self.assertIn(name, files[bench])
                self.assertIn("/out", files["eval/run.py"])
                self.assertIn("metrics.json", files["eval/run.py"])
                compile(files["eval/run.py"], "run.py", "exec")
                task = cli.load_task(name)
                self.assertEqual((task["domain"], task["pdk"]), (domain, "sky130A"))
                self.assertEqual(task["objective"]["metric"], objective)
                self.assertEqual(task["eval"]["cmd"], "python3 /task/eval/run.py")
                # Every field in the definition carries an explanation.
                for field in (
                    "pdk =",
                    "cmd =",
                    "timeout_s =",
                    "metric =",
                    "[[constraints]]",
                ):
                    before = (
                        files["task.toml"].split(field)[0].rstrip().splitlines()[-1]
                    )
                    self.assertTrue(before.startswith(("#", "[")), field)
                # Studio appends reviewed limits and rewrites the objective in this text.
                extra = (
                    files["task.toml"] + '\n[[constraints]]\nmetric = "x"\nmax = 1\n'
                )
                self.assertEqual(
                    len(tomllib.loads(extra)["constraints"]),
                    len(task["constraints"]) + 1,
                )
                self.assertRegex(
                    files["task.toml"], r"(?ms)^\[objective\].*?^\[\[constraints\]\]"
                )
                if sample:
                    self.assertTrue(cli.judge(task, sample)["passed"])
                    self.assertFalse(
                        cli.judge(
                            task, {k: v for k, v in sample.items() if k != objective}
                        )["passed"]
                    )
                    listed = {r["name"]: r for r in scaffold.listing()}
                    self.assertEqual(listed[name]["path"], f"tasks/{target}")

    def test_template_choice(self):
        self.assertEqual(run("new-task", "analog/counter", "--template", "rtl")[0], 0)
        self.assertTrue((self.root / "tasks/analog/counter/design/counter.v").exists())
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(run("new-task", "analog/other", "--template", "gds")[0], 2)

    def test_nothing_is_overwritten_and_names_are_checked(self):
        self.assertEqual(run("new-task", "digital/fifo")[0], 0)
        design = self.root / "tasks/digital/fifo/design/fifo.v"
        design.write_text("mine")
        for target, reason in (
            ("digital/fifo", "already exists"),
            ("analog/fifo", "already exists"),
            ("rf/ota", "already exists"),
            ("fifo2", "<domain>/<name>"),
            ("Digital/fifo2", "<domain>/<name>"),
            ("digital/../x", "<domain>/<name>"),
            ("digital/a", "<domain>/<name>"),
            ("digital/2fast", "<domain>/<name>"),
            ("digital/" + "a" * 25, "<domain>/<name>"),
            ("/abs", "<domain>/<name>"),
        ):
            with self.subTest(target=target):
                status, _ = run("new-task", target)
                self.assertIn(reason, str(status))
        self.assertEqual(design.read_text(), "mine")
        self.assertEqual(
            sorted(p.name for p in (self.root / "tasks").glob("*/*")), ["fifo", "ota"]
        )

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
    def test_starters_measure_in_the_container(self):
        with patch.object(cli, "RUNS", self.root / "runs"):
            for target in ("digital/fifo", "analog/bias"):
                with self.subTest(target=target):
                    result = cli.evaluate(cli.load_task(scaffold.create(target).name))
                    self.assertTrue(result["passed"], result)
                    self.assertGreater(result["score"], 0)


class TaskDataTest(unittest.TestCase):
    """A task describes itself in task.toml: names, metric labels and objectives a run may pick."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        patcher = patch.object(cli, "ROOT", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config = scaffold.create("analog/bias") / "task.toml"
        self.text = self.config.read_text()

    def test_a_starter_describes_itself(self):
        task = tomllib.loads(self.text)
        self.assertEqual(scaffold.problems(task), [])
        self.assertEqual(
            (task["title"], task["short"]), ("Single-stage amplifier", "Amplifier")
        )
        self.assertEqual(task["metrics"]["gain_db"], "gain")
        self.assertEqual(
            task["goals"], dict(bandwidth_mhz="maximize", power_uw="minimize")
        )
        row = scaffold.listing()[0]
        self.assertEqual((row["title"], row["goals"]), (task["title"], task["goals"]))
        self.assertEqual(row["metrics"], task["metrics"])

    def test_each_mistake_is_named(self):
        task = tomllib.loads(self.text)
        for change, reason in (
            (dict(pdk=""), "pdk"),
            (dict(eval=dict(cmd="python3 run.py")), "timeout_s"),
            (dict(objective=dict(metric="gain_db", direction="up")), "direction"),
            (dict(constraints=[dict(metric="power_uw")]), "min or max"),
            (dict(constraints=[dict(metric="power_uw", max="100")]), "numeric"),
            (dict(title="x" * 81), "title"),
            (dict(short=7), "short"),
            (dict(metrics=dict(gain_db=3)), "metrics"),
            (dict(goals=dict(gain_db="rise")), "goals"),
            (dict(goals=dict(unknown_metric="maximize")), "unknown_metric"),
        ):
            with self.subTest(reason=reason):
                found = scaffold.problems(task | change)
                self.assertTrue(found, change)
                self.assertIn(reason, " ".join(found))

    def test_a_broken_task_is_reported_and_left_out(self):
        self.config.write_text(
            self.text.replace('direction = "maximize"', 'direction = "up"')
        )
        status, text = run("tasks")
        self.assertEqual(status, 1)
        self.assertIn("tasks/analog/bias/task.toml needs attention", text)
        self.assertNotIn("\nbias ", text)
        status, text = run("tasks", "--json")
        self.assertEqual(status, 1)
        self.assertTrue(json.loads(text)[0]["problems"])
        self.config.write_text("not toml [")
        self.assertTrue(scaffold.listing()[0]["problems"])


class JsonOutputTest(unittest.TestCase):
    def test_eval_prints_the_whole_result(self):
        result = dict(
            run_id="20260101-000000-abc123",
            duration_s=1.5,
            metrics=dict(adp=50.0),
            passed=True,
            score=50.0,
            failed=[],
            rank=[1, -50.0],
        )
        with patch.object(cli, "evaluate", return_value=dict(result)):
            status, text = run("eval", "mul16", "--json")
            self.assertEqual(status, 0)
            data = json.loads(text)
            self.assertEqual(data, data | result | dict(task="mul16"))
            self.assertTrue(
                data["log"].endswith("runs/mul16/20260101-000000-abc123/log.txt")
            )
        failed = dict(result, passed=False, failed=["adp 50 > 40"], rank=[0, -0.25])
        with patch.object(cli, "evaluate", return_value=failed):
            status, text = run("eval", "mul16", "--json")
            self.assertEqual(status, 1)
            self.assertEqual(json.loads(text)["failed"], ["adp 50 > 40"])

    def test_log_prints_every_record(self):
        rows = [
            dict(
                ts="2026-01-01T00:00:00",
                status="baseline",
                agent="-",
                score=1.0,
                hypothesis="start",
            )
        ]
        with patch.object(cli, "history", return_value=rows):
            status, text = run("log", "mul16", "--json")
            self.assertEqual((status, json.loads(text)), (0, rows))
            status, text = run("log", "mul16")
            self.assertIn("baseline", text)

    def test_doctor_prints_each_check(self):
        required = [
            ("Docker", True, "Start Docker."),
            ("EDA image", False, "docker pull image"),
        ]
        with (
            patch.object(doctor, "checks", return_value=required),
            patch.object(
                doctor,
                "optional",
                return_value=[("PDF import", False, "Install Poppler.")],
            ),
        ):
            status, text = run("doctor", "--json")
        data = json.loads(text)
        self.assertEqual(status, 1)
        self.assertFalse(data["ready"])
        self.assertEqual(
            data["checks"],
            [
                dict(name="Docker", required=True, ready=True, fix=None),
                dict(
                    name="EDA image",
                    required=True,
                    ready=False,
                    fix="docker pull image",
                ),
                dict(
                    name="PDF import",
                    required=False,
                    ready=False,
                    fix="Install Poppler.",
                ),
            ],
        )


NATIVE = {"OperatingSystem": "Ubuntu 24.04.3 LTS", "SecurityOptions": ["name=apparmor", "name=seccomp,profile=builtin", "name=cgroupns"]}
ROOTLESS = {"OperatingSystem": "Ubuntu 24.04.3 LTS", "SecurityOptions": ["name=seccomp,profile=builtin", "name=rootless", "name=cgroupns"]}
REMAPPED = {"OperatingSystem": "Debian GNU/Linux 13", "SecurityOptions": ["name=seccomp,profile=builtin", "name=userns"]}
DESKTOP = {"OperatingSystem": "Docker Desktop", "SecurityOptions": ["name=seccomp,profile=unconfined", "name=cgroupns"]}
PODMAN = {"host": {"security": {"rootless": True}}}


@contextlib.contextmanager
def account(uid, gid=1001, system="linux"):
    with (
        patch.object(cli.sys, "platform", system),
        patch.object(cli.os, "getuid", return_value=uid),
        patch.object(cli.os, "getgid", return_value=gid),
    ):
        yield


class ContainerUserTest(unittest.TestCase):
    """Who runs the tools, so that they can write into the private folder of a run."""

    def test_only_another_account_on_a_plain_linux_engine_changes_the_user(self):
        own = ["--user", "1001:1002", "-e", "HOME=/tmp"]
        for system, uid, info, flags in (
            ("linux", 1001, NATIVE, own),
            ("linux", 1000, NATIVE, []),
            ("linux", 0, NATIVE, []),
            ("linux", 1001, ROOTLESS, []),
            ("linux", 1001, REMAPPED, []),
            ("linux", 1001, DESKTOP, []),
            ("linux", 1001, PODMAN, []),
            ("linux", 1001, {}, []),
            ("darwin", 501, DESKTOP, []),
            ("darwin", 501, NATIVE, []),  # Colima and others: a Linux engine inside a virtual machine
        ):
            with self.subTest(system=system, uid=uid, info=info), account(uid, 1002, system):
                self.assertEqual(cli.user_flags(info), flags)

    def test_docker_is_asked_only_when_the_answer_matters(self):
        for system, uid in (("darwin", 501), ("linux", 1000), ("linux", 0)):
            with self.subTest(system=system, uid=uid), account(uid, system=system), patch.object(cli.subprocess, "run") as asked:
                self.assertEqual(cli.run_as(), [])
                asked.assert_not_called()

    def test_an_engine_that_does_not_answer_keeps_the_user_of_the_image(self):
        def answer(text, code=0):
            return {"return_value": subprocess.CompletedProcess([], code, stdout=text)}

        for reply, flags in (
            (answer(json.dumps(NATIVE)), ["--user", "1001:1001", "-e", "HOME=/tmp"]),
            (answer(json.dumps(NATIVE), 1), []),
            (answer("not json"), []),
            (answer("null"), []),
            ({"side_effect": subprocess.TimeoutExpired("docker", 10)}, []),
            ({"side_effect": FileNotFoundError("docker")}, []),
        ):
            with self.subTest(reply=reply), account(1001), patch.object(cli.subprocess, "run", **reply):
                self.assertEqual(cli.run_as(), flags)

    def evaluate(self, uid, info, system="linux"):
        """The docker run command of an evaluation, with a stand-in for Docker."""
        seen = []

        def docker(command, **kwargs):
            if command[:2] == ["docker", "info"]:
                return subprocess.CompletedProcess(command, 0, stdout=json.dumps(info))
            seen.append(command)
            return subprocess.CompletedProcess(command, 1)

        with tempfile.TemporaryDirectory() as work, account(uid, system=system), patch.object(cli.subprocess, "run", docker):
            cli.evaluate(dict(cli.load_task("mul16"), image_id="sha256:" + "1" * 64), runs=Path(work))
        (command,) = seen
        return command

    def test_an_evaluation_differs_only_in_the_user(self):
        flags = ["--user", "1001:1001", "-e", "HOME=/tmp"]
        plain = self.evaluate(1000, NATIVE)
        own = self.evaluate(1001, NATIVE)
        at = own.index("--user")
        self.assertEqual(own[at : at + 4], flags)
        # Docker reads options only before the image.
        self.assertLess(at, own.index("sha256:" + "1" * 64))

        def fixed(command):
            return [w for w in command if not w.startswith("chip-") and not w.endswith(":/out")]

        self.assertEqual(fixed(own[:at] + own[at + 4 :]), fixed(plain))
        for uid, info, system in ((501, DESKTOP, "darwin"), (1001, ROOTLESS, "linux"), (0, NATIVE, "linux")):
            with self.subTest(uid=uid, system=system):
                self.assertEqual(fixed(self.evaluate(uid, info, system)), fixed(plain))

    def test_every_container_is_started_the_same_way(self):
        found = 0
        for path in sorted((cli.ROOT / "harness").glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text())):
                if not isinstance(node, ast.List):
                    continue
                words = [w.value if isinstance(w, ast.Constant) else None for w in node.elts]
                if words[:2] != ["docker", "run"]:
                    continue
                found += 1
                with self.subTest(file=path.name, line=node.lineno):
                    self.assertIn("--pull=never", words)
                    spread = [ast.unparse(w.value) for w in node.elts if isinstance(w, ast.Starred)]
                    # The Verilog page asks before it stops an old container, and keeps the answer in user.
                    self.assertTrue({"run_as()", "cli.run_as()", "user"} & set(spread), spread)
        self.assertGreaterEqual(found, 11)

    def test_doctor_warns_only_where_the_results_cannot_be_written(self):
        for uid, info, warned in (
            (1000, NATIVE, False),
            (1001, NATIVE, False),
            (0, NATIVE, True),
            (1000, ROOTLESS, True),
            (1001, ROOTLESS, True),
            (1000, REMAPPED, True),
            (1001, PODMAN, True),
            (1001, DESKTOP, False),
            (1001, {}, False),  # an engine that does not answer has its own line
        ):
            with (
                self.subTest(uid=uid, info=info),
                account(uid),
                patch.object(doctor, "identity", return_value=True),
                patch.object(doctor, "engine", return_value=info),
            ):
                self.assertEqual(any("cannot write their results" in line for line in doctor.notes()), warned)


class CompareTest(unittest.TestCase):
    def rows(self):
        def row(agent, status, score=None, passed=True, **extra):
            return dict(task="ota", context="a", agent=agent, status=status) | dict(
                score=score, passed=passed and score is not None, **extra
            )

        return [
            row("-", "baseline", 100.0),
            row("codex", "keep", 110.0, elapsed_s=40, cost_usd=0.5),
            row("claude", "discard", 105.0, elapsed_s=30),
            row("codex", "noop", elapsed_s=20, cost_usd=0.25),
            row("claude", "keep", 121.0, elapsed_s=50),
            row("claude", "timeout"),
            dict(row("-", "baseline", 10.0), context="b"),
            dict(row("claude", "keep", 5.0, elapsed_s=10), context="b"),
            dict(row("codex", "veto", 4.0), context="b"),
        ]

    def test_each_model_is_summarized_from_its_own_trials(self):
        claude, codex = cli.compare(self.rows())
        self.assertEqual(
            claude,
            dict(agent="claude", trials=4, kept=2, not_kept=1, no_result=1)
            | dict(gain_pct=60.0, keep_rate=0.5, median_s=30, cost_usd=None),
        )
        self.assertEqual(
            codex,
            dict(agent="codex", trials=3, kept=1, not_kept=1, no_result=1)
            | dict(gain_pct=10.0, keep_rate=0.333, median_s=40, cost_usd=0.75),
        )
        self.assertEqual(cli.compare([]), [])

    def test_the_command_prints_a_table_or_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp)
            with patch.object(cli, "RUNS", runs):
                status, text = run("compare")
                self.assertIn("No trials recorded yet", text)
                (runs / "experiments.jsonl").write_text(
                    "".join(json.dumps(r) + "\n" for r in self.rows())
                )
                status, text = run("compare")
                lines = text.splitlines()
                self.assertEqual(lines[0].split()[:3], ["AGENT", "TRIALS", "KEPT"])
                self.assertEqual(
                    lines[1].split(),
                    ["claude", "4", "2", "50%", "1", "1", "60.0%", "30", "s", "-"],
                )
                self.assertEqual(lines[2].split()[-1], "$0.75")
                status, text = run("compare", "ota", "--json")
                self.assertEqual(json.loads(text), cli.compare(self.rows()))
                status, text = run("compare", "mul16", "--json")
                self.assertEqual(json.loads(text), [])
