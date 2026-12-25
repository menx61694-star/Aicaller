from __future__ import annotations

import html
import json
import platform
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from aicaller.config import Settings
from aicaller.security.controls import redact_secrets
from aicaller.services.release_readiness import evaluate_production_readiness

_CHECKBOX_PATTERN = re.compile(r"^- \[(x| )\]\s+", re.IGNORECASE)
_PHASE_HEADER_PATTERN = re.compile(r"^##\s+(Phase\s+\d+.*?)$")


@dataclass(frozen=True)
class CheckResult:
    name: str
    passed: bool
    summary: str
    duration_seconds: float | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "passed": self.passed,
            "summary": redact_secrets(self.summary),
            "duration_seconds": (
                round(self.duration_seconds, 3) if self.duration_seconds is not None else None
            ),
        }


@dataclass(frozen=True)
class PhaseChecklistSummary:
    phase: str
    completed: int
    total: int

    def to_dict(self) -> dict[str, object]:
        return {
            "phase": self.phase,
            "completed": self.completed,
            "total": self.total,
        }


@dataclass(frozen=True)
class TestArtifactBundle:
    __test__ = False

    generated_at: str
    git_commit: str
    git_branch: str
    python_version: str
    overall_passed: bool
    checks: tuple[CheckResult, ...]
    phases: tuple[PhaseChecklistSummary, ...]
    ready_for_beta: bool
    ready_for_production: bool
    blockers: tuple[str, ...]
    warnings: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": "1",
            "generated_at": self.generated_at,
            "git_commit": self.git_commit,
            "git_branch": self.git_branch,
            "python_version": self.python_version,
            "overall_passed": self.overall_passed,
            "checks": [check.to_dict() for check in self.checks],
            "phases": [phase.to_dict() for phase in self.phases],
            "readiness": {
                "ready_for_beta": self.ready_for_beta,
                "ready_for_production": self.ready_for_production,
                "blockers": list(self.blockers),
                "warnings": list(self.warnings),
            },
        }


def parse_checklist_progress(checklist_path: Path) -> tuple[PhaseChecklistSummary, ...]:
    """Summarize checked vs total items per phase from docs/PROJECT_CHECKLIST.md."""
    if not checklist_path.is_file():
        return ()
    phases: list[PhaseChecklistSummary] = []
    current_phase: str | None = None
    completed = 0
    total = 0

    for raw_line in checklist_path.read_text(encoding="utf-8").splitlines():
        header = _PHASE_HEADER_PATTERN.match(raw_line.strip())
        if header:
            if current_phase is not None:
                phases.append(PhaseChecklistSummary(current_phase, completed, total))
            current_phase = header.group(1)
            completed = 0
            total = 0
            continue
        if current_phase is not None:
            box = _CHECKBOX_PATTERN.match(raw_line.strip())
            if box:
                total += 1
                if box.group(1).lower() == "x":
                    completed += 1

    if current_phase is not None:
        phases.append(PhaseChecklistSummary(current_phase, completed, total))
    return tuple(phases)


def build_test_artifact_bundle(
    *,
    checks: tuple[CheckResult, ...],
    git_commit: str = "unknown",
    git_branch: str = "unknown",
    checklist_path: Path | None = None,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> TestArtifactBundle:
    timestamp = (now or datetime.now(UTC)).isoformat()
    phases = parse_checklist_progress(checklist_path) if checklist_path is not None else ()
    readiness = evaluate_production_readiness(settings or Settings())
    overall_passed = bool(checks) and all(item.passed for item in checks)
    return TestArtifactBundle(
        generated_at=timestamp,
        git_commit=git_commit.strip() or "unknown",
        git_branch=git_branch.strip() or "unknown",
        python_version=platform.python_version(),
        overall_passed=overall_passed,
        checks=checks,
        phases=phases,
        ready_for_beta=readiness.ready_for_beta,
        ready_for_production=readiness.ready_for_production,
        blockers=readiness.blockers,
        warnings=readiness.warnings,
    )


def render_markdown_report(bundle: TestArtifactBundle) -> str:
    """Render a sanitized Markdown test artifact report."""
    status = "PASS" if bundle.overall_passed else "FAIL"
    lines = [
        "# Aicaller Test Report Artifact",
        "",
        f"- **Status:** {status}",
        f"- **Generated at:** `{bundle.generated_at}`",
        f"- **Branch:** `{bundle.git_branch}`",
        f"- **Commit:** `{bundle.git_commit}`",
        f"- **Python:** `{bundle.python_version}`",
        f"- **Ready for beta:** `{bundle.ready_for_beta}`",
        f"- **Ready for production:** `{bundle.ready_for_production}`",
        "",
        "## Automated Checks",
        "",
        "| Check | Status | Duration (s) | Summary |",
        "|---|---|---:|---|",
    ]
    for check in bundle.checks:
        icon = "PASS" if check.passed else "FAIL"
        duration = f"{check.duration_seconds:.2f}" if check.duration_seconds is not None else "—"
        summary = redact_secrets(check.summary).replace("\n", " ").replace("|", "\\|")
        lines.append(f"| `{check.name}` | {icon} | {duration} | {summary} |")

    if bundle.phases:
        lines.extend(
            [
                "",
                "## Roadmap Checklist Progress",
                "",
                "| Phase | Completed | Total |",
                "|---|---:|---:|",
            ]
        )
        for phase in bundle.phases:
            lines.append(f"| {phase.phase} | {phase.completed} | {phase.total} |")

    if bundle.blockers:
        lines.extend(["", "## Remaining Release Blockers", ""])
        for blocker in bundle.blockers:
            lines.append(f"- `{blocker}`")

    return "\n".join(lines) + "\n"


def render_html_report(bundle: TestArtifactBundle) -> str:
    """Render a self-contained static HTML test report using strict HTML escaping."""
    status_label = "PASS" if bundle.overall_passed else "FAIL"
    status_class = "pass" if bundle.overall_passed else "fail"
    esc = html.escape

    check_rows = "\n".join(
        f"<tr><td><code>{esc(c.name)}</code></td>"
        f"<td><span class='badge {'pass' if c.passed else 'fail'}'>"
        f"{'PASS' if c.passed else 'FAIL'}</span></td>"
        f"<td class='num'>{f'{c.duration_seconds:.2f}s' if c.duration_seconds is not None else '—'}</td>"
        f"<td>{esc(redact_secrets(c.summary))}</td></tr>"
        for c in bundle.checks
    )

    phase_rows = "\n".join(
        f"<tr><td>{esc(p.phase)}</td>"
        f"<td class='num'>{p.completed} / {p.total}</td></tr>"
        for p in bundle.phases
    )

    blocker_items = "\n".join(f"<li><code>{esc(b)}</code></li>" for b in bundle.blockers)

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Aicaller Test Artifact Report</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; margin: 0; padding: 24px; background: #f4f6f8; color: #141b24; }}
    .wrap {{ max-width: 960px; margin: 0 auto; display: grid; gap: 16px; }}
    .card {{ background: #fff; border: 1px solid #dde3eb; border-radius: 10px; padding: 18px 20px; }}
    h1 {{ margin: 0 0 6px; font-size: 1.3rem; }}
    h2 {{ margin: 0 0 12px; font-size: 0.95rem; text-transform: uppercase; letter-spacing: 0.04em; color: #526071; }}
    .meta {{ display: flex; flex-wrap: wrap; gap: 14px; font-size: 0.85rem; color: #526071; }}
    .badge {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 0.74rem; font-weight: 700; }}
    .badge.pass {{ background: #ecfdf5; color: #0f766e; }}
    .badge.fail {{ background: #fef2f2; color: #b91c1c; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 0.86rem; }}
    th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid #e5eaf0; }}
    .num {{ text-align: right; font-family: ui-monospace, monospace; }}
    ul {{ margin: 0; padding-left: 18px; font-size: 0.86rem; }}
  </style>
</head>
<body>
  <main class="wrap">
    <section class="card">
      <h1>Aicaller Test Artifact Report <span class="badge {status_class}">{status_label}</span></h1>
      <div class="meta">
        <span>Branch: <code>{esc(bundle.git_branch)}</code></span>
        <span>Commit: <code>{esc(bundle.git_commit)}</code></span>
        <span>Python: <code>{esc(bundle.python_version)}</code></span>
        <span>Generated: <code>{esc(bundle.generated_at)}</code></span>
      </div>
    </section>
    <section class="card">
      <h2>Automated Checks</h2>
      <table>
        <thead><tr><th>Check</th><th>Status</th><th class="num">Duration</th><th>Summary</th></tr></thead>
        <tbody>{check_rows}</tbody>
      </table>
    </section>
    <section class="card">
      <h2>Roadmap Checklist Progress</h2>
      <table>
        <thead><tr><th>Phase</th><th class="num">Items Complete</th></tr></thead>
        <tbody>{phase_rows}</tbody>
      </table>
    </section>
    <section class="card">
      <h2>Remaining Release Blockers (Fail-Closed)</h2>
      <ul>{blocker_items or '<li>None</li>'}</ul>
    </section>
  </main>
</body>
</html>
"""


def write_test_artifacts(bundle: TestArtifactBundle, output_dir: Path) -> dict[str, Path]:
    """Write JSON, Markdown, and HTML test report artifacts into output_dir."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "aicaller-test-report.json"
    md_path = output_dir / "aicaller-test-report.md"
    html_path = output_dir / "aicaller-test-report.html"

    json_path.write_text(
        json.dumps(bundle.to_dict(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    md_path.write_text(render_markdown_report(bundle), encoding="utf-8")
    html_path.write_text(render_html_report(bundle), encoding="utf-8")
    return {"json": json_path, "markdown": md_path, "html": html_path}
