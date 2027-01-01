"""The first run of a downloaded copy: no Git history, an empty home, no connection and stand-in tools.

Nothing here reaches the network, a real Docker or a port that another program may use."""

import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
import zipfile
from pathlib import Path
from unittest.mock import patch

from harness import cli, doctor, fab, installation

ROOT = Path(__file__).resolve().parents[1]
SYSTEM = ("bash", "sed", "env", "dirname", "cat", "mkdir", "touch")
# Stand-ins. Each one writes down how it was called.
TOOLS = {
    "uname": "echo Linux",
    "id": "echo 1000",
    "git": "exit 0",
    "gitleaks": "echo 8.24.3",
    "uv": 'case "$1" in sync) exit 0 ;; run) shift 3; exec python3 -B "$@" ;; *) exit 1 ;; esac',
    "python3": f'exec "{sys.executable}" "$@"',
    # Both images are here, on an engine with enough of everything.
    "docker": """case "$*" in
    "info --format {{.NCPU}}"*) echo "8 16000000000" ;;
    "info --format {{json .}}") echo '{"NCPU": 8, "OperatingSystem": "Docker Desktop"}' ;;
    *) exit 0 ;;
esac""",
}
NO_IMAGE = TOOLS["docker"].replace("    *) exit 0", '    image*|pull*|build*) echo "no route" >&2; exit 1 ;;\n    *) exit 0')
# The small image exists once its recipe has run.
SMALL_IMAGE = NO_IMAGE.replace(
    "    image*",
    '    build*) touch "$HOME/built" ;;\n    "image inspect"*silico-analog:1) [[ -f $HOME/built ]] ;;\n    image*',
)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Install(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.work.cleanup)
        # A folder name with a space and a letter outside ASCII, as people have.
        cls.source = Path(cls.work.name).resolve() / "My Silicø copy"
        skip = shutil.ignore_patterns("__pycache__", ".DS_Store")
        for name in ("harness", "scripts", "tasks", "docker"):
            shutil.copytree(ROOT / name, cls.source / name, ignore=skip)
        for name in ("pyproject.toml", "program.md", "LICENSE"):
            shutil.copy(ROOT / name, cls.source)

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.home = Path(work.name).resolve() / "home"
        self.bin = Path(work.name).resolve() / "bin"
        self.calls = Path(work.name).resolve() / "calls"
        self.home.mkdir()
        self.bin.mkdir()
        self.calls.touch()
        for name in SYSTEM:
            (self.bin / name).symlink_to(shutil.which(name))
        for name, body in TOOLS.items():
            self.tool(name, body)
        self.env = {
            "HOME": str(self.home),
            "PATH": str(self.bin),
            "TMPDIR": work.name,
            "LANG": "en_US.UTF-8",
            "SILICO_PORT": str(free_port()),
        }

    def tool(self, name, body):
        path = self.bin / name
        path.write_text(f'#!{shutil.which("bash")}\necho "{name} $*" >> "{self.calls}"\n{body}\n')
        path.chmod(0o755)

    def start(self, *words, answer="", **env):
        done = subprocess.run(
            [str(self.bin / "bash"), "scripts/start.sh", *words],
            cwd=self.source, env={**self.env, **env}, input=answer, capture_output=True, text=True, timeout=60,
        )  # fmt: skip
        return done.returncode, done.stdout + done.stderr

    def studio(self, *words, answer=""):
        """Start Studio for real on a free port and return its first page and what the script said."""
        port = self.env["SILICO_PORT"]
        log = self.home.parent / "log"
        with log.open("w") as out:
            process = subprocess.Popen(
                [str(self.bin / "bash"), "scripts/start.sh", *words],
                cwd=self.source, env=self.env, stdin=subprocess.PIPE, stdout=out, stderr=out, text=True,
            )  # fmt: skip
            try:
                process.stdin.write(answer)
                process.stdin.close()
                deadline = time.monotonic() + 40
                while time.monotonic() < deadline and process.poll() is None:
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as page:
                            return page.read().decode(), log.read_text()
                    except OSError:
                        time.sleep(0.1)
                self.fail("Studio did not start:\n" + log.read_text())
            finally:
                process.terminate()
                process.wait(timeout=10)


class CheckTest(Install):
    def test_ready_copy_without_git_and_nothing_written(self):
        before = sorted(self.source.rglob("*"))
        code, text = self.start("--check")
        self.assertEqual(code, 0, text)
        self.assertIn("Ready. Run bash scripts/start.sh", text)
        self.assertNotIn("missing", text)
        self.assertEqual(before, sorted(self.source.rglob("*")))
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertNotIn("uv sync", self.calls.read_text())

    def test_every_missing_tool_has_its_fix(self):
        for name in ("git", "uv", "docker", "gitleaks"):
            (self.bin / name).unlink()
        code, text = self.start("--check")
        self.assertEqual(code, 1)
        for name in ("git", "uv", "docker", "gitleaks"):
            self.assertRegex(text, rf"missing +{name}\n +Fix: \S")

    def test_a_guessed_git_name_is_said_and_not_shown(self):
        self.tool("git", '[[ "$*" != *useConfigOnly* ]] && echo "Jane Roe <jane@laptop.local>"')
        code, text = self.start("--check")
        self.assertEqual(code, 0, text)
        self.assertIn("Git name and email (guessed)", text)
        self.assertNotIn("Jane", text)

    def test_a_git_name_that_the_runs_do_not_receive_does_not_count(self):
        self.tool("git", '[[ -n ${GIT_AUTHOR_NAME:-} ]]')
        code, text = self.start("--check", GIT_AUTHOR_NAME="Jane")
        self.assertEqual(code, 1)
        self.assertRegex(text, r"missing +Git name and email\n")

    def test_the_git_of_a_new_mac_is_only_an_installer(self):
        if not Path("/usr/bin/git").exists():
            self.skipTest("this computer has no /usr/bin/git")
        (self.bin / "git").unlink()
        self.tool("uname", "echo Darwin")
        self.tool("xcode-select", "exit 1")
        code, text = self.start("--check", PATH=f"{self.bin}:/usr/bin")
        self.assertEqual(code, 1)
        self.assertRegex(text, r"missing +git\n")
        self.assertNotIn("Git name and email", text)

    def test_gitleaks_version(self):
        for answer, good in (("8.24.0", True), ("v9.0.1", True), ("8.23.9", False), ("7.6.1", False), ("version is set by build process", True)):  # fmt: skip
            with self.subTest(answer=answer):
                self.tool("gitleaks", f'echo "{answer}"')
                code, text = self.start("--check")
                self.assertEqual(code == 0, good, text)
                self.assertEqual("this one is older" in text, not good)

    def test_docker_with_too_few_cpus_is_not_ready(self):
        self.tool("docker", TOOLS["docker"].replace('"8 16000000000"', '"2 4000000000"'))
        code, text = self.start("--check")
        self.assertEqual(code, 1)
        self.assertIn("4 CPUs for Docker (it has 2)", text)
        self.assertIn("Docker has 4 GB of memory", text)

    def test_docker_that_does_not_answer(self):
        self.tool("docker", "exit 1")
        code, text = self.start("--check")
        self.assertEqual(code, 1)
        self.assertRegex(text, r"missing +Docker engine")
        self.assertNotIn("Simulation image", text)

    def test_a_linux_account_that_the_containers_cannot_write_for(self):
        engine = TOOLS["docker"].replace("    *) exit 0", '    "info --format {{.OperatingSystem}}"*) echo "%s" ;;\n    *) exit 0')
        for system, user, warned in (
            ("Ubuntu 24.04 []", 1000, False),
            ("Ubuntu 24.04 []", 1001, False),
            ("Ubuntu 24.04 []", 0, True),
            ("Ubuntu 24.04 [name=rootless]", 1000, True),
            ("Ubuntu 24.04 [name=userns]", 1001, True),
            ("Docker Desktop []", 1001, False),
        ):
            with self.subTest(system=system, user=user):
                self.tool("docker", engine % system)
                self.tool("id", f"echo {user}")
                code, text = self.start("--check")
                self.assertEqual(code, 0, text)
                self.assertEqual("cannot write their results" in text, warned)

    def test_other_systems_and_options_are_refused(self):
        self.assertEqual(self.start("--chekc")[0], 2)
        self.tool("uname", "echo MINGW64_NT-10.0")
        code, text = self.start("--check")
        self.assertEqual(code, 1)
        self.assertIn("WSL 2, which is not tested yet", text)


class StartTest(Install):
    def test_a_busy_port_stops_before_anything_is_installed(self):
        with socket.socket() as other:
            other.bind(("127.0.0.1", 0))
            other.listen()
            port = str(other.getsockname()[1])
            for words in ((), ("--yes",), ("--research",)):
                with self.subTest(words=words):
                    code, text = self.start(*words, SILICO_PORT=port)
                    self.assertEqual(code, 1)
                    self.assertIn(f"Port {port} is already in use", text)
        self.assertNotIn("uv sync", self.calls.read_text())
        self.assertEqual(self.start(SILICO_PORT="80a")[0], 2)

    def test_no_answer_and_another_answer_install_nothing(self):
        self.tool("docker", NO_IMAGE)
        code, text = self.start()
        self.assertEqual(code, 1)
        self.assertIn("No answer, so nothing was installed", text)
        code, text = self.start(answer="q\n")
        self.assertEqual(code, 1)
        self.assertIn("Stopped. Nothing was installed.", text)
        self.assertNotIn("uv sync", self.calls.read_text())

    def test_without_a_connection_studio_starts_from_the_source(self):
        self.tool("uv", 'echo "error: no connection" >&2; exit 1')
        self.tool("docker", NO_IMAGE)
        page, text = self.studio(answer="3\n")
        self.assertIn("Silic", page)
        self.assertIn("Studio starts without it", text)
        self.assertRegex(text, r"missing +EDA image")
        self.assertTrue((self.home / ".local/share/chip-harness/studio/projects").is_dir())

    def test_without_a_connection_or_a_recent_python(self):
        self.tool("uv", "exit 1")
        self.tool("python3", "exit 1")
        code, text = self.start()
        self.assertEqual(code, 1)
        self.assertIn("install Python 3.11 or newer", text)

    def test_a_failed_download_says_how_to_go_on(self):
        self.tool("docker", NO_IMAGE)
        for words, answer in (((), "1\n"), ((), "2\n"), (("--yes",), "")):
            with self.subTest(words=words, answer=answer):
                code, text = self.start(*words, answer=answer)
                self.assertEqual(code, 1)
                self.assertIn("choose 3 there to open Studio without them", text)

    def test_circuit_simulation_only_is_enough_to_start(self):
        self.tool("docker", SMALL_IMAGE)
        page, text = self.studio(answer="2\n")
        self.assertIn("Silic", page)
        self.assertIn("Only circuit simulation is installed", text)
        self.assertIn("chip eval ota", text)

    def test_research_needs_only_python(self):
        for name in ("git", "uv", "docker", "gitleaks"):
            (self.bin / name).unlink()
        page, text = self.studio("--research")
        self.assertIn("Silic", page)
        self.assertIn("Install Gitleaks 8.24+", text)
        self.tool("python3", "exit 1")
        code, text = self.start("--research")
        self.assertEqual(code, 1)
        self.assertIn("Install Python 3.11+ or uv first", text)
        self.assertNotIn("Open http", text)


class LinkedHomeTest(unittest.TestCase):
    """An installed package whose home folder is reached through a link, as /tmp is on a Mac."""

    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.real = self.base / "real"
        self.real.mkdir()
        (self.base / "link").symlink_to(self.real)
        self.bundle = self.base / "sample.zip"
        reader = b"import json, sys\nprint(json.dumps({'ok': True, 'sha256': sys.argv[3], 'sha256_expected': True}))\n"
        files = {"program.md": b"guide", "harness/cli.py": b"code", "tasks/digital/mul16/task.toml": b"original",
                 "scripts/check_handoff.py": reader}
        with zipfile.ZipFile(self.bundle, "w") as archive:
            for name, data in files.items():
                archive.writestr("Silico/" + name, data)
            archive.writestr("Silico/MANIFEST.sha256", "\n".join(
                hashlib.sha256(data).hexdigest() + "  " + name for name, data in files.items()))
        self.enterContext(patch.object(installation, "BUNDLE", self.bundle))

    def root(self, home):
        with patch.dict(os.environ, {"HOME": str(home)}):
            return installation.directory()

    def layout(self, root):
        """Whether a file that a step wrote in runs, and nobody touched, still counts as unchanged."""
        out = root / "runs/demo"
        out.mkdir(parents=True, exist_ok=True)
        (out / "tb.v").write_bytes(b"bench")
        return fab.intact(out / "tb.v", hashlib.sha256(b"bench").hexdigest(), out)

    def reader(self, root):
        with patch.object(cli, "ROOT", root):
            fab.check_package(self.base / "handoff.zip", "a" * 64)

    def test_links_above_the_workspace_do_not_make_its_files_look_changed(self):
        (self.real / "below").mkdir()
        (self.real / "moved").mkdir()
        (self.base / "disk").mkdir()
        (self.real / "moved/.local").symlink_to(self.base / "disk")
        for home in ("real", "link", "link/below", "real/moved"):
            with self.subTest(home=home):
                root = self.root(self.base / home)
                self.assertEqual(root.parent.resolve(), root.parent)
                self.assertTrue(root.is_relative_to((self.base / home / ".local").resolve()))
                installation.prepare(root)
                self.assertTrue(self.layout(root))
                self.reader(root)

    def test_the_same_home_keeps_its_workspace_and_another_home_has_its_own(self):
        root = self.root(self.real)
        self.assertTrue(installation.prepare(root))
        task = root / "tasks/digital/mul16/task.toml"
        task.write_bytes(b"local edit")
        self.assertEqual(self.root(self.base / "link"), root)
        self.assertFalse(installation.prepare(root))
        self.assertEqual(task.read_bytes(), b"local edit")
        other = self.root(self.base / "other")
        self.assertTrue(other.is_relative_to(self.base / "other"))
        self.assertFalse((self.base / "other").exists())

    def test_a_link_at_or_inside_the_workspace_is_still_refused(self):
        root = self.root(self.base / "link")
        installation.prepare(root)
        away = self.base / "away"

        def swap(path):
            """Move the real thing elsewhere and leave a link to it."""
            path.rename(away)
            path.symlink_to(away)

        def restore(path):
            path.unlink()
            away.rename(path)

        for path in (root, root / "MANIFEST.sha256"):
            with self.subTest(path=path.name):
                swap(path)
                # The link is not followed when the folder is chosen, so it is there to be refused.
                self.assertEqual(self.root(self.base / "link"), root)
                with self.assertRaisesRegex(ValueError, "Unexpected files"):
                    installation.prepare(root)
                restore(path)
        for path in (root, root / "scripts", root / "scripts/check_handoff.py"):
            with self.subTest(path=path.name):
                swap(path)
                with self.assertRaises(fab.PackageCheck):
                    self.reader(root)
                restore(path)
        self.assertTrue(self.layout(root))
        for path in (root, root / "runs", root / "runs/demo"):
            with self.subTest(path=path.name):
                swap(path)
                self.assertFalse(self.layout(root))
                restore(path)
        self.assertTrue(self.layout(root))
        self.reader(root)

    def test_a_home_that_links_to_itself_is_an_ordinary_error(self):
        (self.base / "loop").symlink_to(self.base / "loop")
        root = self.root(self.base / "loop")
        with self.assertRaises(OSError):
            installation.prepare(root)


class DoctorTest(unittest.TestCase):
    def ask(self, answers):
        """Stand in for the tools: the first entry whose words are all in the command answers it."""

        def reply(*args):
            line = " ".join(args)
            return next((text for words, text in answers if all(w in line for w in words)), None)

        return patch.object(doctor, "ask", side_effect=reply)

    def row(self, name):
        return next(r for r in doctor.checks() if r[0] == name)

    def test_docker_says_why_it_is_not_ready(self):
        with self.ask([(("docker", "json"), '{"NCPU": 2}'), (("docker",), "")]):
            _, ok, hint = self.row("Docker")
        self.assertFalse(ok)
        self.assertIn("4 CPUs", hint)
        with self.ask([]):
            self.assertEqual(self.row("Docker")[1:], (False, "Start Docker and check access."))
        # An engine that does not tell its CPUs is not refused for it.
        with self.ask([(("docker", "json"), "not json"), (("docker",), "")]):
            self.assertTrue(self.row("Docker")[1])

    def test_gitleaks_version(self):
        with patch("shutil.which", return_value="/bin/gitleaks"):
            for answer, good in (("8.24.3\n", True), ("v8.30.1", True), ("8.18.4", False), ("dev", True)):
                with self.subTest(answer=answer), self.ask([(("gitleaks",), answer)]):
                    self.assertEqual(doctor.scanner_ready(), good)

    def test_git_is_asked_as_the_runs_ask_it(self):
        with patch.dict(os.environ, {"GIT_AUTHOR_NAME": "Jane", "GIT_AUTHOR_EMAIL": "jane@example.com"}):
            with patch.object(doctor.subprocess, "run") as run:
                doctor.succeeds("git", "var", "GIT_AUTHOR_IDENT")
        self.assertNotIn("GIT_AUTHOR_NAME", run.call_args.kwargs["env"])

    def test_notes(self):
        guessed = [(("git", "useConfigOnly"), None), (("git",), "Jane")]
        with patch.object(doctor.sys, "platform", "darwin"), self.ask(guessed):
            notes = doctor.notes()
        self.assertEqual(len(notes), 1)
        self.assertNotIn("Jane", notes[0])
        linux = [(("git",), ""), (("docker",), '{"OperatingSystem": "Ubuntu 24.04"}')]
        for user, count in ((1000, 0), (1001, 0), (0, 1)):
            with (
                self.subTest(user=user),
                patch.object(doctor.sys, "platform", "linux"),
                patch.object(doctor.os, "getuid", return_value=user),
                self.ask(linux),
            ):
                self.assertEqual(len(doctor.notes()), count)

    def test_the_small_image_alone_is_a_ready_computer(self):
        import contextlib
        import io

        out = io.StringIO()
        with (
            patch.object(cli, "has_image", side_effect=lambda image: image == cli.ANALOG_IMAGE),
            patch.object(doctor, "scanner_ready", return_value=True),
            self.ask([(("image", "photonics"), None), ((), "")]),
            contextlib.redirect_stdout(out),
        ):
            with self.assertRaises(SystemExit) as stop:
                doctor.main(as_json=True)
        data = json.loads(out.getvalue())
        self.assertEqual((stop.exception.code, data["ready"]), (0, True))
        self.assertTrue(any("Only circuit simulation" in line for line in data["notes"]))


class GuideTest(unittest.TestCase):
    def test_the_guides_name_real_options_and_the_matrix(self):
        import re

        script = (ROOT / "scripts/start.sh").read_text()
        for name in ("docs/START.md", "docs/START.es.md"):
            text = (ROOT / name).read_text()
            self.assertIn("release/INSTALLATION_MATRIX.md", text)
            self.assertIn("SILICO_PORT", text)
            for option in set(re.findall(r"start\.sh (--\w+)", text)):
                self.assertRegex(script, rf"{option}[|)]")
        self.assertTrue((ROOT / "docs/release/INSTALLATION_MATRIX.md").is_file())


if __name__ == "__main__":
    unittest.main()
