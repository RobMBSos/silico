#!/usr/bin/env python3
"""Repeat the second-round multiplier study: the original and four registered designs, all laid out at 20 ns.

    python3 -B scripts/registered.py --out runs/registered

The four sources and the selection rule were fixed before the study was first measured. The expected
results below were added afterwards, so this command repeats the study. It is not a new blind test.
The first run took the score of the original from an earlier test. Here the original goes through every step too.
Two of the four layouts are expected to fail. The command succeeds only if they fail for the same reason.

Check a saved run offline, without Docker, against the current source files:

    from scripts.registered import verify_registered
    verify_registered(folder, data, image)
"""

import argparse
import json
import re
import subprocess
import sys
import time
import zipfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import build, cli, context  # noqa: E402
from scripts import benchmark, controls, verify_search  # noqa: E402
from scripts.verify_search import listing, plain, require, same  # noqa: E402

TASK, DESIGN = "mul16", controls.DESIGN
SOURCES = ROOT / "examples/registered"
CANDIDATES = {
    "1": "5f210956f9522e2f01dbd4e9e7a5b990c2d6702378a4edfe124cd7966febf6d6",
    "2": "6bd139833daf5b39f87fe47727d8c106455277f627ca489bf5a7252756ca557c",
    "3": "fad25dad3bff36a21eb8893c29c403a3c2222480768f96eb163823e8d40773a3",
    "4": "7473427c0ab7fa2328ca837a8a27cba513db5a48628f58933ff4774caad779f3",
}
NAMES = ("baseline", *CANDIDATES)
CLOCK_NS, LATENCY, REGISTERED = 20, 1, 33
STUDY = ("Second round of proposals, written with knowledge of earlier results, including a registered design that "
         "missed setup at 20 ns. Supplementary evidence. Not part of the four-trial replay.")
RULE = ("Same task, ports, limits and tool image for all. Lay out every design at 20 ns and keep every outcome. "
        "Among designs with one cycle, 33 directly registered outputs, a passing evaluation and a passing layout, "
        "choose the lowest pre-layout ADP below the original. Ties go to the earlier design. "
        "The chosen RTL must then pass all 2^32 input pairs, or the search is void.")


def figures(area, period, adp, width, height, setup, hold, **errors):
    """Pre-layout and routed measurements of one design. An error count that is not given is zero."""
    before = dict(tests_passed=1, latency_cycles=LATENCY, area_um2=area, tmin_ns=period, adp=adp)
    return before, {**before, **dict.fromkeys(build.DIGITAL, 0), **errors, "width_mm": width, "height_mm": height,
                    "footprint_mm2": width * height, "setup_ns": setup, "hold_ns": hold,
                    "clock_ns": CLOCK_NS, "gate_pass": 1}


# Measured on 30 December 2026 with the reference image. The tolerances are those of benchmark.differences.
EXPECTED = {
    "baseline": figures(9062.44, 6.8865, 62.4085, 0.198530, 0.209250, 3.0004, 2.2744),
    "1": figures(6879.10, 6.1702, 42.4454, 0.179645, 0.190365, -1.3488, 1.8009, flow_errors=1),
    "2": figures(6839.06, 5.3537, 36.6143, 0.172595, 0.183315, 0.5199, 2.2126, slew_errors=4),
    "3": figures(7066.78, 5.6907, 40.2149, 0.171185, 0.181905, 2.0352, 2.3042),
    "4": figures(7717.40, 5.7224, 44.1620, 0.178115, 0.188835, 2.9155, 2.2883),
}
# The limits that each rejected layout misses, and no others. The flow itself stops on a setup violation.
REJECTED = {"1": {"flow_errors", "setup_ns"}, "2": {"slew_errors"}}
CHOSEN = "3"

FIELDS = {"schema", "state", "silico", "started", "seconds", "model_calls", "study", "rule", "toolchain", "sources",
          "cases", "chosen", "arithmetic", "checks"}


def reference():
    return json.loads(benchmark.REFERENCE.read_text())


def cases():
    """The task as shipped, with only the design replaced."""
    benchmark.check_reference(reference(), [TASK])
    base = context.inputs(cli.load_task(TASK)["dir"])
    rtl = {"baseline": base[DESIGN]}
    for name, digest in CANDIDATES.items():
        path = plain(SOURCES / f"{name}.v")
        require(benchmark.sha(path) == digest, f"Restore the recorded examples/registered/{name}.v")
        rtl[name] = path.read_text()
    return {name: {**base, DESIGN: text} for name, text in rtl.items()}


def for_layout(files):
    """The inputs that benchmark.layout uses."""
    return {**files, "task.toml": build.config_for(files["task.toml"], TASK, {"clock": CLOCK_NS, "samples": 8})}


def sources():
    """Hashes of the code, task and designs behind a result."""
    extra = [ROOT / "scripts" / n for n in ("registered.py", "controls.py", "verify_search.py", "compare-search.py")]
    extra += [controls.CHECKER, *(SOURCES / f"{name}.v" for name in CANDIDATES)]
    return benchmark.source_hashes([TASK]) | {p.relative_to(ROOT).as_posix(): benchmark.sha(p) for p in extra}


def pinned(chain):
    known = reference()
    return known["image"] in chain["digests"] and known["platform"] == chain["platform"]


def exports(raw):
    """A rejected layout has no ZIP to hold these hashes, so results.json keeps them for every layout."""
    return {n: benchmark.sha(raw / n) for n in build.OUTPUTS[TASK] if (raw / n).is_file()}


# ------------------------------------------------------------------ the rule and the comparison


def choose(found):
    """The frozen rule. None when no candidate improves on the original."""
    limit = found["baseline"]["result"]["score"]
    fit = [
        (row["result"]["score"], name)
        for name, row in found.items()
        if name in CANDIDATES and row["registered"] == REGISTERED
        and row["result"]["passed"] is True and row["layout"]["passed"] is True
        and row["layout"]["metrics"]["latency_cycles"] == LATENCY and row["result"]["score"] < limit
    ]
    return min(fit)[1] if fit else None


def reasons(verdict):
    """The metrics whose limits were missed. Any other kind of error keeps its whole text."""
    return {text.split("=")[0] for text in verdict["failed"]}


def drift(found):
    """Every measurement outside the existing tolerances of the reference."""
    return [
        issue
        for name in NAMES
        for key, expected in zip(("result", "layout"), EXPECTED[name], strict=True)
        for issue in benchmark.differences(expected, found[name][key]["metrics"], f"{name} {key}")
    ]


def checks(data):
    found = data["cases"]
    return dict(
        measurements_match_reference=not drift(found),
        every_output_registered=all(found[n]["registered"] == REGISTERED for n in NAMES),
        same_layouts_rejected_for_same_reasons=all(
            reasons(found[n]["layout"]) == REJECTED.get(n, set()) for n in NAMES),
        rule_chose_the_same_design=data["chosen"] == choose(found) == CHOSEN,
        all_products_correct=data["arithmetic"]["passed"] is True,
    )


# ------------------------------------------------------------------ the offline check


def check_run(folder, files, run, image):
    """Judge one evaluation again from its raw files. Nothing in the folder may be missing, extra or a link."""
    plain(folder / "result.json")
    verdict, metrics, spec = benchmark.rejudge(folder, TASK, files, run, image)
    home, archive = folder / "runs" / TASK, {"verified.zip"} if "archive" in run else set()
    require(listing(folder) == {"task", "runs", "result.json"} | archive and listing(folder / "runs") == {TASK}
            and listing(home) == {run["run_id"]} and set(run["evidence"]) == set(benchmark.raw_files(TASK, spec)),
            f"{folder.name}: missing or unreported files")
    return verdict, metrics, home / run["run_id"]


def check_case(out, name, files, row, image):
    """Both runs of one design. Return the settings of its layout."""
    require(set(row) == {"source", "result", "registered", "layout", "exports"}
            and row["source"] == benchmark.sha(plain(out / name / "task" / DESIGN)), f"{name}: incomplete case")
    verdict, before, raw = check_run(out / name, files, row["result"], image)
    require(verdict["passed"] and "archive" not in row["result"], f"{name}: did not pass its evaluation")
    count = controls.direct_outputs((raw / "netlist.v").read_text())
    require(same(row["registered"], count) and count == REGISTERED, f"{name}: expected 33 directly registered outputs")

    folder, laid = out / f"layout-{name}", row["layout"]
    verdict, after, raw = check_run(folder, for_layout(files), laid, image)
    require(set(row["exports"]) == set(build.OUTPUTS[TASK]), f"{folder.name}: incomplete list of layout files")
    for path, digest in row["exports"].items():
        require(benchmark.sha(plain(raw / path)) == digest, f"{folder.name}: {path} changed")
    expected = REJECTED.get(name, set())
    require(reasons(verdict) == expected and verdict["passed"] is not bool(expected),
            f"{folder.name}: expected {sorted(expected) or 'a pass'}, got {verdict['failed'] or 'a pass'}")
    require(all(same(after[k], v) for k, v in before.items())
            and laid["evidence"]["netlist.v"] == row["result"]["evidence"]["netlist.v"],
            f"{folder.name}: another design was laid out")
    if expected:
        # listing() has already refused a verified.zip that the result does not mention.
        require("archive" not in laid, f"{folder.name}: a rejected layout has a verified archive")
    else:
        zipped = plain(folder / "verified.zip")
        require(same(benchmark.verify_archive(zipped, laid), laid["archive"]), f"{folder.name}: verified.zip changed")
    return json.loads((raw / "layout.json").read_text())


def check(folder, data, image):
    require(not folder.is_symlink(), "The evidence folder is a link")
    folder = folder.resolve()
    require(same(json.loads(plain(folder / "results.json").read_text()), data), "results.json differs from the report")
    require(set(data) == FIELDS and data["state"] == "COMPLETE" and same([data["schema"], data["model_calls"]], [1, 0])
            and data["silico"] == cli.VERSION and [data["study"], data["rule"]] == [STUDY, RULE]
            and list(data["cases"]) == list(NAMES), "Incomplete study, or another study")
    require(data["toolchain"]["id"] == image and pinned(data["toolchain"]), "Another tool image or platform")
    require(same(data["sources"], sources()), "Sources have changed")
    require(listing(folder) == {"results.json", "REPORT.md", "arithmetic", *NAMES, *(f"layout-{n}" for n in NAMES)},
            "Missing or unreported files")

    settings = [check_case(folder, name, files, data["cases"][name], image) for name, files in cases().items()]
    require(all(same(s, settings[0]) for s in settings), "Layout settings differ")
    issues = drift(data["cases"])
    require(not issues, "; ".join(issues))
    require(data["chosen"] == choose(data["cases"]) == CHOSEN, "The rule chose another design")

    sweep = folder / "arithmetic"
    require(listing(sweep) == {"result.json", "log.txt", "check.cpp", f"{TASK}.v"}, "Incomplete arithmetic sweep")
    for name in listing(sweep):
        plain(sweep / name)
    benchmark.check_arithmetic(sweep, data["arithmetic"], image, CANDIDATES[CHOSEN], LATENCY)
    found = checks(data)
    require(same(data["checks"], found) and all(found.values()), "Checks differ or failed")
    require(plain(folder / "REPORT.md").read_text() == report(data), "REPORT.md does not match the results")


def verify_registered(folder: Path, data: dict, image: str) -> None:
    """Raise ValueError unless folder holds the complete study with its two known rejections."""
    try:
        check(folder, data, image)
    except (OSError, RuntimeError, KeyError, TypeError, AttributeError, IndexError, zipfile.BadZipFile) as exc:
        # Python 3.11 and 3.12 raise RuntimeError for a link that points to itself.
        raise ValueError(f"registered: {type(exc).__name__}: {exc}") from exc


# ------------------------------------------------------------------ the run and its report


def report(data):
    lines = ["# Registered multiplier study · second round", "",
             f"**{data['state']}**" + (f" · {data['error']}" if data.get("error") else ""), "", data["study"], "",
             f"**Rule fixed before the first measurement.** {data['rule']}", "",
             "| Design | Direct Q outputs / 33 | Cell area (µm²) | Minimum period (ns) | ADP | Setup (ns) | Hold (ns) | Layout at 20 ns |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |"]
    found = data["cases"]
    for name, row in found.items():
        m, laid = row["result"]["metrics"], row.get("layout")
        after = laid["metrics"] if laid else {}
        slack = [f"{after[k]:+.3f}" if k in after else "—" for k in ("setup_ns", "hold_ns")]
        outcome = "not run" if not laid else "passed" if laid["passed"] else "**rejected** · " + "; ".join(laid["failed"])
        cells = [name, row["registered"], *(m.get(k, "—") for k in ("area_um2", "tmin_ns", "adp")), *slack, outcome]
        lines.append("| " + " | ".join(str(c).replace("|", "/") for c in cells) + " |")
    if data.get("chosen"):
        best, start = (found[n]["result"]["score"] for n in (data["chosen"], "baseline"))
        lines += ["", f"**Design {data['chosen']} chosen.** ADP {best} against {start} for the original, {1 - best / start:.1%} lower."]
        lines += [f"Design {n} has a lower ADP, {row['result']['score']}, but its layout was rejected."
                  for n, row in found.items() if row["result"]["passed"] and row["result"]["score"] < best]
    if "arithmetic" in data:
        lines += ["", f"Input pairs checked on the chosen RTL · {data['arithmetic']['pairs'] or 'failed'}"]
    if "checks" in data:
        lines += ["", "## Checks", "", *(f"- {k.replace('_', ' ')} · {'yes' if v else 'NO'}" for k, v in data["checks"].items())]
    lines += ["", "## Limits", "",
              "- ADP is cell area × minimum period / 1000, before layout. Lower is better. The layout only accepts or rejects a design at 20 ns.",
              "- Direct outputs are counted in the evaluator's netlist. The layout flow synthesizes the RTL again and can buffer the output pins.",
              "- The sweep over all input pairs is a two-state RTL simulation of the chosen design. The other designs have only the fixed testbench.",
              "- The expected results come from the first run of this study. A match shows that it repeats, not that the choice is general.",
              "- That first run used a saved score for the original. Here the original has its own evaluation and layout.",
              "- Simulation and layout checks only. No silicon.",
              "", f"Silicø {data['silico']} · {data['toolchain']['tag']} · {data['toolchain']['id']} · {data['seconds']} s"]
    return "\n".join(lines) + "\n"


def run(out):
    began = time.monotonic()
    designs = cases()
    chain = benchmark.toolchain()
    require(pinned(chain), f"This study needs {reference()['image']} on {reference()['platform']}")
    data = dict(schema=1, state="RUNNING", silico=cli.VERSION, started=datetime.now(UTC).isoformat(), model_calls=0,
                study=STUDY, rule=RULE, toolchain=chain, sources=sources(), cases={})

    def save():
        data["seconds"] = round(time.monotonic() - began, 1)
        benchmark.write(out / "results.json", data)
        context.save(out / "REPORT.md", report(data))

    try:
        # A failed evaluation or layout is an outcome of the study. Keep it and go on with the next design.
        for name, files in designs.items():
            result, raw = benchmark.measure(TASK, files, out / name, chain)
            netlist = raw / "netlist.v"
            count = controls.direct_outputs(netlist.read_text()) if netlist.is_file() else 0
            data["cases"][name] = dict(source=benchmark.sha(out / name / "task" / DESIGN), result=result,
                                       registered=count)
            print(f"{name}  ADP {result['score']}  {count}/{REGISTERED} direct outputs", flush=True)
            save()
        for name, files in designs.items():
            row, folder = data["cases"][name], out / f"layout-{name}"
            laid = row["layout"] = benchmark.layout(TASK, files, folder, chain)
            row["exports"] = exports(folder / "runs" / TASK / laid["run_id"])
            print(f"{name}  layout {'passed' if laid['passed'] else 'rejected ' + '; '.join(laid['failed'])}", flush=True)
            save()
        chosen = data["chosen"] = choose(data["cases"])
        require(chosen, "No design met the rule")
        print(f"Design {chosen} chosen. Testing all input pairs", flush=True)
        data["arithmetic"] = benchmark.arithmetic(out, chain["id"], designs[chosen][DESIGN], LATENCY, controls.CHECKER)
        data["checks"] = checks(data)
        data["state"] = "COMPLETE"
        save()
        verify_registered(out, data, chain["id"])
    except (Exception, KeyboardInterrupt) as exc:
        data.update(state="FAILED", error=str(exc) or type(exc).__name__)
        save()
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description="Repeat the second-round multiplier study with the reference image.")
    parser.add_argument("--out", type=Path, required=True, help="a new folder under runs/ or outside this project")
    args = parser.parse_args(argv)
    out = args.out.resolve()
    if out.is_relative_to(ROOT) and not out.is_relative_to(ROOT / "runs"):
        parser.error("Choose a new directory under runs/ or outside this project")
    try:
        out.mkdir(mode=0o700, parents=True)
        run(out)
        print("Repeated the registered study.", out / "REPORT.md")
    except (OSError, RuntimeError, KeyError, TypeError, ValueError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
        print(f"Registered study failed. {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
