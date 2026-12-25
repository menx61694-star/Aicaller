import importlib.util
import json
from datetime import UTC, datetime
from pathlib import Path

from aicaller.config import Settings
from aicaller.services.test_artifact import (
    CheckResult,
    build_test_artifact_bundle,
    parse_checklist_progress,
    render_html_report,
    render_markdown_report,
    write_test_artifacts,
)

SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "generate_test_artifact.py"


def _load_cli():
    spec = importlib.util.spec_from_file_location("generate_test_artifact", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_parse_checklist_progress_counts_phases(tmp_path: Path) -> None:
    checklist = tmp_path / "PROJECT_CHECKLIST.md"
    checklist.write_text(
        "## Phase 0 — Freeze\n- [x] One\n- [x] Two\n## Phase 1 — Telephony\n- [x] A\n- [ ] B\n",
        encoding="utf-8",
    )
    summary = parse_checklist_progress(checklist)
    assert [(p.phase, p.completed, p.total) for p in summary] == [
        ("Phase 0 — Freeze", 2, 2),
        ("Phase 1 — Telephony", 1, 2),
    ]


def test_artifact_bundle_redacts_secrets_and_escapes_html(tmp_path: Path) -> None:
    checklist = tmp_path / "PROJECT_CHECKLIST.md"
    checklist.write_text("## Phase 0 — Freeze\n- [x] Done\n", encoding="utf-8")

    bundle = build_test_artifact_bundle(
        checks=(
            CheckResult(
                name="pytest",
                passed=True,
                summary="361 passed <script>alert(1)</script> Bearer supersecret123",
                duration_seconds=1.8,
            ),
        ),
        git_commit="abc1234",
        git_branch="feat/test",
        checklist_path=checklist,
        settings=Settings(exotel_api_key="sk-should-not-appear"),
        now=datetime(2026, 12, 25, 13, 50, tzinfo=UTC),
    )

    outputs = write_test_artifacts(bundle, tmp_path / "out")
    data = json.loads(outputs["json"].read_text(encoding="utf-8"))
    md = render_markdown_report(bundle)
    html_out = render_html_report(bundle)

    assert data["overall_passed"] is True
    assert data["git_commit"] == "abc1234"
    assert "supersecret123" not in outputs["json"].read_text(encoding="utf-8")
    assert "sk-should-not-appear" not in outputs["json"].read_text(encoding="utf-8")
    assert "supersecret123" not in md
    assert "<script>" not in html_out
    assert "&lt;script&gt;" in html_out
    assert "innerHTML" not in html_out
    assert outputs["markdown"].is_file()
    assert outputs["html"].is_file()


def test_generate_test_artifact_cli_skip_checks(tmp_path: Path, capsys) -> None:
    cli = _load_cli()
    out_dir = tmp_path / "artifacts"
    code = cli.main(["--output-dir", str(out_dir), "--skip-checks"])
    captured = capsys.readouterr().out

    assert code == 0
    assert (out_dir / "aicaller-test-report.json").is_file()
    assert (out_dir / "aicaller-test-report.md").is_file()
    assert (out_dir / "aicaller-test-report.html").is_file()
    assert "ARTIFACT[json]" in captured
