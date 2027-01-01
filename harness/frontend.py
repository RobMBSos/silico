"""Simulate the three latest verified RF blocks together in both switch states."""

import base64
import hashlib
import io
import json
import os
import shutil
import uuid
import zipfile
from datetime import datetime

from harness import build, cli, context, rf, studio

CONNECTIONS = {
    "rx": """Vtx vtx 0 0
Vrx vrx 0 1.2
Rsrc_off input_off 0 50
Xpa input_off tx 0 0 pa
Xsw rfin tx rx vtx vrx 0 spdt
Xlna rx rfout vdd 0 lna""",
    "tx": """Vtx vtx 0 1.2
Vrx vrx 0 0
Rload_off output_off 0 50
Xpa rfin tx vdd 0 pa
Xsw rfout tx rx vtx vrx 0 spdt
Xlna rx output_off 0 0 lna""",
}


def source(name):
    items = studio.api({"op": "build-list", "task": name})
    item = next((b for b in items if b.get("passed") and b.get("rf")), None)
    if not item:
        raise ValueError(f"Recheck and export a passing {name} checkpoint first")
    return verified(studio.workspace(""), name, item["id"])


def verified(root, name, key, pin=None):
    data = checked(root, name, key)
    if pin:
        ref = {k: pin[k] for k in ("project", "block", "kind", "id", "bench")}
        if context.digest([ref, data["archive"]]) != pin["uid"]:
            raise ValueError("The chosen RF archive has changed.")
    return key, data["source"]


def checked(root, name, key):
    """Use one checked ZIP for the source, bench and readings, even if loose files change."""
    try:
        raw = build.api(root, {"op": "build-export", "task": name, "id": key})
        payload = base64.b64decode(raw, validate=True)
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            if sum(f.file_size for f in archive.infolist()) > 100_000_000:
                raise ValueError("Build unavailable. Rebuild the checkpoint.")
            manifest = json.loads(archive.read("manifest.json"))
            hashes = manifest["hashes"]
            names = archive.namelist()
            if (
                len(names) != len(set(names))
                or set(names) != set(hashes) | {"manifest.json"}
                or manifest["id"] != key
                or manifest["task"] != name
                or manifest["passed"] is not True
                or manifest["image"] != cli.image_for(name)
                or "image_id" in manifest and manifest["image_id"] != cli.image_id(manifest["image"])
            ):
                raise ValueError("Build or image mismatch.")
            files = {}
            for path, digest in hashes.items():
                data = archive.read(path)
                if hashlib.sha256(data).hexdigest() != digest:
                    raise ValueError("Build file changed.")
                if path.startswith("task/"):
                    files[path[5:]] = data.decode()
        if context.digest(files) != manifest["snapshot"]:
            raise ValueError("Build snapshot changed.")
        readings = {
            k: v for k, v in manifest["metrics"].items() if type(v) in (float, int)
        }
        if name in rf.BENCHES:
            source = files[f"design/{name}.spice"]
            if not source.strip() or len(source.encode()) > 250000:
                raise ValueError("Build unavailable. Rebuild the checkpoint.")
            if not cli.judge(cli.load_task(name), readings)["passed"]:
                raise ValueError("RF measurements do not meet the fixed limits.")
        return dict(
            id=key,
            archive=hashlib.sha256(payload).hexdigest(),
            readings=readings,
            files=files,
            source=files.get(f"design/{name}.spice"),
        )
    except (
        OSError,
        KeyError,
        TypeError,
        AttributeError,
        zipfile.BadZipFile,
        RuntimeError,
    ) as error:
        raise ValueError("Build unavailable. Rebuild the checkpoint.") from error


def connect(folder, mode, name, design):
    (folder / "design" / (name + ".spice")).write_text(design)
    for path in (folder / "eval").glob("tb*.spice"):
        deck = path.read_text()
        device = f"Xdut rfin rfout vdd 0 {name}"
        if deck.count(device) != 1:
            raise ValueError(f"Unexpected testbench {path.name}")
        path.write_text(deck.replace(device, CONNECTIONS[mode]))


def run():
    studio.initialize()
    parts = {name: source(name) for name in rf.CONNECTED}
    root = studio.workspace("").resolve() / "rf-links"
    if root.is_symlink():
        raise ValueError("Invalid report folder")
    folder = root / (datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6])
    return simulate(parts, folder)


def simulate(parts, folder):
    if set(parts) != set(rf.CONNECTED):
        raise ValueError("The connected switch test needs three 5.8 GHz circuits.")
    design = "\n".join(parts[name][1] for name in rf.CONNECTED)
    folder.mkdir(mode=0o700, parents=True)
    report = {
        "id": folder.name,
        "builds": {k: v[0] for k, v in parts.items()},
        "image": cli.image_for("lna"),
        "scope": "Exploratory 50 ohm front end, inactive supply grounded, no system limits",
    }
    with zipfile.ZipFile(folder / "front-end.zip", "x", zipfile.ZIP_DEFLATED) as z:
        for mode, name in (("rx", "lna"), ("tx", "pa")):
            task = cli.load_task(name)
            bench = folder / mode
            shutil.copytree(task["dir"], bench)
            connect(bench, mode, name, design)
            # Do not publish the standalone spec or limits with a connected circuit.
            (bench / "task.toml").write_text(
                "# Connected front end, exploratory only.\n"
            )
            (bench / "spec.md").unlink()
            result = cli.evaluate(
                dict(task, dir=bench, constraints=[], image_id=report["image"]),
                runs=folder / "runs",
            )
            out = folder / "runs" / name / result["run_id"]
            if not result["passed"] or result["metrics"].get("illegal_lines") != 0:
                raise ValueError(f"Check {out}/log.txt")
            report[mode] = result["metrics"]
            rf.characterize(out, name, report[mode])
            for filename in rf.outputs(name):
                z.write(out / filename, f"{mode}/results/{filename}")
            for path in [
                bench / "task.toml",
                bench / "design" / (name + ".spice"),
                *(bench / "eval").glob("tb*.spice"),
                bench / "eval" / "run.py",
            ]:
                z.write(path, f"{mode}/{path.relative_to(bench)}")
        payload = json.dumps(report, indent=2, allow_nan=False)
        z.writestr("report.json", payload)
    tmp = folder / "report.tmp"
    tmp.write_text(payload)
    tmp.rename(folder / "report.json")
    return folder


if __name__ == "__main__":
    os.umask(0o077)
    print(run())
