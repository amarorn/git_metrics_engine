#!/usr/bin/env python3
"""Ensure every PR body is filled according to the template."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

EVENT_PATH = os.environ.get("GITHUB_EVENT_PATH")
if not EVENT_PATH:
    raise SystemExit("GITHUB_EVENT_PATH is required for this tool.")


def load_event_body() -> str | None:
    try:
        with open(Path(EVENT_PATH), encoding="utf-8") as file:
            payload = json.load(file)
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"falha ao ler {EVENT_PATH}: {exc}") from exc

    pull_request = payload.get("pull_request")
    if not pull_request:
        return None
    return pull_request.get("body")


def require_section(pull_body: str, heading: str) -> None:
    if heading.lower() not in pull_body.lower():
        raise RuntimeError(f"cabeçalho {heading!r} ausente do corpo do PR.")


def main() -> int:
    body = load_event_body()
    if body is None:
        print("⚠️ Evento inválido (não há pull_request).", file=sys.stderr)
        return 0

    headings = [
        "## 📋 Resumo do Pull Request",
        "## 🔍 Escopo das Mudanças",
        "## 📊 Estatísticas do PR",
        "## 🔗 Commits",
        "## 🧪 Testes executados",
        "## ✅ Checklist antes de submeter",
    ]
    for heading in headings:
        require_section(body, heading)

    print("✅ Template preenchido corretamente.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RuntimeError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        raise SystemExit(1)

