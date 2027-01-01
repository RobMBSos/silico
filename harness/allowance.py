"""One reviewed optimization job. Never store authorization to send or a provider login."""

import json
import os
import time
from contextlib import contextmanager
from decimal import ROUND_CEILING, Decimal, InvalidOperation

from harness import context, providers


def micros(value):
    """Treat the decimal amount the user saw as exact, including at the cap."""
    if type(value) not in (int, float, str):
        raise ValueError("Enter a nonnegative amount in USD.")
    try:
        amount = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("Enter a number in USD.") from exc
    if not amount.is_finite() or not 0 <= amount <= 1_000_000:
        raise ValueError("Enter a nonnegative amount up to 1000000 USD.")
    # Check before multiplying, so very small or long decimals cannot round to zero.
    if amount.as_tuple().exponent < -6 and amount != amount.quantize(Decimal("0.000001")):
        raise ValueError("Use at most six decimal places for USD.")
    return int(amount * 1_000_000)


def dollars(value):
    return micros(value) / 1_000_000


def money(units):
    whole, fraction = divmod(units, 1_000_000)
    return f"${whole}.{str(fraction).zfill(6).rstrip('0').ljust(2, '0')}"


def hosted(agent):
    return agent.partition(":")[0] != providers.LOCAL


def read_private(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError(f"Missing or invalid {path.name}. Start a new reviewed run.")
    value = json.loads(path.read_text())
    if not isinstance(value, dict):
        raise ValueError(f"Invalid {path.name}. Review this run.")
    return value


def charges(runs):
    path = runs / "charges.json"
    if not path.exists() and not path.is_symlink():
        return {}
    values = read_private(path)
    for index, value in values.items():
        if type(value) not in (float, int):
            raise ValueError("Invalid recorded charge.")
        if not 0 <= value <= 1_000_000:
            raise ValueError("Invalid recorded charge.")
        # Older Studio versions allowed more precision. Never restore spending
        # capacity by rounding a historical bill down, or rewrite its source.
        values[index] = float(Decimal(str(value)).quantize(Decimal("0.000001"), rounding=ROUND_CEILING))
    return values


def approval(job, selection, accounts, saved=None, costs=None):
    """Only Studio passes this per-launch check to its worker, never to a provider."""
    return context.digest([str(job), selection, accounts, saved, costs or {}])


def summary(policy, rows, charges, pending=None):
    """Totals include reservations after an interruption. A bill can increase
    the amount set aside for a trial, but a small bill cannot restore quota."""
    options = policy["settings"]
    cap = micros(options.get("budget_usd", 0))
    price = micros(options.get("call_usd", 0))
    spent = calls = trials = 0
    for i, row in enumerate(rows):
        if row["status"] == "baseline":
            continue
        trials += 1
        calls += row["hosted_calls"]
        spent += max(micros(row.get("estimate_usd", 0)), micros(charges.get(str(i), 0)))
    if pending:
        calls += pending["hosted_calls"]
        spent += pending["hosted_calls"] * price
        trials += 1
    agents = policy["agents"].split(",")
    needed = int(hosted(agents[trials % len(agents)]))
    if options["review"]:
        needed += int(hosted(agents[(trials + 1) % len(agents)]))
    return dict(
        calls=calls, pending=pending["hosted_calls"] if pending else 0,
        spent_usd=spent / 1_000_000 if cap else None,
        left_usd=max(0, cap - spent) / 1_000_000 if cap else None,
        blocked=bool(cap and needed and spent + needed * price > cap),
    )


def describe(policy, usage, iters):
    settings = policy["settings"]
    n = iters * (2 if settings["review"] else 1)
    if usage["blocked"]:
        n = iters = 0
    elif settings.get("call_usd") and all(map(hosted, policy["agents"].split(","))):
        n = min(n, micros(usage["left_usd"]) // micros(settings["call_usd"]))
        iters = min(iters, n - int(settings["review"]))
    lines = [f"{policy['agents']} · Proposal limit this batch · {iters} · Tool invocation limit · {n}"]
    for name in dict.fromkeys(a.partition(":")[0] for a in policy["agents"].split(",")):
        config = policy["models"].get(name, {})
        selected = config.get("model") or policy["defaults"].get(name)
        if selected or config.get("effort"):
            lines.append(" · ".join(filter(None, (name, selected, config.get("effort")))))
    line = f"Hosted calls so far · {usage['calls']} · Reserved calls included · {usage['pending']}"
    if usage["left_usd"] is not None:
        line += (f" · {money(micros(settings['call_usd']))} per call"
                 f" · {money(micros(usage['spent_usd']))} counted"
                 f" · {money(micros(usage['left_usd']))} left")
    else:
        line += " · no USD cap"
    lines.extend((line, "Estimates only. One tool invocation can use multiple requests."))
    if usage["blocked"]:
        lines.append("The remaining spending cap does not cover the next trial.")
    return "\n".join(lines)


@contextmanager
def worker(runs, *, checking=False):
    """Lock the checkout, including the shared journal, across Studio restarts."""
    runs.mkdir(exist_ok=True)
    path = runs / "worker.lock"
    if runs.is_symlink() or path.is_symlink():
        raise ValueError("Linked worker paths are not supported.")
    with path.open("rb" if checking and os.name == "posix" else "a+b") as lock:
        if os.name == "posix":
            import fcntl

            # Multiple readers may inspect the state together. Allow a new
            # writer to outlast a brief check without queuing a second job.
            mode = fcntl.LOCK_SH if checking else fcntl.LOCK_EX
            for attempt in range(5):
                try:
                    fcntl.flock(lock, mode | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if checking or attempt == 4:
                        raise
                    time.sleep(0.01)
        else:
            import msvcrt

            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise BlockingIOError("Worker lock unavailable") from exc
        if checking or os.name != "posix":
            yield
        else:
            token = providers.worker_locks.set((*providers.worker_locks.get(), lock.fileno()))
            try:
                yield
            finally:
                providers.worker_locks.reset(token)


def busy(runs):
    if not (runs / "worker.lock").exists():
        return False
    try:
        with worker(runs, checking=True):
            return False
    except FileNotFoundError:
        return False
    except BlockingIOError:
        return True


class Batch:
    """Reserve before calling the tool. A completed trial replaces the reservation
    with one journal entry when its next checkpoint is written."""

    def __init__(self, folder, policy, accounts, rows, costs, iters):
        self.folder, self.policy, self.accounts = folder, policy, accounts
        self.rows, self.costs = rows, costs
        self.agents = policy["agents"].split(",")
        self.price = micros(policy["settings"].get("call_usd", 0))
        self.pending = None
        self.proposals_left = iters

    def begin(self, index):
        if self.proposals_left <= 0 or summary(self.policy, self.rows, self.costs)["blocked"]:
            raise ValueError("The remaining spending cap does not cover the next trial.")
        self.proposals_left -= 1
        self.next_agent = self.agents[index % len(self.agents)]
        self.reviewer = self.agents[(index + 1) % len(self.agents)] if self.policy["settings"]["review"] else None
        self.pending = dict(agent=self.agents[index % len(self.agents)], hosted_calls=0)

    def invoke(self, agent, prompt, cwd, timeout, *, review=False):
        name = agent.partition(":")[0]
        if (self.reviewer if review else self.next_agent) != agent or (review and self.next_agent):
            raise providers.ProviderError("Provider was not reviewed.")
        if review:
            self.reviewer = None
        else:
            self.next_agent = None
        if self.accounts[name] is not None:
            try:
                providers.require_ready([name], {name: self.accounts[name]})
            except ValueError as exc:
                raise providers.ProviderError(str(exc)) from exc
        if (self.folder.parent / "STOP").exists():
            raise providers.ProviderError("Stopped by user")
        if review:
            self.pending["reviewer"] = agent

        selected = self.policy["defaults"].get(name)
        return providers.invoke(
            f"{name}:{selected}" if selected and ":" not in agent else agent,
            prompt, cwd, timeout, review=review, config=self.policy["models"].get(name, {}),
            before_send=lambda: self.reserve(agent),
        )

    def reserve(self, agent):
        # Account and model discovery can take seconds. Honor a stop that
        # arrived during those checks, before reserving or starting the tool.
        if (self.folder.parent / "STOP").exists():
            raise providers.ProviderError("Stopped by user")
        if hosted(agent):
            saved = read_private(self.folder / "checkpoint.json")
            if (context.loop_policy(saved) != self.policy or
                    saved["journal"] != context.digest(self.rows) or
                    (saved["pending"] or {}).get("hosted_calls", 0) != self.pending["hosted_calls"]):
                raise ValueError("Checkpoint changed before the model call.")
            self.pending["hosted_calls"] += 1
            context.save_loop(self.folder, saved, self.policy, self.pending)

    def annotate(self, result, pending):
        calls = pending["hosted_calls"]
        result.update(hosted_calls=calls, cost_usd=None if calls else 0)
        if self.price:
            result["estimate_usd"] = calls * self.price / 1_000_000
