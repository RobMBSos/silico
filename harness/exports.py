"""Read back layout exports offline. Never unpack an archive or run its contents."""

import hashlib
import json
import re
import stat
import struct
import sys
import tomllib
import zipfile
import zlib
from pathlib import Path

from harness import build, cli, context, export_checks, provenance, verilog
from harness.export_checks import TEXT_LIMIT, document, require

FILE_LIMIT = 100_000_000
# Comments and spacing, or text whose slashes and spaces must be kept.
VERILOG = re.compile(rb'(?:\s|//[^\n]*|/\*.*?\*/)+|("(?:\\.|[^"\\\n])*"|\\\S+|/\*.*)', re.DOTALL)


def version(info):
    value = info.get("silico")
    require(isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9._+-]{1,48}", value),
            "Missing Silicø version. Create a fresh layout export.")
    return value


def tools(info):
    data = provenance.describe(info.get("image_tag"), info.get("platform"), info.get("image_digests"))
    data["silico"] = version(info)
    return data


def gds_digest(data):
    """Fingerprint every byte except the two 12-byte dates in BGNLIB and BGNSTR.

    Check framing so that only genuine record payloads can be skipped. This is
    byte comparison, not a geometry reader, netlist comparison or DRC.
    """
    digest = hashlib.sha256()
    view = memoryview(data)
    start = offset = structures = 0
    inside = geometry = units = False
    require(data.startswith(b"\x00\x06\x00\x02"), "Missing GDS header")
    while offset + 4 <= len(data):
        size, kind = struct.unpack_from(">HH", view, offset)
        require(size >= 4 and size % 2 == 0 and offset + size <= len(data), "Invalid GDS record")
        if offset == 6:
            require(kind == 0x0102, "Missing GDS library")
        if kind in (0x0102, 0x0502):
            require(size == 28 and ((kind == 0x0102 and offset == 6)
                    or (kind == 0x0502 and units and not inside)), "Invalid GDS date record")
            digest.update(view[start:offset + 4])
            digest.update(bytes(24))
            start = offset + size
            inside = kind == 0x0502
        elif kind == 0x0305:
            require(size == 20 and not units, "Invalid GDS units")
            units = True
        elif kind == 0x1003:
            require(inside and size >= 12 and size % 8 == 4, "Invalid GDS coordinates")
            geometry = True
        elif kind == 0x0700:
            require(inside and size == 4, "Unexpected GDS structure end")
            structures += 1
            inside = False
        elif kind == 0x0400:
            require(size == 4 and structures and geometry and not inside and not any(view[offset + 4:]),
                    "Empty or trailing GDS data")
            digest.update(view[start:])
            return digest.hexdigest()
        offset += size
    raise ValueError("Incomplete GDS file")


def netlist_digest(data):
    """Fingerprint a routed netlist without its comments and spacing, where a tool may write a date.

    This compares text. A renamed net or reordered cell counts as a change.
    """
    # A line break can end a compiler directive, so those files must match exactly.
    if b"`" not in data:
        data = VERILOG.sub(lambda m: m[1] or b" ", data).strip()
    require(data, "Empty routed netlist")
    return hashlib.sha256(data).hexdigest()


def netlist_path(name, gds):
    """The OTA layout is compared with its schematic instead and has no routed Verilog."""
    folder, found, _ = gds.rpartition(f"gds/{name}.gds")
    return folder + f"nl/{name}.nl.v" if found else None


def layout_digests(gds, netlist):
    row = dict(gds_sha256=hashlib.sha256(gds).hexdigest(), gds_without_dates_sha256=gds_digest(gds),
               netlist_sha256=None, netlist_without_comments_sha256=None)
    if netlist is not None:
        row.update(netlist_sha256=hashlib.sha256(netlist).hexdigest(),
                   netlist_without_comments_sha256=netlist_digest(netlist))
    return row


def contents(archive):
    """Bound memory and require an unambiguous set of ordinary file names."""
    members = archive.infolist()
    require(len(members) <= 256 and sum(m.file_size for m in members) <= 256_000_000, "Oversized export")
    seen, files = set(), {}
    for member in members:
        name = member.filename
        require(name == member.orig_filename and re.fullmatch(r"[a-zA-Z0-9._$/+ -]+", name)
                and all(part not in ("", ".", "..") and not part.endswith((" ", ".")) for part in name.split("/"))
                and name.casefold() not in seen, "Ambiguous or unsafe export path")
        seen.add(name.casefold())
        require(0 < member.file_size <= FILE_LIMIT and not member.flag_bits & 1
                and member.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                and stat.S_IFMT(member.external_attr >> 16) in (0, stat.S_IFREG), "Unsupported export member")
        data = archive.read(member)
        require(len(data) == member.file_size, "Truncated export member")
        files[name] = data
    return files


def example(files, hashes):
    from harness.studio import goals

    info = document(files["manifest.json"])
    task = info["task"]
    require(task in (*build.GATES, "ota"), "Expected a digital or OTA layout")
    require(info["hashes"] == hashes, "Export contents differ from the manifest")
    sources = {k[5:]: v.decode("utf-8") for k, v in files.items() if k.startswith("task/")}
    require(context.digest(sources) == info["snapshot"], "Source snapshot changed")
    required = {"README.txt", "manifest.json", *("task/" + name for name in sources)}
    required.update("results/" + name for name in build.OUTPUTS[task] if name != "violations.tsv")
    require(set(files) == required and "results/metrics.json" in files,
            "Expected a current layout export including results/metrics.json")
    current = cli.load_task(task)
    saved = tomllib.loads(sources["task.toml"])
    design = f"design/{task}." + ("spice" if task == "ota" else "v")
    evaluator = {k: v for k, v in sources.items() if k.startswith("eval/")}
    native = {k: v for k, v in context.inputs(current["dir"]).items() if k.startswith("eval/")}
    goal = saved["objective"]
    require(goal == current["objective"] or goals(current).get(goal["metric"]) == goal["direction"],
            "Unsupported layout objective")
    require(design in sources and "spec.md" in sources and evaluator and evaluator == native
            and saved["eval"] == current["eval"] and saved["pdk"] == current["pdk"],
            f"Missing design or different evaluator. Try Silicø {version(info)}.")
    metrics = document(files["results/metrics.json"])
    require(context.digest(metrics) == context.digest(info["metrics"]), "Measurements differ from the manifest")
    options = saved["implementation"]
    require(options.get("layout") is True, "Missing layout settings")
    # Enforce both the recorded project limits and the installed minimum checks.
    fixed = tomllib.loads(build.config_for((current["dir"] / "task.toml").read_text(), task, options))
    judged = cli.judge(saved, metrics)
    require(info["passed"] is True and info["state"] == "Passed"
            and judged["passed"] and cli.judge(fixed, metrics)["passed"]
            and all(context.digest(info[key]) == context.digest(value) for key, value in judged.items()),
            "Recorded checks, score or rank did not pass")
    details = dict(objective=goal, score=judged["score"], limits=saved["constraints"])
    if task in build.GATES:
        require(options["clock"] == metrics["clock_ns"] == info["clock"], "Clock differs from the measured layout")
        export_checks.digital(task, metrics, document(files["results/" + build.FINAL + "metrics.json"], routed=True),
                              files["results/gate.log"].decode())
        if task == "popcount32":
            details["count_proof"] = export_checks.count_proof(files)
        gds = build.FINAL + f"gds/{task}.gds"
    else:
        details["mismatch"] = export_checks.amplifier(metrics, saved, files)
        if "samples" in info:
            require(type(info["samples"]) is int and info["samples"] == details["mismatch"]["count"],
                    "Mismatch sample count differs from the layout test")
        if "min_pass" in info:
            require(export_checks.number(info["min_pass"]) and info["min_pass"] == details["mismatch"]["minimum_pct"],
                    "Mismatch threshold differs from the layout test")
        gds = "ota.gds"
    return task, info["snapshot"], info, metrics, "results/" + gds, details


def rtl(files, hashes):
    lines = files["SHA256SUMS"].decode("utf-8").splitlines()
    sums = {name: digest for digest, name in (line.split("  ", 1) for line in lines)}
    require(len(sums) == len(lines) and sums == hashes, "Export contents differ from SHA256SUMS")
    required = {"job.json", "design.v", "tb.v", "run.py", "provenance.json", "job-layout.json",
                "README.txt", "result.json", "SHA256SUMS"}
    require(required == {k for k in files if not k.startswith("layout/")},
            "Expected a completed Verilog layout with provenance. Build and save it again.")
    info = document(files["provenance.json"])
    require(hashes["run.py"] == info.get("recipe_sha256"), "Verilog recipe differs from the export record.")
    installed = verilog.fingerprint(verilog.RECIPE / "run.py")
    require(hashes["run.py"] == installed,
            f"Different Verilog recipe. This export needs Silicø {version(info)} with recipe SHA-256 "
            f"{hashes['run.py']}. Installed recipe SHA-256 {installed}. "
            "Use the original trusted build or run the design again.")
    job = document(files["job.json"])
    settings = document(files["job-layout.json"])
    corners = settings.get("optimize_corners", False)
    require(verilog.NAME.fullmatch(job["top"]) and verilog.NAME.fullmatch(job["bench"])
            and set(job) - {"expected_checks"} == {"top", "clock", "bench", "mhz", "period_ns", "kit"}
            and ("expected_checks" not in job or verilog.layout_flow.valid_plan(job["expected_checks"]))
            and job["kit"] in verilog.KITS and (job["clock"] == "" or verilog.NAME.fullmatch(job["clock"]))
            and verilog.number(job["mhz"]) and 0.001 <= job["mhz"] <= 2000
            and verilog.number(job["period_ns"]) and job["period_ns"] == verilog.clock_period(job["mhz"])
            and context.digest(verilog.layout_job(job, corners)) == context.digest(settings),
            "Invalid Verilog job or clock")
    found = document(files["result.json"])
    mark = context.digest([files["design.v"].decode(), files["tb.v"].decode(), job])
    before = verilog.before_layout(found, {**info, "job": job, "mark": mark})
    require(before in ("pass", "slow")
            and found.get("layout") and not verilog.still_open(found, job, corners, mark=mark), "Open Verilog checks")
    outputs = {k[7:]: value for k, value in hashes.items() if k.startswith("layout/")}
    gds = f"gds/{job['top']}.gds"
    require(found["layout"]["output_sha256"] == outputs and found["layout"]["gds_sha256"] == outputs[gds]
            and "metrics.json" in outputs and f"nl/{job['top']}.nl.v" in outputs, "Changed Verilog layout files")
    source = context.digest({k: hashes[k] for k in ("job.json", "job-layout.json", "run.py", "design.v", "tb.v")})
    export_checks.rtl_artifacts({k[7:]: data for k, data in files.items() if k.startswith("layout/")}, job, found)
    count = verilog.layout_flow.test_count(found)
    readme = files["README.txt"].decode()
    require(readme.startswith(f"{job['top']}: files and results from Silicø\n")
            and f"{verilog.constraint_line(job)} on {job['kit']}." in readme.splitlines()
            and f"The testbench reported {count} checks in each RTL, mapped and startup simulation." in readme
            and f"The routed gates reported the same {count} checks." in readme
            and verilog.load_line(found["layout"]) in readme,
            "The README differs from the verified job, output load or check count")
    return job["top"], source, info, found, "layout/" + gds, dict(
        **{"clock_ns" if job["clock"] else "virtual_clock_ns": job["period_ns"]},
        kit=job["kit"], before_layout=before, optimize_corners=corners,
        testbench_checks=count, output_load_ff=found["layout"]["output_load_ff"],
        output_bits=found["gates"]["output_test"]["bits"],
        width_check=found["gates"]["width_check"],
        reset_levels=found["gates"]["output_test"]["resets"],
        inverted_bits_detected=len(found["gates"]["output_test"]["trials"]),
        delayed_bits_detected=sum(t.get("delayed") == "rejected" for t in found["gates"]["output_test"]["trials"]),
        mixed_seeds=list(verilog.layout_flow.MIXED_SEEDS))


def figures(data, is_rtl):
    """Concise measurements only. Testbench output may contain private text."""
    row = data["layout"] if is_rtl else data
    keys = ("adp", "area_um2", "tmin_ns", "delay_ns", "latency_cycles", "clock_ns", "setup_ns", "hold_ns",
            "power_w", "width_um", "height_um", "width_mm", "height_mm", "footprint_mm2", "gain_db", "pm_deg", "ugb_mhz", "fom",
            "power_uw", "sample_pass_pct", *build.DIGITAL)
    return {k: row[k] for k in keys if export_checks.number(row.get(k))}


def measurements(data, is_rtl):
    if not is_rtl:
        return context.digest(data)
    # SDF, SPEF and GDS include dates. File hashes are checked within each
    # export, never used as measurements when comparing independent reruns.
    def drop_dates(record):
        return {k: v for k, v in record.items() if k not in ("gds_sha256", "output_sha256")}

    # The layout digest binds the dated files too. Each report must pass
    # its own digest check before this comparison of measurements.
    return context.digest({k: drop_dates(v) if k in ("layout", "first_layout", "second_layout") and v else v
                           for k, v in data.items() if k != "layout_sha256"})


def local_file(root, name, limit):
    path = root / name
    require(path.resolve() == path and path.is_file() and 0 < path.stat().st_size <= limit,
            "Missing, linked or oversized rerun file")
    return path.read_bytes()


def verify(path, *, expected=None, rerun=None):
    """Verify one ZIP and optionally compare its measurements with a local rerun."""
    try:
        path = Path(path)
        require(path.is_file() and 0 < path.stat().st_size <= FILE_LIMIT, "Missing or oversized layout ZIP")
        with path.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
            if expected is not None:
                require(checksum == expected.lower(), "ZIP SHA-256 does not match the expected value")
            stream.seek(0)
            with zipfile.ZipFile(stream) as archive:
                files = contents(archive)
        is_rtl = "SHA256SUMS" in files
        index = "SHA256SUMS" if is_rtl else "manifest.json"
        hashes = {k: hashlib.sha256(v).hexdigest() for k, v in files.items() if k != index}
        name, source, info, data, gds, details = (rtl if is_rtl else example)(files, hashes)
        image = info["image_id"]
        require(re.fullmatch(r"sha256:[0-9a-f]{64}", image), "Missing recorded image ID")
        netlist = netlist_path(name, gds)
        report = dict(sha256=checksum, expected_sha256_checked=expected is not None, checked_files=len(hashes),
                      kind="verilog" if is_rtl else "task", name=name, source_sha256=source, image_id=image,
                      measurements_sha256=measurements(data, is_rtl), tools=tools(info),
                      checks=details, figures=figures(data, is_rtl),
                      **layout_digests(files[gds], files[netlist] if netlist else None))
        if rerun is not None:
            root = Path(rerun).resolve()
            results = document(local_file(root, "result.json" if is_rtl else "metrics.json", TEXT_LIMIT))
            final = build.FINAL if is_rtl else ""
            new = {k: local_file(root, final + k.split("/", 1)[1], FILE_LIMIT) for k in (gds, netlist) if k}
            other = dict(measurements_sha256=measurements(results, is_rtl), figures=figures(results, is_rtl),
                         **layout_digests(new[gds], new.get(netlist)))
            if is_rtl:
                require(results["layout"]["gds_sha256"] == other["gds_sha256"], "Rerun GDS changed after measurement")
                job = document(files["job.json"])
                require(verilog.recorded_layout(results, name, bool(job["clock"])), "Rerun layout record is incomplete or changed")
                verilog.check_output(root, job, results, rerun=True)
                saved = results["layout"]["output_sha256"]
                require(other["netlist_sha256"] == saved[f"nl/{name}.nl.v"], "Rerun files changed after measurement")
            elif name in build.GATES:
                routed = document(local_file(root, build.FINAL + "metrics.json", TEXT_LIMIT), routed=True)
                export_checks.digital(name, results, routed, local_file(root, "gate.log", TEXT_LIMIT).decode())
                if name == "popcount32":
                    proof = {"results/" + key: local_file(root, key, FILE_LIMIT) for key in
                             ("word.aig", "reduced.aig", "proof.log", "obligation.v", "netlist.v")}
                    proof["task/eval/obligation.v"] = files["task/eval/obligation.v"]
                    export_checks.count_proof(proof)
            else:
                raw = {"results/" + key: local_file(root, key, FILE_LIMIT) for key in ("extracted.spice", "lvs.log")}
                export_checks.amplifier(results, tomllib.loads(files["task/task.toml"].decode()), raw)
            compare(report, other, outputs_only=True)
        return report
    except (AttributeError, IndexError, KeyError, TypeError, ArithmeticError, EOFError, RecursionError,
            zipfile.BadZipFile, zlib.error, struct.error, NotImplementedError) as err:
        raise ValueError("Incomplete or invalid layout export. Use a fresh ZIP and its matching Silicø version.") from err


def compare(report, other, *, outputs_only=False):
    if not outputs_only:
        require(report["image_id"] == other["image_id"], "Different recorded image IDs")
        for key in ("kind", "name", "source_sha256"):
            require(report[key] == other[key], "Different design, settings or evaluator")
    same = report["gds_without_dates_sha256"] == other["gds_without_dates_sha256"]
    netlist = report.get("netlist_without_comments_sha256")
    same_netlist = netlist == other.get("netlist_without_comments_sha256")
    layout = ["GDS matches apart from dates" if same else "GDS differs beyond dates"]
    if netlist or not same_netlist:
        layout.append("Routed netlist matches" if same_netlist else "Routed netlist differs")
    if report["measurements_sha256"] != other["measurements_sha256"]:
        a, b = report.get("figures", {}), other.get("figures", {})
        changes = [f"{k} {a.get(k)} → {b.get(k)}" for k in sorted(a.keys() | b.keys()) if a.get(k) != b.get(k)]
        raise ValueError("\n".join(["Reported measurements changed", *changes[:6], *layout]))
    require(same and same_netlist, "\n".join(layout))
    report["comparison"] = dict(measurements_match=True, gds_match_except_dates=True,
                                gds_identical=report["gds_sha256"] == other["gds_sha256"],
                                netlists_match=True if netlist else None,
                                checked_inputs=not outputs_only, other=other)


def command(args):
    try:
        report = verify(args.archive, expected=args.sha256, rerun=args.rerun)
        if args.compare:
            compare(report, verify(args.compare))
    except (OSError, ValueError) as error:
        if not args.json:
            raise
        print(json.dumps({"verified": False, "error": str(error)}))
        sys.exit(1)
    if args.json:
        print(json.dumps(dict(verified=True, **report), indent=2))
        return
    print("Recorded checks and file hashes passed for", report["name"])
    meta, checks, values = report["tools"], report["checks"], report["figures"]
    print("Silicø", meta["silico"], meta["platform"] or "", report["image_id"])
    for digest in meta["image_digests"]:
        print(digest)
    if "objective" in checks:
        print(checks["objective"]["metric"], checks["score"])
    if "virtual_clock_ns" in checks:
        print(f"No clock input. Pre-layout timing uses a virtual clock with a {checks['virtual_clock_ns']:g} ns period.")
    elif checks.get("before_layout") == "slow":
        print("The initial timing estimate missed the target. The routed layout met it.")
    if checks.get("optimize_corners"):
        print("Placement and routing used typical, slow and fast corners. Resizing used slow and fast corners.")
    if "count_proof" in checks:
        print("Saved all-word check passed for the synthesized counter. The routed gates passed simulation.")
    if spread := checks.get("mismatch"):
        print(f"Mismatch samples passed {spread['passed']}/{spread['count']}, minimum {spread['minimum_pct']:g}%")
        if spread["advisory"]:
            print("Advisory screen. Zero passing samples would meet this minimum.")
    elif "virtual_clock_ns" not in checks and "setup_ns" in values and "hold_ns" in values:
        clock = values.get("clock_ns", checks.get("clock_ns"))
        print(f"Clock {clock:g} ns, setup {values['setup_ns']:.6g} ns, hold {values['hold_ns']:.6g} ns")
    print("ZIP SHA-256", report["sha256"])
    print("GDS SHA-256", report["gds_sha256"])
    print("GDS SHA-256 excluding dates", report["gds_without_dates_sha256"])
    if match := report.get("comparison"):
        print("Reported measurements match exactly.")
        print("GDS files are identical." if match["gds_identical"] else "Only GDS dates differ.")
        print("Routed netlist matches" if match["netlists_match"] else "No routed Verilog netlist to compare.")
        if not match["checked_inputs"]:
            print("The output folder cannot establish the inputs, image or independence of the rerun.")
    if not report["expected_sha256_checked"]:
        print("No trusted ZIP digest supplied. Use --sha256 to check the original archive.")
    print("Offline comparison only. No simulation, fabrication approval or proof of authorship.")
