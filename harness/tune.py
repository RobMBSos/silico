"""Numeric sizing search over parameters a design declares.

A design names its tunable numbers in `design/tune.json`. The harness, never a
model, proposes values, evaluates several candidates side by side with the same
fixed evaluator and keeps the best. A model may edit the file to change what is
searched. It cannot change how a candidate is judged.

The search is a seeded trust-region search: a space-filling sweep of the whole
range first, then samples in a box around the best point that grows after an
improvement and halves after a miss. It needs no numeric library.
"""

import json
import math
import random
import re

SPACE = "design/tune.json"
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,31}")
NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
PRIMES = (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37)
LIMIT = len(PRIMES)


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def parse(files):
    """Read and check the search space of a design. Raises ValueError with the reason."""
    if SPACE not in files:
        raise ValueError(f"No search space. Add {SPACE} to name the numbers to size.")
    try:
        data = json.loads(files[SPACE])
    except ValueError as exc:
        raise ValueError(f"{SPACE} is not valid JSON") from exc
    rows = data.get("parameters") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not 1 <= len(rows) <= LIMIT:
        raise ValueError(f"{SPACE} needs 1 to {LIMIT} parameters")
    space, names = [], set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Each parameter is an object")
        name, key = row.get("name"), row.get("key", row.get("name"))
        path = f"design/{row.get('file')}"
        on = row.get("on", [])
        if not isinstance(name, str) or not NAME.fullmatch(name) or name in names:
            raise ValueError(
                "Each parameter needs a unique name of letters, digits or _"
            )
        if not isinstance(key, str) or not NAME.fullmatch(key):
            raise ValueError(f"{name}: key must be a plain identifier")
        if path == SPACE or path not in files:
            raise ValueError(f"{name}: file must name a source in design/")
        if not isinstance(on, list) or not all(
            isinstance(x, str) and NAME.fullmatch(x) for x in on
        ):
            raise ValueError(
                f"{name}: on lists the instance names that share the value"
            )
        low, high, step = row.get("min"), row.get("max"), row.get("step", 0)
        log = row.get("log", False)
        if not number(low) or not number(high) or not low < high:
            raise ValueError(f"{name}: give min below max")
        if not number(step) or step < 0 or step > high - low:
            raise ValueError(f"{name}: step must fit between min and max")
        if type(log) is not bool or (log and low <= 0):
            raise ValueError(f"{name}: a log scale needs min above zero")
        names.add(name)
        param = dict(
            name=name, key=key, file=path, on=on, min=low, max=high, step=step, log=log
        )
        locate(files[path], param)
        space.append(param)
    return space


def locate(text, param):
    """Find every place a parameter's number is written. One per named line, else one in the file."""
    key = re.escape(param["key"])
    pattern = re.compile(
        rf'(?:(?<![\w.]){key}\s*=\s*|"{key}"\s*:\s*)({NUMBER})', re.MULTILINE
    )
    spans = []
    if param["on"]:
        offset = 0
        lines = {}
        for line in text.splitlines(keepends=True):
            head = line.split(None, 1)[0] if line.strip() else ""
            if head in param["on"]:
                hits = list(pattern.finditer(line))
                if len(hits) != 1 or head in lines:
                    raise ValueError(
                        f"{param['name']}: expected one {param['key']} on one {head} line"
                    )
                lines[head] = (offset + hits[0].start(1), offset + hits[0].end(1))
            offset += len(line)
        missing = [x for x in param["on"] if x not in lines]
        if missing:
            raise ValueError(f"{param['name']}: no line starts with {missing[0]}")
        spans = sorted(lines.values())
    else:
        hits = list(pattern.finditer(text))
        if len(hits) != 1:
            raise ValueError(
                f"{param['name']}: {param['key']} must be assigned a number exactly once in"
                f" {param['file']}, found {len(hits)}. Use on to name the lines."
            )
        spans = [(hits[0].start(1), hits[0].end(1))]
    return spans


def read(files, space):
    """The values the design holds now. Tied instances must already agree."""
    values = {}
    for param in space:
        text = files[param["file"]]
        found = {float(text[a:b]) for a, b in locate(text, param)}
        if len(found) != 1:
            raise ValueError(
                f"{param['name']}: the tied instances hold different values"
            )
        values[param["name"]] = snap(param, found.pop())
    return values


def snap(param, value):
    """Clamp to the range and move onto the step grid."""
    low, high, step = param["min"], param["max"], param["step"]
    value = min(high, max(low, value))
    if step:
        value = min(high, low + round((value - low) / step) * step)
    whole = all(float(x).is_integer() for x in (low, step)) and step
    return int(round(value)) if whole else float(f"{value:.6g}")


def write(files, space, values):
    """A copy of the design with the given values written in. Nothing else changes."""
    result = dict(files)
    for param in space:
        text = result[param["file"]]
        shown = f"{values[param['name']]:.6g}"
        for a, b in reversed(locate(text, param)):
            text = text[:a] + shown + text[b:]
        result[param["file"]] = text
    return result


def to_unit(param, value):
    low, high = param["min"], param["max"]
    if param["log"]:
        return math.log(value / low) / math.log(high / low)
    return (value - low) / (high - low)


def from_unit(param, u):
    low, high = param["min"], param["max"]
    value = low * (high / low) ** u if param["log"] else low + u * (high - low)
    return snap(param, value)


def halton(index, base):
    value, scale = 0.0, 1.0 / base
    while index:
        index, digit = divmod(index, base)
        value += digit * scale
        scale /= base
    return value


def label(values):
    return " ".join(f"{k}={v:.6g}" for k, v in values.items())


class Search:
    """Ask for candidates, tell it how they ranked. The same seed gives the same run."""

    def __init__(self, space, start, rank, *, explore=None, seed=0):
        self.space = space
        self.best, self.rank = dict(start), rank
        self.rng = random.Random(seed)
        self.shift = [self.rng.random() for _ in space]
        self.explore = 2 * len(space) + 2 if explore is None else explore
        self.swept = self.index = 0
        self.length = 0.5
        self.seen = {self.key(start)}

    def key(self, values):
        return tuple(values[p["name"]] for p in self.space)

    def point(self):
        if self.swept < self.explore:
            self.index += 1
            return [
                (halton(self.index, base) + shift) % 1
                for base, shift in zip(PRIMES, self.shift)
            ]
        return [
            min(
                1.0,
                max(
                    0.0,
                    to_unit(p, self.best[p["name"]])
                    + (self.rng.random() - 0.5) * self.length,
                ),
            )
            for p in self.space
        ]

    def ask(self, count):
        """Up to count new candidates. Fewer, or none, once the grid near the best is used up."""
        batch = []
        for _ in range(count * 60):
            if len(batch) == count:
                break
            sweeping = self.swept < self.explore
            values = {
                p["name"]: from_unit(p, u) for p, u in zip(self.space, self.point())
            }
            if self.key(values) in self.seen:
                continue
            self.seen.add(self.key(values))
            self.swept += sweeping
            batch.append(values)
        return batch

    def tell(self, results):
        """Take (values, rank) pairs from one batch. Returns whether the best improved."""
        local = self.swept >= self.explore
        improved = False
        for values, rank in results:
            if rank > self.rank:
                self.best, self.rank, improved = dict(values), rank, True
        if local:
            self.length = min(1.0, self.length * 1.5) if improved else self.length / 2
        return improved
