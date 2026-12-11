"""Pre-commit guard: refuse files or a commit message that carry personal data or Claude session links.

Personal entries come from a private, untracked list (default prywatne/privacy-guard.txt,
override with PRIVACY_GUARD_LIST), one per line:

    12345.67      an amount, caught in any spelling: 12345.67, 12345,67, 12 345,67, 12,345.67,
                  with a no-break, narrow no-break, thin or figure space or a run of spaces as
                  the separator, and with the separator escaped in source (12\\xa0345,67, 12_345.67);
                  an amount ending in 0 also without it (12345.60 as 12345.6, 12345.00 as 12345.0);
                  an amount ending in .00, or rounded to whole złoty from 1000 up (unless the
                  result is a round hundred), also matches without decimals
    re:<regex>    any other pattern, e.g. an account number format
    # comment

Without the list only the session-link check runs.

    python tools/privacy_guard.py FILE...              # pre-commit stage
    python tools/privacy_guard.py --commit-msg FILE    # commit-msg stage
"""

from __future__ import annotations

import os
import re
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

SESSION_LINK = re.compile(r"claude\.ai/code/session_|^Claude-Session:", re.MULTILINE)
_SEP = "[  ,.]?"


def amount_pattern(amount: str) -> re.Pattern[str]:
    whole, _, frac = amount.strip().lstrip("-").partition(".")
    groups = []
    while whole:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    body = _SEP.join(groups)
    if frac == "00":
        tail = r"(?:[.,]00?)?"
    elif frac.endswith("0"):
        tail = rf"[.,]{frac[:-1]}0?"
    elif frac:
        tail = rf"[.,]{frac}"
    else:
        tail = ""
    return re.compile(rf"(?<![\w.,]){body}{tail}(?![\w]|[.,]\d)")


# Thousands separators the pattern does not spell itself: escapes and digit grouping in source code,
# narrow no-break, thin and figure spaces; then a run of spaces between digits counts as one.
_OTHER_SEP = re.compile(r"\\x[aA]0|\\u00[aA]0|\\u202[fF]|\\u200[79]|[\u202f\u2009\u2007']|(?<=\d)_(?=\d)")
_SPACE_RUN = re.compile(r"(?<=\d)[ \u00a0]{2,}(?=\d)")


def normalise(line: str) -> str:
    return _SPACE_RUN.sub(" ", _OTHER_SEP.sub(" ", line))


def load_patterns(path: Path) -> list[re.Pattern[str]]:
    if not path.exists():
        return []
    patterns = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("re:"):
            patterns.append(re.compile(line[3:]))
            continue
        patterns.append(amount_pattern(line))
        whole = Decimal(line).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        if whole >= 1000 and whole != Decimal(line) and whole % 100:
            patterns.append(amount_pattern(f"{whole}.00"))
    return patterns


def findings(text: str, patterns: list[re.Pattern[str]]) -> list[tuple[int, str]]:
    hits = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if SESSION_LINK.search(line):
            hits.append((lineno, "Claude session link"))
        plain = normalise(line)
        hits.extend((lineno, "entry from the private list") for p in patterns if p.search(plain))
    return hits


def main(argv: list[str]) -> int:
    commit_msg = argv[:1] == ["--commit-msg"]
    paths = [Path(a) for a in (argv[1:] if commit_msg else argv)]
    patterns = load_patterns(Path(os.environ.get("PRIVACY_GUARD_LIST", "prywatne/privacy-guard.txt")))
    failed = False
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError):
            continue
        if commit_msg:
            text = "\n".join(line for line in text.splitlines() if not line.startswith("#"))
        for lineno, what in findings(text, patterns):
            print(f"{'commit message' if commit_msg else path}:{lineno}: {what}", file=sys.stderr)
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
