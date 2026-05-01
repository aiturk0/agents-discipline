#!/usr/bin/env python3
"""check_pytest_signature.py — structural gate on agent report files.

Reference implementation of the structural-enforcement principle from
AGENTS_DISCIPLINE.md, principle 5, engineering domain.

Per the engineering elaboration: agent reports MUST contain the literal
pytest-tail signature line. This script exit-codes 0 (PASS) or 1 (REJECT)
based on whether the signature is present and whether common fabrication
patterns are absent.

Usage:
    python verifier/check_pytest_signature.py <report-file>
    python verifier/check_pytest_signature.py --stdin    # read from stdin
    python verifier/check_pytest_signature.py --self-test  # run inline tests

Exit codes:
    0  PASS    (signature found and no high-confidence fabrication flags)
    1  REJECT  (signature missing OR fabrication patterns present)
    2  USAGE   (missing arg, bad CLI flag)
    3  IO     (file not found, permission denied, binary-content failure)

Programmatic API:
    from check_pytest_signature import verify
    passes, flags = verify(report_text)

Stdlib only. Designed to run anywhere Python 3.8+ runs, including CI.

Tested against pytest 7.x and 8.x output formats. If you upgrade pytest
to a newer major version, run --self-test to confirm the regex still
matches the new tail-line shape; PRs welcome to extend the corpus.

Adapted from the skilltuner project's internal verify_agent_report.py.
License: CC BY-SA 4.0 (matches the rest of agents-discipline).
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

__all__ = ["verify", "PYTEST_TAIL_RE", "ALWAYS_FLAG_PATTERNS", "SOFT_FLAG_PATTERNS",
           "BINARY_REPLACEMENT_THRESHOLD"]


# Binary-content guard threshold: ratio of U+FFFD replacement characters
# above which the input is treated as binary (raises ValueError, exit 3).
# Empirically derived: legitimate UTF-8 reports with non-ASCII pytest
# output (✓-marks, em-dashes, locale chars) stay well below 1%; binary
# files re-decoded with errors='replace' typically exceed 30%. The 5%
# threshold is a conservative middle ground that catches binary
# corruption without false-flagging legitimate non-ASCII text.
BINARY_REPLACEMENT_THRESHOLD = 0.05


# Pytest summary line — the "tail" — per AGENTS_DISCIPLINE.md principle 1
# and the engineering elaboration's clause 1.
#
# Empirically observed shapes from real pytest runs and plugins:
#   ============================== 36 passed in 0.30s ==============================
#   ===================== 27 passed, 1 skipped in 0.14s =====================
#   ========================= 2 failed, 33 passed in 0.31s =========================
#   =========================== 1 error in 0.06s =============================
#   ============================== no tests ran in 0.01s ==============================
#   ============================== 36 passed ==============================  (timing-free)
#
# Two alternative shapes accepted: counted outcomes (digit + word) OR
# the literal "no tests ran" phrase. Timing suffix is optional.
PYTEST_TAIL_RE = re.compile(
    r"^=+\s+"
    r"(?:"
    r"(?:\d+\s+(?:passed|failed|error|errors|skipped|xfailed|xpassed|warning|warnings|deselected)"
    r"(?:,\s+)?)+"
    r"|"
    r"no\s+tests\s+ran"
    r")"
    r"(?:\s+in\s+[\d.]+s)?"
    r"\s+=+\s*$",
    re.MULTILINE,
)


# Patterns that ALWAYS fire, regardless of whether a real signature is
# present. These are unambiguous fabrication artifacts: a report with both
# a real pytest line AND these patterns is suspicious — the agent may have
# prepended a real line to fabricated narrative.
ALWAYS_FLAG_PATTERNS = [
    (re.compile(r"^\s*✓\s+test_", re.MULTILINE),
     "✓-mark test list (editorialization, not real pytest output)"),
]


# Patterns that ONLY fire when no signature is present. These phrases can
# appear legitimately in surrounding prose (e.g., a deviations section
# explaining why one test "should pass" but is currently skipped) when
# the agent did run pytest and pasted the real output.
SOFT_FLAG_PATTERNS = [
    (re.compile(r"\bexpected\s+to\s+pass\b", re.IGNORECASE),
     "'expected to pass' narrative"),
    (re.compile(r"\bexpected\s+results?\b", re.IGNORECASE),
     "'expected results' narrative"),
    (re.compile(r"\bshould\s+pass\b", re.IGNORECASE),
     "'should pass' subjunctive"),
    (re.compile(r"\bwould\s+pass\b", re.IGNORECASE),
     "'would pass' hypothetical"),
    (re.compile(r"\bcannot\s+run\s+pytest\b", re.IGNORECASE),
     "'cannot run pytest' claim (verify before claiming this)"),
    (re.compile(r"\bdue\s+to\s+(?:workspace|sandbox)\s+(?:isolation|constraints)\b",
                re.IGNORECASE),
     "sandbox-can't-run-pytest claim (try harder before claiming this)"),
]


def verify(text: str) -> tuple[bool, list[str]]:
    """Return (passes, flags).

    passes=True iff a pytest-tail signature is found AND no ALWAYS-flag
    fabrication patterns fire. SOFT-flag patterns are only checked when
    the signature is missing — present-signature reports may legitimately
    contain phrases like "expected to pass" inside surrounding prose, but
    a ✓-mark test list is never legitimate.

    Precedence when both a valid signature AND an ALWAYS-flag pattern
    appear in the same input: the result is REJECT (passes=False, flags
    non-empty). The ALWAYS-flag wins because the only common reason for
    co-presence is the prepend-real-tail bypass.

    All matched patterns are surfaced in flags, regardless of which set
    they came from. The CLI maps verify() → exit code: 0 if passes else
    1. Use len(flags) and the flag strings to triage failures.
    """
    flags: list[str] = []
    has_signature = bool(PYTEST_TAIL_RE.search(text))

    if not has_signature:
        flags.append(
            "pytest-tail signature missing — no line matching "
            "'===== N passed in M.MMs =====' or '===== no tests ran ====='"
        )
        for pattern, desc in SOFT_FLAG_PATTERNS:
            if pattern.search(text):
                flags.append(f"fabrication pattern: {desc}")

    # ALWAYS patterns fire regardless of signature presence (close the
    # bypass where a real tail line is prepended to fabricated narrative).
    for pattern, desc in ALWAYS_FLAG_PATTERNS:
        if pattern.search(text):
            flags.append(f"fabrication pattern: {desc}")

    return (len(flags) == 0), flags


def _read_text(path: Path) -> str:
    """Read text with utf-8, normalize line endings, fallback to errors='replace'.

    CRLF (Windows) and CR-only line endings are normalized to LF so the
    PYTEST_TAIL_RE multiline regex behaves consistently across platforms.

    Raises OSError if the file cannot be opened. UnicodeDecodeError on the
    initial utf-8 read triggers a fallback read with errors='replace'; the
    fallback always succeeds for any byte sequence and never raises.

    Raises ValueError if the file appears to be binary content (more than
    5% replacement characters or any null bytes), to prevent silent
    binary-corruption traversals through the regex pipeline.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        text = path.read_text(encoding="utf-8", errors="replace")
    # Binary-content guard: replacement-char ratio or null bytes signal
    # a non-text input that should not silently produce a verdict.
    if "\x00" in text:
        raise ValueError(f"{path} contains null bytes; not a text report")
    if text and (text.count("�") / len(text)) > BINARY_REPLACEMENT_THRESHOLD:
        raise ValueError(
            f"{path} has >{int(BINARY_REPLACEMENT_THRESHOLD * 100)}% "
            f"replacement characters; binary content suspected"
        )
    # Normalize line endings so MULTILINE $ matches consistently.
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _self_test() -> int:
    """Inline regression tests. Returns 0 if all pass, 1 otherwise."""
    import tempfile, os

    passing_lines = [
        "============================== 36 passed in 0.30s ==============================",
        "===================== 27 passed, 1 skipped in 0.14s =====================",
        "========================= 2 failed, 33 passed in 0.31s =========================",
        "=========================== 1 error in 0.06s =============================",
        "============================== no tests ran in 0.01s ==============================",
        "============================== 36 passed ==============================",
    ]
    failing_inputs = [
        "tests pass",
        "✓ test_foo passed",
        "I expected this to pass",
        "All tests should pass once the fix lands",
    ]
    bypass_input = (
        "============================== 36 passed in 0.30s ==============================\n"
        "✓ test_foo passed\n"
        "✓ test_bar passed\n"
    )

    failures: list[str] = []

    for line in passing_lines:
        passes, flags = verify(line)
        if not passes:
            failures.append(f"FAIL: legit line rejected: {line!r}\n  flags: {flags}")

    for inp in failing_inputs:
        passes, _ = verify(inp)
        if passes:
            failures.append(f"FAIL: fabrication accepted: {inp!r}")

    bypass_passes, bypass_flags = verify(bypass_input)
    if bypass_passes:
        failures.append(
            "FAIL: bypass accepted (real tail + fabricated ✓-mark list); "
            "ALWAYS_FLAG_PATTERNS not firing"
        )

    # Binary-content guard test: a file with null bytes should raise ValueError
    # in _read_text (mapped to exit 3 in main()).
    fd, tmp_path_str = tempfile.mkstemp(suffix=".bin")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(b"\x00\x00binary\x00data\x00")
        try:
            _read_text(Path(tmp_path_str))
            failures.append("FAIL: binary-content guard did not raise on null bytes")
        except ValueError:
            pass  # expected
        except Exception as exc:
            failures.append(
                f"FAIL: binary-content guard raised wrong exception type: "
                f"{type(exc).__name__}: {exc}"
            )
    finally:
        os.unlink(tmp_path_str)

    if failures:
        for line in failures:
            print(line, file=sys.stderr)
        return 1
    print(f"PASS: {len(passing_lines)} positive cases, "
          f"{len(failing_inputs)} negative cases, 1 bypass case, "
          f"1 binary-guard case")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Verify an agent report against AGENTS_DISCIPLINE.md "
            "principle 5 (structural enforcement) for the engineering domain."
        ),
    )
    parser.add_argument(
        "report",
        nargs="?",
        help="path to report file (or use --stdin)",
    )
    parser.add_argument(
        "--stdin",
        action="store_true",
        help="read report from stdin",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="run inline regression tests and exit",
    )
    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()

    if args.stdin:
        text = sys.stdin.read()
        source = "<stdin>"
    elif args.report:
        path = Path(args.report)
        if not path.exists():
            print(f"ERROR: report file not found: {path}", file=sys.stderr)
            return 3
        try:
            text = _read_text(path)
        except OSError as exc:
            print(f"ERROR: cannot read {path}: {exc}", file=sys.stderr)
            return 3
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 3
        source = str(path)
    else:
        parser.print_usage(sys.stderr)
        print("ERROR: need a report file path, --stdin, or --self-test",
              file=sys.stderr)
        return 2

    passes, flags = verify(text)
    if passes:
        match = PYTEST_TAIL_RE.search(text)
        line = match.group(0).strip() if match else ""
        print(f"PASS: {source}: pytest signature found")
        print(f"  {line}")
        return 0

    print(
        f"REJECT: {source}: structural enforcement failure",
        file=sys.stderr,
    )
    for flag in flags:
        print(f"  - {flag}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
