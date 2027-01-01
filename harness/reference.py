"""What the verified example of a test does differently from a tested option.

Both circuits passed through the same fixed test on this computer, so a design
that cannot reach a limit can be read next to one that does. This reads saved
files only: it simulates nothing and asks no model.
"""

import re

from harness import assistant, cli, context, frontend, rf, spread

SCALE = {"": 1.0, "f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3}


def cards(text):
    """The parts of a netlist: name, nodes, model and parameters."""
    found = {}
    for line in re.sub(r"\n\s*\+", " ", text).splitlines():
        words = line.split()
        if not words or not re.fullmatch(r"X\w+", words[0], re.IGNORECASE):
            continue
        named = dict(w.split("=", 1) for w in words[1:] if "=" in w)
        plain = [w for w in words[1:] if "=" not in w]
        if len(plain) < 2:
            continue
        found[words[0]] = {
            "nodes": [n.lower() for n in plain[:-1]],
            "model": plain[-1],
            "values": named,
        }
    return found


def number(text):
    raw = re.fullmatch(r"([\d.]+(?:e[-+]?\d+)?)([fpnum]?)", text.lower())
    return float(raw[1]) * SCALE[raw[2]] if raw else None


def size(card):
    """The dimensions of one part, as a person writes them."""
    out, values = [], {k.lower(): v for k, v in card["values"].items()}
    for key in ("w", "l"):
        value = number(values.pop(key, ""))
        if value is not None:
            # The length of an inductor card is its inductance. Everything else is a dimension.
            scale, unit = (1e-9, "nH") if card["model"].lower() == "ind" else (1e-6, "µm")  # fmt: skip
            out.append(f"{float(f'{value / scale:.6g}'):g} {unit}")
    text = " / ".join(out)
    rest = []
    for key, label in (("ng", "fingers"), ("nf", "fingers"), ("m", "in parallel"), ("nx", "emitters")):  # fmt: skip
        value = number(values.pop(key, ""))
        if value not in (None, 1):
            rest.append(f"{value:g} {label}")
    # Any other value is shown as the netlist writes it, so no difference is hidden.
    rest += [f"{k}={v}" for k, v in sorted(values.items()) if number(v) != 0]
    return ", ".join([t for t in (text, *rest) if t])


def families(mine, theirs):
    """Parts under one name. A part split in two, such as XRB1 and XRB2, goes with XRB."""
    groups = {}
    for side, parts, other in ((0, mine, theirs), (1, theirs, mine)):
        for name in parts:
            base = re.sub(r"\d+$", "", name)
            key = name if name in other or base not in {**mine, **theirs} else base
            groups.setdefault(key, ([], []))[side].append(name)
    return groups


def adjustable(name, a, b, slots):
    """Can the controls reproduce this card, including linked and derived fields?"""
    if name not in slots or name not in a or name not in b:
        return False
    bench = next((k for k, s in assistant.SLOTS.items() if s == slots), None)
    if (
        bench not in assistant.PARAMS
        or a[name]["nodes"] != b[name]["nodes"]
        or a[name]["model"] != b[name]["model"]
    ):
        return False
    fields = slots[name]
    before, after = a[name]["values"], b[name]["values"]
    if set(before) != set(after):
        return False
    limits = {k: (lo, hi) for k, _, _, lo, hi in assistant.PARAMS[bench]}
    values = {}
    for field, key in fields.items():
        if callable(key):
            continue
        raw = number(after.get(field, ""))
        if raw is None:
            return False
        unit = before.get(field, "")[-1:]
        if unit not in SCALE:
            return False
        value = round(raw / SCALE[unit], 10)
        low, high = limits[key]
        if not low <= value <= high or values.setdefault(key, value) != value:
            return False
    # One control may set several parts. All of them have to end up as in the other circuit.
    for other, shared in slots.items():
        for field, key in shared.items():
            if callable(key) or key not in values or other not in a or other not in b:
                continue
            # A control is a number in the unit of the circuit being adjusted, not of the one it is compared with.
            raw, unit = number(b[other]["values"].get(field, "")), a[other]["values"].get(field, "")[-1:]
            if raw is None or unit not in SCALE or round(raw / SCALE[unit], 10) != values[key]:
                return False
    for field, original in before.items():
        key = fields.get(field)
        if callable(key) and key(values) != number(after[field]):
            return False
        if (
            key is None
            and original != after[field]
            and (number(original) is None or number(original) != number(after[field]))
        ):
            return False
    return True


def differences(mine, theirs, reach=()):
    """One row for each part that is not the same in both circuits."""
    a, b = cards(mine), cards(theirs)
    rows = []
    for name, sides in families(a, b).items():
        texts, shapes = [], []
        for parts, names in ((a, sides[0]), (b, sides[1])):
            sizes = [size(parts[n]) for n in names]
            text = sizes[0] if sizes else ""
            if len(sizes) > 1:
                same = len(set(sizes)) == 1
                text = f"{len(sizes)} × {text}" if same else " + ".join(sizes)
            texts.append(text)
            shapes.append(
                sorted(
                    (parts[n]["model"], size(parts[n]), tuple(parts[n]["nodes"]))
                    for n in names
                )
            )
        if shapes[0] == shapes[1]:
            continue
        wired = [
            {node for n in names for node in parts[n]["nodes"]}
            for parts, names in ((a, sides[0]), (b, sides[1]))
        ]
        rows.append(
            {
                "part": name,
                "mine": texts[0],
                "theirs": texts[1],
                "reach": sides == ([name], [name]) and adjustable(name, a, b, reach),
                # A node added inside a split part is not a new connection.
                "moved": bool(sides[0] and sides[1])
                and (
                    a[name]["nodes"] != b[name]["nodes"]
                    if sides == ([name], [name])
                    else not wired[0] <= wired[1]
                ),
            }
        )
    return rows


def example(root, task):
    """The newest verified build of this test among the examples, or nothing."""
    folder = root / "builds"
    if folder.is_symlink() or not folder.is_dir():
        return None
    for path in sorted(folder.glob("*/build.json"), reverse=True):
        base = path.parent
        if path.is_symlink() or base.is_symlink():
            continue
        try:
            found = frontend.checked(root, task["name"], base.name)
            if spread.conditions(found["files"]) != spread.conditions(
                task.get("snapshot") or context.inputs(task["dir"])
            ):
                continue
            if cli.judge(task, found["readings"])["passed"]:
                return found
        except ValueError:
            continue
    return None


def beside(root, examples, req, task):
    """The example next to one option of a report, or None when there is nothing to compare."""
    report = assistant.load(root, req["id"])
    index, bench = req.get("index"), report["bench"]
    if type(index) is not int or index not in (0, 1):
        raise ValueError("Choose an option.")
    if bench not in rf.BENCHES or not task or task["name"] != bench:
        return None
    option = report["options"][index] if index < len(report["options"]) else {}
    source, test = option.get("source"), option.get("test") or {}
    if not isinstance(source, str) or test.get("passed") or not test.get("readings"):
        return None
    current = assistant.evaluation(bench, task, source)
    if option.get("evaluation") != current:
        return {
            "stale": "The saved test setup differs or is unknown. Test this option again."
        }
    found = example(examples, task)
    if not found:
        return None
    rows = differences(source, found["source"], assistant.SLOTS[bench])
    if not rows:
        return None
    goal = task["objective"]["metric"]
    limits = []
    for metric, bounds in current["limits"].items():
        value = test["readings"].get(metric)
        for bound, limit in bounds.items():
            if value is None or (value < limit if bound == "min" else value > limit):
                limits.append(
                    dict(
                        metric=metric,
                        bound=bound,
                        limit=limit,
                        mine=value,
                        theirs=found["readings"][metric],
                    )
                )
    return {
        "archive": found["archive"],
        "goal": {
            "metric": goal,
            "mine": test["readings"].get(goal),
            "theirs": found["readings"].get(goal),
        },
        "limits": limits,
        "rows": rows,
        "source": found["source"],
    }
