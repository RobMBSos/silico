"""Spanish for the command line. Studio uses the same phrase file in harness/i18n.js.

English stays the source text everywhere in the code. One file per language under
harness/locale/ maps each English phrase to its translation. A key with {0}, {1} is a
template: the numbered parts are whatever the program filled in, and they are
translated on their own when the file knows them. Text with no entry stays English.

The command line translates at the edge: what is printed passes through `say`, and
table builders call it on each cell before they measure the columns. Logs, JSON
output and the text sent to a model are never translated.
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path

LOCALES = Path(__file__).with_name("locale")
LANGUAGES = {"en": "English", "es": "Español"}
LANG = "en"
DEPTH = 2
SHORT, LONG = 12, 40
_books = {}


class Book:
    """The phrases of one language, ready to match."""

    def __init__(self, phrases):
        self.exact = {}
        self.templates = []
        self.seen = {}
        for english, other in phrases.items():
            parts = re.split(r"\{(\d+)\}", english)
            if len(parts) == 1:
                self.exact[english] = other
                continue
            literal = parts[0::2]
            pattern = "".join(
                re.escape(text) + ("(.+?)" if i < len(parts[1::2]) else "")
                for i, text in enumerate(literal)
            )
            self.templates.append(
                (
                    sum(map(len, literal)),
                    max(literal, key=len),
                    re.compile(pattern, re.DOTALL),
                    [int(n) for n in parts[1::2]],
                    other,
                )
            )
        # The most specific template wins: the one with the most fixed text.
        self.templates.sort(key=lambda entry: -entry[0])

    def whole(self, text, depth):
        if text in self.exact:
            return self.exact[text]
        for fixed, anchor, pattern, numbers, other in self.templates:
            if anchor not in text:
                continue
            match = pattern.fullmatch(text)
            if not match:
                continue
            if fixed < SHORT and any(len(part) > LONG for part in match.groups()):
                # A few fixed letters around a long text is a sentence someone wrote, not a label.
                continue
            filled = dict(zip(numbers, match.groups()))
            if depth < DEPTH:
                filled = {
                    n: self.phrase(part, depth + 1) or part
                    for n, part in filled.items()
                }
            return re.sub(
                r"\{(\d+)\}",
                lambda found: filled.get(int(found.group(1)), found.group(0)),
                other,
            )
        return None

    def pieces(self, text, mark, depth):
        parts = text.split(mark)
        if len(parts) == 1:
            return None
        out = [self.phrase(part, depth) for part in parts]
        if all(new is None for new in out):
            return None
        return mark.join(part if new is None else new for part, new in zip(parts, out))

    def phrase(self, text, depth=0):
        """The translation of a text, or None when no entry covers it."""
        core = text.strip()
        if not core or not re.search("[A-Za-z]", core):
            return None
        if (text, depth) in self.seen:
            return self.seen[text, depth]
        new = self.whole(core, depth)
        if new is None and "\n" in core:
            new = self.whole(" ".join(core.split()), depth)
        if new is None:
            new = self.pieces(core, "\n", depth)
        for mark in (" · ", ": "):
            if new is None:
                new = self.pieces(core, mark, depth)
        if new is not None:
            start = len(text) - len(text.lstrip())
            new = text[:start] + new + text[len(text.rstrip()) :]
        if len(self.seen) < 5000:
            self.seen[text, depth] = new
        return new


def phrases(lang):
    """Keep the text of optional RF examples with the examples themselves."""
    path = LOCALES / f"{lang}.json"
    words = json.loads(path.read_text()) if path.is_file() else {}
    if lang == "es":
        from harness import trials

        words.update(trials.private().get("es", {}))
    return words


def book(lang):
    if lang not in _books:
        _books[lang] = Book(phrases(lang))
    return _books[lang]


def say(text, lang=None):
    """A text in the chosen language. English, and text with no entry, come back as given."""
    lang = lang or LANG
    if lang == "en" or not isinstance(text, str):
        return text
    new = book(lang).phrase(text)
    return text if new is None else new


def cells(rows):
    """The rows of a table with every cell translated, before the columns are measured."""
    if LANG == "en":
        return rows
    return [tuple(say(cell) for cell in row) for row in rows]


class Stream:
    """Wraps a terminal stream and translates each finished line."""

    def __init__(self, raw):
        self.raw = raw
        self.held = ""

    def write(self, text):
        self.held += text
        *lines, self.held = self.held.split("\n")
        for line in lines:
            self.raw.write(say(line) + "\n")
        return len(text)

    def flush(self):
        if self.held:
            self.raw.write(say(self.held))
            self.held = ""
        self.raw.flush()

    def __getattr__(self, name):
        return getattr(self.raw, name)


def choose(lang):
    """Set the language of this process. Unknown names are refused."""
    global LANG
    if lang not in LANGUAGES:
        raise ValueError(
            f"Unknown language {lang!r}. Use one of: {', '.join(LANGUAGES)}."
        )
    LANG = lang
    return LANG


def setup(argv):
    """Read --lang or SILICO_LANG, take the option out of argv and start translating.

    The option may stand anywhere on the line, so `chip die mul16 --lang es` works.
    """
    lang = os.environ.get("SILICO_LANG", "").strip().lower()[:2] or "en"
    rest = []
    words = iter(argv)
    for word in words:
        if word == "--lang":
            lang = next(words, "")
        elif word.startswith("--lang="):
            lang = word.split("=", 1)[1]
        else:
            rest.append(word)
    argv[:] = rest
    try:
        choose(lang)
    except ValueError as error:
        sys.exit(str(error))
    if LANG != "en":
        # argparse looks up its own words, such as "usage" and "options", through this name.
        argparse._ = say
        sys.stdout = Stream(sys.stdout)
        sys.stderr = Stream(sys.stderr)
    return LANG


def localize(parser):
    """Translate the help of a parser and of every command under it."""
    if LANG == "en":
        return parser
    for name in ("description", "epilog"):
        text = getattr(parser, name)
        if text:
            setattr(parser, name, say(text))
    for action in parser._actions:
        if action.help and action.help is not argparse.SUPPRESS:
            action.help = say(action.help)
        if isinstance(action, argparse._SubParsersAction):
            for choice in action._choices_actions:
                if choice.help:
                    choice.help = say(choice.help)
            for child in set(action.choices.values()):
                localize(child)
    return parser
