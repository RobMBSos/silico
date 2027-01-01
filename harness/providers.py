"""Provider adapters. Authentication stays with the official CLIs.

Local mode connects only to loopback. A server can still forward a request.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from pathlib import Path

# A Studio loop owns both the Studio lock and its job lock. Only the local
# supervisor inherits these descriptors. They never reach the provider tool.
worker_locks = ContextVar("worker_locks", default=())

# Binary, sign-in command, account status arguments, official setup page.
SPECS = {
    "codex": (
        "codex",
        "codex login",
        ["login", "status"],
        "https://developers.openai.com/codex/cli/",
    ),
    "claude": (
        "claude",
        "claude auth login",
        ["auth", "status", "--json"],
        "https://code.claude.com/docs/en/authentication",
    ),
    "antigravity": (
        "agy",
        "agy login",
        ["login", "--status"],
        "https://antigravity.google/docs/install/?tab=cli",
    ),
}
# How each tool forgets its saved account. Signing in again then asks which account to use.
LOGOUT = {
    "codex": "codex logout",
    "claude": "claude auth logout",
    "antigravity": "agy logout",
}
PROBE_PROMPT = "Reply with only CHIP_OK. Do not use any tools."
# A model served on this computer through an OpenAI-compatible endpoint. Ollama is the default.
LOCAL = "local"
LOCAL_URL = "http://127.0.0.1:11434/v1"
LOCAL_START = "ollama serve"
LOCAL_DOCS = "https://ollama.com/download"
KNOWN = (*SPECS, LOCAL)
OPTIONS = (*KNOWN, "claude,codex", "claude,codex,antigravity")
READY = ("signed in", "ready")


def environment():
    # Keep local keychain and CLI discovery, never forward the caller's full env.
    keys = (
        "HOME",
        "USER",
        "LOGNAME",
        "PATH",
        "TMPDIR",
        "LANG",
        "LC_ALL",
        "CODEX_HOME",
        "CLAUDE_CONFIG_DIR",
        "XDG_CONFIG_HOME",
        "XDG_RUNTIME_DIR",
        "DBUS_SESSION_BUS_ADDRESS",
        "SYSTEMROOT",
        "APPDATA",
        "LOCALAPPDATA",
    )
    return {k: os.environ[k] for k in keys if k in os.environ}


def status(name):
    if name == LOCAL:
        return local_status()
    binary, login, flags, docs = SPECS[name]
    result = dict(name=name, login=login, docs=docs, state="missing")
    result["logout"] = LOGOUT[name]
    if not shutil.which(binary):
        return result
    try:
        with tempfile.TemporaryDirectory() as work:
            p = subprocess.run(
                [binary, *flags],
                cwd=work,
                env=environment(),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=8,
            )
        ok = p.returncode == 0
        signed_out = False
        if name == "claude" and (ok or p.stdout.lstrip().startswith("{")):
            info = json.loads(p.stdout)
            if not isinstance(info, dict) or type(info.get("loggedIn")) is not bool:
                raise ValueError("Invalid status")
            signed_out = not info["loggedIn"]
            ok = ok and not signed_out
            if ok:
                email = info.get("email")
                org = info.get("orgId")
                if isinstance(email, str) and re.fullmatch(r"[\w.+-]+@[\w.-]+", email):
                    result["account"] = email[0] + "•••@" + email.split("@")[1]
                    result["identity"] = hashlib.sha256(
                        json.dumps([email, org]).encode()
                    ).hexdigest()
                if isinstance(org, str) and re.fullmatch(r"[\w-]{6,80}", org):
                    result["workspace"] = "•••" + org[-4:]
        if ok:
            result["state"] = "signed in"
        elif signed_out or re.search(
            r"not (?:logged|signed) in|unauthenticated|login required|please log in",
            p.stdout + " " + p.stderr,
            re.IGNORECASE,
        ):
            result["state"] = "sign in"
        else:
            result["state"] = "check failed"
        if name == "antigravity" and os.getenv("CHIP_GEMINI_MODEL"):
            result["model"] = gemini_model()
    except (OSError, ValueError, subprocess.TimeoutExpired):
        result["state"] = "check failed"
    return result


def statuses(names):
    names = list(dict.fromkeys(a.partition(":")[0] for a in names))
    if not names or any(a not in KNOWN for a in names):
        raise ValueError("Unknown provider")
    with ThreadPoolExecutor(max_workers=3) as pool:
        return list(pool.map(status, names))


def identities(entries):
    return {entry["name"]: entry.get("identity") for entry in entries}


def require_ready(names, expected=None):
    entries = statuses(names)
    for info in entries:
        if info["state"] not in READY:
            raise ValueError(f"{info['name']} · {info['state']}. Open Model setup.")
    current = identities(entries)
    if expected is not None and current != expected:
        raise ValueError("Provider account changed. Review the current accounts again.")
    return current


def open_login(name, switch=False):
    """Open Terminal with the tool's sign-in command, after its sign-out when switching accounts."""
    if sys.platform != "darwin" or name not in KNOWN:
        raise ValueError("Use the displayed command in your terminal.")
    binary, command = ("ollama", LOCAL_START) if name == LOCAL else SPECS[name][:2]
    if not shutil.which(binary):
        raise ValueError("Install the provider tool first.")
    if switch:
        if name not in LOGOUT:
            raise ValueError("This provider has no account to switch.")
        command = f"{LOGOUT[name]}; {command}"
    # Only the fixed commands above may reach Terminal. No user text.
    script = f'tell application "Terminal" to do script "{command}"'
    try:
        subprocess.run(
            ["/usr/bin/osascript", "-e", script],
            timeout=15,
            capture_output=True,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(
            "Open Terminal and run the displayed command instead."
        ) from exc
    return True


class ProviderError(ValueError):
    """Only these fixed messages may enter the journal or the UI."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def local_url():
    url = os.environ.get("CHIP_LOCAL_URL", LOCAL_URL).rstrip("/")
    try:
        parts = urllib.parse.urlsplit(url)
        parts.port
    except ValueError:
        parts = None
    if (
        parts is None
        or parts.scheme != "http"
        or parts.hostname not in ("127.0.0.1", "localhost", "::1")
        or parts.username
        or parts.query
        or parts.fragment
    ):
        raise ValueError(
            "CHIP_LOCAL_URL must name a server on this computer, such as " + LOCAL_URL
        )
    return url


def local_call(path, body=None, timeout=8):
    # Silicø never follows a redirect or uses a proxy for loopback requests.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
    request = urllib.request.Request(
        local_url() + path,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with opener.open(request, timeout=timeout) as response:
        return json.loads(response.read(16_000_000))


def cloud_tag(model):
    """Block known cloud selectors. Only the server operator can verify the route."""
    return bool(re.search(r"(?:^|[.:/_-])cloud(?:[.:/_-]|$)", model, re.I))


def local_models():
    rows = local_call("/models")["data"]
    return [
        row["id"]
        for row in rows
        if isinstance(row, dict)
        and isinstance(row.get("id"), str)
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}", row["id"])
        and not cloud_tag(row["id"])
        and not any(row.get(k) for k in ("remote_host", "remote_model", "cloud"))
    ]


def local_model(models=None):
    models = local_models() if models is None else [m for m in models if not cloud_tag(m)]
    wanted = os.environ.get("CHIP_LOCAL_MODEL")
    if wanted:
        if cloud_tag(wanted):
            raise ValueError("Choose a model without a cloud tag for local mode.")
        if wanted not in models:
            raise ValueError("CHIP_LOCAL_MODEL is not served. Pull it first.")
        return wanted
    if not models:
        raise ValueError("The local server has no model. Pull one first.")
    return models[0]


def local_status():
    result = dict(name=LOCAL, login=LOCAL_START, docs=LOCAL_DOCS, state="missing")
    try:
        models = local_models()
        result["state"] = "no model"
        if models:
            result.update(account="This computer", model=local_model(models), state="ready")
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return result


LOCAL_RULES = """\
You have no tools and cannot open files. The files of the task follow this message.
To change the design, reply with the complete new text of each file you change, in this form:

=== FILE: design/<file name> ===
<the whole file>
=== END FILE ===

Only files under design/ are accepted. Anything outside these blocks is read as explanation."""
LOCAL_BLOCK = re.compile(
    r"^=== FILE: (design/[\w.-]+(?:/[\w.-]+)*) ===[ \t]*\n(.*?)\n=== END FILE ===[ \t]*$",
    re.MULTILINE | re.DOTALL,
)


def local_files(cwd, limit=120_000):
    """The task files a model without tools needs to see: the design first, then the evaluator."""
    parts, used = [], 0
    for folder in ("design", "eval"):
        for path in sorted((cwd / folder).rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            try:
                text = path.read_text()
            except (OSError, UnicodeDecodeError):
                continue
            name = path.relative_to(cwd).as_posix()
            if used + len(text) > limit:
                parts.append(f"--- {name} (left out, too long) ---")
                continue
            used += len(text)
            parts.append(f"--- {name} ---\n{text}")
    return "\n".join(parts)


def local_invoke(model, prompt, cwd, timeout, edit, before_send=None):
    if cloud_tag(model or os.environ.get("CHIP_LOCAL_MODEL", "")):
        raise ProviderError("Choose a model without a cloud tag for local mode.")
    try:
        if model and model not in local_models():
            raise ProviderError("The chosen local model is unavailable. Check your server.")
        selected = model or local_model()
        content = prompt + (f"\n\n{LOCAL_RULES}\n\n{local_files(cwd)}" if edit else "")
        if before_send:
            before_send()
        reply = local_call(
            "/chat/completions",
            dict(
                model=selected,
                stream=False,
                messages=[dict(role="user", content=content)],
            ),
            timeout,
        )["choices"][0]["message"]["content"]
    except (ProviderError, InterruptedError):
        # A cancelled dispatch is not a local server failure.
        raise
    except TimeoutError as exc:
        raise subprocess.TimeoutExpired(LOCAL, timeout) from exc
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        if isinstance(getattr(exc, "reason", None), TimeoutError):
            raise subprocess.TimeoutExpired(LOCAL, timeout) from exc
        raise ProviderError(
            "local model returned no usable result. Check that the server runs and the model is pulled."
        ) from exc
    if not isinstance(reply, str) or not reply.strip():
        raise ProviderError("local model returned an empty reply.")
    # Reasoning models print their scratch work first. It is not part of the answer.
    reply = re.sub(r"(?s)<think>.*?</think>", "", reply).strip()
    if edit:
        blocks = LOCAL_BLOCK.findall(reply)
        if len(blocks) > 20 or any(len(text) > 400_000 for _, text in blocks):
            raise ProviderError("local model returned too much to apply.")
        root = (cwd / "design").resolve()
        for name, text in blocks:
            target = (cwd / name).resolve()
            if ".." in name.split("/") or not target.is_relative_to(root):
                continue
            fenced = re.fullmatch(r"(?s)```[\w+-]*\n(.*?)\n```", text.strip())
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text((fenced[1] if fenced else text).rstrip("\n") + "\n")
    return reply


def failure(name, diagnostic):
    text = diagnostic.lower()
    if re.search(
        r"quota|usage[_ ]limit|credit balance|out of credits|billing limit|spending limit|(?:hit|reached|exceeded) (?:your |the )?limit|resource_exhausted",
        text,
    ):
        return ProviderError(
            f"{name} reported a usage limit. Check your allowance before resuming."
        )
    if re.search(r"rate.?limit|too many requests|\b429\b", text):
        return ProviderError(f"{name} is rate limited. Wait before retrying.")
    if re.search(
        r"unauthori[sz]ed|unauthenticated|not (?:logged|signed) in|(?:log|sign)[ -]?in required|please (?:log|sign) in|expired token|token (?:has )?expired|invalid_grant|authentication|\b401\b",
        text,
    ):
        return ProviderError(f"{name} needs sign-in. Reconnect in Model setup.")
    return ProviderError(
        f"{name} returned no usable result. Check the connection and permissions."
    )


# Bounded effort choices. Long-running and delegation modes are outside Studio's runs.
EFFORTS = ("low", "medium", "high", "xhigh", "max")
_catalogs = {}


def _output(command):
    with tempfile.TemporaryDirectory() as work:
        result = subprocess.run(
            command,
            env=environment(),
            cwd=work,
            text=True,
            capture_output=True,
            timeout=15,
            stdin=subprocess.DEVNULL,
            check=True,
        )
    return result.stdout


def gemini_choices():
    return re.findall(
        r"^gemini-[a-zA-Z0-9._-]+(?=\s|$)", _output(["agy", "models"]), re.MULTILINE
    )


def model_catalog(name, refresh=False):
    """Expose just selectable model IDs and effort levels, never raw account data."""
    if name not in KNOWN:
        raise ValueError("Choose a supported provider.")
    cached = _catalogs.get(name)
    if cached and not refresh and time.monotonic() - cached[0] < 180:
        return cached[1]
    choices = {"": []}
    try:
        if name == "codex":
            rows = json.loads(_output(["codex", "debug", "models"]))["models"]
            for row in rows:
                slug = row["slug"]
                if row.get("visibility") != "list" or not re.fullmatch(
                    r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", slug
                ):
                    continue
                levels = {v["effort"] for v in row["supported_reasoning_levels"]}
                choices[slug] = [level for level in EFFORTS if level in levels]
            if len(choices) > 1:
                choices[""] = [
                    level
                    for level in EFFORTS
                    if all(
                        level in levels for model, levels in choices.items() if model
                    )
                ]
        elif name == "claude":
            help_text = _output(["claude", "--help"])
            match = re.search(r"--effort <level>[^()]*\(([^()]+)\)", help_text)
            levels = match[1].replace(",", " ").split() if match else []
            choices[""] = [level for level in EFFORTS if level in levels]
            # The CLI advertises examples, not an account-specific list.
            # Keep quoted model names from --model, including wrapped help,
            # without turning examples for unrelated options into choices.
            option = re.search(
                r"^[ \t]*(?:-\w,[ \t]+)?--model[ \t]+(.*?)(?=^[ \t]*-\S|\n[ \t]*\n|\Z)",
                help_text,
                re.MULTILINE | re.DOTALL,
            )
            if option:
                for alias in re.findall(r"""['"]([a-zA-Z0-9][a-zA-Z0-9._-]{0,99})['"]""", option[1]):
                    choices[alias] = choices[""]
        elif name == LOCAL:
            choices.update({model: [] for model in local_models()})
        else:
            # agy lists distinct Gemini variants for each degree of reasoning.
            choices.update({model: [] for model in gemini_choices()})
        if len(choices) == 1 and not choices[""]:
            raise ValueError("Empty catalog")
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
    ) as exc:
        _catalogs.pop(name, None)
        raise ValueError(
            "Cannot list models. Check the installed tool and sign-in, or use provider defaults."
        ) from exc
    _catalogs[name] = (time.monotonic(), choices)
    return choices


def normalized_model(name, config):
    if (
        name not in KNOWN
        or not isinstance(config, dict)
        or set(config) - {"model", "effort"}
    ):
        raise ValueError("Invalid model settings.")
    model, effort = config.get("model", ""), config.get("effort", "")
    if (
        not isinstance(model, str)
        or not isinstance(effort, str)
        or (effort and effort not in EFFORTS)
    ):
        raise ValueError("Invalid model or reasoning effort.")
    if name == LOCAL and cloud_tag(model):
        raise ValueError("Choose a model without a cloud tag for local mode.")
    return {k: v for k, v in (("model", model), ("effort", effort)) if v}


def model_config(name, config):
    values = normalized_model(name, config)
    model, effort = values.get("model", ""), values.get("effort", "")
    if model or effort:
        choices = model_catalog(name)
        if model not in choices or (effort and effort not in choices[model]):
            raise ValueError("This model or effort is unavailable. Reopen Model setup.")
    return values


def run_models(data, *, check_available=True):
    configured = data.get("models", {})
    if not isinstance(configured, dict) or set(configured) - set(
        data.get("agents", "").split(",")
    ):
        raise ValueError("Review settings for the selected providers.")
    normalize = model_config if check_available else normalized_model
    return {name: normalize(name, config) for name, config in configured.items()}


def gemini_model():
    configured = os.environ.get("CHIP_GEMINI_MODEL")
    if configured:
        if not re.fullmatch(r"gemini-[a-zA-Z0-9._-]+", configured):
            raise ValueError("Check CHIP_GEMINI_MODEL.")
        return configured
    try:
        choices = gemini_choices()
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("Cannot list Gemini models. Check agy models.") from exc
    if not choices:
        raise ValueError("No accessible Gemini model. Check agy models.")
    return next((m for m in choices if m.endswith("-medium")), choices[0])


def invoke(agent, prompt, cwd, timeout, *, test=False, review=False, config=None, before_send=None):
    name, _, model = agent.partition(":")
    if name not in KNOWN:
        raise ValueError("Unsupported model provider")
    if config is None and not test:
        config = json.loads(os.getenv("SILICO_MODELS", "{}")).get(name)
    settings = model_config(name, {} if config is None else config)
    model = settings.get("model", model)
    effort = settings.get("effort")
    if os.getenv("SILICO_ACCOUNTS") and not test:
        expected = json.loads(os.environ["SILICO_ACCOUNTS"])
        if name not in expected:
            raise ProviderError("Provider was not reviewed.")
        if expected[name]:
            try:
                require_ready([name], {name: expected[name]})
            except ValueError as exc:
                raise ProviderError(str(exc)) from exc
    if name == LOCAL:
        return local_invoke(model, prompt, cwd, timeout, edit=not (test or review), before_send=before_send)
    if name == "codex":
        cmd = [
            "codex",
            "exec",
            "--ephemeral",
            "--skip-git-repo-check",
            "--ignore-user-config",
            "--sandbox",
            "read-only" if test or review else "workspace-write",
        ]
        if model:
            cmd.extend(["--model", model])
        if effort:
            cmd.extend(["-c", f'model_reasoning_effort="{effort}"'])
        cmd.append("-")
    elif name == "claude":
        cmd = [
            "claude",
            "-p",
            "--no-session-persistence",
            "--strict-mcp-config",
            "--permission-mode",
            "acceptEdits",
            "--tools",
            "" if test else "Read" if review else "Read,Edit,Write,Glob,Grep",
        ]
        if model:
            cmd.extend(["--model", model])
        if effort:
            cmd.extend(["--effort", effort])
    else:
        cmd = [
            "agy",
            "--sandbox",
            "--disable-slash-commands",
            "--mode",
            "plan" if test or review else "accept-edits",
        ]
        cmd.extend(["--model", model or gemini_model()])
        if test and prompt == PROBE_PROMPT:
            cmd.extend(["-p", PROBE_PROMPT])
        else:
            # agy takes a prompt argument. Keep private content out of process listings.
            (cwd / "BRIEF.md").write_text(prompt)
            cmd.extend(
                [
                    "-p",
                    "Read BRIEF.md in this directory and follow the design iteration instructions.",
                ]
            )
        prompt = ""
    locks = worker_locks.get()
    if os.name == "posix":
        guard = Path(__file__).with_name("provider_guard.py").resolve()
        cmd = [sys.executable, "-IBS", str(guard), str(os.getpid()), *cmd]
    if before_send:
        before_send()
    with subprocess.Popen(
        cmd,
        cwd=cwd,
        env=environment(),
        pass_fds=locks,
        text=True,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        errors="replace",
        start_new_session=True,
    ) as proc:
        try:
            reply, diagnostic = proc.communicate(prompt, timeout=timeout)
        except BaseException:
            proc.terminate()
            proc.wait()
            raise
        if proc.returncode or not reply.strip():
            raise failure(name, (diagnostic or "") + "\n" + reply)
        # Some tools print a short error and still exit successfully.
        if len(reply) < 600 and re.match(
            r"(?i)^\s*(?:(?:api )?error[: ]+)?(?:you(?:'ve| have) (?:hit|reached|exceeded) (?:your |the )?(?:usage |rate )?limit|quota exceeded|usage limit reached|rate limit exceeded|please (?:log|sign) in|not logged in|insufficient_quota)",
            reply,
        ):
            raise failure(name, reply)
        return reply


def probe(name, config=None):
    if name not in KNOWN:
        raise ValueError("Unknown provider")
    require_ready([name])
    with tempfile.TemporaryDirectory() as work:
        try:
            answer = invoke(
                name, PROBE_PROMPT, Path(work), 35, test=True, config=config
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError("Connection test timed out.") from exc
    return {"ok": answer.strip() == "CHIP_OK"}
