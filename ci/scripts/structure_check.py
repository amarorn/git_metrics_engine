#!/usr/bin/env python3
"""Validate the repository layout, summarize PR deltas, and optionally update ClickUp."""

from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(os.environ.get("GITHUB_WORKSPACE", Path.cwd()))

EXPECTED_LAYERS = [
    ("domains", "capsules that encapsulate domain logic (gold/silver/bronze)"),
    ("platform", "shared platform utilities, connectors, and orchestration helpers"),
    ("pipelines", "entry points for the data pipelines"),
    ("orchestrator", "jobs and dags that execute the pipelines"),
    ("connectors", "raw connectors for external systems"),
    ("config", "configuration templates referenced across layers"),
    ("scripts", "developer and maintenance automation scripts"),
]


def run_git(args: list[str]) -> str:
    """Run a git command relative to the repository root."""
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


def validate_layers() -> list[str]:
    """Ensure every medalhão layer referenced in the architecture exists."""
    issues = []
    for relative_path, description in EXPECTED_LAYERS:
        full_path = ROOT / relative_path
        if not full_path.exists():
            issues.append(f"- {relative_path}: {description}")
    return issues


def base_ref() -> str:
    """Determine the base branch from the GitHub context or fall back to main."""
    base = os.environ.get("GITHUB_BASE_REF") or os.environ.get("BASE_REF")
    if not base:
        return "origin/main"
    return f"origin/{base}"


def changed_files(base: str) -> list[str]:
    """Return the list of files changed in the current branch relative to the base."""
    output = run_git(["diff", "--name-only", f"{base}...HEAD"])
    return [line for line in output.splitlines() if line]


def diff_stats(base: str) -> tuple[list[tuple[int, int, str]], int, int]:
    """Collect add + delete counts for every file touched."""
    output = run_git(["diff", "--numstat", f"{base}...HEAD"])
    results: list[tuple[int, int, str]] = []
    added = deleted = 0
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        add, rem, path = parts
        try:
            add_count = int(add)
            remove_count = int(rem)
        except ValueError:
            continue
        added += add_count
        deleted += remove_count
        results.append((add_count, remove_count, path))
    return results, added, deleted


def implementation_summary(base: str) -> list[str]:
    """Summarize commit messages for the PR."""
    output = run_git(["log", f"{base}...HEAD", "--oneline", "-n", "10"])
    return [line for line in output.splitlines() if line]


def implementation_duration(base: str) -> str | None:
    """Measure time between the oldest and newest commit in the PR."""
    times = run_git(["log", f"{base}...HEAD", "--format=%ct"]).splitlines()
    if len(times) < 2:
        return None
    timestamps = sorted(int(value) for value in times)
    start = datetime.datetime.fromtimestamp(timestamps[0])
    end = datetime.datetime.fromtimestamp(timestamps[-1])
    delta = end - start
    return str(delta)


def build_report_lines(
    files: list[str],
    stats: list[tuple[int, int, str]],
    added: int,
    deleted: int,
    summary: list[str],
    duration: str | None,
) -> list[str]:
    """Format the report that is printed to the log and sent to ClickUp."""
    lines: list[str] = ["✅ Estrutura medalhão verificada.", ""]

    lines.append("Arquivos alterados:")
    if files:
        lines.extend(f"- {file_path}" for file_path in files)
    else:
        lines.append("- Nenhum arquivo detectado em relação ao branch base.")

    lines.append("")
    lines.append("Linhas adicionadas/removidas por arquivo:")
    if stats:
        lines.extend(f"- {path}: +{add} / -{rem}" for add, rem, path in stats)
        lines.append(f"Total: +{added} / -{deleted}")
    else:
        lines.append("- Nenhuma alteração nas métricas de linhas.")

    lines.append("")
    lines.append("Resumo da implementação:")
    if summary:
        lines.extend(f"- {entry}" for entry in summary)
    else:
        lines.append("- Não há commits novos para resumir.")

    lines.append("")
    if duration:
        lines.append(f"Duração aproximada do trabalho: {duration}")
    else:
        lines.append("Duração não disponível (poucos commits para medir).")

    return lines


def build_clickup_comment(report_lines: list[str]) -> str:
    """Add a header so ClickUp comments are easier to find."""
    header = "📋 Structure Guard report"
    spacer = "-" * len(header)
    return "\n".join([header, spacer, *report_lines])


CLICKUP_PATTERN = re.compile(r"\bCU-?\d+\b", re.IGNORECASE)


def discover_clickup_task_id() -> str | None:
    """Find a ClickUp task ID by env or branch/title metadata."""
    env_id = os.environ.get("CLICKUP_TASK_ID")
    if env_id:
        return env_id.strip()

    candidates: list[str | None] = [
        os.environ.get("GITHUB_HEAD_REF"),
        os.environ.get("GITHUB_REF"),
    ]
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    event_data: dict | None = None
    if event_path:
        try:
            with open(event_path, "r", encoding="utf-8") as file:
                event_data = json.load(file)
        except (FileNotFoundError, json.JSONDecodeError):
            event_data = None

    if event_data:
        pr = event_data.get("pull_request") or {}
        candidates.extend(
            [
                pr.get("title"),
                pr.get("body"),
                pr.get("head", {}).get("ref"),
                pr.get("base", {}).get("ref"),
            ]
        )

    for text in (value for value in candidates if isinstance(value, str)):
        match = CLICKUP_PATTERN.search(text)
        if match:
            return match.group(0).upper()
    return None


def post_clickup_comment(task_id: str, token: str, comment: str) -> None:
    """Post the generated report as a comment on the ClickUp task."""
    url = f"https://api.clickup.com/api/v2/task/{task_id}/comment"
    payload = json.dumps({"comment_text": comment}).encode("utf-8")
    headers = {
        "Authorization": token,
        "Content-Type": "application/json",
    }

    request_obj = urllib.request.Request(
        url,
        data=payload,
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request_obj, timeout=15) as response:
            if not 200 <= response.status < 300:
                raise RuntimeError(
                    f"status {response.status}; {response.read().decode(errors='ignore')}"
                )
    except urllib.error.HTTPError as exc:
        raise RuntimeError(
            f"{exc.code} {exc.reason}: {exc.read().decode(errors='ignore')}"
        ) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(str(exc)) from exc


def main() -> int:
    base = base_ref()
    try:
        missing = validate_layers()
    except Exception as err:  # pragma: no cover
        print(f"❌ Falha ao validar a estrutura: {err}", file=sys.stderr)
        return 1

    if missing:
        print("Estrutura mandatória incompleta:")
        print("\n".join(missing))
        print(
            "Garanta a arquitetura em medalhão (domínio → aplicação → infra) antes de prosseguir."
        )
        return 1

    files = changed_files(base)
    stats, added, deleted = diff_stats(base)
    summary = implementation_summary(base)
    duration = implementation_duration(base)

    report_lines = build_report_lines(files, stats, added, deleted, summary, duration)

    print("\n".join(report_lines))

    clickup_token = os.environ.get("CLICKUP_API_TOKEN")
    task_id = discover_clickup_task_id()
    if clickup_token and task_id:
        comment = build_clickup_comment(report_lines)
        try:
            post_clickup_comment(task_id, clickup_token, comment)
            print()
            print("✅ Comentário publicado no ClickUp.")
        except RuntimeError as err:
            print()
            print(f"⚠️ Falha ao publicar no ClickUp: {err}", file=sys.stderr)
    elif clickup_token:
        print()
        print(
            "⚠️ Não foi possível identificar o ID da tarefa do ClickUp; "
            "adicione um texto como 'CU-123' no título ou no nome da branch."
        )
    elif task_id:
        print()
        print("⚠️ Token do ClickUp ausente; defina o segredo CLICKUP_API_TOKEN.")

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RuntimeError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        raise SystemExit(1)

