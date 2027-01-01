"""Account-free sizing, microarchitecture and photonics experiments."""

import json
from pathlib import Path

from harness import rf

ARCHIVE = Path(__file__).with_name("flows") / "rf"


def private():
    """Load starting sizes and trials only when the optional RF examples are installed."""
    path = ARCHIVE / "private-5g8.json"
    return json.loads(path.read_text()) if path.is_file() else {}


def rf_trial(path, index):
    """Replay three archived topologies, then refine the most promising one."""
    name = path.stem
    if name != rf.family(name):
        # Keep the measured design, then vary one matching element at a time.
        text = (ARCHIVE / f"{name}-1.spice").read_text()
        variants = {
            "lna10": [("2.57n", "2.52n"), ("3.105n", "3.15n"), ("0.01n", "0.02n")],
            "lna24": [("0.473n", "0.49n"), ("0.68n", "0.66n"), ("l=7.5u", "l=6u")],
            "pa10": [("3.72n", "3.67n"), ("1.76n", "1.8n"), ("3.03n", "3.1n")],
        }
        if not index:
            path.write_text(text)
            return f"Check the tuned circuit at {rf.centre(name):g} GHz."
        old, new = variants[name][index - 1]
        path.write_text(text.replace(old, new))
        return f"Change one {'resistor' if old.endswith('u') else 'inductor'} from {old} to {new} and check the match."
    found = private().get("trials", {}).get(name)
    if not found:
        raise ValueError("Unexpected RF candidate")
    base = found["base"] if index == 3 else index + 1
    text = (ARCHIVE / f"{name}-{base}.spice").read_text()
    if index == 3:
        for old, new, count in found["changes"]:
            if text.count(old) != count:
                raise ValueError("Unexpected RF candidate")
            text = text.replace(old, new)
        text = text.replace(f"candidate {base}", "candidate 4")
    path.write_text(text)
    return found["notes"][index]


# Each stage multiplies one slice of b by a, then sums the aligned products.
def multiplier(bits):
    pieces = list(range(0, 16, bits))
    lines = [
        "module mul16 (",
        "    input wire clk, rst, in_valid,",
        "    input wire [15:0] a, b,",
        "    output reg out_valid,",
        "    output reg [31:0] p",
        ");",
        "    reg valid;",
    ]
    for lo in pieces:
        width = min(bits, 16 - lo)
        lines.append(f"    reg [{15 + width}:0] part_{lo};")
    lines += [
        "    always @(posedge clk) begin",
        "        valid <= !rst && in_valid;",
        "        out_valid <= !rst && valid;",
    ]
    for lo in pieces:
        lines.append(f"        part_{lo} <= a * b[{min(lo + bits, 16) - 1}:{lo}];")
    terms = [f"(part_{lo} << {lo})" for lo in pieces]
    lines += ["        p <= " + " + ".join(terms) + ";", "    end", "endmodule", ""]
    return "\n".join(lines)


WIDTHS = (6, 8, 10, 7)


def propose(folder, index):
    for name in rf.TASKS:
        path = folder / "design" / (name + ".spice")
        if path.is_file():
            return rf_trial(path, index)
    if (folder / "design/wdm4.json").is_file():
        import json

        root, upper, lower = (
            (55.030, 27.272, 27.432),
            (55.680, 27.922, 28.086),
            (56.332, 28.572, 28.738),
            (55.682, 27.922, 28.084),
        )[index]
        data = dict(root_um=root, upper_um=upper, lower_um=lower)
        (folder / "design/wdm4.json").write_text(json.dumps(data, indent=2) + "\n")
        return f"Try arm differences of {root}, {upper} and {lower} µm to reject adjacent channels."
    if (folder / "design/mzi.json").is_file():
        import json

        delta = (26.702, 27.354, 28.004, 28.656)[index]
        (folder / "design/mzi.json").write_text(
            json.dumps(dict(imbalance_um=delta, straight_um=50), indent=2) + "\n"
        )
        return f"Set the optical path imbalance to {delta:g} µm to move the stop band."
    if (folder / "design/ota.spice").is_file():
        return size_ota(folder, index)
    bits = WIDTHS[index]
    (folder / "design/mul16.v").write_text(multiplier(bits))
    return f"Register partial products in {bits}-bit slices before summing."


SIZING = ((32, 1, 8), (40, 1, 6), (32, 0.8, 6), (40, 0.8, 8))


def size_ota(folder, index):
    import re

    path = folder / "design/ota.spice"
    w, l, pm = SIZING[index]

    def resize(match):
        is_input = match[1].startswith(("XM1", "XM2"))
        return match[1] + f"w={w if is_input else pm} l={l if is_input else 2}"

    result, n = re.subn(
        r"^(XM[1-4] .*? )w=[0-9.]+ +l=[0-9.]+$", resize, path.read_text(), flags=re.M
    )
    if n != 4:
        raise ValueError("Guided sizing expects the supplied OTA")
    path.write_text(result)
    return f"Input pair {w} × {l} µm, mirror {pm} × 2 µm."
