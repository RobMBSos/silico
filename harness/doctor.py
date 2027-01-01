"""Local readiness checks shared by the installer and Studio."""

import json
import os
import re
import shutil
import subprocess
import sys

from harness import cli, providers

# Each test asks Docker for this many CPUs, and Docker refuses to start it with fewer.
CPUS = 4
SCANNER = (8, 24)


def ask(*args):
    """What a tool answers, or None when it is absent, fails or takes too long."""
    is_git = args[0] == "git"
    try:
        out = subprocess.run(
            args,
            timeout=6,
            capture_output=True,
            text=True,
            errors="replace",
            cwd="/" if is_git else None,
            # The runs get this environment, so a name set only in GIT_AUTHOR_NAME does not reach them.
            env=providers.environment() if is_git else None,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout if out.returncode == 0 else None


def succeeds(*args):
    return ask(*args) is not None


def identity(*settings):
    return all(succeeds("git", *settings, "var", f"GIT_{who}_IDENT") for who in ("AUTHOR", "COMMITTER"))  # fmt: skip


def engine():
    """What the Docker engine says about itself, or an empty record when it does not answer."""
    try:
        found = json.loads(ask("docker", "info", "--format", "{{json .}}") or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def scanner_ready():
    if not shutil.which("gitleaks"):
        return False
    # A build from source may not know its version. That one is accepted.
    found = re.match(r"v?(\d+)\.(\d+)", (ask("gitleaks", "version") or "").strip())
    return not found or (int(found[1]), int(found[2])) >= SCANNER


def eda_checks(task="mul16", physical=False):
    """Local engine and image. The Verilog bench uses these without a Git run or a model."""
    if not isinstance(task, str) or type(physical) is not bool:
        raise ValueError("Choose a task and layout setting.")
    optical = task in cli.PHOTONICS_TASKS
    package = "photonics" if optical else "tools"
    if task in cli.CIRCUIT_TASKS and not physical:
        package = "analog"
    try:
        ready = succeeds("docker", "image", "inspect", cli.image_for(task, physical))
    except ValueError:
        ready = False
    docker = succeeds("docker", "info")
    small = docker and (engine().get("NCPU") or CPUS) < CPUS
    return [
        (
            "Docker",
            docker and not small,
            "Give Docker at least 4 CPUs in its settings."
            if small
            else "Start Docker and check access.",
        ),
        (
            "Photonics" if optical else "EDA image",
            ready,
            f"chip packages install {package}",
        ),
    ]


def checks(task="mul16", physical=False):
    return [
        ("Git identity", identity(), "Configure your Git name and email."),
        *eda_checks(task, physical),
        ("Gitleaks", scanner_ready(), "Install Gitleaks 8.24 or newer."),
    ]


def only_circuits():
    """Whether just the small image is here, which is a choice of the setup and not a fault."""
    return cli.circuit_image() == cli.ANALOG_IMAGE


def notes():
    """What works here but deserves a look. These never block."""
    found = []
    if identity() and not identity("-c", "user.useConfigOnly=true"):
        found.append("Git guesses your name and email from the account and name of this computer. Set your own before you share a run.")  # fmt: skip
    if sys.platform.startswith("linux"):
        # Docker Desktop adapts the owner of a shared folder. For an engine on the same Linux, cli.user_flags
        # runs the tools as this account, except for root and where the engine moves the user ids.
        info = engine()
        fits = cli.user_flags(info) or (os.getuid() == 1000 and not cli.moved_ids(info))
        if info and "Desktop" not in str(info.get("OperatingSystem")) and not fits:
            found.append("The tool containers run as user 1000. With another user id or a rootless Docker, tests probably cannot write their results.")  # fmt: skip
    return found


def optional():
    """Extras that unlock features. Their absence never blocks a local evaluation."""
    return [
        (
            "Photonics image",
            succeeds("docker", "image", "inspect", cli.PHOTONICS_IMAGE),
            "chip packages install photonics",
        ),
        (
            "PDF import",
            bool(shutil.which("pdftotext")),
            "Install Poppler for pdftotext. Text and Markdown work without it.",
        ),
        *(
            (
                f"{title} CLI",
                bool(shutil.which(command)),
                f"Install it, then run `{login}`.",
            )
            for title, command, login in (
                ("Codex", "codex", "codex login"),
                ("Claude Code", "claude", "claude auth login"),
                ("Gemini", "agy", "agy login"),
            )
        ),
    ]


def main(as_json=False):
    circuits = only_circuits()
    example = "ota" if circuits else "mul16"
    status, remarks = checks(example), notes()
    if circuits:
        remarks.append("Only circuit simulation is installed. Digital designs and layouts need `chip packages install tools`.")  # fmt: skip
    if as_json:
        rows = [
            dict(name=name, required=needed, ready=ok, fix=None if ok else hint)
            for needed, group in ((True, status), (False, optional()))
            for name, ok, hint in group
        ]
        ready = all(ok for _, ok, _ in status)
        print(json.dumps(dict(ready=ready, checks=rows, notes=remarks), indent=1))
        raise SystemExit(0 if ready else 1)
    print("Required")
    for name, ok, hint in status:
        print(
            f"  {'ready  ' if ok else 'missing'}  {name}"
            + ("" if ok else f"\n           Fix: {hint}")
        )
    print("Optional")
    for name, ok, hint in optional():
        print(
            f"  {'ready  ' if ok else 'absent '}  {name}"
            + ("" if ok else f"\n           {hint}")
        )
    if remarks:
        print("Notes")
        for line in remarks:
            print("  " + line)
    if not all(ok for _, ok, _ in status):
        print("\nFix the missing items, then run `chip doctor` again.")
        raise SystemExit(1)
    if circuits:
        print("\nReady. Try `chip tasks`, then `chip eval ota`.")
    else:
        print("\nReady. Try `chip tasks`, then `chip eval mul16`.")


if __name__ == "__main__":
    main()
