#!/usr/bin/env python3
"""Basic checks for this repo, run by CI on every pull request.

What it checks:
  - Markdown files that start with '---' have front matter that parses as YAML.
    SKILL.md files, and files matching a pattern in ci/needs-name.txt (one glob
    per line, relative to the repo root), must also have a non-empty 'name' and
    'description'. claude-agents lists '*.md' there, so it works under any folder name.
  - Python files compile.
  - Shell scripts pass 'bash -n' (syntax only); files ending in .test.sh are run.
  - JSON files parse.

Run locally:  python3 ci/check.py
Exit code is 1 if anything fails, with one line per problem.
"""
import json
import pathlib
import py_compile
import subprocess
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "archive", "backups"}
NEEDS_NAME = ("SKILL.md",)


def files(pattern):
    for path in ROOT.rglob(pattern):
        if not SKIP_DIRS.intersection(path.relative_to(ROOT).parts):
            yield path


def front_matter(text):
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---", 4)
    if end == -1:
        raise ValueError("front matter has no closing '---'")
    return yaml.safe_load(text[4:end]) or {}


NEEDS_NAME_FILE = ROOT / "ci" / "needs-name.txt"
NEEDS_NAME_GLOBS = [line.strip() for line in NEEDS_NAME_FILE.read_text().splitlines()
                    if line.strip() and not line.startswith("#")] if NEEDS_NAME_FILE.exists() else []


def is_agent_or_skill(path):
    rel = path.relative_to(ROOT)
    if path.name in NEEDS_NAME or path.name == "README.md":
        return path.name in NEEDS_NAME
    return any(rel.match(pattern) and len(rel.parts) == len(pathlib.PurePath(pattern).parts)
               for pattern in NEEDS_NAME_GLOBS)


problems = []

for path in files("*.md"):
    rel = path.relative_to(ROOT)
    try:
        meta = front_matter(path.read_text(encoding="utf-8"))
    except Exception as error:  # yaml errors and the missing-close case
        problems.append(f"{rel}: front matter does not parse ({error})")
        continue
    if is_agent_or_skill(path):
        if not isinstance(meta, dict):
            problems.append(f"{rel}: needs front matter with name and description")
            continue
        for key in ("name", "description"):
            if not str(meta.get(key) or "").strip():
                problems.append(f"{rel}: front matter is missing '{key}'")

for path in files("*.py"):
    try:
        py_compile.compile(str(path), doraise=True)
    except py_compile.PyCompileError as error:
        problems.append(f"{path.relative_to(ROOT)}: does not compile ({error.msg.strip()})")

for path in files("*.sh"):
    rel = path.relative_to(ROOT)
    result = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True)
    if result.returncode:
        problems.append(f"{rel}: shell syntax error ({result.stderr.strip()})")
    elif path.name.endswith(".test.sh"):
        result = subprocess.run(["bash", str(path)], capture_output=True, text=True, cwd=path.parent)
        if result.returncode:
            problems.append(f"{rel}: test failed\n{result.stdout[-800:]}{result.stderr[-800:]}")

for path in files("*.json"):
    try:
        json.loads(path.read_text(encoding="utf-8"))
    except Exception as error:
        problems.append(f"{path.relative_to(ROOT)}: invalid JSON ({error})")

for line in problems:
    print(line)
print(f"{len(problems)} problem(s)")
sys.exit(1 if problems else 0)
