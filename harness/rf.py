"""Cross-check ngspice traces against the scored corners before exporting RF data."""

import csv
import math
import re
import subprocess
import uuid

# A display sweep, separate from the scored test. The band edges and the carriers are samples of it.
SWEEP, SWEEPS = (0.5e9, 12e9, 461), {"lna24": (1e9, 41e9, 641)}
# First frequency, step and count of the stability sweep of a test.
STABILITY, STABILITIES = (1e8, 1e7, 1991), {"lna24": (1e8, 1e8, 1000)}
# Testbench, switch states and whether the bench reports noise.
_DECKS = {
    "lna": ("tb.spice", {"": {}}, True),
    "pa": ("tb_small.spice", {"": {}}, False),
    "spdt": (
        "tb.spice",
        {"tx": {"VTX": "1.2", "VRX": "0"}, "rx": {"VTX": "0", "VRX": "1.2"}},
        False,
    ),
}
# Switch curves worth reading in each state: through path, leak, and the two matched ports.
SWITCH = {"tx": ("21", "31", "11", "22"), "rx": ("32", "12", "22", "33")}
# Task -> circuit family and carrier in GHz. Only the original band has a switch.
TASKS = {
    "lna": ("lna", 5.8), "pa": ("pa", 5.8), "spdt": ("spdt", 5.8),
    "lna10": ("lna", 10.0), "pa10": ("pa", 10.0),
    "lna24": ("lna", 24.0),
}
# Circuits made with bipolar transistors, and their supply in volts. The others are CMOS.
BIPOLAR = {"lna24": 2.0}
# A band that is not 75 MHz to each side of its carrier.
BANDS = {"lna24": (24.0, 24.25)}
BENCHES = {name: _DECKS[kind] for name, (kind, _) in TASKS.items()}
CONNECTED = ("pa", "spdt", "lna")


def family(name):
    return TASKS[name][0] if name in TASKS else name


def centre(name):
    return TASKS[name][1]


def sweep(name):
    return SWEEPS.get(name, SWEEP)


def stability(name):
    return STABILITIES.get(name, STABILITY)


def supply(name):
    return BIPOLAR.get(name, 1.2)


def nominal(deck, name):
    """A testbench with typical parts at 27 °C."""
    process = "hbt_typ" if name in BIPOLAR else "mos_tt"
    return deck.replace("@MOS@", process).replace("@HBT@", process).replace("@TEMP@", "27")


def edges(name):
    if name in BANDS:
        return BANDS[name]
    mhz = round(centre(name) * 1000)
    return (mhz - 75) / 1000, (mhz + 75) / 1000


def select(kind, ghz):
    for name, (key, _) in TASKS.items():
        low, high = edges(name)
        if kind == key and low <= ghz <= high:
            return name
    return ""


def near(kind, ghz):
    """The block whose test is the closest one, when it is near enough to say something: within a fifth of its band."""
    found = min((k for k, (key, _) in TASKS.items() if key == kind), key=lambda k: abs(centre(k) - ghz), default="")
    return found if found and abs(centre(found) - ghz) <= 0.2 * centre(found) else ""


def facts(name):
    """What the page says about the fixed test of a circuit."""
    start, stop, _ = sweep(name)
    first, step, count = stability(name)
    return {
        "family": family(name), "ghz": centre(name), "band": edges(name), "volts": supply(name),
        "bipolar": name in BIPOLAR, "points": len(grid(name)), "sweep": [start / 1e9, stop / 1e9],
        "stability": [count, first / 1e9, round((first + step * (count - 1)) / 1e9, 6)],
    }  # fmt: skip


CONTROL = re.compile(r"(?ms)^\.control\b.*?^\.endc\b[^\n]*\n")
OSDI = "/foss/pdks/ihp-sg13g2/libs.tech/ngspice/osdi"


def corners(name):
    if name in BIPOLAR:
        return ["hbt_typ_27", "hbt_wcs_85", "hbt_bcs_-40", "hbt_typ_-40", "hbt_typ_85"]
    hot = 125 if name == "spdt" else 85
    modes = ("_tx", "_rx") if name == "spdt" else ("",)
    return [
        f"mos_{process}_{temp}{mode}"
        for process, temp in (
            ("tt", 27),
            ("ss", 27),
            ("ff", 27),
            ("tt", -40),
            ("tt", hot),
        )
        for mode in modes
    ]


def outputs(name):
    suffix = "s3p" if name == "spdt" else "s2p"
    files = ["corners.csv", "sweep.csv", *[f"{key}.{suffix}" for key in corners(name)]]
    if name != "spdt":
        files.append("stability.csv")
    if family(name) == "pa":
        files.append("waveforms.csv")
    return files


def samples(path, count, columns, start, step):
    if (
        path.resolve() != path
        or not path.is_file()
        or path.stat().st_nlink != 1
        or path.stat().st_size > 1_000_000
    ):
        raise ValueError("Invalid RF trace")
    rows = [list(map(float, line.split())) for line in path.read_text().splitlines()]
    if len(rows) != count or any(
        len(row) != columns
        or not all(math.isfinite(x) for x in row)
        or not math.isclose(row[0], start + i * step, rel_tol=1e-8)
        for i, row in enumerate(rows)
    ):
        raise ValueError(f"Invalid grid or values in {path.name}")
    return rows


def check(values, key, value):
    if not math.isclose(values[key], value, rel_tol=1e-7, abs_tol=1e-7):
        raise ValueError(f"Trace disagrees with {key}")


def grid(name):
    """The frequencies of the scored band in MHz: one sample every 2.5 MHz."""
    low, high = (round(v * 1000, 6) for v in edges(name))
    return [low + 2.5 * i for i in range(round((high - low) / 2.5) + 1)]


def band(out, name, key, values):
    switch = name == "spdt"
    order = (
        ["11", "12", "13", "21", "22", "23", "31", "32", "33"]
        if switch
        else ["11", "21", "12", "22"]
    )
    raw = samples(
        out / (key + ".band"), len(grid(name)), 1 + 2 * len(order) + (family(name) == "lna"), edges(name)[0] * 1e9, 2.5e6
    )
    curves = {}
    ports = "1 TX, 2 ANT, 3 RX" if switch else "1 RF input, 2 RF output"
    with (out / (key + (".s3p" if switch else ".s2p"))).open("x") as f:
        f.write(f"! {name} {key} | {ports}\n# Hz S RI R 50\n")
        for freq, *data in raw:
            if family(name) == "lna":
                curves.setdefault("nf_db", []).append(data.pop())
            # Touchstone 1.x uses column order for two ports and row order for three.
            for i, (real, imag) in enumerate(zip(data[::2], data[1::2])):
                curves.setdefault("s" + order[i] + "_db", []).append(
                    20 * math.log10(math.hypot(real, imag))
                )
            if switch:
                for i in range(0, 18, 6):
                    f.write(
                        ("  " if i else f"{freq:.0f} ")
                        + " ".join(map(str, data[i : i + 6]))
                        + "\n"
                    )
            else:
                f.write(f"{freq:.0f} " + " ".join(map(str, data)) + "\n")
    if switch:
        thru, leak, a, b = (
            ("21", "31", "11", "22")
            if key.endswith("_tx")
            else ("32", "12", "22", "33")
        )
        for param, index in (("il_db", thru), ("iso_db", leak)):
            curves[param] = [-x for x in curves["s" + index + "_db"]]
        curves["rl_db"] = [
            -max(x, y) for x, y in zip(curves["s" + a + "_db"], curves["s" + b + "_db"])
        ]
        extrema = {"il_db": max, "iso_db": min, "rl_db": min}
    else:
        extrema = {"s21_db": min, "s11_db": max}
        if family(name) == "lna":
            extrema.update(s22_db=max, nf_db=max)
    for k, fn in extrema.items():
        check(values, k, fn(curves[k]))
    return curves


def waveform(out, key, values, name="pa"):
    hz = centre(name) * 1e9
    raw = samples(out / (key + ".time"), 2001, 3, float(f"{220 / hz:.8g}"), float(f"{0.01 / hz:.8g}"))
    data = raw[:-1]

    def power(harmonic):
        phase = math.tau * hz * harmonic
        tone = sum(
            v * complex(math.cos(phase * t), math.sin(phase * t)) for t, v, _ in data
        )
        return (2 * abs(tone) / len(data)) ** 2 / 100

    pout = power(1)
    pdc = -1.2 * sum(row[2] for row in data) / len(data)
    check(values, "pdc_mw", pdc * 1000)
    if name != "pa":
        first = -1.2 * sum(row[2] for row in data[:1000]) / 1000
        check(values, "settle_pct", 200 * abs(first - pdc) / pdc)
    check(values, "pout_dbm", 10 * math.log10(pout * 1000))
    check(values, "pae_pct", 100 * (pout - 1e-4) / pdc)
    check(values, "h2_dbc", 10 * math.log10(max(power(2), 1e-30) / pout))
    return data


def write_csv(path, header, rows):
    with path.open("x", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerows(rows)


def characterize(out, name, metrics):
    cases = metrics["corners"]
    keys = corners(name)
    if set(cases) != set(keys):
        raise ValueError("Incomplete RF corner set")
    columns = list(cases[keys[0]])
    for field in columns:
        worst = (
            min
            if field in {"mu", "s21_db", "pout_dbm", "pae_pct", "iso_db", "rl_db"}
            else max
        )
        check(metrics, field, worst(case[field] for case in cases.values()))
    write_csv(
        out / "corners.csv",
        ["case", *columns],
        [[key, *[cases[key][k] for k in columns]] for key in keys],
    )
    freq = grid(name)
    curves = {key: band(out, name, key, cases[key]) for key in keys}
    fields = list(curves[keys[0]])
    write_csv(
        out / "sweep.csv",
        ["case", "MHz", *fields],
        (
            [k, f, *[v[a][i] for a in fields]]
            for k, v in curves.items()
            for i, f in enumerate(freq)
        ),
    )
    report = {"mhz": freq, "curves": curves}
    if name != "spdt":
        traces = []
        first, step, count = stability(name)
        report["mu_min_mhz"] = {}
        for k in keys:
            trace = samples(out / (k + ".stability"), count, 2, first, step)
            f, mu = min(trace, key=lambda row: row[1])
            check(cases[k], "mu", mu)
            report["mu_min_mhz"][k] = f / 1e6
            traces.extend((k, *row) for row in trace)
        write_csv(out / "stability.csv", ["case", "Hz", "mu"], traces)
    if family(name) == "pa":
        write_csv(
            out / "waveforms.csv",
            ["case", "time_s", "out_v", "i_vdd_a"],
            ((k, *row) for k in keys for row in waveform(out, k, cases[k], name)),
        )
    return report


def ports(name):
    return 3 if name == "spdt" else 2


def response_deck(name, bench, mode=""):
    """The task's own small-signal bench at the nominal corner, with only its analysis replaced."""
    _, modes, noise = BENCHES[name]
    count = ports(name)
    waves = " ".join(
        f"s_{a}_{b}" for a in range(1, count + 1) for b in range(1, count + 1)
    )
    start, stop, points = sweep(name)
    control = (
        ".control\nset num_threads=1\nset numdgt=9\nset wr_singlescale\n"
        f"sp lin {points} {start:.0f} {stop:.0f}{' 1' if noise else ''}\n"
        f"wrdata wide{mode}.txt {waves}{' real(NF)' if noise else ''}\nquit\n.endc\n"
    )
    if len(CONTROL.findall(bench)) != 1:
        raise ValueError(
            "The RF testbench changed: its analysis block is not readable."
        )
    deck = nominal(CONTROL.sub(lambda _: control, bench), name)
    for key, value in modes[mode].items():
        deck = deck.replace(f"@{key}@", value)
    if re.search(r"@[A-Z_]+@", deck):
        raise ValueError("The RF testbench changed: a field was left unfilled.")
    return deck


def response_curves(name, rows, mode=""):
    """Magnitudes in dB by frequency, from ngspice's real and imaginary columns."""
    count = ports(name)
    noise = BENCHES[name][2]
    start, stop, points = sweep(name)
    step = (stop - start) / (points - 1)
    width = 1 + 2 * count * count + noise
    if len(rows) != points or any(
        len(row) != width
        or not all(math.isfinite(x) for x in row)
        or not math.isclose(row[0], start + i * step, rel_tol=1e-8)
        for i, row in enumerate(rows)
    ):
        raise ValueError("The frequency sweep returned an unexpected grid.")
    curves = {}
    prefix = mode + "_" if mode else ""
    for row in rows:
        data = row[1:]
        if noise:
            curves.setdefault("nf_db", []).append(round(data.pop(), 4))
        pairs = zip(data[::2], data[1::2])
        for (a, b), (real, imag) in zip(
            ((a, b) for a in range(1, count + 1) for b in range(1, count + 1)), pairs
        ):
            size = max(math.hypot(real, imag), 1e-12)
            curves.setdefault(f"{prefix}s{a}{b}_db", []).append(
                round(20 * math.log10(size), 4)
            )
    return curves


def response(name, task_dir, out, image, timeout=90):
    """Sweep one design far beyond its band at the nominal corner. Display data, never a verdict."""
    bench_file, modes, _ = BENCHES[name]
    bench = (task_dir / "eval" / bench_file).read_text()
    out.mkdir(parents=True, exist_ok=True)
    (out / ".spiceinit").write_text(
        "".join(
            f"osdi '{OSDI}/{m}.osdi'\n"
            for m in ("psp103", "psp103_nqs", "r3_cmc", "mosvar")
        )
    )
    for mode in modes:
        (out / f"wide{mode}.spice").write_text(response_deck(name, bench, mode))
    from harness import cli  # cli imports this module

    container = "chip-sweep-" + uuid.uuid4().hex[:10]
    command = " && ".join(f"ngspice -b wide{mode}.spice" for mode in modes)
    cmd = [
        "docker", "run", "--rm", "--pull=never", "--name", container, "--network", "none", *cli.run_as(),
        "-v", f"{task_dir}:/task:ro", "-v", f"{out}:/out", "-w", "/out",
        "--cpus=2", "--memory=4g", "--entrypoint", "/bin/bash", image, "-lc", command,
    ]  # fmt: skip
    try:
        with open(out / "sweep.log", "w") as log:
            done = subprocess.run(
                cmd, stdout=log, stderr=subprocess.STDOUT, timeout=timeout, check=False
            )
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "kill", container], capture_output=True, check=False)
        raise ValueError("The frequency sweep timed out.") from None
    if done.returncode:
        raise ValueError("The frequency sweep did not run. Check the local tools.")
    curves = {}
    for mode in modes:
        path = out / f"wide{mode}.txt"
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 4_000_000:
            raise ValueError("The frequency sweep left no readable result.")
        rows = [
            list(map(float, line.split())) for line in path.read_text().splitlines()
        ]
        found = response_curves(name, rows, mode)
        if mode:
            found = {f"{mode}_s{k}_db": found[f"{mode}_s{k}_db"] for k in SWITCH[mode]}
        curves.update(found)
    start, stop, points = sweep(name)
    step = (stop - start) / (points - 1)
    return {
        "ghz": [round((start + i * step) / 1e9, 6) for i in range(points)],
        "curves": curves,
        "band_ghz": list(edges(name)),
        "corner": "Typical · 27 °C" if name in BIPOLAR else "TT · 27 °C",
    }
