"""Pre-commit guard: refuse files or a commit message that carry personal data or Claude session links.

Personal entries come from a private, untracked list (default prywatne/privacy-guard.txt,
override with PRIVACY_GUARD_LIST), one per line:

    12345.67      an amount, caught in any spelling: 12345.67, 12345,67, 12 345,67, 12,345.67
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
from pathlib import Path

SESSION_LINK = re.compile(r"claude\.ai/code/session_|^Claude-Session:", re.MULTILINE)
_SEP = "[  ,.]?"


def amount_pattern(amount: str) -> re.Pattern[str]:
    whole, _, frac = amount.strip().lstrip("-").partition(".")
    groups = []
    while whole:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    body = _SEP.join(groups) + (rf"[.,]{frac}" if frac else "")
    return re.compile(rf"(?<![\d.,]){body}(?![\d]|[.,]\d)")


def load_patterns(path: Path) -> list[re.Pattern[str]]:
    if not path.exists():
        return []
    patterns = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        patterns.append(re.compile(line[3:]) if line.startswith("re:") else amount_pattern(line))
    return patterns


def findings(text: str, patterns: list[re.Pattern[str]]) -> list[tuple[int, str]]:
    hits = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if SESSION_LINK.search(line):
            hits.append((lineno, "Claude session link"))
        hits.extend((lineno, "entry from the private list") for p in patterns if p.search(line))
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
