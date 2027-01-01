"""Spanish: the phrase file, the command line, the documents and what Studio serves."""

import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import i18n, studio, verilog

ROOT = Path(__file__).resolve().parents[1]
LOCALE = ROOT / "harness" / "locale"
DOCS = {
    "README.es.md": "README.md",
    "docs/START.es.md": "docs/START.md",
    "docs/TUTORIAL.es.md": "docs/TUTORIAL.md",
}
HOLES = re.compile(r"\{(\d+)\}")


def chip(*words, **env):
    """Run the command line the way a person does, in a clean language setting."""
    settings = {k: v for k, v in os.environ.items() if k != "SILICO_LANG"}
    return subprocess.run(
        [sys.executable, "-c", "from harness.cli import main; main()", *words],
        cwd=ROOT,
        env={**settings, **env},
        capture_output=True,
        text=True,
        timeout=60,
    )


def headings(path):
    out, fenced = [], False
    for line in path.read_text().splitlines():
        if line.startswith("```"):
            fenced = not fenced
        elif not fenced and re.match(r"#{1,6} ", line):
            out.append(line)
    return out


def anchors(path):
    """The link targets GitHub makes from the headings of a document."""
    seen, out = {}, set()
    for line in headings(path):
        text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", line.lstrip("#").strip())
        text = text.lower().replace("`", "").replace("*", "")
        slug = re.sub(r"[^\w\- ]", "", text).replace(" ", "-")
        count = seen.get(slug, 0)
        seen[slug] = count + 1
        out.add(slug if not count else f"{slug}-{count}")
    return out


def code(path):
    """Fenced and indented code with the comments taken off: commands must not change."""
    out, fenced = [], False
    for line in path.read_text().splitlines():
        if line.startswith("```"):
            fenced = not fenced
        elif fenced or line.startswith("    "):
            out.append(re.split(r"\s+#\s", line)[0].rstrip())
    return [line for line in out if line.strip() and not line.lstrip().startswith("#")]


class PhraseTest(unittest.TestCase):
    def test_every_verilog_progress_label_is_translated(self):
        labels = [label for _, label in verilog.STEPS] + [label for label, _ in verilog.LAYOUT]
        phrases = json.loads((LOCALE / "es.json").read_text())
        self.assertEqual([label for label in labels if not phrases.get(label) or phrases[label] == label], [])

    def test_both_engines_share_the_cases(self):
        data = json.loads((ROOT / "tests" / "i18n-cases.json").read_text())
        book = i18n.Book(data["phrases"])
        for text, expected in data["cases"]:
            with self.subTest(text=text):
                self.assertEqual(book.phrase(text), expected)

    def test_no_script_finds_a_part_of_the_page_by_its_shown_text(self):
        """Spanish replaces the labels, so a lookup by the English one finds nothing there."""
        for path in sorted((ROOT / "harness").glob("*.js")):
            for number, text in enumerate(path.read_text().splitlines(), 1):
                with self.subTest(script=path.name, line=number):
                    self.assertNotRegex(text, r"\[(?:aria-label|title|placeholder)[*^$]?=")
                    self.assertNotRegex(text, r"(?:textContent|innerText|ariaLabel)===['\"]")

    def test_phrase_file_is_sound(self):
        phrases = json.loads((LOCALE / "es.json").read_text())
        from harness import trials
        optional = trials.private().get("es", {})
        self.assertFalse(phrases.keys() & optional.keys())
        self.assertEqual(i18n.phrases("es"), phrases | optional)
        self.assertGreater(len(phrases), 2000)
        for english, spanish in phrases.items():
            with self.subTest(english=english):
                self.assertEqual(english, english.strip())
                self.assertTrue(spanish.strip())
                self.assertNotIn("—", spanish)
                self.assertEqual(
                    set(HOLES.findall(english)), set(HOLES.findall(spanish))
                )
                if HOLES.search(english):
                    fixed = HOLES.sub("", english)
                    self.assertGreaterEqual(len(re.findall(r"[^\W\d_]", fixed)), 4)
        ignored = json.loads((LOCALE / "ignore.json").read_text())
        self.assertFalse(set(ignored) & set(phrases))

    def test_every_command_line_text_has_an_entry(self):
        spec = importlib.util.spec_from_file_location(
            "i18n_check", ROOT / "scripts" / "i18n-check.py"
        )
        check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(check)
        known = set(json.loads((LOCALE / "es.json").read_text()))
        known.update(json.loads((LOCALE / "ignore.json").read_text()))
        missing = [
            f"{where}  {line}"
            for path in sorted((ROOT / "harness").glob("*.py"))
            for line, where in check.phrases(path)
            if line not in known
        ]
        self.assertEqual(missing, [])

    def test_long_written_text_is_left_alone(self):
        self.assertEqual(i18n.say("Compare OTA", "es"), "Comparar OTA")
        text = "Compare a wider input pair against the mirror and report the gain"
        self.assertEqual(i18n.say(text, "es"), text)

    def test_stream_translates_finished_lines_only(self):
        raw = io.StringIO()
        with patch.object(i18n, "LANG", "es"):
            stream = i18n.Stream(raw)
            stream.write("Requ")
            self.assertEqual(raw.getvalue(), "")
            stream.write("ired\nnothing known here\nOptio")
            self.assertEqual(raw.getvalue(), "Obligatorio\nnothing known here\n")
            stream.write("nal")
            stream.flush()
        self.assertEqual(raw.getvalue(), "Obligatorio\nnothing known here\nOpcional")

    def test_tables_are_translated_before_they_are_measured(self):
        rows = [("CHECK", "RESULT"), ("Magic DRC", "pass")]
        self.assertIs(i18n.cells(rows), rows)
        with patch.object(i18n, "LANG", "es"):
            self.assertEqual(
                i18n.cells(rows),
                [("COMPROBACIÓN", "RESULTADO"), ("Magic DRC", "correcto")],
            )


class CommandLineTest(unittest.TestCase):
    def test_help_and_reports_in_spanish(self):
        english = chip("--help").stdout
        self.assertIn("usage: chip", english)
        self.assertNotIn("uso:", english)
        spanish = chip("--lang", "es", "--help").stdout
        self.assertIn("uso: chip", spanish)
        self.assertIn("comprueba que este ordenador está listo", spanish)
        self.assertIn("opciones:", spanish)
        # The option may stand anywhere on the line, and the setting does the same.
        for result in (chip("tasks", "--lang", "es"), chip("tasks", SILICO_LANG="es")):
            head = result.stdout.splitlines()[0].split()
            self.assertEqual(head[:2], ["TAREA", "ÁMBITO"])
            self.assertIn("minimizar adp", result.stdout)
        self.assertEqual(chip("tasks").stdout.splitlines()[0].split()[0], "TASK")
        self.assertIn("uso: chip die", chip("die", "--help", "--lang=es").stdout)

    def test_columns_stay_aligned_in_spanish(self):
        lines = chip("tasks", "--lang", "es").stdout.splitlines()
        start = lines[0].index("PDK")
        rows = [line for line in lines[1:] if line.strip()][:12]
        self.assertTrue(all(line[start - 1] == " " for line in rows))
        self.assertTrue(all(line[start] != " " for line in rows))

    def test_json_is_the_same_in_both_languages(self):
        self.assertEqual(
            chip("tasks", "--json").stdout,
            chip("tasks", "--json", "--lang", "es").stdout,
        )
        json.loads(chip("tasks", "--json", SILICO_LANG="es").stdout)

    def test_unknown_language_is_refused(self):
        result = chip("tasks", "--lang", "fr")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unknown language", result.stderr)

    def test_errors_are_translated(self):
        result = chip("eval", "--lang", "es")
        self.assertEqual(result.returncode, 2)
        self.assertIn("faltan estos argumentos obligatorios: task", result.stderr)


class DocumentTest(unittest.TestCase):
    def test_spanish_documents_keep_the_structure(self):
        for spanish, english in DOCS.items():
            with self.subTest(spanish=spanish):
                a, b = ROOT / english, ROOT / spanish
                self.assertEqual(
                    [line.split(" ")[0] for line in headings(a)],
                    [line.split(" ")[0] for line in headings(b)],
                )
                self.assertEqual(code(a), code(b))
                rows = lambda path: sum(
                    line.startswith("|") for line in path.read_text().splitlines()
                )
                self.assertEqual(rows(a), rows(b))
                self.assertNotIn("—", b.read_text())
                self.assertIn(f"]({Path(english).name})", b.read_text())
                self.assertIn(f"]({Path(spanish).name})", a.read_text())

    def test_links_in_the_documents_resolve(self):
        for name in (*DOCS, *DOCS.values()):
            path = ROOT / name
            for target, anchor in re.findall(
                r"\]\(([^)#\s]*)(?:#([^)\s]+))?\)", path.read_text()
            ):
                if "://" in target:
                    continue
                with self.subTest(document=name, target=target, anchor=anchor):
                    file = (path.parent / target).resolve() if target else path
                    self.assertTrue(file.exists(), target)
                    if anchor and file.suffix == ".md":
                        self.assertIn(anchor, anchors(file))

    def test_spanish_documents_link_to_spanish_documents(self):
        for spanish in DOCS:
            text = (ROOT / spanish).read_text()
            links = set(re.findall(r"\]\(([^)#\s]+\.md)", text))
            english = {Path(name).name for name in DOCS.values()}
            self.assertEqual(
                {link for link in links if Path(link).name in english},
                {Path(DOCS[spanish]).name},
            )

    def test_every_task_has_a_spanish_description(self):
        for spec in sorted((ROOT / "tasks").glob("*/*/spec.md")):
            name = spec.parent.name
            with self.subTest(task=name):
                spanish = ROOT / "docs" / "es" / "tasks" / f"{name}.md"
                self.assertTrue(spanish.is_file())
                marks = lambda path: sorted(re.findall(r"`[^`\n]+`", path.read_text()))
                self.assertEqual(marks(spec), marks(spanish))
                self.assertNotIn("—", spanish.read_text())

    def test_package_holds_the_spanish_files(self):
        # Both packaging commands use the same list.
        public = ROOT / "scripts" / "source-files.txt"
        lists = {}
        if public.is_file():
            lists[public.name] = "\n".join(n for n in public.read_text().splitlines() if n.startswith("+ "))
        self.assertTrue(lists)
        for source, listed in lists.items():
            for name in (
                "harness/i18n.py",
                "harness/i18n.js",
                "harness/locale/es.json",
                "harness/locale/ignore.json",
                "scripts/i18n-check.py",
                "tests/test_i18n.py",
                "tests/i18n-cases.json",
                *DOCS,
            ):
                with self.subTest(source=source, name=name):
                    self.assertIn(name, listed)
            tasks = re.findall(r"tasks/\w+/(\w+)/task\.toml", listed)
            self.assertTrue(tasks)
            for task in tasks:
                with self.subTest(source=source, task=task):
                    self.assertIn(f"docs/es/tasks/{task}.md", listed)


class StudioTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = patch.multiple(
            studio, HOME=Path(temp.name), PROCESS=None, ACTIVE_JOB=None
        )
        home.start()
        self.addCleanup(home.stop)
        studio.initialize()

    def test_task_description_in_spanish_for_people_only(self):
        english = studio.api(dict(op="read", task="ota", name="spec.md"))
        spanish = studio.api(dict(op="read", task="ota", name="spec.md", lang="es"))
        self.assertEqual(english, (ROOT / "tasks/analog/ota/spec.md").read_text())
        self.assertEqual(spanish, (ROOT / "docs/es/tasks/ota.md").read_text())
        self.assertNotEqual(english, spanish)
        # Only the description has a translation. Other files and languages get the file itself.
        self.assertEqual(
            studio.api(dict(op="read", task="ota", name="spec.md", lang="fr")), english
        )
        self.assertEqual(
            studio.api(dict(op="read", task="ota", name="task.toml", lang="es")),
            (ROOT / "tasks/analog/ota/task.toml").read_text(),
        )

    def test_page_loads_the_language_files(self):
        page = (ROOT / "harness" / "studio.html").read_text()
        self.assertIn('id="language"', page)
        scripts = re.findall(r'<script src="([^"]+)"', page)
        self.assertEqual(scripts[0], "/i18n.js")
        source = (ROOT / "harness" / "studio.py").read_text()
        self.assertIn(
            '"/locale/es.json": ("locale/es.json", "application/json")', source
        )
        self.assertNotIn("ignore.json", source)


if __name__ == "__main__":
    unittest.main()
