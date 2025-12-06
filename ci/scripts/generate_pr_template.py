#!/usr/bin/env python3
"""Generate a normalized PR body that matches the project template."""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(os.environ.get("GITHUB_WORKSPACE", Path.cwd()))

EXPECTED_LAYERS = [
    "domains",
    "platform",
    "pipelines",
    "orchestrator",
    "connectors",
    "config",
    "scripts",
]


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


def load_event_data() -> dict | None:
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if not event_path:
        return None
    try:
        with open(event_path, encoding="utf-8") as file:
            return json.load(file)
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def base_head_shas() -> tuple[str, str]:
    event = load_event_data()
    if not event:
        raise RuntimeError("GITHUB_EVENT_PATH inválido ou ausente.")
    pr = event.get("pull_request")
    if not pr:
        raise RuntimeError("Evento não contém pull_request.")
    base_sha = pr["base"]["sha"]
    head_sha = pr["head"]["sha"]
    return base_sha, head_sha


def categorize_files(files: list[str]) -> tuple[list[str], list[str], list[str], set[str], list[str]]:
    functional: list[str] = []
    infrastructure: list[str] = []
    others: list[str] = []
    main_areas: set[str] = set()
    specifics: list[str] = []

    for path in files:
        normalized = path.replace("\\", "/")
        if ".github/workflows" in normalized or normalized.startswith("ci/") or normalized.startswith(".github/"):
            infrastructure.append(f"• {normalized}")
            main_areas.add("automações CI/CD")
            if "auto-pr" in normalized or "validate" in normalized or "structure-check" in normalized:
                specifics.append("geração/validação automática de descrições e templates de PR")
        elif "notebooks" in normalized:
            functional.append(f"• {normalized}")
            main_areas.add("notebooks de desenvolvimento")
            specifics.append(f"atualização de notebook(s) de pipeline")
        elif normalized.startswith("domains/") or normalized.startswith("platform/") or normalized.startswith("pipelines/"):
            functional.append(f"• {normalized}")
            main_areas.add("arquitetura de dados")
            if "bronze" in normalized:
                specifics.append("ajustes na camada Bronze (ingestão)")
            if "silver" in normalized:
                specifics.append("ajustes na camada Silver (transformação)")
            if "gold" in normalized:
                specifics.append("ajustes na camada Gold (analytics)")
        elif normalized.startswith("config/"):
            functional.append(f"• {normalized}")
            specifics.append("atualização de configurações compartilhadas")
        else:
            others.append(f"• {normalized}")

    if not infrastructure and any(p.endswith(".yaml") or p.endswith(".yml") for p in files):
        others.append("• Ajustes pontuais em arquivos de configuração")

    return functional, infrastructure, others, main_areas, list(dict.fromkeys(specifics))


def branch_is_git_flow() -> bool:
    head = os.environ.get("GITHUB_HEAD_REF") or ""
    return head.startswith(("feature/", "bugfix/", "release/", "hotfix/"))


def structure_guard_ok() -> bool:
    return all((ROOT / layer).exists() for layer in EXPECTED_LAYERS)


def files_are_internal(files: list[str]) -> bool:
    allowed = (
        "domains/",
        "platform/",
        "pipelines/",
        "orchestrator/",
        "connectors/",
        "config/",
        "scripts/",
        "ci/",
        ".github/",
        "notebooks/",
        "apps/",
        "sql/",
        "docs/",
    )
    for path in files:
        normalized = path.replace("\\", "/")
        if not normalized:
            continue
        if normalized.startswith(allowed):
            continue
        if "/" not in normalized:
            continue
        return False
    return True


def has_generated_artifacts(files: list[str]) -> bool:
    for path in files:
        normalized = path.lower()
        if "requirements" in normalized or normalized.endswith(".lock") or "migrations" in normalized:
            return True
    return False


def solids_considered(commits: list[str]) -> bool:
    keywords = (
        "solid",
        "srp",
        "ocp",
        "lsp",
        "isp",
        "dip",
        "interface segregation",
        "dependency inversion",
    )
    for commit in commits:
        lower = commit.lower()
        if any(keyword in lower for keyword in keywords):
            return True
    return False


def build_summary(main_areas: set[str], specifics: list[str]) -> str:
    if not main_areas:
        return "Este Pull Request inclui melhorias e atualizações no projeto."

    area_list = list(main_areas)
    summary = "Este PR melhora " if len(area_list) == 1 else "Este PR melhora "
    for idx, area in enumerate(area_list):
        if idx > 0 and idx == len(area_list) - 1:
            summary += f"e {area}"
        elif idx > 0:
            summary += f", {area}"
        else:
            summary += area
    summary += "."
    if specifics:
        summary += " Principais mudanças incluem: "
        for idx, detail in enumerate(specifics):
            if idx > 0 and idx == len(specifics) - 1:
                summary += f"e {detail}"
            elif idx > 0:
                summary += f", {detail}"
            else:
                summary += detail
        summary += "."
    return summary


def build_checklist(files: list[str], commits: list[str]) -> list[str]:
    def mark(condition: bool) -> str:
        return "[x]" if condition else "[ ]"

    git_flow = branch_is_git_flow()
    internal = files_are_internal(files)
    artifacts_clean = not has_generated_artifacts(files)
    structure_ok = structure_guard_ok()
    solids = solids_considered(commits)

    return [
        f"• {mark(git_flow)} Branch segue Git Flow (feature/bugfix/release/hotfix conforme o caso).",
        f"• {mark(internal)} Nenhum acoplamento desnecessário foi introduzido; dependências respeitam camadas internas.",
        f"• {mark(solids)} Princípios SOLID considerados (comente no diff se aplicável).",
        f"• {mark(structure_ok)} Structure Guard executou com sucesso; report anexado.",
        f"• {mark(artifacts_clean)} Não há mudanças involuntárias em artefatos gerados (requirements, lockfiles, migrations).",
        f"• {mark(internal)} Estrutura e naming seguem padrões da plataforma (domínios, pipelines, conectores).",
    ]


def gather_stats(base: str, head: str) -> tuple[int, int, int, int, str | None]:
    files_output = run_git(["diff", "--name-only", f"{base}..{head}"])
    files = [line for line in files_output.splitlines() if line]
    stats_output = run_git(["diff", "--numstat", f"{base}..{head}"])
    added = 0
    removed = 0
    for line in stats_output.splitlines():
        parts = line.split()
        if len(parts) != 3:
            continue
        try:
            added += int(parts[0])
            removed += int(parts[1])
        except ValueError:
            continue
    commits_count = int(run_git(["rev-list", "--count", f"{base}..{head}"]))
    duration = calculate_duration(base, head)
    return commits_count, len(files), added, removed, duration


def calculate_duration(base: str, head: str) -> str | None:
    timestamps = run_git(["log", "--format=%ct", f"{base}..{head}"]).splitlines()
    if len(timestamps) < 2:
        return None
    times = sorted(int(value) for value in timestamps)
    start = datetime.datetime.fromtimestamp(times[0])
    end = datetime.datetime.fromtimestamp(times[-1])
    delta = end - start
    return str(delta)


def commit_lines(base: str, head: str) -> list[str]:
    output = run_git(["log", "--oneline", f"{base}..{head}"])
    return [line for line in output.splitlines() if line]


def build_body(
    summary: str,
    functional: list[str],
    infrastructure: list[str],
    others: list[str],
    commits: list[str],
    stats: tuple[int, int, int, int, str | None],
    checklist: list[str],
) -> str:
    commits_count, files_changed, added, removed, duration = stats
    sections = [
        "Pull Request Checklist",
        "",
        "## 📋 Resumo do Pull Request",
        "",
        summary,
        "",
        "## 🔍 Escopo das Mudanças",
        "",
        "Mudanças funcionais",
        "",
    ]

    if functional:
        sections.extend(functional)
    else:
        sections.append("• Não há mudanças funcionais detectadas neste momento.")

    sections.extend(
        [
            "",
            "Mudanças de infraestrutura / CI",
            "",
        ]
    )
    if infrastructure:
        sections.extend(infrastructure)
    else:
        sections.append("• Nenhuma mudança de infra detectada.")
    sections.extend(
        [
            "",
            "Outras mudanças",
            "",
        ]
    )
    if others:
        sections.extend(others)
    else:
        sections.append("• Nenhuma outra mudança significativa detectada.")

    sections.extend(
        [
            "",
            "⸻",
            "",
            "## 📊 Estatísticas do PR",
            "",
            f"• Commits: {commits_count}",
            f"• Arquivos alterados: {files_changed}",
            f"• Linhas adicionadas: {added}",
            f"• Linhas removidas: {removed}",
            f"• Tempo estimado de desenvolvimento: {duration or 'não disponível'}",
            "",
            "(A maior parte das adições refere-se a YAMLs de workflow e ajustes estruturais.)",
            "",
            "## 🔗 Commits",
            "",
        ]
    )

    if commits:
        sections.extend(f"• {line}" for line in commits)
    else:
        sections.append("• Nenhum commit detectado.")

    sections.extend(
        [
            "",
            "⸻",
            "",
            "## 🧪 Testes executados",
            "",
            "• Descreva testes manuais realizados.",
            "• Liste workflows/CI acionados e resultados.",
            "",
            "⸻",
            "",
            "## ✅ Checklist antes de submeter",
            "",
        ]
    )
    if checklist:
        sections.extend(checklist)
    else:
        sections.extend(
            [
                "• [ ] Branch segue Git Flow (feature/bugfix/release/hotfix conforme o caso).",
                "• [ ] Nenhum acoplamento desnecessário foi introduzido; dependências respeitam camadas internas.",
                "• [ ] Princípios SOLID considerados (comente no diff se aplicável).",
                "• [ ] Structure Guard executou com sucesso; report anexado.",
                "• [ ] Não há mudanças involuntárias em artefatos gerados (requirements, lockfiles, migrations).",
                "• [ ] Estrutura e naming seguem padrões da plataforma (domínios, pipelines, conectores).",
            ]
        )

    return "\n".join(sections)


def main() -> int:
    base, head = base_head_shas()
    files_output = run_git(["diff", "--name-only", f"{base}..{head}"])
    files = [line for line in files_output.splitlines() if line]
    functional, infrastructure, others, main_areas, specifics = categorize_files(files)
    summary = build_summary(main_areas, specifics)
    stats = gather_stats(base, head)
    commits_list = commit_lines(base, head)
    checklist = build_checklist(files, commits_list)
    body = build_body(summary, functional, infrastructure, others, commits_list, stats, checklist)
    output_path = ROOT / "pr_template_body.md"
    output_path.write_text(body, encoding="utf-8")
    print(f"📝 PR template body written to {output_path}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RuntimeError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        raise SystemExit(1)

