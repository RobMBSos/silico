"""One-way static co-simulation of a 3-bit flash ADC with seven extracted OTAs."""

import csv
import math
import subprocess
from pathlib import Path


def simulate():
    deck = [
        "3-bit flash reference at TT / 27 C",
        ".lib /foss/pdks/sky130A/libs.tech/ngspice/sky130.lib.spice tt",
        ".include extracted.spice",
        ".temp 27",
        "Vdd vdd 0 1.8",
        "Vin ain 0 0.9",
    ]
    for i in range(1, 8):
        deck.extend(
            [
                f"Vref{i} ref{i} 0 {0.82 + i * 0.02:.3f}",
                f"Ib{i} vdd bias{i} 10u",
                f"Xcmp{i} ain ref{i} out{i} vdd 0 bias{i} ota",
            ]
        )
    nodes = " ".join(f"v(out{i})" for i in range(1, 8))
    deck += [
        ".control",
        "dc Vin 0.82 0.98 0.001",
        "set wr_singlescale",
        f"wrdata analog.txt {nodes}",
        "quit",
        ".endc",
        ".end",
    ]
    Path("adc.spice").write_text("\n".join(deck) + "\n")
    subprocess.run(["ngspice", "-b", "adc.spice"], check=True)
    raw = [
        [float(v) for v in line.split()]
        for line in Path("analog.txt").read_text().splitlines()
    ]
    if len(raw) != 161 or any(
        len(row) != 8
        or abs(row[0] - (820 + i) * 0.001) > 1e-6
        or not all(math.isfinite(v) for v in row)
        for i, row in enumerate(raw)
    ):
        raise ValueError("Invalid ADC sweep")
    words = ["".join("1" if v >= 0.9 else "0" for v in row[:0:-1]) for row in raw]
    Path("therm.mem").write_text("\n".join(words) + "\n")
    subprocess.run(
        ["iverilog", "-g2012", "-s", "bench", "-o", "encode", "/task/eval/encoder.v"],
        check=True,
    )
    output = subprocess.check_output(["vvp", "encode"], text=True)
    codes = [int(x) for x in output.split()]
    if len(codes) != 161 or any(w.count("1") != c for w, c in zip(words, codes)):
        raise ValueError("Encoder mismatch")
    with open("adc.csv", "w") as f:
        writer = csv.writer(f)
        writer.writerow(["input_V", "thermometer", "code"])
        writer.writerows((row[0], w, c) for row, w, c in zip(raw, words, codes))
    if sorted(set(codes)) != list(range(8)) or codes != sorted(codes):
        raise ValueError("ADC missing codes or nonmonotonic response")
    return dict(transitions_mv=[820 + codes.index(i) for i in range(1, 8)], codes=codes)


if __name__ == "__main__":
    print(simulate())
