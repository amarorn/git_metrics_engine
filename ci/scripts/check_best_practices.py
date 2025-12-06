#!/usr/bin/env python3
"""Fail when code changes lack a matching test update."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(os.environ.get("GITHUB_WORKSPACE", Path.cwd()))


def run_git(args: list[str]) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if completed.returncode:
        raise RuntimeError(
            f"git {' '.join(args)} failed ({completed.returncode}): {completed.stderr.strip()}"
        )
    return completed.stdout.strip()


def base_ref() -> str:
    base = os.environ.get("GITHUB_BASE_REF") or os.environ.get("BASE_REF")
    if not base:
        return "origin/main"
    return f"origin/{base}"


def changed_files(base: str) -> list[str]:
    output = run_git(["diff", "--name-only", f"{base}...HEAD"])
    return [line.strip() for line in output.splitlines() if line.strip()]


def is_test_path(path: str) -> bool:
    parts = Path(path).parts
    return "tests" in parts or path.startswith("tests/") or path.endswith("_test.py")


def is_exempt_path(path: str) -> bool:
    normalized = path.replace("\\", "/")
    return normalized.startswith(("ci/", ".github/")) or normalized.startswith("docs/") or normalized.startswith("config/") or normalized.startswith("notebooks/")


def main() -> int:
    base = base_ref()
    files = changed_files(base)
    tests = [path for path in files if is_test_path(path)]
    code = [
        path
        for path in files
        if path.endswith(".py") and not is_test_path(path) and not is_exempt_path(path)
    ]

    print("Arquivos modificados:", ", ".join(files) or "nenhum")
    print("Arquivos de teste detectados:", ", ".join(tests) or "nenhum")

    if code and not tests:
        print(
            "❌ Boas práticas: alterações em código Python exigem também mudanças em testes.",
            file=sys.stderr,
        )
        print("Arquivos de código atualizados:", file=sys.stderr)
        for path in code:
            print(f"- {path}", file=sys.stderr)
        print("Inclua testes relacionados (qualquer arquivo em `tests/` ou contendo `tests` no caminho).", file=sys.stderr)
        return 1

    print("✅ Boas práticas atendidas (há alteração em testes quando há alterações de código).")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RuntimeError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        raise SystemExit(1)

