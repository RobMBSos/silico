"""Private experiment inputs, stable context identifiers and resumable checkpoints."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from harness.providers import environment

# Only regular, text-based task sources enter a model's temporary directory.
EXTS = {
    ".v",
    ".sv",
    ".svh",
    ".vh",
    ".vhd",
    ".vhdl",
    ".spice",
    ".sp",
    ".cir",
    ".inc",
    ".lib",
    ".sdc",
    ".tcl",
    ".va",
    ".vams",
    ".py",
    ".sh",
    ".md",
    ".toml",
    ".txt",
    ".json",
    ".csv",
    ".yaml",
    ".yml",
    ".hex",
    ".mem",
}
SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:postgres(?:ql)?|https?)://[^\s/@]+:[^\s/@]+@"
    r"|(?:password|api[_-]?key|secret[_-]?key|access[_-]?token|database_url)\s*[:=]\s*['\"]?[^\s'\"]{6,}"
    r"|\b(?:gh[pousr]_|github_pat_|sk-(?:ant-|proj-)?|AIza)[\w-]{16,}",
    re.IGNORECASE,
)


def check_text(text):
    if "\0" in text or SECRET.search(text):
        raise ValueError(
            "Possible credential or binary content blocked. Remove it and review again."
        )


def scan(text):
    check_text(text)
    scanner = shutil.which("gitleaks")
    if not scanner:
        raise ValueError("Install Gitleaks v8.24+ before using model runs.")
    proc = subprocess.run(
        [scanner, "stdin", "--redact=100", "--no-banner"],
        input=text,
        text=True,
        capture_output=True,
        timeout=30,
        env=environment(),
    )
    if proc.returncode:
        raise ValueError("Secret check failed. Review inputs and the local Gitleaks installation.")


def inputs(folder):
    result = {}
    if folder.is_symlink():
        raise ValueError("Linked task folders are not supported.")
    for p in sorted(folder.rglob("*")):
        name = p.relative_to(folder)
        if p.is_symlink():
            raise ValueError("Linked task files are not supported.")
        if p.is_dir():
            continue
        if not p.is_file() or p.stat().st_nlink != 1 or p.stat().st_size > 2_000_000:
            raise ValueError("Expected regular task source files up to 2 MB.")
        # Finder creates these while browsing. Never include them in a snapshot.
        if p.name == ".DS_Store":
            continue
        if str(name) not in ("spec.md", "task.toml") and (
            name.parts[0] not in ("design", "eval") or p.suffix.lower() not in EXTS
        ):
            raise ValueError(
                f"Unexpected task file {name.as_posix()}."
                " Move private or generated files outside the task."
            )
        if any(s.startswith(".") or s.lower() in ("private", "secrets") for s in name.parts):
            raise ValueError("Private files are not allowed in task snapshots.")
        result[name.as_posix()] = p.read_bytes().decode()
        check_text(result[name.as_posix()])
    return result


def materialize(files, folder):
    for name, text in files.items():
        dest = folder / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def identity(files, program, image):
    return digest([program, image, {k: v for k, v in files.items() if not k.startswith("design/")}])


def save(path, text, *, durable=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        f.write(text)
        if durable:
            f.flush()
            os.fsync(f.fileno())
    Path(f.name).replace(path)
    if durable and os.name == "posix":
        fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def save_loop(folder, saved, policy, pending=None):
    """Reserve each hosted invocation before dispatch. One atomic document also
    ties an outstanding reservation to the precise journal it belongs to."""
    data = dict(saved, policy=policy, pending=pending)
    data["allowance"] = digest([data["journal"], policy, pending])
    save(folder / "checkpoint.json", json.dumps(data, indent=2) + "\n", durable=True)


def loop_policy(saved):
    policy = saved.get("policy")
    if not isinstance(policy, dict) or policy.get("version") != 1 or type(policy.get("studio")) is not bool:
        raise ValueError("This checkpoint has no saved run permissions. Start a new reviewed run in a fresh workspace.")
    if ("pending" not in saved or saved.get("allowance") !=
            digest([saved.get("journal"), policy, saved["pending"]])):
        raise ValueError("The saved run limits or outstanding call changed. Review the checkpoint.")
    return policy


def checkpoint(folder, task, best, records, revision, image, *, policy=None):
    files = inputs(task["dir"])
    recent = [r for r in records if r.get("context") == records[-1]["context"]]
    data = {
        "task": task["name"],
        "pdk": task["pdk"],
        "image": image,
        "context": records[-1]["context"],
        "sources": digest(files),
        "revision": revision,
        "journal": digest(records),
        "attempts": sum(r["status"] != "baseline" for r in recent),
        "best": {k: best[k] for k in ("metrics", "score", "failed", "passed", "rank")},
    }
    lines = [
        f"# {task['name']} · {task['pdk']}",
        "",
        f"Revision `{revision}`",
        f"Context `{data['context']}`",
        f"Evaluator image `{image}`",
        "",
        "## Goal and required limits",
        json.dumps([task["objective"], task["constraints"]]),
        "",
        "## Best evaluated design",
        json.dumps(data["best"]),
        "",
        "## Recent attempts",
    ]
    for row in recent[-10:]:
        lines.append(f"- {row['status']} · {row['hypothesis'][:180]}")
    lines.extend(
        [
            "",
            "## Next step",
            "Re-evaluate this revision and address remaining failed limits. "
            "Use the experiment journal to avoid repeating discarded changes.",
        ]
    )
    handoff = "\n".join(lines) + "\n"
    data["handoff"] = digest(handoff)
    save(folder / "HANDOFF.md", handoff)
    if policy is not None:
        save_loop(folder, data, policy)
    else:
        save(folder / "checkpoint.json", json.dumps(data, indent=2) + "\n")


def verify(folder, task, program, image, records, revision):
    saved = json.loads((folder / "checkpoint.json").read_text())
    files = inputs(task["dir"])
    if saved.get("revision") != revision:
        raise ValueError(
            "Context mismatch. The Git revision differs from the checkpoint. "
            "Check the latest commit for an unsaved trial. Start a new reviewed run in a fresh workspace."
        )
    if (
        saved.get("handoff") != digest((folder / "HANDOFF.md").read_text())
        or saved["task"] != task["name"]
        or saved["pdk"] != task["pdk"]
        or saved["sources"] != digest(files)
        or saved["context"] != identity(files, program, image)
        or saved["journal"] != digest(records)
        or saved.get("image") != image
        or saved.get("attempts") != sum(
            r["status"] != "baseline" and r.get("context") == saved["context"] for r in records
        )
    ):
        raise ValueError("Context mismatch. Start a new reviewed run.")
    if "policy" in saved or any("policy_hash" in r for r in records):
        policy = loop_policy(saved)
        baseline = next((r for r in reversed(records) if r["status"] == "baseline"), {})
        if baseline.get("policy_hash") != digest(policy):
            raise ValueError("The checkpoint and journal disagree on the run permissions.")
    return saved
