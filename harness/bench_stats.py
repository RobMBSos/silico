"""Circuit measurements, operating conditions and reproducible process draws."""

import json
import math
import re
import statistics
import subprocess
import threading
import uuid
from itertools import product

from harness import workbench as wb

# Keep the kit's global draws, but load its local mismatch subcircuits in place
# of the ordinary ones. Only kit files are read, never the designer's text.
IHP_SETUP = r"""
set -e
dir=/foss/pdks/ihp-sg13g2/libs.tech/ngspice/models
for v in lv hv; do
  sed -n '/^.LIB mos_tt_stat/,/^.ENDL mos_tt_stat/p' "$dir/cornerMOS$v.lib" |
    sed -E "s|\.include (sg13g2_mos..)_mod.lib|.include \1_mismatch.lib\n.include \1_mod_mismatch.lib|;s|\.include |.include $dir/|g" > "mos$v.lib"
done
set +e
"""


# Split the kit's two 7000+ parameter lines. Otherwise ngspice can spend
# tens of seconds parsing a single chip. Preserve order and relative includes.
SKY_SETUP = r"""
set -e
dir=/foss/pdks/sky130A/libs.tech/ngspice/parameters
sed -E '/^\.param *$/d; /^\.include "invariant.spice"/d; s/^\+ /.param /; s|^\.include "|.include "'$dir'/|' \
    "$dir/invariant.spice" "$dir/montecarlo.spice" > mc.spice
# Most circuits use a small fraction of the available MOS models.
# Filter whole families only when every kit part is a standard MOS.
if test -s families; then
  awk 'NR==FNR {used[$1]=1;next}
       /^\.param sky130_fd_pr__/ {split($2,a,"__");if (!(a[2] in used)) next}
       /^\.include/ {split($0,a,"__");split(a[2],b,".");if (!(b[1] in used)) next}
       {print}' families mc.spice > selected.spice
  mv selected.spice mc.spice
fi
printf '%s\n' '.param mc_mm_switch=1 mc_pr_switch=1' ".include $dir/critical.spice" '.include mc.spice' > chips.spice
set +e
# The kit's chip-to-chip models exist only for some exact sizes. With any other size, use the models
# for every size: there only the transistors of one chip differ from each other.
first=$(ls deck_*.spice | head -1)
timeout 110 ngspice -b "$first" > first.txt 2>&1
if grep -q "could not find a valid modelname" first.txt; then
  echo ".lib $dir/../sky130.lib.spice tt_mm" > chips.spice
  if test -s families; then
    corners=$dir/../corners
    { printf "%s\n" ".param mc_mm_switch=1 mc_pr_switch=0" ".include $dir/../all.spice"
      while read -r family; do
        grep -E "__${family}__[a-z_.0-9]*spice\"" "$corners/tt.spice" | sed "s|^\.include \"|.include \"$corners/|"
      done < families; } > chips.spice
  fi
  touch local
fi
"""


def statistical(kit):
    if kit == "ihp-sg13g2":
        return [
            ".lib moslv.lib mos_tt_stat",
            ".lib moshv.lib mos_tt_stat",
            *(
                f".lib {wb.IHP}/models/corner{k}.lib {section}"
                for k, section in (
                    ("RES", "res_stat_mismatch"),
                    ("CAP", "cap_typ_stat"),
                    ("HBT", "hbt_typ_stat"),
                    ("DIO", "dio_tt_stat"),
                )
            ),
        ]
    if kit == "gf180mcuD":
        return [
            f".include {wb.GF}/design.ngspice",
            ".param sw_stat_mismatch=1 sw_stat_global=1",
            *(
                f".lib {wb.GF}/sm141064.ngspice {section}"
                for section in (
                    "statistical",
                    "res_statistical",
                    "mimcap_statistical",
                    "bjt_statistical",
                    "diode_typical",
                    "moscap_typical",
                )
            ),
        ]
    if kit == "sky130A":
        # tt_mm alone turns process variation off. mc supplies the global
        # draws and the models, whose per-instance terms use mc_mm_switch.
        return [".include chips.spice"]
    raise ValueError("Ideal parts have no statistical models.")


def coverage(kit, circuit):
    """Report unmodelled parts even when other parts in the design vary."""
    supported = {
        "ihp-sg13g2": r"sg13_(?:lv|hv)_[np]mos|rhigh|rppd|rsil|cap_cmim|npn13\w*|dschottky_nbl1",
        "sky130A": r"sky130_fd_pr__(?:[np]fet_|res_|cap_mim_)\w+",
        "gf180mcuD": r"[np]fet_03v3|pfet_06v0|nfet_06v0_nvt|[np](?:plus|polyf)_\w+|cap_mim_\w+|v(?:npn|pnp)\w*",
    }
    fixed, varied = set(), set()
    for line in circuit["lines"]:
        words = [w for w in wb.words_of(line.lower()) if "=" not in w]
        if not words or words[0][0] not in "xrlcdqmj":
            continue
        model = words[-1] if words[0][0] == "x" else words[0]
        if model in circuit["blocks"]:
            continue
        (varied if re.fullmatch(supported.get(kit, r"(?!)"), model) else fixed).add(model)
    if not varied:
        parts = ", ".join(sorted(fixed)[:10]) or "this circuit"
        raise ValueError(f"No supported statistical models for {parts}. Ideal parts stay fixed.")
    return sorted(fixed)[:30]


def measures(row):
    values = {r["name"]: (r["unit"], r["value"]) for r in row.get("readings", [])}
    values.update({f"{n}: DC voltage": ("V", v) for n, v in row.get("nodes", {}).items()})
    for d in row.get("devices", []):
        for key, label, unit in (
            ("id", "current", "A"),
            ("gm", "gm", "S"),
            ("ft", "fT", "Hz"),
            ("gm_id", "gm/Id", "1/V"),
            ("gain", "gm/gds", ""),
        ):
            if key in d:
                values[f"{d['name']}: {label}"] = (unit, abs(d[key]))
    return values


def options(value, snap):
    if not isinstance(value, dict) or len(json.dumps(value)) > 16384:
        raise ValueError("Choose readings from the last run.")
    seed, supply, picks = (
        value.get(k, d) for k, d in (("seed", 1), ("supply", ""), ("limits", []))
    )
    if type(seed) is not int or not 1 <= seed <= 1_000_000_000:
        raise ValueError("Use a whole seed from 1 to 1000000000.")
    if not isinstance(supply, str) or supply and supply not in snap["result"]["supplies"]:
        raise ValueError("Choose a constant DC voltage source as the supply.")
    if not isinstance(picks, list) or len(picks) > 12:
        raise ValueError("Choose up to 12 readings.")
    limits, seen = [], set()
    for pick in picks:
        name = pick.get("name") if isinstance(pick, dict) else None
        if not isinstance(name, str) or name in seen or name not in snap["result"]["metrics"]:
            raise ValueError("Choose different readings from this run.")
        seen.add(name)
        rule = {"name": name}
        for bound in ("min", "max"):
            v = pick.get(bound)
            if v is not None and v != "":
                if len(str(v)) > 32 or not re.fullmatch(
                    r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?(?:meg|[tgkmunpfa])?",
                    str(v).replace(",", ".").replace("µ", "u"),
                    re.IGNORECASE,
                ):
                    raise ValueError("Enter a number in the unit shown.")
                if str(v).strip().endswith("M"):
                    # SPICE reads M as a thousandth and a designer reads it as a million.
                    raise ValueError("Write meg for a million or m for a thousandth, not M.")
                rule[bound] = float(f"{wb.number(v):.15g}")
                if abs(rule[bound]) > 1e30:
                    raise ValueError("Limit is too large.")
        if rule.get("min", -math.inf) > rule.get("max", math.inf):
            raise ValueError("The lower limit must not exceed the upper limit.")
        limits.append(rule)
    return dict(seed=seed, supply=supply, limits=limits)


def summary(rows, rules):
    samples = [measures(row) for row in rows]
    passed, missing, stats = set(range(len(rows))), set(), []
    for rule in rules:
        low, high = rule.get("min", -math.inf), rule.get("max", math.inf)
        values = [s.get(rule["name"], ("", None))[1] for s in samples]
        valid = [(i, v) for i, v in enumerate(values) if v is not None and math.isfinite(v)]
        missing.update(i for i, v in enumerate(values) if v is None or not math.isfinite(v))
        passed.intersection_update(i for i, v in valid if low <= v <= high)
        data = [v for i, v in valid]
        metric = dict(
            **rule,
            values=values,
            count=len(data),
            failed=sum(not low <= v <= high for v in data),
        )
        if data:
            # With no direction specified, mark both ends of the observed range.
            distances = [(i, min(v - low, high - v)) for i, v in valid]
            margin = min(d for i, d in distances)
            lo, hi = min(data), max(data)
            worst = (
                [i for i, d in distances if d == margin]
                if math.isfinite(margin)
                else [i for i, v in valid if v in (lo, hi)]
            )
            bins = [0] * 10
            for v in data:
                bins[min(9, int(10 * (v - lo) / (hi - lo))) if hi > lo else 0] += 1
            metric.update(
                mean=statistics.fmean(data),
                sigma=statistics.stdev(data) if len(data) > 1 else None,
                worst=worst,
                bins=bins,
                low=lo,
                high=hi,
            )
        stats.append(metric)
    return dict(
        total=len(rows),
        passed=len(passed) if any(len(r) > 1 for r in rules) else None,
        missing=len(missing),
        metrics=stats,
    )


class Batch:
    def __init__(self, snap, mode, opts):
        self.snap, self.mode, self.opts = snap, mode, opts
        self.kit = snap["inputs"]["kit"]
        self.name = "silico-bench-" + uuid.uuid4().hex[:12]
        self.stop = threading.Event()
        self.folder = self.report = self.error = None
        # Set when only the differences between the transistors of one chip could vary.
        self.local = False
        self.fixed = []
        if not opts["limits"]:
            raise ValueError("Choose at least one reading.")
        if mode == "chips":
            self.fixed = coverage(self.kit, wb.read(snap["inputs"]["text"]))
            self.cases = [dict(seed=opts["seed"] + i) for i in range(100)]
        elif mode == "matrix":
            if self.kit == "ideal":
                raise ValueError("Ideal parts have no process corners. Choose a kit.")
            if not opts["supply"]:
                raise ValueError("Mark a constant DC voltage source as the supply.")
            if (
                snap["inputs"]["analysis"]["kind"] == "dc"
                and opts["supply"] == snap["result"]["source"]
            ):
                raise ValueError("Choose a supply other than the source being swept.")
            self.cases = [
                dict(corner=c, percent=p, temp=t)
                for c, p, t in product(wb.CORNERS, (-10, 0, 10), (-40, 27, 125))
            ]
        else:
            raise ValueError("Choose a matrix or 100 chips.")

    def decks(self, circuit, chosen, probes, parts):
        decks = {}
        for i, case in enumerate(self.cases):
            lines = circuit["lines"].copy()
            if "seed" in case:
                models = [f".options seed={case['seed']}", *statistical(self.kit)]
                if self.kit == "ihp-sg13g2":
                    for k, line in enumerate(lines):
                        if re.match(
                            r"^x\S+\s+(?:\S+\s+){4}sg13_(?:lv|hv)_[np]mos\b", line, re.IGNORECASE
                        ):
                            lines[k] = (
                                re.sub(r"\s+mm_ok\s*=\s*\S+", "", line, flags=re.IGNORECASE)
                                + " mm_ok=1"
                            )
                temp = self.snap["result"]["temp"]
            else:
                index, dc = circuit["supplies"][self.opts["supply"]]
                case["volts"] = dc * (100 + case["percent"]) / 100
                lines[index] = " ".join([*lines[index].split()[:3], str(case["volts"])])
                models = wb.KITS[self.kit]["models"](case["corner"])
                temp = case["temp"]
            key = f"s{i:03}"
            decks[key] = wb.deck(
                {**circuit, "lines": lines},
                self.kit,
                key,
                temp,
                chosen,
                probes,
                parts,
                models=models,
            )
        return decks

    def execute(self, folder, command):
        self.folder = folder
        if self.stop.is_set():
            raise ValueError("Stopped.")
        if self.mode == "chips" and self.kit == "ihp-sg13g2":
            command = IHP_SETUP + command
        if self.mode == "chips" and self.kit == "sky130A":
            circuit = wb.read(self.snap["inputs"]["text"])
            models = {
                [w for w in wb.words_of(line.lower()) if "=" not in w][-1]
                for line in circuit["lines"]
                if line.lower().startswith("x")
            } - circuit["blocks"].keys()
            if (
                models
                and all(re.fullmatch(r"sky130_fd_pr__[np]fet_01v8", m) for m in models)
                and not any(line[0].lower() in "dqmj" for line in circuit["lines"])
            ):
                (folder / "families").write_text(
                    "\n".join(sorted(m.split("__")[1] for m in models)) + "\n"
                )
            command = SKY_SETUP + command
        done = wb.container(folder, command, timeout=600, name=self.name)
        self.local = (folder / "local").is_file()
        return done

    def run(self):
        try:
            rows = wb.run(self.snap["inputs"], batch=self)
            if all("error" in row for row in rows):
                if self.kit == "sky130A" and self.mode == "chips":
                    raise ValueError(
                        "SKY130 could not simulate these chips. Check that the statistical models cover each device and its dimensions."
                    )
                raise ValueError("No case ran successfully. " + rows[0]["error"])
            self.report = dict(
                mode=self.mode,
                options=self.opts,
                cases=self.cases,
                fixed=self.fixed,
                local=self.local,
                **summary(rows, self.opts["limits"]),
            )
        except Exception as exc:
            # Always release a waiting browser, even for an unexpected tool failure.
            self.error = str(exc) or "Incomplete readings."
        finally:
            if self.stop.is_set():
                self.error = "Stopped."

    def cancel(self):
        self.stop.set()
        if self.folder and not (self.report or self.error):
            try:
                (self.folder / "stop").touch(exist_ok=False)
            except (FileExistsError, FileNotFoundError):
                return
            subprocess.run(
                ["docker", "kill", self.name],
                check=False,
                capture_output=True,
                timeout=10,
            )


# Only server-produced results enter a project. Tokens refer to immutable run
# inputs, not to the editable form or a client-supplied table of readings.
_CACHE = {}
_LOCK = threading.Lock()
_active = None


def remember(snapshot):
    token = uuid.uuid4().hex
    with _LOCK:
        if len(_CACHE) >= 8:
            del _CACHE[next(iter(_CACHE))]
        _CACHE[token] = snapshot
    return token


def recall(token):
    with _LOCK:
        if not isinstance(token, str) or token not in _CACHE:
            raise ValueError("This run has expired. Reopen the design or simulate it again.")
        return _CACHE[token]


def drawing(req):
    data = wb.schematic(req)
    key = remember(dict(drawing=req["text"], kit=req["kit"], **data))
    return dict(**data, drawing=key)


def simulate(req):
    keys = ("text", "kit", "corner", "temp", "probes", "analysis")
    inputs = {k: req[k] for k in keys if k in req}
    inputs.setdefault("temp", 27)
    inputs.setdefault("probes", [])
    if len(json.dumps({k: v for k, v in inputs.items() if k != "text"}, allow_nan=False)) > 8192:
        raise ValueError("Use shorter analysis settings.")
    original = {}
    if req.get("drawing"):
        original = recall(req["drawing"])
        if original.get("netlist") != inputs.get("text") or original.get("kit") != inputs.get(
            "kit"
        ):
            raise ValueError("The drawing and the netlist differ. Open the drawing again.")
    result = wb.run(inputs)
    if "error" in result:
        return result
    circuit = wb.read(inputs["text"])
    result.update(
        metrics={n: u for row in result["results"] for n, (u, v) in measures(row).items()},
        supplies={n: dc for n, (_, dc) in circuit["supplies"].items()},
    )
    return dict(
        **result,
        token=remember(dict(inputs=inputs, result=result, original=original, reports={})),
    )


def snapshot(req):
    snap = recall(req.get("token"))
    if "result" not in snap:
        raise ValueError("Simulate this circuit first.")
    opts = options(req.get("options", {}), snap)
    reports = {k: v for k, v in snap["reports"].items() if v["options"] == opts}
    return dict(
        **{k: snap[k] for k in ("inputs", "result", "original")},
        options=opts,
        reports=reports,
    )


def restore(data):
    original = data["original"]
    return dict(
        inputs=data["inputs"],
        # Every sample stays in the memory of the Studio that simulated it. The design keeps the chart.
        result=dict(data["result"], token=remember(data), samples=wb.held(data["result"].get("samples"))),
        drawing=remember(original) if original else "",
        svg=original.get("svg", ""),
        options=data["options"],
        reports=data["reports"],
    )


def check(req):
    """Studio serializes start/status/stop, never the long simulation."""
    global _active
    op = req["op"]
    if op == "bench-start":
        if _active and not (_active.report or _active.error):
            raise ValueError("A check is already running.")
        snap = recall(req.get("token"))
        if "result" not in snap:
            raise ValueError("Simulate this circuit first.")
        _active = Batch(snap, req.get("mode"), options(req.get("options"), snap))
        threading.Thread(target=_active.run, daemon=True).start()
        return dict(job=_active.name, total=len(_active.cases))
    job = _active
    if not job or req.get("job") != job.name:
        raise ValueError("This check is no longer active.")
    if op == "bench-stop":
        job.cancel()
        return True
    if job.error:
        raise ValueError(job.error)
    if job.report:
        job.snap["reports"][job.mode] = job.report
        return dict(report=job.report)
    return dict(done=len(list(job.folder.glob("done_*"))) if job.folder else 0)
