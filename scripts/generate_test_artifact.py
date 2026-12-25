"""Generate sanitized JSON, Markdown, and HTML test report artifacts.

Usage:
    python scripts/generate_test_artifact.py --output-dir artifacts
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

from aicaller.config import settings
from aicaller.services.test_artifact import (
    CheckResult,
    build_test_artifact_bundle,
    write_test_artifacts,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _git_value(args: list[str]) -> str:
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=REPO_ROOT,
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return completed.stdout.strip() or "unknown"


def _run_check(name: str, command: list[str]) -> CheckResult:
    start = time.perf_counter()
    try:
        completed = subprocess.run(
            command,
            cwd=REPO_ROOT,
            check=False,
            capture_output=True,
            text=True,
            timeout=180,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        elapsed = time.perf_counter() - start
        return CheckResult(name=name, passed=False, summary=type(exc).__name__, duration_seconds=elapsed)

    elapsed = time.perf_counter() - start
    combined = "\n".join(part.strip() for part in (completed.stdout, completed.stderr) if part.strip())
    last_line = combined.splitlines()[-1] if combined else f"exit code {completed.returncode}"
    return CheckResult(
        name=name,
        passed=completed.returncode == 0,
        summary=last_line,
        duration_seconds=elapsed,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate Aicaller test report artifacts.")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=REPO_ROOT / "artifacts",
        help="Directory where JSON, Markdown, and HTML artifacts are written.",
    )
    parser.add_argument(
        "--skip-checks",
        action="store_true",
        help="Skip executing pytest/ruff and record checklist/readiness snapshot only.",
    )
    args = parser.parse_args(argv)

    if args.skip_checks:
        checks = (
            CheckResult(
                name="checks_skipped",
                passed=True,
                summary="Snapshot generated with --skip-checks",
            ),
        )
    else:
        checks = (
            _run_check("pytest", [sys.executable, "-m", "pytest", "-q"]),
            _run_check("ruff", [sys.executable, "-m", "ruff", "check", "."]),
        )

    bundle = build_test_artifact_bundle(
        checks=checks,
        git_commit=_git_value(["rev-parse", "--short", "HEAD"]),
        git_branch=_git_value(["rev-parse", "--abbrev-ref", "HEAD"]),
        checklist_path=REPO_ROOT / "docs" / "PROJECT_CHECKLIST.md",
        settings=settings,
    )
    outputs = write_test_artifacts(bundle, args.output_dir)
    for kind, path in outputs.items():
        print(f"ARTIFACT[{kind}]: {path}")
    return 0 if bundle.overall_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
