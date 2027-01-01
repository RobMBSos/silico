#!/usr/bin/env python3
"""List the English phrases of the Python code and say which have no translation.

    python3 scripts/i18n-check.py            # phrases with no Spanish entry
    python3 scripts/i18n-check.py --list     # every phrase, as JSON, with where it is
    python3 scripts/i18n-check.py --strict   # exit 1 when a phrase is missing

A phrase is a string or an f-string that reads like a sentence. In an f-string each
filled-in part becomes {0}, {1} and so on, which is the form harness/locale/es.json uses.
A phrase that people never see, such as text sent to a model, goes in
harness/locale/ignore.json so this check stops naming it.

Studio's page text is not read here. Open Studio in Spanish and run
silicoUntranslated() in the browser console to see what the page left in English.
"""

import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCALES = ROOT / "harness" / "locale"
CODE = re.compile(
    r"\$\(|&&|\|\||\\[dwsn.]|^\s*(SELECT|INSERT|CREATE|UPDATE|DELETE) |[{}<>]=|^[#/.-]"
)
WORD = re.compile(r"[A-Za-z][a-z']+")


def pieces(node):
    """A string expression as text with {n} for each filled-in part, or None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.JoinedStr):
        out = []
        for value in node.values:
            if isinstance(value, ast.Constant):
                out.append(value.value)
            else:
                out.append(None)
        return out
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = pieces(node.left), pieces(node.right)
        if left is None and right is None:
            return None
        return (left or [None]) + (right or [None])
    return None


def text(parts):
    out, n = "", 0
    last_hole = False
    for part in parts:
        if part is None:
            if not last_hole:
                out += "{" + str(n) + "}"
                n += 1
            last_hole = True
        else:
            out += part
            last_hole = last_hole and not part
    return out


def prose(line):
    bare = re.sub(r"\{\d+\}", " ", line)
    return (
        len(WORD.findall(bare)) >= 2 and " " in bare.strip() and not CODE.search(bare)
    )


def phrases(path):
    tree = ast.parse(path.read_text())
    docs = set()
    for node in ast.walk(tree):
        # The container meter is a Python program passed to python -c.
        if (path.name == "usage.py" and isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "METER" for t in node.targets)):
            docs.add(id(node.value))
        # A scaffold writes source files verbatim. Keep checking its command
        # messages and labels, without treating Verilog or Python as UI text.
        if path.name == "scaffold.py" and isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if (isinstance(key, ast.Constant) and isinstance(key.value, str)
                        and key.value.startswith(("eval/", "design/", "spec.md"))):
                    docs.add(id(value))
        if isinstance(
            node, (ast.Module, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)
        ):
            body = node.body
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
            ):
                docs.add(id(body[0].value))
    inner = set()
    found = []
    for node in ast.walk(tree):
        if id(node) in inner or id(node) in docs:
            continue
        parts = pieces(node)
        if parts is None:
            continue
        for child in ast.walk(node):
            inner.add(id(child))
        for line in text(parts).split("\n"):
            line = line.strip()
            if prose(line):
                found.append((line, f"{path.relative_to(ROOT)}:{node.lineno}"))
    return found


def main():
    seen = {}
    for path in sorted((ROOT / "harness").glob("*.py")):
        for line, where in phrases(path):
            seen.setdefault(line, where)
    if "--list" in sys.argv:
        print(
            json.dumps(
                [{"text": k, "where": v} for k, v in seen.items()],
                indent=1,
                ensure_ascii=False,
            )
        )
        return
    known = set()
    for name in ("es.json", "ignore.json"):
        path = LOCALES / name
        if path.is_file():
            known.update(json.loads(path.read_text()))
    missing = {k: v for k, v in seen.items() if k not in known}
    for line, where in missing.items():
        print(f"{where}  {line}")
    print(
        f"{len(missing)} of {len(seen)} phrases have no Spanish entry", file=sys.stderr
    )
    if missing and "--strict" in sys.argv:
        sys.exit(1)


if __name__ == "__main__":
    main()
