"""Simulate, synthesize, time and, on request, lay out Verilog of the user. Runs inside the design image.

/task holds job.json, design/*.v and tb.v, read-only. /out is the working folder. Each step
writes result.json again, so the page can show how far the work is and what stopped it.
"""

import gzip
import hashlib
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from collections import Counter
from contextlib import ExitStack
from pathlib import Path
from signal import SIGKILL

# The tests of Silicø run this file outside the image, with folders of their own.
TASK, OUT = Path(os.environ.get("SILICO_TASK", "/task")), Path(os.environ.get("SILICO_OUT", "/out"))
PDKS = Path("/foss/pdks")
SKY, IHP = PDKS / "sky130A/libs.ref/sky130_fd_sc_hd", PDKS / "ihp-sg13g2/libs.ref/sg13g2_stdcell"
# The cells of each kit: typical and slowest corner, and the models that simulate the gates.
KITS = {
    "sky130A": dict(
        scl="sky130_fd_sc_hd",
        typical=SKY / "lib/sky130_fd_sc_hd__tt_025C_1v80.lib.gz",
        slow=SKY / "lib/sky130_fd_sc_hd__ss_100C_1v60.lib.gz",
        fast=SKY / "lib/sky130_fd_sc_hd__ff_n40C_1v95.lib.gz",
        models=[SKY / "verilog/primitives.v", SKY / "verilog/sky130_fd_sc_hd.v"],
        # Wire load in fF per micron as extraction finds it in a routed layout, by corner of the wires.
        # The table of the kit says about 0.08 for every layer, so repairs looked done before the wires were drawn.
        wires=dict(
            min=dict(met1=0.160, met2=0.142, met3=0.182, met4=0.163, met5=0.282),
            nom=dict(met1=0.181, met2=0.158, met3=0.207, met4=0.174, met5=0.294),
            max=dict(met1=0.194, met2=0.183, met3=0.219, met4=0.184, met5=0.317),
        ),
        # Wire resistance in ohm per micron, as the kit gives it.
        ohms=dict(met1=0.8929, met2=0.8929, met3=0.1567, met4=0.1567, met5=0.0178),
    ),
    "ihp-sg13g2": dict(
        scl="sg13g2_stdcell",
        typical=IHP / "lib/sg13g2_stdcell_typ_1p20V_25C.lib.gz",
        slow=IHP / "lib/sg13g2_stdcell_slow_1p08V_125C.lib.gz",
        fast=IHP / "lib/sg13g2_stdcell_fast_1p32V_m40C.lib.gz",
        models=[IHP / "verilog/sg13g2_udp.v", IHP / "verilog/sg13g2_stdcell.v"],
    ),
}
# Studio imports the output reader. Only the standalone recipe has a job.
if __name__ == "__main__" or not __package__:
    JOB = json.loads((TASK / "job.json").read_text())
    TOP, CLOCK, PERIOD = JOB["top"], JOB["clock"], JOB["period_ns"]
    KIT = KITS[JOB["kit"]]
FOUND = {"step": "simulate"}
LAYOUT_DEADLINE = None
TESTS = r"(?:tests?|checks?|cases?|vectors?|testcases?|assertions?|scenarios?)"
OF = r"(?:/|of|out of) ?(?:the |all )?"
# Negative reports can follow a PASS. Strip only the zero-error field, never the number of passes.
NO_FAIL = re.compile(
    rf"(?:(?<=PASSED)|(?<=PASS)) ?(?:(?:[,;|&/]|and) ?)?0+ (?:{TESTS} )?(?:FAIL(?:ED)?|ERR)\b(?! ?[:=])"
    # "0 FAIL" alone can be the first failing vector. Require a paired count.
    rf"|^ ?0+ (?:FAIL(?:ED|URE)?|ERROR|MISMATCH)(?= ?[,;|] ?\d+ (?:{TESTS} )?PASS(?:ED)?\b)"
    r"|\bwithout errors?(?= ?(?:$|[.,;!)]))"
    r"|(?<![\w.])0+ (?:ERROR|FAILURE|MISMATCH)\((?:e?s)\)"
    r"|\berror injection (?=test\b|case\b)"
    r"|\bno (?:ERR(?:OR)?S?|MISMATCH(?:ES)?)(?: detected| found)?(?= ?(?:$|[.,;!)]))"
    r"|\bno FAILURES?(?= ?(?:$|[.,;!)]))",
    re.I | re.M,
)
SAYS_FAIL = re.compile(
    r"\b(?:FAIL(?:ED|URE)?|ERROR|FATAL|MISMATCH)\b|(?-i:_FAIL(?:ED|URE)?\b|(?<!0 )(?<!NO )\bFAILS\b(?! ?[:=] ?0))"
    # A count of mistakes above zero, in either order: "3 errors", "failures = 2", "2 mismatched words", "errors found: 3".
    rf"|\b0*[1-9]\d* (?:{TESTS} )?(?:ERR(?:OR)?S?|FAILURES|FAILS|MISMATCHES|MISMATCHED|BAD)\b(?! ?[:=] ?0+\b)"
    r"|(?<![A-Za-z])BAD ?[:=] ?0*[1-9]"
    r"|(?<![A-Za-z])(?:ERRORS|ERRS|FAILURES|FAILS|MISMATCHES) ?[:=(] ?0*[1-9]"
    r"|(?<![A-Za-z])(?:ERRORS?|ERRS?|FAILURES?|FAILS?|MISMATCH(?:ES)?)[ _]"
    r"(?:(?:were|are|found|detected|seen|counted|reported|observed|count|cnt|total|in total|so far) ?)+[:=(]? ?0*[1-9]",
    re.I,
)
# A singular label identifies the failed item. Its index can legitimately be zero.
# Check it before removing zero counters such as "failed_tests=0" or "FAIL: 0".
INDEXED_FAILURE = re.compile(
    r"\b(?:ERR(?:OR)?|FAIL(?:ED|URE)?|MISMATCH(?:ED)?|MISCOMPARE|BAD)[ _]"
    r"(?:test|check|case|vector|testcase|assertion|scenario|word|bit|index)\b"
    r"|^ ?(?:ERR(?:OR)?|FAIL(?:ED|URE)?|MISMATCH|MISCOMPARE) 0+\b", re.I | re.M,
)
# Imported benches commonly print separate counters next to a PASS headline.
# A count must be an unambiguous integer zero. Unknown or overflowing values prove nothing.
FAIL_COUNT = re.compile(
    rf"(?<![a-z])(?:n|num|total|tests?)?(?:ERR(?:OR)?S?|FAIL(?:ED|URE)?S?|MISMATCH(?:ES|ED)?|MISCOMPARES?|BAD)(?:[ _]?(?:{TESTS}|count|cnt|total|found|detected|flag|words?|bits?))?"
    r"(?: ?[:=|] ?| (?=[-+0-9xz?]))(?P<count>[-+]?[\w.'?]+)"
    r"(?: ?(?:/|of) ?[1-9]\d*\b)?(?P<detail> ?(?:[,;] ?)?(?:[!=/]|of\b|got\b|expected\b))?",
    re.I,
)
# A diagnostic can follow a timestamp, a label or PASS on the same line.
# Match whole fields, leaving "PASS: 0 errors" and "PASS: detects mismatches" alone.
FAIL_FIELD = re.compile(
    r"(?:^ ?|[^\w\s] ?"
    r"|^[^\w\n]*(?:INFO |(?:test|case|vector) ?#?\d+ |(?:\d+(?:\.\d+)? ?[fpnum]?s|[1-9]\d*) )"
    r"|\bPASS(?:ED)?\b(?: ?[:=]? ?[1-9]\d*(?: ?/ ?[1-9]\d*)?)? "
    r"|(?:@ ?|\bt(?:ime)? ?= ?)\d+(?:\.\d+)?(?: ?[fpnum]?s)? )"
    r"(?:ERR(?:OR)?S?|FAILURES|FAILING|MISMATCH(?:ES|ED)|MISCOMPARES?|NG)\b"
    r"(?: ?[@#] ?\d| (?:at|in|on)\b| \w+ ?(?:=| \d)|[^\w\n]*$| ?(?:[\]})>,;|]|\bPASS(?:ED)?\b))",
    re.I | re.M,
)
# Short diagnostics can be indexed, qualified with an arbitrary signal name or
# printed after a simulator timestamp. A zero count has already been removed.
DIAGNOSTIC = re.compile(
    r"\b(?:ERR|MISCOMPARE|MISMATCHED|FAILING|NOK)\b|\bERR_\d+\b"
    r"|\b(?:bad|wrong|incorrect|unexpected) \w+ at \d+\b|\b(?:discrepancy|differs) at \d+\b"
    r"|\bmismatches \w+ at \d+\b", re.I,
)
# Each stage must account for the same nonempty, planned suite. Keep integer
# counts exact in both Python and Studio's JavaScript.
PROTOCOL = "SILICO_RESULT/1"
RESULT = re.compile(r"SILICO_RESULT PASS ([1-9][0-9]{0,14})/\1")
REVERSE_TOTAL = re.compile(rf"\bPASS(?:ED)?(?: {TESTS})? ?[:=] ?(\d+)[\s,;|]+(?:{TESTS} )?total(?: {TESTS})? ?[:=] ?(\d+)\b", re.I)
VALUE = r"[-+]?(?:0x[0-9a-f_]+|\d*'[s]?[bodh][0-9a-f_xz?]+|[0-9a-f]+|[xz])(?![\w'.])"
PAIR = re.compile(rf"\b(expected|exp|got|actual|received) ?[:=]? ?({VALUE})")
ASSIGNED_EXPECTATION = re.compile(
    rf"(?<![=<>!])= ?({VALUE}) ?(?:, ?|\( ?)(?:should be|expected) ?[:=]? ?({VALUE})"
)
FILE_FAILURE = re.compile(r"(?i)\b(?:invalid file descriptor|unable to open|not enough words in the file)\b")
# Weaker words. They also name what a test is about, so a line that states a pass for them does not count.
SAYS_WRONG = re.compile(
    r"(?-i:\b(?:TIMEOUT|TIME-OUT)\b(?! ?=)|\b(?:WRONG|INCORRECT)\b(?! ?[:=] ?0+\b))|\btimed[ -]out\b"
    r"|(?<!no )\btime-?out\b\W*(?:$|(?:at|after|waiting|while|before|on|in|reached|expired|occurred|hit)\b)"
    r"|\b(?:wrong|incorrect)\b.{0,200}\b(?:got|expected)\b|\b(?:got|expected)\b.{0,200}\b(?:wrong|incorrect)\b"
    r"|\b0*[1-9]\d* (?:\w+ )?(?:wrong|incorrect)(?= ?(?:$|[,;.!)]|(?:words?|bits?|bytes?|values?|results?|answers?|outputs?|samples?|checks?)\b))"
    r"|\b0*[1-9]\d* (?:timeouts?|violations?)(?= ?(?:$|[,;.!)]|(?:found|detected)\b))"
    r"|(?<![A-Za-z])(?:wrong|incorrect|timeouts|violations)(?: (?:found|detected|count|total))? ?[:=] ?0*[1-9]"
    r"|(?<!no )(?<!0 )(?<!zero )(?<!any )\b(?:errors|mismatches) (?:were )?(?:found|detected|occurred)\b(?! ?[:=(]? ?0+\b)"
    r"|\b(?:did not|didn't|never) (?:finish|complete|end|terminate)(?:e?d)?\b"
    r"|\b(?:simulation|testbench|test|run)(?: \w+)? (?:was )?abort(?:ed|ing)\b|^\W*abort(?:ed|ing)\b"
    r"|^\W*bad\b(?! ?[:=] ?0+\b)(?= ?(?:$|:|at\b|result\b|output\b))"
    r"|\bnot ok\b|\bunsuccessful(?:ly)?\b",
    re.I,
)
# Lines that only announce such a case, or say that it was wanted.
ABOUT = re.compile(r"\b(?:testing|checking|setting|configur\w+)\b|\bas (?:expected|intended|planned)\b|(?<![\w.])(?:0+|no|zero) (?:timeouts?|wrong|incorrect)\b", re.I)
# "PASS: a timeout is flagged" and "timeout test PASS" state a pass. "passed: 3, TIMEOUT" does not.
LEADS = re.compile(r"^\W*(?:[\w.#]+ ){0,3}?PASS(?:ED)? ?[:(–-](?! ?\d+ ?(?:$|[,;|/)]|of\b|out\b|TIMEOUT|WRONG))", re.I)
ENDS = re.compile(r"\bPASS(?:ED)?[\s.!)\]]*$", re.I)
# Words that hold PASS and say the opposite: "not passed", "0 tests passed", "passed: 0 of 9".
NOT_PASS = re.compile(
    rf"(?:\bnot|n't|\bcannot|\bnever|\bnone|\bwithout) (?:(?:all|every|each|any|of|the|a|yet|have|has|been|{TESTS}) )*PASS(?:ED)?\b", re.I
)
ZERO_PASS = re.compile(
    r"^ ?(?:0|no|zero) PASS(?:ED)?\b"
    rf"|(?:^|[:=,;(]) ?(?:0+|no|zero) {TESTS} PASS(?:ED)?\b"
    r"|\bPASS(?:ED)? ?[:=] ?(?:0+(?= ?(?:$|[,;/]|of\b))|(?:no|none|false)\b)"
    rf"|\b0+ ?{OF}\d+ (?:{TESTS} )?PASS(?:ED)?\b",
    re.I,
)
# PASS as a wish or a heading, not as a result.
WISH = re.compile(
    r"\b(?:expect(?:ed|ing|s)?|should|must|will|if|until|unless|want(?:ed|s)?|prints?|says?|wait(?:ing)? for) (?:(?:to|be|a|the|it|all|print|say|tests?) ){0,3}PASS(?:ED)?\b"
    r"|\bPASS (?:expected|if|criteri(?:a|on)|conditions?|thresholds?|limits?|marks?|through|filter)\b"
    r"|\b(?:first|second|third|low|high|band) pass\b|(?-i:\b[Pp]ass \d+ ?(?::|started|begins?|done|complete))",
    re.I,
)
# Passes counted against a total. "Test 3 of 5: PASS" and "[3/5] PASS" give the place of one test instead.
PLACE = re.compile(rf"(?:\b(?:test|case|check|step|vector|phase|scenario|testcase) ?#? ?|[#\[] ?)(\d+) ?{OF}(\d+)[\])]? ?[:-]? ?PASS(?:ED)?\b|^ ?(\d+) ?/ ?(\d+) ?: PASS(?:ED)?\b", re.I)
SHARES = (
    # Zero-failure fields may already have been stripped between these two counts.
    re.compile(rf"(?<![\w.])(\d+) (?:{TESTS} )?PASS(?:ED)?[ ,;|/(]+(\d+) TOTAL\b", re.I),
    re.compile(r"\bPASS(?:ED)? ?[:=]? ?(\d+)[ ,;|/]+(?:total|checked) ?[:=]? ?(\d+)\b", re.I),
    re.compile(rf"(?<![\w.])(\d+) (?:{TESTS} )?PASS(?:ED)? (?:out )?of (\d+)\b", re.I),
    re.compile(r"\bPASS(?:ED)? ?[:=] ?(\d+) ?\((?:out )?of (\d+)\)", re.I),
    re.compile(rf"(?<![\w.])(\d+) ?{OF}(\d+)[\])]? ?[:-]? ?(?:{TESTS} )?(?:(?:have|has|were|was|are|is) )?PASS(?:ED)?\b", re.I),
    re.compile(rf"\bPASS(?:ED)? ?(?:(?:{TESTS}|count) ?)?[:=(\[]? ?(\d+) ?{OF}(\d+)(?= ?(?:$|,(?! ?\d+ ?/)|[;.)\]|!]|{TESTS}\b))", re.I),
    re.compile(rf"\bPASS(?:ED)? ?[:=] ?(\d+) ?[,;|]? ?(?:{TESTS} )?total ?[:=]? ?(\d+)\b", re.I),
)  # fmt: skip
TOTALS = (
    re.compile(rf"\b(?:expected|planned) (\d+)(?: {TESTS})? ?[,;:]? ?(?:ran|executed) (\d+)\b", re.I),
    re.compile(r"\b(\d+) TOTAL[ ,;|/]+(\d+) PASS(?:ED)?\b", re.I),
    re.compile(rf"\b(?:{TESTS}|run) ?[:=]? ?(\d+)[ ,;|]+PASS(?:ED)? ?[:=]? ?(\d+)\b", re.I),
    re.compile(rf"(?<![\w.])(\d+) {TESTS}(?: (?:run|total|done|executed))? ?[,;:] ?(\d+) PASS(?:ED)?\b", re.I),
    re.compile(rf"\b(?:total ?(?:{TESTS} ?)?|{TESTS} (?:run|total|done|executed) ?|{TESTS} ?(?=[:=]))[:=]? ?(\d+)[\s,;|]+(?:(?:{TESTS}|number) )?PASS(?:ED)? ?[:=]? ?(\d+)\b", re.I),
    re.compile(rf"\b{TESTS}(?: (?:run|total|done|executed))? ?[:=] ?(\d+)[\s,;|]+(\d+) PASS(?:ED)?\b", re.I),
    re.compile(rf"(?<![\w.])(\d+) {TESTS}(?: (?:run|total|done|executed))?[\s,;:|]+PASS(?:ED)? ?[:=] ?(\d+)\b", re.I),
)
PERCENT = re.compile(
    rf"(?<![\w.])(\d+(?:\.\d+)?) ?% (?:of (?:the |all )?)?(?:{TESTS} )?PASS(?:ED)?\b"
    rf"|\bPASS(?:ED| rate)? ?[:=(]? ?(\d+(?:\.\d+)?) ?%(?= ?(?:$|[,;.)]|of\b|{TESTS}\b))",
    re.I,
)


class Stop(Exception):
    """A step that ends the work, with a message for the page."""


def save(**more):
    FOUND.update(more)
    part = OUT / "result.part"
    part.write_text(json.dumps(FOUND, allow_nan=False))
    part.replace(OUT / "result.json")


def run(*cmd, timeout=600, cwd=None, require_quiet_stderr=False):
    """One tool. Returns its exit code and what it printed, the end of it when it is long."""
    if LAYOUT_DEADLINE is not None:
        timeout = min(timeout, LAYOUT_DEADLINE - time.monotonic())
        if timeout <= 0:
            raise Stop("layout", "Layout time limit reached")
    with subprocess.Popen([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, errors="replace", cwd=cwd or OUT, start_new_session=True) as process:
        try:
            stdout, stderr = process.communicate(timeout=timeout)
            code = process.returncode
        except subprocess.TimeoutExpired:
            # A layout driver can leave workers writing into the next attempt's folder.
            # The new session confines the timeout to this tool and its children.
            try:
                os.killpg(process.pid, SIGKILL)
            except ProcessLookupError:
                pass
            stdout, stderr = process.communicate()
            code = None
    # A verdict belongs on stdout. Never concatenate a diagnostic onto a
    # partial line and accidentally create a passing record.
    if require_quiet_stderr and stderr and code == 0:
        code = 1
    text = stdout + ("\n" if stdout and not stdout.endswith("\n") and stderr else "") + stderr
    print(f"--- {' '.join(map(str, cmd))[:300]}\n{text[-6000:]}", flush=True)
    return code, text


def shown(text, most=60):
    """The lines for the page, without the folders of the container."""
    lines = [x.rstrip()[:300] for x in text.replace("/task/design/", "").replace("/task/", "").splitlines() if x.strip()]
    # A tool that repeats one complaint for every cell says it once.
    lines = [x for i, x in enumerate(lines) if x not in lines[max(0, i - 8) : i] or not re.search("error|warning", x, re.I)]
    return lines if len(lines) <= most else [*lines[: most // 2], f"… {len(lines) - most} lines …", *lines[-most // 2 :]]


def comparison_failed(line):
    """Compare reported values, including Verilog literals. Unknown bits cannot certify a match."""
    line = line.lower()
    # Also accept "q=7, expected 8" and "3+5=7 (should be 8)" as comparisons.
    if any(values_differ(pair) for pair in ASSIGNED_EXPECTATION.findall(line)):
        return True
    pairs = PAIR.findall(line)
    if len(pairs) != 2 or sum(field in ("expected", "exp") for field, _ in pairs) != 1:
        return False
    return values_differ([value for _, value in pairs])


def values_differ(values):
    words = [value.replace("_", "") for value in values]
    # A bare Verilog %h often prints no prefix, for example "expected 0f got 1f".
    bare = 16 if any(re.fullmatch(r"[-+]?[0-9a-f]*[a-f][0-9a-f]*", w) for w in words) else 10
    numbers = []
    for word in words:
        try:
            if "'" in word:
                literal = word.partition("'")[2].removeprefix("s")
                sign = -1 if word.startswith("-") else 1
                numbers.append(sign * int(literal[1:], {"b": 2, "o": 8, "d": 10, "h": 16}[literal[0]]))
            else:
                numbers.append(int(word, 16 if "0x" in word else bare))
        except ValueError:
            return True
    return numbers[0] != numbers[1]


def legacy_diagnostic(text):
    """Distinguish a reported fault from an unchecked legacy run. Never grant a pass."""
    text = re.sub(r"[^\S\n]+", " ", text)
    if INDEXED_FAILURE.search(text):
        return "fail"
    text = NO_FAIL.sub(" ", text)
    for m in FAIL_COUNT.finditer(text):
        if m["detail"] or not re.fullmatch(r"(?:0+|0x0+|\d+'[bodh]0+|none)\.?", m["count"], re.I):
            return "fail"
    text = re.sub(" +", " ", FAIL_COUNT.sub(" ", text))
    if SAYS_FAIL.search(text) or FAIL_FIELD.search(text) or DIAGNOSTIC.search(text) or FILE_FAILURE.search(text):
        return "fail"
    shares = {}
    counters = re.findall(r"\b(pass|test)_count ?[:=] ?([0-9]+)\b", text, re.I)
    if counters:
        counts = {key.lower(): int(n) for key, n in counters}
        if "pass" in counts and "test" in counts:
            shares.setdefault(counts["test"], []).append(counts["pass"])
    for total, count in (m.groups() for pattern in TOTALS for m in pattern.finditer(text)):
        shares.setdefault(int(total), []).append(int(count))
    for count, total in REVERSE_TOTAL.findall(text):
        shares.setdefault(int(total), []).append(int(count))
    for line in text.splitlines():
        if re.search(r"\bPASS(?:ED)? ?[:=] ?[xz?](?:\W|$)|\bincorrect (?:output|result|answer|value) (?:at|on)\b", line, re.I):
            return "fail"
        if comparison_failed(line):
            return "fail"
        line = PLACE.sub(" ", line)
        for one in (m for pattern in SHARES for m in pattern.finditer(line)):
            shares.setdefault(int(one[2]), []).append(int(one[1]))
        if any(float(a or b) < 100 for a, b in PERCENT.findall(line)):
            return "fail"
        leads = LEADS.search(line)
        line = WISH.sub(" ", ZERO_PASS.sub(" ", NOT_PASS.sub(" ", line)))
        if SAYS_WRONG.search(line) and not (leads or ENDS.search(line) or ABOUT.search(line)):
            return "fail"
    for total, counts in shares.items():
        # A running count that goes from 1 to the total is complete.
        if any(n != total for n in counts) and (len(counts) != total or counts != list(range(1, total + 1))):
            if any(counts):
                return "fail"
    return "silent"


def judged(text):
    """Only one exact machine record can pass. No other bench output is authoritative."""
    if RESULT.fullmatch(text.removesuffix("\n")):
        return "pass"
    if re.search(r"silico[ _-]?result", text, re.I):
        return "fail"
    try:
        return legacy_diagnostic(text)
    except (ValueError, OverflowError):
        return "fail"


def transcript(text, bench, dump, capped=False):
    """Remove at most one exact Icarus notice of each kind, before any UI truncation."""
    finish = re.compile(re.escape(str(bench)) + r":[1-9][0-9]*: \$finish(?:\([12]\))? called at [0-9]+ \([0-9]+[munpf]?s\)")
    opened = f"VCD info: dumpfile {dump} opened for output." if dump else None
    lines = []
    for line in text.removesuffix("\n").split("\n"):
        if finish and finish.fullmatch(line):
            finish = None
        elif line == opened:
            opened = None
        elif capped and line == f"WARNING: Dump file limit ({WAVE_LIMIT} bytes) exceeded.":
            capped = False
        else:
            lines.append(line)
    return "\n".join(lines)


def report(verdict, lines):
    """Persist the complete successful bench output. Diagnostics may be abbreviated."""
    row = dict(verdict=verdict, lines=lines)
    if verdict == "failure_before_timeout":
        return dict(row, verdict="fail", protocol=PROTOCOL, reason="testbench", timed_out=True)
    if verdict == "pass":
        match = RESULT.fullmatch(lines[0]) if len(lines) == 1 else None
        if not match:
            return dict(row, verdict="fail")
        row.update(protocol=PROTOCOL, checks=int(match[1]))
    elif verdict == "silent":
        row["reason"] = "missing_result"
    elif verdict == "fail":
        if lines[-1:] == ["SILICO_RESULT FAIL"]:
            row.update(protocol=PROTOCOL, reason="testbench")
        elif any("SILICO_RESULT" in line for line in lines):
            row["reason"] = "invalid_result"
    return row


RECEIPT_FIELDS = {"verdict", "protocol", "checks", "lines"}
MAPPED_FIELDS = RECEIPT_FIELDS | {"startup", "startup_results", "mixed", "output_test", "width_check"}


def certified(row, *, mapped=False):
    """Only fields produced by a successful run can accompany a pass.

    The mapped receipt accumulates its controls in stages. mapped_count checks
    that all of them are present before the result can authorize a layout.
    """
    allowed = MAPPED_FIELDS if mapped else RECEIPT_FIELDS
    if (not isinstance(row, dict) or row.keys() - allowed
            or row.get("verdict") != "pass" or row.get("protocol") != PROTOCOL
            or type(row.get("checks")) is not int or not 0 < row["checks"] < 10**15):
        return None
    n = row["checks"]
    return n if row.get("lines") == [f"SILICO_RESULT PASS {n}/{n}"] else None


MIXED_SEEDS = ("17", "73", "211")
OUTPUT_TRIALS = 64


def sampled_bits(width, widths):
    """Include control ports between wide buses. Fill the largest untested gaps first."""
    if width <= OUTPUT_TRIALS:
        return list(range(width))
    places = [0]
    for size in widths[:-1]:
        places.append(places[-1] + size)
    if len(widths) > OUTPUT_TRIALS:
        # Sample distinct ports even if a single bus takes most of the bits.
        return [places[i * (len(places) - 1) // (OUTPUT_TRIALS - 1)] for i in range(OUTPUT_TRIALS)]
    if places[-1] < width - 1 and len(places) < OUTPUT_TRIALS:
        places.append(width - 1)
    while len(places) < OUTPUT_TRIALS:
        a, b = max(zip(places, places[1:]), key=lambda pair: pair[1] - pair[0])
        places.append((a + b) // 2)
        places.sort()
    return places


def observed(probe, checks):
    """A positive control must pass unchanged and the bench must reject each fault."""
    if not isinstance(probe, dict) or not isinstance(probe.get("resets"), dict):
        return False
    resets = probe["resets"]
    fields = {"bits", "widths", "events", "resets", "baseline", "trials"}
    if resets:
        fields.add("last_active")
    if set(probe) != fields or any(
        not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z_][\w$]*", key) or
        type(level) is not int or level not in (0, 1) for key, level in resets.items()
    ):
        return False
    width, trials = probe["bits"], probe["trials"]
    if not valid_plan(width) or not checks or certified(probe["baseline"]) != checks or not isinstance(trials, list):
        return False
    widths, events = probe["widths"], probe["events"]
    if (not isinstance(widths, list) or not all(valid_plan(n) for n in widths) or sum(widths) != width
            or type(events) is not int or not 0 <= events < 2**31):
        return False
    if resets:
        last = probe["last_active"]
        if (not isinstance(last, dict) or set(last) != set(resets)
                or any(type(n) is not int or not 0 <= n <= events for n in last.values())):
            return False
    sampled = sampled_bits(width, widths)
    if len(trials) != len(sampled):
        return False
    names, used = set(), set()
    for index, row in zip(sampled, trials):
        expected = {"bit", "signal", "outcome", "delayed"} if events >= 4 else {"bit", "signal", "outcome"}
        if isinstance(row, dict) and "reset" in row:
            if not isinstance(row["reset"], str) or row["reset"] not in resets:
                return False
            expected.add("reset")
            used.add(row["reset"])
            if "also_reset" in row:
                others = row["also_reset"]
                if (not isinstance(others, list) or not others
                        or any(not isinstance(pin, str) or pin not in resets for pin in others)
                        or [row["reset"], *others] != sorted({row["reset"], *others})):
                    return False
                expected.add("also_reset")
                used.update(others)
        if (not isinstance(row, dict) or set(row) != expected
                or type(row["bit"]) is not int or row["bit"] != index or row["outcome"] != "rejected"
                or events >= 4 and row["delayed"] != "rejected"
                or not isinstance(row["signal"], str)
                or not re.fullmatch(r"[a-zA-Z_][\w$]*(?:\[-?\d+\])?", row["signal"])
                or row["signal"] in names):
            return False
        names.add(row["signal"])
    return used == set(resets)


def mapped_count(mapped):
    """Verify the technology cells, startup variations and testbench controls together."""
    n = certified(mapped, mapped=True)
    if (not n or mapped.get("startup") != {"0": "pass", "1": "pass"}
            or mapped.get("width_check") not in ("checked", "unavailable", "timeout")):
        return None
    mixed = mapped.get("mixed")
    if (not isinstance(mixed, dict) or set(mixed) != set(MIXED_SEEDS)
            or any(certified(row) != n for row in mixed.values()) or not observed(mapped.get("output_test"), n)):
        return None
    starts = mapped.get("startup_results")
    if isinstance(starts, dict) and set(starts) == {"0", "1"} and all(certified(r) == n for r in starts.values()):
        return n
    return None


def test_count(found):
    """The same nonzero number of checks completed on all unmodified simulations."""
    n = certified(found.get("simulation"))
    return n if n and n == mapped_count(found.get("gates")) else None


def valid_plan(n):
    return type(n) is int and 0 < n < 10**15


def matches_plan(result, job):
    """The job can independently require a total, even if a bench claims a smaller set is complete."""
    return "expected_checks" not in job or (valid_plan(job["expected_checks"]) and certified(result) == job["expected_checks"])


def routed_count(made):
    if made.get("gates") == "pass" and "gates_start" not in made:
        return certified(made.get("gate_result"))
    return None


def test_mark(sources):
    """Same identity as Studio's mark(), including a separately supplied check count."""
    if len(sources) != 1:
        raise Stop("simulate", "Expected one circuit source file.")
    job = {key: JOB[key] for key in ("top", "clock", "bench", "mhz", "period_ns", "kit")}
    if "expected_checks" in JOB:
        if not valid_plan(JOB["expected_checks"]):
            raise Stop("simulate", "Invalid number of planned checks.")
        job["expected_checks"] = JOB["expected_checks"]
    inputs = [p.read_bytes().decode() for p in (sources[0], TASK / "tb.v")]
    return hashlib.sha256(json.dumps([*inputs, job], sort_keys=True).encode()).hexdigest()


def test_digest(found):
    """Detect drift of the saved measurements when a layout or export reuses them."""
    data = {k: found.get(k) for k in ("test_mark", "simulation", "gates", "synthesis", "timing", "lint")}
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def matches_test(found, mark):
    return found.get("test_mark") == mark and found.get("test_sha256") == test_digest(found)


def layout_digest(found):
    """Tie the routed measurements and any repair to the test they reused."""
    data = {k: found.get(k) for k in ("test_sha256", "layout", "attempt", "repair", "repair_error",
                                      "first_layout", "second_layout", "chosen_attempt")}
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def read_result(path):
    """A repeated key must not hide an earlier verdict or number."""
    def unique(pairs):
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError("Repeated key in test result")
        return data

    data = json.loads(path.read_bytes().decode(), object_pairs_hook=unique)
    if not isinstance(data, dict):
        raise ValueError("Invalid test result")
    json.dumps(data, allow_nan=False)
    return data


WAVE_LIMIT = 20_000_000


def code_only(source):
    return re.sub(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"', ' ', source, flags=re.S)


def remaps_source(source):
    """Port warnings must retain the name of the file that contains the connection."""
    return bool(re.search(r"`line\b", code_only(source)))


def has_dump(source):
    """A bench may request a dump without specifying a filename."""
    return bool(re.search(r"\$dump(?:vars|file)\b", code_only(source)))


def wave_notice(text, work, capture, automatic):
    """Ignore a dump notice only if the corresponding regular file was created."""
    notice = re.search(r"^VCD info: dumpfile ((?:\./)?[^/\r\n\x00]+) opened for output\.$", text, re.M)
    if not notice:
        return None, False
    name = notice[1]
    path = work / name
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_size:
            return None, False
        capped = automatic and name == "wave.vcd" and info.st_size >= WAVE_LIMIT
        if capture and info.st_size <= 60_000_000:
            path.replace(OUT / "wave.vcd")
        return name, capped
    except (OSError, ValueError):
        return None, False


def simulate(name, sources, waves=False, activity=None):
    """Compile the testbench with these sources and run it. Returns a verdict and the lines it printed."""
    extra = []
    automatic = waves and not any(has_dump(p.read_text()) for p in (TASK / "tb.v", *sources))
    if automatic:
        # The signals of the testbench, unless it already writes a file of its own.
        (OUT / "dump.v").write_text(
            f'module silico_dump; initial begin $dumpfile("wave.vcd"); $dumplimit({WAVE_LIMIT}); $dumpvars(1, {JOB["bench"]}); end endmodule\n'
        )
        extra = ["-s", "silico_dump", OUT / "dump.v"]
    code, text = run("iverilog", "-g2012", "-Wimplicit", "-Wportbind", "-s", JOB["bench"],
                     "-o", OUT / name, *extra, TASK / "tb.v", *sources)
    if code != 0:
        return "compile", shown(text)
    # A typo in the bench can leave the real wire disconnected in every simulation.
    # Check only the submitted files, not warnings in the technology library.
    wiring = [line for line in text.splitlines()
              if (line.startswith(str(TASK) + "/") and re.search(r"implicit definition of wire|dangling input port", line, re.I))
              or (line.startswith(str(TASK / "tb.v") + ":") and re.search(r"\bPort [0-9]+ .*expects [0-9]+ bit", line, re.I))]
    if wiring:
        return "wiring", shown("\n".join(wiring))
    # The source can mention the circuit in a disabled preprocessor or generate branch.
    # Require an elaborated module instance in the Icarus program that vvp will actually run.
    scope = re.compile(rb'^S_\S+ \.scope module, "[^"]+" "' + re.escape(TOP.encode()) + rb'" ')
    with (OUT / name).open("rb") as program:
        if not any(scope.search(line) for line in program):
            return "inactive", ["The selected testbench did not instantiate the circuit."]
    return exercise(name, capture=waves, automatic=automatic, activity=activity)


def exercise(name, *, capture=False, automatic=False, args=(), timeout=90, fault=False, activity=None):
    """Run a compiled bench with independent scratch files for every trial."""
    # Relative files created by a previous stage must not change this one.
    # -N also makes $stop fail instead of treating it as successful $finish.
    with tempfile.TemporaryDirectory(dir=OUT) as private:
        work = Path(private) / "simulation"
        work.mkdir()
        # A bench can report a mismatch and then leave a free-running clock.
        # Flush each message so killing the simulator preserves the failure.
        code, text = run("vvp", "-i", "-N", OUT / name, *args, timeout=timeout, cwd=work, require_quiet_stderr=True)
        dump, capped = wave_notice(text, work, capture, automatic)
        if activity is not None and code == 0:
            path = work / "__silico_events.txt"
            try:
                status = path.lstat()
                if stat.S_ISREG(status.st_mode) and status.st_nlink == 1 and 0 < status.st_size <= 12 * (1 + OUTPUT_TRIALS):
                    values = path.read_text(encoding="ascii").splitlines()
                    if values and all(re.fullmatch(r"[0-9]{1,10}", v) and int(v) < 2**31 for v in values):
                        activity["events"] = int(values[0])
                        if len(values) > 1:
                            activity["last_active"] = [int(v) for v in values[1:]]
            except (OSError, UnicodeError):
                pass
    raw = transcript(text, TASK / "tb.v", dump, capped)
    lines = shown(raw)
    if code is None:
        # A timeout can never certify a pass or count as a detected fault.
        if not fault and "SILICO_RESULT FAIL" in raw.split("\n"):
            return "failure_before_timeout", lines
        return "endless", lines
    if fault:
        # A compiler error, timeout, unexpected exit or missing marker is not a detection.
        markers = [line for line in raw.split("\n") if "SILICO_RESULT" in line]
        if not code and markers == ["SILICO_RESULT FAIL"] and raw.split("\n")[-1] == markers[0]:
            return "rejected", lines
        return "missed" if not code and RESULT.fullmatch(raw) else "inconclusive", lines
    return "fail" if code or raw.endswith("\n") else judged(raw), lines


def gates(name, netlist):
    """Run the actual mapped cells unmodified, including their unknown startup behaviour."""
    # Keep library switches out of the testbench's preprocessor context.
    # Icarus reads the files in order in the same compilation unit.
    switches = OUT / "cell_switches.v"
    switches.write_text("`define FUNCTIONAL\n`define UNIT_DELAY #0.01\n")
    return report(*simulate(name, [netlist, switches, *KIT["models"]]))


def connected_outputs(program):
    """Direct connections from an elaborated output to a bench wire in Icarus.

    Compare driver IDs rather than assuming that a bench uses the port name.
    Never infer a connection from a truncated argument or a source comment.
    """
    scope = re.compile(r'^S_\S+ \.scope (\w+), "[^"]+" "([^"]+)"')
    port = re.compile(r'^\s*\.port_info \d+ /OUTPUT (\d+) "([^"]+)";')
    signal = re.compile(r'^(\S+) \.(net|var|alias)\S* "([^"]+)", -?\d+ -?\d+(?:, (\S+?))?;')
    module, outputs, drivers, wires = None, {}, set(), {}
    for line in program:
        if line.startswith("S_"):
            match = scope.match(line)
            module = match[2] if match and match[1] == "module" else None
            outputs = {}
        elif module == TOP and (match := port.match(line)):
            outputs[match[2]] = int(match[1])
        elif module in (TOP, JOB["bench"]) and (match := signal.match(line)):
            ident, kind, name, source = match.groups()
            if module == TOP and name in outputs:
                drivers.add((source or ident, outputs[name]))
            elif module == JOB["bench"] and kind != "var" and source:
                wires[name] = source
    widths = dict(drivers)
    return {(name, widths[source]) for name, source in wires.items() if source in widths}


def narrowed_outputs(sources):
    """A full-width idle check can hide a truncated task argument at every active check.

    This is an additional diagnostic. Some Icarus benches cannot be elaborated
    by Verilator. Neither incomplete lint output nor an unrelated loop counter
    is evidence that the measured output was truncated.
    """
    code, text = run("verilator", "--lint-only", "--timing", "-Wno-fatal", "--top-module",
                     JOB["bench"], TASK / "tb.v", *sources, timeout=30)
    pattern = re.compile(r"^%Warning-WIDTHTRUNC: " + re.escape(str(TASK / "tb.v"))
                         + r":(\d+):\d+: Operator (?:TASK|FUNC)REF .*? expects (\d+) bits? on the Function Argument,"
                         + r" but Function Argument's VARREF '([\w$]+)' generates (\d+) bits?\.", re.M)
    warnings = pattern.findall(text)
    if warnings:
        with (OUT / "sim").open(errors="replace") as program:
            outputs = connected_outputs(program)
        narrow = [f"tb.v:{line}: The helper takes {small} bits of the {wide}-bit circuit output {name}."
                  for line, small, name, wide in warnings if (name, int(wide)) in outputs and int(small) < int(wide)]
        if narrow:
            return "truncated", narrow[:20]
    return ("timeout" if code is None else "unavailable" if code else "checked"), []


def check_startup(mapped):
    """A loose != comparison can miss X. Repeat the bench on two independent copies
    of the generic gates, with unknown initial state and undefined bits resolved by Yosys.
    Changing the initial values in a PDK primitive alone can still leave its outputs X.
    """
    if mapped["verdict"] != "pass":
        return mapped
    starts, results = {}, {}
    for value in "01":
        row = report(*simulate(f"sim_start{value}", [OUT / f"start{value}.v"]))
        results[value] = row
        verdict, lines = row["verdict"], row["lines"]
        if verdict == "pass" and certified(row) != certified(mapped):
            verdict = "different check count"
        starts[value] = verdict
        if verdict != "pass":
            reason = f"The test on generic gates with startup {value} returned {verdict}."
            if verdict in ("fail", "silent"):
                reason += " Check reset and use !== for comparisons."
            return dict(verdict="fail", lines=[reason, *lines], mapped="pass", startup=starts, startup_results=results)
    return dict(mapped, startup=starts, startup_results=results)


def reset_masks(ports, cells=None, taps=None):
    """Find reset pins for individual output bits, with the asserted level at the port.

    An asynchronous reset can have any name. Yosys can implement ordinary logic
    with a synchronous reset cell, so require a reset name in that case. Use the
    name as a fallback for reset muxes that lack a dedicated cell pin.
    """
    inputs = {p["bits"][0]: name for name, p in ports.items()
              if p["direction"] == "input" and len(p["bits"]) == 1}
    named = {}
    for name in inputs.values():
        word = name.lower().removesuffix("_i").removesuffix("_in")
        match = re.search(r"(?:^|_)(n_?)?(?:[as]?(?:rst|reset|clr|clear|por)|[ph]reset(?=_?n))"
                          r"(?:_a?sync)?(_?[nbl]i?)?$", word)
        if match:
            named[name] = int(not (match[1] or match[2]))
    links, pins, registers, drivers = {}, [], set(), {}
    clocks, stages = {}, {}
    for cell in (cells or {}).values():
        kind, nets = cell["type"], cell["connections"]
        if "Y" in nets:
            drivers[nets["Y"][0]] = [b for key, bits in nets.items() if key != "Y" for b in bits]
        if kind in ("$_NOT_", "$_BUF_"):
            links[nets["Y"][0]] = nets["A"][0], kind == "$_NOT_"
        if kind.startswith(("$_DFF", "$_SDFF", "$_ALDFF")):
            registers.update(nets.get("Q", []))
            if nets.get("C") and (edge := re.match(r"\$_S?DFF(?:C?E)?_([PN])", kind)):
                for q in nets.get("Q", []):
                    clocks[q] = nets["C"][0], edge[1]
                    if re.fullmatch(r"\$_DFF(?:_[PN]|E_[PN][PN])_", kind) and nets.get("D"):
                        stages[q] = nets["D"][0]
                        drivers[q] = nets["D"] + nets.get("E", [])
        match = re.fullmatch(r"\$_(S?)DFF(?:C?E)?_[PN]([PN])[01][PN]?_", kind)
        if match:
            pins.append((nets["R"][0], int(match[2] == "P"), bool(match[1]), nets.get("Q", [])))
            for q in nets.get("Q", []):
                # A register cleared by reset may also carry ordinary data.
                # A reset synchronizer has no such input in its data path.
                drivers[q] = [b for key, bits in nets.items() if key not in ("Q", "C") for b in bits]

    def trace(bit):
        seen, polarity = set(), 0
        while bit in links and bit not in seen:
            seen.add(bit)
            bit, invert = links[bit]
            polarity ^= invert
        return bit, polarity

    def reset_inputs(bit):
        # A synthesized synchronous clear can be a valid/data mux in
        # disguise. For example, gating inversion on rst_n & valid would
        # miss a correct comparison one cycle after a short valid pulse.
        # A reset passed through plain flops is still a reset. Feedback,
        # even when driven only by a reset and clock, can be a counter.
        pending, active, seen, names, data = [(bit, False)], set(), set(), set(), False
        while pending:
            current, leaving = pending.pop()
            if leaving:
                active.remove(current)
                seen.add(current)
                continue
            if current in seen or current in ("0", "1"):
                continue
            if current in active:
                data = True
            elif inputs.get(current) in named:
                names.add(inputs[current])
            elif current in drivers:
                active.add(current)
                pending.append((current, True))
                pending.extend((source, False) for source in drivers[current])
            else:
                data = True
        return names, data

    by_q, senses, indirect, inherited = {}, {}, {}, set(named)
    for bit, high, synchronous, outputs in pins:
        bit, invert = trace(bit)
        name = inputs.get(bit)
        if name and (not synchronous or name in named):
            senses.setdefault(name, set()).add(high ^ invert)
            by_q.update(dict.fromkeys(outputs, name))
        elif not name and taps is not None and type(bit) is int:
            # Observe pure reset combinations and synchronized releases.
            # With mixed synchronous logic, mask only the reset inputs. A
            # valid signal must not suppress the fault on the output cycle.
            if bit not in indirect:
                indirect[bit] = reset_inputs(bit)
            names, data = indirect[bit]
            if synchronous and (not names or data):
                if names:
                    mask = next(iter(names)) if len(names) == 1 else tuple(sorted(names))
                    inherited.add(mask)
                    by_q.update(dict.fromkeys(outputs, mask))
            else:
                alias = f"internal_reset_{bit}"
                while alias in ports:
                    alias += "_"
                taps[alias] = bit
                if names and not data:
                    inherited.add(alias)
                senses.setdefault(alias, set()).add(high ^ invert)
                by_q.update(dict.fromkeys(outputs, alias))
    # A full-width check during reset can hide a sliced comparison in
    # operation. Propagate a probe mask only when every data path to a
    # pipeline stage comes from one recognized reset and clock edge.
    # This also handles a sum of two registered values, and an enable
    # that holds a stage. It says nothing about the initial value of Q.
    # Synthesis can reduce "if (reset) valid <= 0; else valid <= 1"
    # to a plain flop with the release level on D. Keep the same active
    # window for that output as for the data, even with a long reset tail.
    for q, data in stages.items():
        name = inputs.get(trace(data)[0])
        if name in named:
            by_q[q] = name
    domains = {q: (name, clocks[q]) for q, name in by_q.items() if name in inherited and q in clocks}
    sources = {out: set(bits) - {"0", "1"} for out, bits in drivers.items() if out not in registers}
    sources.update({q: {data} for q, data in stages.items()})
    following = {}
    for out, bits in sources.items():
        for bit in bits:
            following.setdefault(bit, []).append(out)
    pending = list(domains)
    while pending:
        source = pending.pop()
        name, clock = domain = domains[source]
        for out in following.get(source, ()):
            if out in domains or any(domains.get(bit) != domain for bit in sources[out]):
                continue  # mixed domains, primary inputs and cycles remain unknown
            if out in stages and clocks[out] != clock:
                continue
            by_q[out] = name
            domains[out] = domain
            pending.append(out)
    levels = {name: next(iter(values)) for name, values in senses.items() if len(values) == 1}
    levels.update({k: v for k, v in named.items() if k not in senses})
    common = next(iter(named)) if len(named) == 1 else None
    masks = []
    for port in ports.values():
        if port["direction"] != "output":
            continue
        bits = [trace(b)[0] for b in port["bits"]]
        # A constant high half (e.g. a truncated multiplier) loses its flops
        # during synthesis. Use the same reset as the rest of that port.
        peers = {by_q[b] for b in bits if b in by_q}
        fallback = next(iter(peers)) if len(peers) == 1 else common
        for b in bits:
            # An unrelated internal bit counter can be reset by chip select.
            # It must not suppress a check of the unreset data register.
            pin = by_q.get(b, None if b in registers else fallback)
            if isinstance(pin, tuple) and all(key in levels for key in pin):
                masks.append([(key, levels[key]) for key in pin])
            else:
                masks.append((pin, levels[pin]) if pin in levels else None)
    return masks


def expose_resets(taps):
    """Add read-only observation ports to a copy of the generic circuit only."""
    data = json.loads((OUT / "structure.json").read_bytes())
    module = data["modules"][TOP]
    for name, bit in taps.items():
        if name in module["netnames"]:
            raise ValueError("An internal reset name conflicts with a circuit signal.")
        module["ports"][name] = dict(direction="output", bits=[bit])
        module["netnames"][name] = dict(hide_name=0, bits=[bit], attributes={})
    (OUT / "observed.json").write_text(json.dumps(data))
    (OUT / "observed.ys").write_text(f"read_json {OUT}/observed.json\n"
                                      f"rename -top __silico_original_{TOP}\n"
                                      f"write_verilog -noattr {OUT}/observed.v\n")
    code, _ = run("yosys", "-Q", "-T", "-s", OUT / "observed.ys", timeout=30)
    if code != 0:
        raise ValueError("Could not observe the internal reset signals.")
    return OUT / "observed.v"


def output_wrapper(ports, masks=None, taps=()):
    """Recreate the synthesized port boundary. Insert the XOR only on the way out.

    The circuit keeps its internal feedback. A single compiled program runs first
    with no fault, then once for each selected bit. Index zero is the least
    significant bit of the first output in Yosys port order.
    """
    prefix = "__silico_check_"
    while any(name.startswith(prefix) for name in ports):
        prefix += "_"
    selector, events, delay, handle = (prefix + part for part in ("bit", "events", "after", "file"))
    # A full-width comparison in reset can otherwise hide a truncated helper,
    # even with a long initial reset or another reset at the end of the bench.
    released = prefix + "released"
    enabled = f"{events} >= {delay} && ({delay} == 0 || {released})"
    declarations, connections, body, labels = [], [], [], {}
    count = 0
    for name, port in ports.items():
        direction, width = port["direction"], len(port["bits"])
        if not width or direction not in ("input", "output") or not re.fullmatch(r"[a-zA-Z_][\w$]*", name):
            raise ValueError("The output test needs ordinary input and output ports.")
        span = f"[{width - 1}:0]"
        signed = "signed " if port.get("signed") else ""
        declarations.append(f"{direction} wire {signed}{span} {name}")
        wire = name
        if direction == "output":
            wire = prefix + "raw_" + name
            body += [f"wire {span} {wire};",
                     f"assign {name} = ({enabled} && {selector} >= {count} && {selector} < {count + width})"
                     f" ? {wire} ^ ({width}'d1 << ({selector} - {count})) : {wire};"]
            labels[count] = (name, width, port.get("offset", 0), port.get("upto", 0))
            count += width
        connections.append(f".{name}({wire})")
    if not count:
        raise ValueError("The circuit has no output bits to test.")
    trials, groups = [], {}
    for index in sampled_bits(count, [label[1] for label in labels.values()]):
        start = max(key for key in labels if key <= index)
        name, width, offset, upto = labels[start]
        position = index - start
        bit = offset + (width - 1 - position if upto else position)
        signal = name if width == 1 and not offset else f"{name}[{bit}]"
        trials.append(dict(bit=index, signal=signal))
        if masks and masks[index]:
            pairs = mask_pairs(masks[index])
            trials[-1]["reset"] = pairs[0][0]
            if len(pairs) > 1:
                trials[-1]["also_reset"] = [pin for pin, _ in pairs[1:]]
            groups.setdefault(pairs, []).append(str(index))
    for pin in taps:
        connections.append(f".{pin}({pin})")
    if groups:
        decoder = [f"reg {released};", f"always @* case ({selector})"]
        for pairs, selectors in groups.items():
            condition = " && ".join(f"({pin} === 1'b{1-level})" for pin, level in pairs)
            decoder.append(f"  {', '.join(selectors)}: {released} = {condition};")
        decoder += [f"  default: {released} = 1'b1;", "endcase"]
    else:
        decoder = [f"wire {released} = 1'b1;"]
    # Measure changes at the external inputs in the passing run. This works
    # for clocked and combinational designs without guessing the time unit.
    inputs = [key for key, port in ports.items() if port["direction"] == "input"]
    # Independently reset outputs can finish their useful work at different
    # times. Measure the last input event outside each reset in the reference.
    domains = list(dict.fromkeys(pair for pairs in groups for pair in pairs))
    counters = [prefix + f"last_{i}" for i in range(len(domains))]
    measure = []
    if inputs:
        measure = [f"always @({' or '.join(inputs)}) begin", f"  {events} = {events} + 1;"]
        for (pin, level), counter in zip(domains, counters):
            measure.append(f"  if ({pin} === 1'b{1-level}) {counter} = {events};")
        measure.append("end")
    text = [f"module {TOP}({', '.join(declarations)});", f"integer {selector}, {delay}, {handle};",
            *(f"wire {pin};" for pin in taps), *(f"integer {c} = 0;" for c in counters),
            f"integer {events} = 0;", *decoder, *measure,
            f'initial if (!$value$plusargs("silico_flip=%d", {selector})) {selector} = -1;',
            f'initial if (!$value$plusargs("silico_after=%d", {delay})) {delay} = 0;',
            f"final if ({selector} == -1) begin",
            f'  {handle} = $fopen("__silico_events.txt", "w");',
            *(f'  $fdisplay({handle}, "%0d", {c});' for c in [events, *counters]),
            f'  $fclose({handle}); end',
            *body, f"__silico_original_{TOP} {prefix}dut({', '.join(connections)});", "endmodule"]
    return "\n".join(text) + "\n", count, trials


def mask_pairs(mask):
    """Keep the original single-pin form for the ordinary case."""
    return tuple(mask) if isinstance(mask, list) else (mask,)


def output_test(ports, checks, cells=None):
    """A passing transcript alone cannot tell whether a comparison drops high bits."""
    try:
        taps = {}
        masks = reset_masks(ports, cells, taps)
        taps = {pin: bit for pin, bit in taps.items() if any(mask and mask[0] == pin for mask in masks)}
        original = expose_resets(taps) if taps else OUT / "original.v"
        wrapper, count, trials = output_wrapper(ports, masks, taps)
        resets = dict(pair for t in trials if "reset" in t for pair in mask_pairs(masks[t["bit"]]))
    except ValueError as exc:
        return {"error": str(exc)}
    boundary = OUT / "boundary.v"
    boundary.write_text(wrapper)
    activity = {}
    baseline = report(*simulate("sim_output", [boundary, original], activity=activity))
    widths = [len(port["bits"]) for port in ports.values() if port["direction"] == "output"]
    limits = activity.pop("last_active", [])
    result = dict(bits=count, widths=widths, resets=resets, baseline=baseline, trials=[], **activity)
    if len(limits) != len(resets):
        return dict(result, error="Could not measure activity for each reset.")
    if limits:
        result["last_active"] = dict(zip(resets, limits))
    if baseline["verdict"] == "endless":
        result["timeout"] = dict(phase="reference")
    if certified(baseline) != checks or "events" not in activity:
        return result
    result["trials"] = trials
    phases = ["outcome"]
    if activity["events"] >= 4:
        phases.append("delayed")
    for phase in phases:
        deadline = time.monotonic() + 90
        for i, trial in enumerate(trials):
            remaining = deadline - time.monotonic()
            if remaining > 0:
                args = (f"+silico_flip={trial['bit']}",)
                if phase == "delayed":
                    last = result.get("last_active", {})
                    end = min(last.get(pin, activity["events"])
                              for pin in (trial.get("reset"), *trial.get("also_reset", ())))
                    args += (f"+silico_after={max(1, end // 4)}",)
                trial[phase], _ = exercise("sim_output", args=args, timeout=min(remaining, 15), fault=True)
            if remaining <= 0 or trial[phase] == "endless":
                result["timeout"] = dict(phase=phase, finished=i, total=len(trials))
                if remaining >= 15:
                    result["timeout"]["signal"] = trial["signal"]
                return result
        if any(t[phase] != "rejected" for t in trials):
            break
    return result


def check_bench(mapped, module):
    """Try mixed register starts, then require a negative control for the comparisons."""
    checks = certified(mapped, mapped=True)
    if not checks:
        return mapped
    mixed = {}
    for seed in MIXED_SEEDS:
        row = report(*simulate(f"sim_mixed{seed}", [OUT / f"mixed{seed}.v"]))
        mixed[seed] = row
        if certified(row) != checks:
            if row["verdict"] == "endless":
                return dict(mapped, verdict="fail", reason="mixed_timeout", mixed=mixed,
                            lines=[f"The mixed startup test with seed {seed} timed out after 90 seconds."])
            return dict(mapped, verdict="fail", reason="mixed_start", mixed=mixed,
                        lines=[f"The generic gates failed with mixed startup seed {seed}.", *row["lines"]])
    probe = output_test(module["ports"], checks, module.get("cells"))
    result = dict(mapped, mixed=mixed, output_test=probe)
    if not observed(probe, checks):
        missed = [r["signal"] for r in probe.get("trials", []) if "missed" in (r.get("outcome"), r.get("delayed"))]
        if "timeout" in probe:
            limit = probe["timeout"]
            phase = "Delayed" if limit["phase"] == "delayed" else "Initial"
            if limit["phase"] == "reference":
                reason = "The reference run for the output test timed out after 90 seconds."
            elif "signal" in limit:
                reason = f"{phase} inversion of {limit['signal']} timed out after 15 seconds."
            else:
                reason = f"{phase} output test reached its time limit after {limit['finished']} of {limit['total']} bits."
        elif missed:
            delayed = all(t.get("outcome") == "rejected" for t in probe["trials"])
            reason = ("The testbench missed these changes in the second round. Check them again later in the test: "
                      if delayed else "The testbench passed with inverted outputs: ") + ", ".join(missed)
        elif probe.get("error"):
            reason = probe["error"]
        elif certified(probe.get("baseline")) != checks:
            reason = probe.get("error") or "The reference run for the output test did not pass the same checks."
        elif "events" not in probe:
            reason = "The reference run did not record input activity."
        else:
            reason = "The testbench must finish with SILICO_RESULT FAIL when an output is inverted."
        return dict(result, verdict="fail", reason="output_test", lines=[reason])
    return result


def liberty(corner):
    path = OUT / f"{corner}.lib"
    if not path.exists():
        path.write_bytes(gzip.open(KIT[corner]).read())
    return path


def conflicting_drivers(code, text):
    return code == "MULTIDRIVEN" and "multiple combinational drivers" in text


def lint(sources):
    _, text = run("verilator", "--lint-only", "-Wall", "-Wno-DECLFILENAME", "-Wno-EOFNEWLINE", "--top-module", TOP, *sources)
    notes = re.findall(r"^%(?:Warning|Error)-?(\w*): ([^\n]+)", text.replace("/task/design/", ""), re.M)
    # Constant folding can hide two assignments from Yosys. Keep this finding
    # even if many unrelated warnings precede it in the human-readable list.
    conflicts = [what[:300] for code, what in notes if conflicting_drivers(code, what)]
    return [dict(code=code, text=what[:300]) for code, what in notes if "Exiting due" not in what][:20], conflicts


def synthesize(sources):
    lib = liberty("typical")
    (OUT / "synth.ys").write_text(
        "\n".join(f"read_verilog -sv {s}" for s in sources)
        + f"""
hierarchy -check -top {TOP}
setattr -mod -unset keep_hierarchy
setattr -unset keep_hierarchy
synth -top {TOP} -flatten
write_json {OUT}/structure.json
tee -o {OUT}/latches.txt select -list t:$_DLATCH*
dfflibmap -liberty {lib}
abc -liberty {lib} -D {round(PERIOD * 1000)}
opt_clean -purge
tee -q -o {OUT}/stat.json stat -json -liberty {lib}
write_verilog -noattr {OUT}/netlist.v
design -reset
read_json {OUT}/structure.json
setattr -unset init w:*
setundef -init -undriven -zero
write_verilog -noattr {OUT}/start0.v
design -reset
read_json {OUT}/structure.json
setattr -unset init w:*
setundef -init -undriven -one
write_verilog -noattr {OUT}/start1.v
design -reset
read_json {OUT}/structure.json
rename -top __silico_original_{TOP}
write_verilog -noattr {OUT}/original.v
"""
        + "".join(f"""
design -reset
read_json {OUT}/structure.json
setattr -unset init w:*
setundef -init -undriven -random {seed}
write_verilog -noattr {OUT}/mixed{seed}.v
""" for seed in MIXED_SEEDS)
    )
    code, text = run("yosys", "-Q", "-T", "-s", OUT / "synth.ys")
    # Without an exit code the tool ran out of time.
    if code != 0:
        lines = [x for x in text.splitlines() if "ERROR" in x] or text.splitlines()[-6:]
        raise Stop("synthesis", "\n".join(shown("\n".join(lines))))
    # A test may never look at a floating output, or may drive both conflicting
    # sources identically. Check the original synthesis warnings before mapping
    # can discard one driver. Leave loops to the separate timing diagnosis.
    drivers = [line for line in text.splitlines() if line.startswith("Warning:")
               and re.search(r"used but has no driver|multiple conflicting drivers|driver-driver conflict|drivers conflicting with a constant", line, re.I)]
    if drivers:
        raise Stop("synthesis", "\n".join(shown("\n".join(drivers))))
    stat = json.loads((OUT / "stat.json").read_text())["design"]
    kinds = stat.get("num_cells_by_type", {})
    flops = sum(n for kind, n in kinds.items() if re.search(r"_s?dfs?[rsb]?|_s?dfx|_s?edf|_dlh|_dll", kind))
    latches = [x.split("/")[-1] for x in (OUT / "latches.txt").read_text().splitlines() if "/" in x]
    cells = int(stat["num_cells"])
    return dict(area_um2=round(float(stat["area"]), 2) if cells else 0, cells=cells, flops=flops, latches=latches[:12])


def clock_coverage(module):
    """Trace clock pins before library mapping, where Yosys still identifies each primitive.

    STA can propagate the primary clock through a bypass mux, hiding a second path
    through a divider. Check every input of the logic driving a clock. Only a
    direct or inverted primary clock is covered by this single-clock flow.
    """
    clocks = []
    drivers = {}
    for cell in module["cells"].values():
        kind, pins = cell["type"], cell["connections"]
        seq = kind.startswith(("$_DFF", "$_SDFF", "$_ADFF", "$_ALDFF", "$_DLATCH", "$_SR_"))
        if seq:
            clocks.extend(pins.get("C", pins.get("E", [None])))
        inputs = [b for p, bits in pins.items() if cell["port_directions"][p] == "input" for b in bits]
        for p, bits in pins.items():
            if cell["port_directions"][p] == "output":
                for bit in bits:
                    drivers[bit] = (seq, kind, inputs)
    roots = set(module["ports"].get(CLOCK, {}).get("bits", []))
    if len(roots) != 1:
        roots.clear()  # Each bit of a vector can be a different clock.
    generated = gated = 0
    for pin, count in Counter(clocks).items():
        todo, seen = [pin], set()
        derived = complex_path = False
        while todo:
            bit = todo.pop()
            if bit in seen or bit in roots:
                continue
            seen.add(bit)
            if bit not in drivers:
                complex_path = True
                continue
            seq, kind, inputs = drivers[bit]
            if seq:
                derived = True
                break
            if kind not in ("$_NOT_", "$_BUF_"):
                complex_path = True
            todo.extend(inputs)
        if derived:
            generated += count
        elif complex_path:
            gated += count
    return dict(generated=generated, gated=gated)


def timing():
    """Slack and the shortest clock period in each corner, with the slowest path of the slow one."""
    corners = {}
    clock = f"[get_ports {{{CLOCK}}}]" if CLOCK else ""
    for corner in ("slow", "typical"):
        (OUT / "sta.tcl").write_text(f"""
read_liberty {liberty(corner)}
read_verilog {OUT}/netlist.v
link_design {TOP}
proc rules {{p}} {{
  create_clock -name clk -period $p {clock}
  set ins [all_inputs -no_clocks]
  # The same shares as the layout: inputs arrive, and outputs must be ready, a fifth of the period away from the edge.
  set margin [expr 0.2 * $p]
  if {{[llength $ins]}} {{ set_input_delay $margin -clock clk $ins }}
  set_output_delay $margin -clock clk [all_outputs]
}}
rules {PERIOD}
puts "METRIC setup [sta::worst_slack -max]"
puts "BEGIN path"
report_checks -path_delay max -format full -digits 4
puts "END path"
puts "BEGIN setup"
check_setup -verbose
puts "END setup"
set low 0.0
set high 1000.0
# The slowest clock accepted by Studio is 0.001 MHz. Check the upper
# bound before searching. A failing bound is never a measured period.
set steps 22
rules $high
while {{[sta::worst_slack -max] < 0 && $high < 1000000.0}} {{
  set low $high
  set high [expr {{min(2 * $high, 1000000.0)}}]
  incr steps
  rules $high
}}
if {{[sta::worst_slack -max] < 0}} {{
  set high -1
}} else {{
  for {{set i 0}} {{$i < $steps}} {{incr i}} {{
    set mid [expr {{($low + $high) / 2}}]
    rules $mid
    if {{[sta::worst_slack -max] >= 0}} {{ set high $mid }} else {{ set low $mid }}
  }}
  # A printed period can round down to a failing clock. Check the actual
  # four-decimal number that will be saved, including for very long paths.
  set candidate [expr {{ceil($high * 10000.0) / 10000.0}}]
  set high -1
  for {{set i 0}} {{$i < 3 && $candidate <= 1000000.0}} {{incr i}} {{
    rules $candidate
    if {{[sta::worst_slack -max] >= 0}} {{ set high $candidate; break }}
    set candidate [expr {{ceil(10000.0 * ($candidate + max(0.0001, $candidate * 1e-6))) / 10000.0}}]
  }}
}}
puts "METRIC period $high"
""")
        code, text = run("sta", "-no_init", "-no_splash", "-exit", OUT / "sta.tcl")
        rows = re.findall(r"^METRIC (\w+) (\S+)$", text, re.M)
        reports = re.findall(r"^BEGIN path\n(.*?)^END path$", text, re.M | re.S)
        setups = re.findall(r"^BEGIN setup\n(.*?)^END setup$", text, re.M | re.S)
        try:
            found = {k: float(v) for k, v in rows}
        except ValueError:
            found = {}
        if (code != 0 or len(rows) != 2 or set(found) != {"setup", "period"}
                or not all(math.isfinite(v) for v in found.values()) or len(reports) != 1 or len(setups) != 1):
            raise Stop("timing", "\n".join(shown(text)[-8:]))
        # A missing path gives a huge sentinel slack and every trial period
        # appears to pass. Such a search says nothing about maximum frequency.
        setup = None
        if abs(found["setup"]) < 1e6 and "No paths found." not in reports[0]:
            setup = round(found["setup"], 4)
            if setup == 0 and found["setup"] < 0:
                setup = found["setup"]
        period = round(found["period"], 4)
        corners[corner] = dict(setup=setup, period=period if setup is not None and 0 < period <= 1e6 else None)
        if corner == "slow":
            report, checks = reports[0], setups[0]
            # The worst check can be in an asynchronous recovery group, not the clock group.
            # The Tcl scalar and the printed table use different precisions.
            # Prefer the nearest row if several path groups are close.
            paths = re.split(r"(?m)(?=^Startpoint: )", report)
            matches = []
            for block in paths:
                slack = re.search(r"(?m)^ *(-?\d+(?:\.\d+)?) +slack \(", block)
                if slack and math.isclose(float(slack[1]), found["setup"], rel_tol=2e-7, abs_tol=0.00011):
                    matches.append((abs(float(slack[1]) - found["setup"]), block))
            path = min(matches, default=(0, ""), key=lambda pair: pair[0])[1]
            ends = re.findall(r"^(Startpoint|Endpoint): (.+)$", path, re.M)
            corners["path"] = dict(ends=[signal(v) for _, v in ends], lines=shown(path, 80))
            corners["loose"] = [x.strip()[:200] for x in checks.splitlines() if x.strip()][:12]
            # The list above is cut. Registers without a clock and loops have no slack, so their number is kept.
            for key, name in (("unclocked", "unclocked"), ("loops", "combinational loop")):
                corners[key] = sum(int(n) for n in re.findall(rf"There (?:is|are) (\d+) {name}", text))
    return corners


def signal(place):
    """An end of a path by the name of the signal: a register of the netlist only has a number."""
    name, _, kind = place.partition(" (")
    cell = re.search(rf"^\s*\w+ {re.escape(name)} \((.*?)\);", (OUT / "netlist.v").read_text(), re.M | re.S)
    out = re.search(r"\.Q(?:_N)?\(\\?([^\s)]+)", cell[1]) if cell else None
    return dict(name=out[1] if out else name, kind="register" if cell else "input" if "input port" in kind else "output")


def waves(most=24, points=5000):
    """The signals of the testbench as lists of changes, for the drawing on the page."""
    path = OUT / "wave.vcd"
    if not path.is_file():
        path = next(iter(sorted(OUT.glob("*.vcd"))), None)
    if path is None or path.stat().st_size > 60_000_000:
        return None
    names, scale, now, depth, signals = {}, "1ns", 0, 0, []
    with path.open(errors="replace") as file:
        head = True
        for line in file:
            words = line.split()
            if not words:
                continue
            if head:
                if words[0] == "$scope":
                    depth += 1
                elif words[0] == "$upscope":
                    depth -= 1
                elif words[0] == "$timescale":
                    scale = "".join(words[1:]).replace("$end", "") or next(file).strip()
                elif words[0] == "$var" and depth == 1 and words[1] in ("wire", "reg", "logic") and words[3] not in names and len(signals) < most:
                    names[words[3]] = dict(name=words[4], bits=int(words[2]), at=[], to=[])
                    signals.append(names[words[3]])
                elif words[0] == "$enddefinitions":
                    head = False
                continue
            if words[0][0] == "#":
                now = int(words[0][1:])
            elif words[0][0] in "bB" and len(words) == 2:
                change(names.get(words[1]), now, words[0][1:].lower(), points)
            elif words[0][0] in "01xzXZ" and len(words) == 1:
                change(names.get(words[0][1:]), now, words[0][0].lower(), points)
    return dict(scale=scale, end=now, signals=signals) if signals else None


def change(signal, now, value, points):
    if signal is None or len(signal["at"]) >= points:
        if signal is not None:
            signal["cut"] = True
        return
    if set(value) <= {"0", "1"} and signal["bits"] > 1:
        value = f"{int(value, 2):x}"
    elif signal["bits"] > 1:
        value = "z" if set(value) == {"z"} else "x"
    if signal["at"] and signal["at"][-1] == now:
        signal["to"][-1] = value
    else:
        signal["at"].append(now)
        signal["to"].append(value)


def layout(sources):
    """Try one repair. Keep both sets of measurements, including a rejected repair."""
    global LAYOUT_DEADLINE
    began = time.monotonic()
    # Leave the outer 3400 s watchdog time to restore a rejected repair and save the result.
    LAYOUT_DEADLINE = began + 3300
    try:
        chosen = layout_attempts(sources, began)
        # A failed repair can put the first run back in place. Check its
        # measured files again when collecting the winner's other outputs.
        try:
            hashes = output_hashes(OUT / "runs/full/final")
        except OSError as error:
            raise Stop("layout", "Could not read the selected layout outputs.") from error
        if not chosen.get("output_sha256", {}).items() <= hashes.items():
            raise Stop("layout", "The measured files changed before the layout was saved.")
        if hashes:
            chosen["output_sha256"] = hashes
        return chosen
    finally:
        LAYOUT_DEADLINE = None


def repair_reason(made, clocked):
    """Use one second attempt, even if both routing and fanout failed."""
    clock = clocked and (made.get("cap_errors") or made.get("fanout_errors"))
    if any(made.get(key) for key in ("route_errors", "drc_errors", "klayout_errors")):
        return "routing_clock" if clock else "routing"
    return "clock" if clock else None


def layout_attempts(sources, began):
    fill = JOB.get("fill", 40)
    made = place(sources, fill)
    repair = repair_reason(made, CLOCK)
    # Avoid a second long run that would exhaust the container's 3400 s budget.
    if not repair or time.monotonic() - began > 1400:
        return made
    save(attempt=2, repair=repair, first_layout=made)
    first, full = OUT / "runs/first", OUT / "runs/full"
    full.rename(first)
    try:
        again = place(sources, fill if repair == "clock" else 32, None if repair == "routing" else 50)
    except (Stop, ValueError, OSError, subprocess.SubprocessError) as error:
        save(repair_error=str(error)[:500], chosen_attempt=1)
    else:
        checks = test_count(FOUND)
        better = errors(again, CLOCK, checks) < errors(made, CLOCK, checks)
        save(second_layout=again, chosen_attempt=2 if better else 1)
        if better:
            return again
    if full.exists():
        full.rename(OUT / "runs/second")
    first.rename(full)
    return made


def errors(made, clocked, checks):
    """How wrong a layout is, to compare two. A check without a number did not run, which is worse than any count."""
    hard = [made.get(k) for k in ("route_errors", "drc_errors", "klayout_errors", "lvs_errors", "antenna_errors", "flow_errors")]
    quality = [made.get(k) for k in ("cap_errors", "fanout_errors", "slew_errors")]
    slack = [made.get(k) for k in ("setup_ns", "hold_ns")] if clocked else []
    missing = (hard + quality + slack).count(None)
    verified = routed_count(made)
    failed = sum(n or 0 for n in hard) + (not verified or verified != checks) + (made.get("finished") is not True)
    return missing, failed, sum((s or 0) < 0 for s in slack), sum(n or 0 for n in quality)


# Checks of the flow that have no line of their own on the page. Each of them has to be zero.
OTHERS = (
    "design__xor_difference__count", "design__power_grid_violation__count", "design__critical_disconnected_pin__count",
    "magic__illegal_overlap__count", "design__instance_unmapped__count", "synthesis__check_error__count",
    "timing__setup_vio__count", "timing__hold_vio__count",
    "timing__setup_r2r_vio__count", "timing__hold_r2r_vio__count",
)  # fmt: skip


OUTPUT_LIMIT = 60_000_000
OUTPUT_FOLDERS = ("gds", "lef", "nl", "pnl", "sdc", "sdf", "spef", "render")


# Final reports come from the pinned kit, regardless of which corners the
# optimizer used. Never infer the required views from the surviving keys.
FINAL_CORNERS = {
    "sky130A": tuple(f"{rc}_{cell}" for rc in ("nom", "min", "max")
                     for cell in ("tt_025C_1v80", "ss_100C_1v60", "ff_n40C_1v95")),
    "ihp-sg13g2": ("nom_typ_1p20V_25C", "nom_slow_1p08V_125C", "nom_fast_1p32V_m40C"),
}
DETAIL_COUNTS = (
    "design__lvs_device_difference__count", "design__lvs_net_difference__count", "design__lvs_property_fail__count",
    "design__lvs_unmatched_device__count", "design__lvs_unmatched_net__count", "design__lvs_unmatched_pin__count",
    "antenna__violating__nets", "antenna__violating__pins", "flow__errors__count", "design__lint_error__count",
    "design__power_grid_violation__count__net:VGND", "design__power_grid_violation__count__net:VPWR",
    "timing__drv__floating__nets", "timing__drv__floating__pins", "design__violations",
    "timing__unannotated_net_filtered__count",
)
ELECTRICAL = tuple(f"design__max_{kind}_violation__count" for kind in ("slew", "cap", "fanout"))


def wire_views(top, kit):
    return {f"spef/{rc}/{top}.{rc}.spef": rc for rc in sorted({k.split("_")[0] for k in FINAL_CORNERS[kit]})}


def delay_views(top, kit):
    return {f"sdf/{corner}/{top}__{corner}.sdf": corner for corner in FINAL_CORNERS[kit]}


# The library's reset arc can describe only one edge. Conditional arcs
# have an extra closing parenthesis for COND on the IOPATH line.
TRIPLE = rb"-?\d+\.\d+:-?\d+\.\d+:-?\d+\.\d+"
ARC = re.compile(rb"^ +\(INTERCONNECT (\S+) (\S+) \((" + TRIPLE + rb")\)(?: \((" + TRIPLE + rb")\))?\)$", re.M)
CELL_ARC = re.compile(rb"^\s*\(IOPATH (\S+) (\S+) \((" + TRIPLE + rb")?\)(?: \((" + TRIPLE + rb")?\))?\)\)?$")
TIMING_CHECK = re.compile(rb"^ +\((?:SETUP|HOLD|WIDTH|RECOVERY|REMOVAL) .+ \((" + TRIPLE + rb")\)\)$", re.M)


def delay_total(data):
    """Keep separate sums of wire delays, cell delays and timing constraints."""
    def values(rows):
        for row in rows:
            if not row or not (row[3] or row[4]):
                raise ValueError("Incomplete SDF delays")
            for triple in row.group(3, 4):
                if triple:
                    yield from map(float, triple.split(b":"))

    interconnect = math.fsum(values(ARC.finditer(data)))
    paths = (CELL_ARC.fullmatch(line) for line in data.splitlines() if b"(IOPATH " in line)
    checks = TIMING_CHECK.findall(data)
    if len(checks) != len(re.findall(rb"\((?:SETUP|HOLD|WIDTH|RECOVERY|REMOVAL) ", data)):
        raise ValueError("Incomplete SDF timing checks")
    return {"interconnect": interconnect, "cell": math.fsum(values(paths)),
            "checks": math.fsum(float(n) for row in checks for n in row.split(b":"))}


def spef_total(data):
    """Sum the reported net loads in a view. Couplings can occur in two nets.

    The sum identifies each extraction for comparison. It is not the total
    capacitance of the circuit or an input to a power estimate.
    """
    caps = [float(v) for v in re.findall(rb"^\*D_NET \S+ ([-+.eE0-9]+)\s*$", data, re.M)]
    if not caps or b"\n*C_UNIT 1 PF\n" not in data or not all(0 <= v < 1e12 for v in caps):
        raise ValueError("Incomplete SPEF capacitances")
    return len(caps), math.fsum(caps)


def report_problems(metrics, kit, clocked):
    """Find missing and contradictory raw evidence in a final LibreLane report.

    Shared with the reader outside the image. A failing setup diagnosis can
    still be complete. Its negative slack must match the paths that failed.
    """
    corners = FINAL_CORNERS[kit]
    suffixes = ["__corner:" + corner for corner in corners]
    for key in (*DETAIL_COUNTS, *("timing__unannotated_net_filtered__count" + s for s in suffixes)):
        if type(metrics.get(key)) is not int or metrics[key] != 0:
            yield key
    classes = [n for k, n in metrics.items() if k.startswith("design__instance__count__class:")]
    instances = metrics.get("design__instance__count")
    if (type(instances) is not int or instances <= 0 or any(type(n) is not int or n < 0 for n in classes)
            or sum(classes) != instances):
        yield "design__instance__count"
    expected = set(corners)
    for key in (*ELECTRICAL, "timing__unannotated_net_filtered__count"):
        if {k.split("__corner:", 1)[1] for k in metrics if k.startswith(key + "__corner:")} != expected:
            yield key
    # A clockless constant may have no path. Once any paths are reported,
    # the virtual clock has to cover the same views as a real clock.
    if not clocked and not any(k.startswith(("timing__setup", "timing__hold")) for k in metrics):
        return
    for mode in ("setup", "hold"):
        base = "timing__" + mode
        for field in ("__ws", "__wns", "__tns", "_vio__count", "_r2r__ws", "_r2r_vio__count"):
            key = base + field
            seen = {k.split("__corner:", 1)[1] for k in metrics if k.startswith(key + "__corner:")}
            if seen != expected or key not in metrics:
                yield key
        totals = []
        for suffix in ("", *suffixes):
            ws, wns, tns = (metrics.get(base + "__" + field + suffix) for field in ("ws", "wns", "tns"))
            if (not all(type(v) in (float, int) and -1e12 < v < 1e12 for v in (ws, wns, tns))
                    or wns != min(0, ws) or tns > wns or wns == 0 and tns != 0):
                yield base + "__wns" + suffix
                continue
            if suffix:
                totals.append(tns)
            # Register subsets are rounded to six places. They can omit a
            # path but cannot be worse than the worst path at that corner.
            r2r = metrics.get(base + "_r2r__ws" + suffix)
            if type(r2r) in (int, float) and r2r < ws - 1e-6:
                yield base + "_r2r__ws" + suffix
        if totals and metrics.get(base + "__tns") != min(totals):
            yield base + "__tns"


def flow_checks(metrics, clocked, *, kit=None):
    """Count a late path once. Corner totals and register subsets are supporting checks."""
    required = [k for k in OTHERS if clocked or not k.startswith("timing__") or k in metrics]
    required.extend(k for k in metrics if k.partition("__corner:")[0] in OTHERS and "__corner:" in k)
    missing = [k for k in required if type(metrics.get(k)) is not int or metrics[k] < 0]
    counts = {k: metrics[k] for k in required if k not in missing}
    total = sum(v for k, v in counts.items() if not k.startswith("timing__") and "__corner:" not in k)
    power = metrics.get("power__total")
    if power is not None and (type(power) not in (int, float) or not 0 <= power < 1e12):
        missing.append("power__total")
    # Electrical totals report the largest number at one corner. The same
    # pin may violate at every corner, so adding them overstates the count.
    expected = {k.partition("__corner:")[2] for k in metrics
                if "__corner:" in k and k.partition("__corner:")[0] in ELECTRICAL}
    for key in ELECTRICAL:
        corners = [metrics.get(key + "__corner:" + name) for name in expected]
        if corners and ("" in expected or any(type(v) is not int or v < 0 for v in corners)
                        or type(metrics.get(key)) is not int or metrics[key] != max(corners)):
            missing.append(key)
    # A nonzero detail must never disappear behind a clean aggregate.
    for key in OTHERS:
        split = [v for k, v in counts.items() if k.startswith(key + "__corner:")]
        if split and counts.get(key) != sum(split) and key not in missing:
            missing.append(key)
        if not key.startswith("timing__"):
            continue
        if "_r2r_" not in key:
            total += counts.get(key, 0)
        slack = key.replace("_vio__count", "__ws")
        corners = {k.partition("__corner:")[2] for k in metrics
                   if "__corner:" in k and k.partition("__corner:")[0] in (key, slack)}
        slacks = []
        for suffix in ("", *("__corner:" + c for c in sorted(corners))):
            name, value = key + suffix, metrics.get(slack + suffix)
            if name in missing:
                continue
            # Only LibreLane's empty register subset has a defined reason to
            # use positive infinity. The ZIP reader applies the same rule.
            if slack + suffix in metrics and (type(value) not in (int, float)
                    or not math.isfinite(value) and not ("_r2r_" in key and value == math.inf and counts.get(name) == 0)):
                missing.append(slack + suffix)
                continue
            if suffix and (name not in counts or slack + suffix not in metrics):
                missing.append(name if name not in counts else slack + suffix)
                continue
            if suffix:
                slacks.append(value)
            if "_r2r_" in name and counts.get(name, 0) > counts.get(name.replace("_r2r_", "_"), 0):
                missing.append(name)
            elif (counts.get(name) and (type(value) not in (int, float) or not math.isfinite(value) or value >= 1e-6)
                  or not counts.get(name) and type(value) in (int, float) and value < -1e-6):
                missing.append(slack + suffix)
        if slacks and metrics.get(slack) != min(slacks) and slack not in missing:
            missing.append(slack)
    if kit is not None:
        missing = list(dict.fromkeys([*missing, *report_problems(metrics, kit, clocked)]))
    return missing, total + len(missing)


def output_files(root, relative="runs/full/final", *, only=None):
    """Yield (relative name, open file, size) in order. Each file stays open for one iteration.

    Walk from the layout directory by descriptor so neither the tools nor
    the archive reader follow links, including a replaced parent directory.
    """
    directory = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

    def visit(parent, prefix):
        names = sorted(os.listdir(parent))
        if not prefix and only is None:
            # Keep the archive order of earlier downloads.
            names = [name for name in (*OUTPUT_FOLDERS, "metrics.json") if name in names]
        for leaf in names:
            name = prefix + leaf
            if only is not None and not any(k == name or k.startswith(name + "/") for k in only):
                continue
            info = os.stat(leaf, dir_fd=parent, follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                if name == "metrics.json" or only is not None and name in only:
                    continue
                child = os.open(leaf, directory, dir_fd=parent)
                try:
                    yield from visit(child, name + "/")
                finally:
                    os.close(child)
            elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                if name in OUTPUT_FOLDERS or only is not None and name not in only:
                    continue
                fd = os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
                with os.fdopen(fd, "rb") as stream:
                    opened = os.fstat(fd)
                    if not os.path.samestat(info, opened) or opened.st_nlink != 1:
                        raise OSError("Layout file changed while opening it")
                    yield name, stream, opened.st_size
                    after = os.fstat(fd)
                    if (opened.st_size, opened.st_mtime_ns) != (after.st_size, after.st_mtime_ns) or after.st_nlink != 1:
                        raise OSError("Layout file changed while reading it")

    parts = Path(relative)
    if parts.is_absolute() or ".." in parts.parts:
        raise ValueError("Invalid layout folder")
    with ExitStack() as stack:
        parent = None
        for name in (root, *parts.parts):
            try:
                if not stat.S_ISDIR(os.stat(name, dir_fd=parent, follow_symlinks=False).st_mode):
                    return
                parent = os.open(name, directory, dir_fd=parent)
            except FileNotFoundError:
                return
            stack.callback(os.close, parent)
        yield from visit(parent, "")


def output_hashes(final):
    """The subset of the chosen run's outputs available for download."""
    return {name: hashlib.file_digest(stream, "sha256").hexdigest()
            for name, stream, size in output_files(OUT, final.relative_to(OUT)) if size < OUTPUT_LIMIT}


def signed_port_error():
    """Some tool images use an older OpenSTA parser inside LibreLane."""
    for _, log, _ in output_files(OUT, "runs/full", only={"error.log"}):
        error = re.search(
            rf"Error: 171 /out/runs/full/(\d+-yosys-synthesis/{re.escape(TOP)}\.nl\.v) line ([1-9]\d{{0,6}}), syntax error",
            log.read(1_000_000).decode(errors="replace"),
        )
        if not error:
            return None
        for _, net, _ in output_files(OUT, "runs/full", only={error[1]}):
            lines = net.read(1_000_000).splitlines()
            n = int(error[2])
            if n <= len(lines) and re.match(rb"\s*(input|output|wire)\s+signed\b", lines[n - 1]):
                return ("Layout timing could not read a signed declaration in the synthesized netlist. "
                        "Use unsigned ports and convert with $signed inside the circuit where needed. "
                        "Repeat the test, including negative values, before building the layout again.")
    return None


def place(sources, fill, clock_distance=None):
    """Place, route and check with LibreLane and the default settings of the kit."""
    config = {"DESIGN_NAME": TOP, "VERILOG_FILES": [str(s) for s in sources], "CLOCK_PERIOD": PERIOD, "FP_CORE_UTIL": fill}
    config["CLOCK_PORT"] = CLOCK or None
    # Optional retry for clocked SKY130 designs. Optimize against early and
    # late timing during routing, leaving the final signoff constraints alone.
    corners = JOB.get("optimize_corners", False)
    if corners:
        if corners is not True or JOB["kit"] != "sky130A" or not CLOCK:
            raise Stop("layout", "Optimizing across corners needs a clocked SKY130 design.")
        config.update(PNR_CORNERS=["nom_tt_025C_1v80", "max_ss_100C_1v60", "min_ff_n40C_1v95"],
                      RSZ_CORNERS=["max_ss_100C_1v60", "min_ff_n40C_1v95"])
    # The slowest corner decides, so signals that rise too slowly there get a larger driver or a repeater.
    config.update({"DESIGN_REPAIR_MAX_SLEW_PCT": 40, "RUN_POST_GRT_DESIGN_REPAIR": True, "GRT_DESIGN_REPAIR_MAX_SLEW_PCT": 40})
    if KIT.get("wires"):
        # The repairs judge a wire before it is drawn, so they need its real load: kiloohm and picofarad per micron.
        config["LAYERS_RC"] = {
            f"{corner}_*": {layer: {"res": KIT["ohms"][layer] / 1000, "cap": load / 1000} for layer, load in layers.items()}
            for corner, layers in KIT["wires"].items()
        }
        # A buffer every 150 microns along the clock tree, so that no branch of it carries more wire than the flow allows.
        config["CTS_DISTANCE_BETWEEN_BUFFERS"] = 150
    if clock_distance:
        config["CTS_DISTANCE_BETWEEN_BUFFERS"] = clock_distance
    cells = FOUND["synthesis"]["cells"]
    if cells < 150:
        # A very small block still needs room for its power straps and pins.
        side = (70 if cells < 60 else 90) + (0 if fill >= 40 else 15)
        config.update({"FP_SIZING": "absolute", "DIE_AREA": [0, 0, side, side]})
    (OUT / "config.json").write_text(json.dumps(config, indent=1))
    code, text = run(
        "librelane", "--manual-pdk", "--pdk-root", PDKS, "--pdk", JOB["kit"], "--scl", KIT["scl"],
        "--run-tag", "full", "--jobs", "4", "--condensed", "config.json", timeout=3000,
    )  # fmt: skip
    if code is None:
        raise Stop("layout", "Layout time limit reached")
    # Keep the identities of the files used to judge this attempt. Read
    # each timing view separately so a large design doesn't need all of
    # the SDF and SPEF files in memory at once.
    gds, netlist = f"gds/{TOP}.gds", f"nl/{TOP}.nl.v"
    wires, delays = wire_views(TOP, JOB["kit"]), delay_views(TOP, JOB["kit"])
    loads, times = {}, {}
    measured, inputs = {}, {}
    gds_digest = None
    for name, stream, size in output_files(OUT, only={"metrics.json", gds, netlist, *wires, *delays}):
        if name == gds:
            gds_digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if size < OUTPUT_LIMIT:
                measured[name] = gds_digest
        elif size < OUTPUT_LIMIT:
            data = stream.read(size + 1)
            measured[name] = hashlib.sha256(data).hexdigest()
            try:
                if name in wires:
                    loads[wires[name]] = spef_total(data)
                elif name in delays:
                    total = delay_total(data)
                    if all(math.isfinite(v) for v in total.values()) and b"(INTERCONNECT " in data:
                        times[delays[name]] = total
                else:
                    inputs[name] = data
            except (ValueError, OverflowError):
                pass  # The missing measurement is reported below.
    if "metrics.json" not in inputs:
        raise Stop("layout", signed_port_error() or "\n".join(shown(text)[-12:]) or "Missing or unreadable layout metrics.")
    metrics = json.loads(inputs["metrics.json"])
    if not isinstance(metrics, dict):
        raise Stop("layout", "Invalid layout metrics.")
    names = dict(
        drc_errors="magic__drc_error__count", klayout_errors="klayout__drc_error__count", lvs_errors="design__lvs_error__count",
        route_errors="route__drc_errors", antenna_errors="route__antenna_violation__count", slew_errors="design__max_slew_violation__count",
        cap_errors="design__max_cap_violation__count", fanout_errors="design__max_fanout_violation__count",
        setup_ns="timing__setup__ws", hold_ns="timing__hold__ws", area_um2="design__die__area",
        power_w="power__total",
    )  # fmt: skip
    found = {k: metrics.get(v) for k, v in names.items()}
    found = {k: v if type(v) in (int, float) and math.isfinite(v) and abs(v) < 1e12 else None for k, v in found.items()}
    found["clock_buffer_spacing_um"] = config.get("CTS_DISTANCE_BETWEEN_BUFFERS")
    resolved = {}
    for _, stream, size in output_files(OUT, "runs/full", only={"resolved.json"}):
        if size < OUTPUT_LIMIT:
            resolved = json.loads(stream.read(size + 1))
    if not isinstance(resolved, dict):
        raise Stop("layout", "Invalid resolved timing settings.")
    # write_sdc rounds the SKY130 load from 0.033442 pF to 0.0334 pF.
    # Keep the effective load for independent timing at full precision.
    load = resolved.get("OUTPUT_CAP_LOAD")
    if type(load) in (float, int) and 0 < load < 1e6:
        found["output_load_ff"] = load
    if corners:
        found["optimizer"] = {key: resolved.get(key) for key in ("PNR_CORNERS", "RSZ_CORNERS")}
        if any(config[key] != value for key, value in found["optimizer"].items()):
            raise Stop("layout", "Did not apply the requested timing corners.")
    for key in ("slew", "cap", "fanout"):
        # The same count at typical conditions tells a limit of the slowest corner from one that is always there.
        typical = [v for k, v in metrics.items() if k.startswith(f"design__max_{key}_violation__count__corner:nom_t")]
        if typical and type(typical[0]) is int:
            found[key + "_typical"] = typical[0]
    box = re.findall(r"-?[0-9.]+", str(metrics.get("design__die__bbox", "")))
    if len(box) == 4:
        x0, y0, x1, y1 = map(float, box)
        found.update(width_um=round(x1 - x0, 2), height_um=round(y1 - y0, 2))
    found["finished"] = code == 0
    found["unmeasured"], found["flow_errors"] = flow_checks(metrics, bool(CLOCK), kit=JOB["kit"])
    if "output_load_ff" not in found:
        found["unmeasured"].append("OUTPUT_CAP_LOAD")
        found["flow_errors"] += 1
    # Neither file labels the wire corner internally. Preserve the numeric
    # summaries alongside the attempt, including on an unsuccessful run.
    # OpenROAD counts even an unused input with no wire. The host checks
    # exactly which nets may be absent, using the final routed netlist.
    found["spef_sum_pf"] = {rc: value for rc, (count, value) in loads.items()
                            if type(metrics.get("route__net")) is int and count <= metrics["route__net"]}
    found["sdf_sum_ns"] = times
    for name, corner in {**wires, **delays}.items():
        if corner not in (found["spef_sum_pf"] if name in wires else times):
            found["unmeasured"].append(name)
            found["flow_errors"] += 1
    if gds_digest:
        found["gds_sha256"] = gds_digest
    else:
        found["flow_errors"] += 1
    if netlist in inputs:
        # Give the simulator the exact bytes read above, even if a repair
        # or another process replaces the original file.
        with tempfile.TemporaryDirectory(dir=OUT) as work:
            snapshot = Path(work) / Path(netlist).name
            snapshot.write_bytes(inputs[netlist])
            check = gates("sim_layout", snapshot)
        found["gate_result"] = check
        found["gates"] = check["verdict"]
        if check["verdict"] == "pass" and (not certified(check) or certified(check) != test_count(FOUND)):
            found["gates"] = "fail"
        if check.get("start"):
            found["gates_start"] = check["start"]
    found["output_sha256"] = measured
    if code == 0:
        # The steps in between take 50 MB or more. The reports of a layout with errors stay.
        for step in (OUT / "runs/full").glob("[0-9]*"):
            shutil.rmtree(step, ignore_errors=True)
    return found


def main():
    sources = sorted((TASK / "design").glob("*.v"))
    if any(remaps_source(p.read_text()) for p in (TASK / "tb.v", *sources)):
        raise Stop("simulate", "Remove `line directives so port warnings identify the original files.")
    mark = test_mark(sources)
    if JOB.get("layout"):
        before = read_result(TASK / "before.json")
        if (before.get("step") or before.get("stopped") or "layout" in before
                or not isinstance(before.get("timing"), dict) or not before["timing"]
                or not matches_test(before, mark) or not test_count(before) or not matches_plan(before["simulation"], JOB)):
            raise Stop("layout", "Test this version again. Missing or inconsistent simulation results.")
        save(**{**before, "step": "layout"})
        chosen = layout(sources)
        save(layout=chosen, layout_sha256=layout_digest(dict(FOUND, layout=chosen)), step="")
        return
    save(test_mark=mark)
    notes, conflicts = lint(sources)
    verdict, lines = simulate("sim", sources, waves=True)
    drawn = waves()
    if drawn:
        (OUT / "waves.json").write_text(json.dumps(drawn))
    simulation = report(verdict, lines)
    if verdict == "pass" and not matches_plan(simulation, JOB):
        save(lint=notes, simulation=dict(simulation, verdict="fail", reason="count_mismatch"), step="")
        return
    save(lint=notes, simulation=simulation, step="synthesis" if verdict in ("pass", "silent") else "")
    if verdict not in ("pass", "silent"):
        return
    if conflicts:
        raise Stop("synthesis", "Multiple conflicting drivers. " + "\n".join(conflicts[:4]))
    save(synthesis=synthesize(sources), step="gates")
    mapped = gates("sim_gates", OUT / "netlist.v")
    if mapped["verdict"] == "pass" and certified(mapped) != certified(FOUND["simulation"]):
        mapped = dict(verdict="fail", lines=["The gate check count differs from the RTL test.", *mapped["lines"]])
    module = json.loads((OUT / "structure.json").read_text())["modules"][TOP]
    checked = check_bench(check_startup(mapped), module)
    if checked["verdict"] == "pass":
        checked["width_check"], narrow = narrowed_outputs(sources)
        if narrow:
            checked = dict(checked, verdict="fail", reason="bench_width", lines=narrow)
    # Keep the completed checks even if the timing tool stops. An unfinished
    # step or stop record still blocks layout.
    save(gates=checked, test_sha256=test_digest(dict(FOUND, gates=checked)), step="timing")
    measured = {}
    if FOUND["synthesis"]["cells"]:
        coverage = clock_coverage(module)
        measured = {**timing(), **coverage}
    save(timing=measured, test_sha256=test_digest(dict(FOUND, timing=measured)), step="")


if __name__ == "__main__":
    try:
        main()
    except Stop as stop:
        save(stopped=dict(step=stop.args[0], text=stop.args[1]), step="")
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        save(stopped=dict(step=FOUND["step"], text=f"{type(error).__name__}: {error}"[:500]), step="")
        sys.exit(1)
