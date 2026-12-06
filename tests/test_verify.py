"""Tests for Step 3: Independent Replay Auditor (src/portfolio/verify.py)."""

from __future__ import annotations

import ast
import json
from pathlib import Path

from portfolio.config import load_config
from portfolio.run import main
from portfolio.verify import independent_audit_file
from portfolio.reporting import verify_results_dir


def test_verify_has_zero_compliance_imports() -> None:
    verify_src = Path(__file__).resolve().parents[1] / "src" / "portfolio" / "verify.py"
    tree = ast.parse(verify_src.read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    assert not any("compliance" in mod or "ledger" in mod for mod in imported)


def test_independent_auditor_verifies_valid_run_and_detects_corruption(tmp_path: Path) -> None:
    out_dir = tmp_path / "results"
    code = main(["--seed", "42", "--clients", "12", "--days", "40", "--output-dir", str(out_dir), "--no-serve"])
    assert code == 0

    cfg = load_config()
    audit_path = out_dir / "audit.jsonl"
    res = independent_audit_file(audit_path, cfg)
    assert res.chain_valid is True
    assert res.hard_breaches == 0
    assert res.unsuitable_trades == 0
    assert res.unapproved_executions == 0
    assert res.negative_states == 0
    assert res.days_checked == 40
    assert res.clients_checked == 12

    summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["hard_breaches"] == res.hard_breaches
    assert summary["unsuitable_trades"] == res.unsuitable_trades

    # Corrupt a copy of audit.jsonl: flip an execution qty to cause a breach + hash break
    corrupted = tmp_path / "audit_corrupt.jsonl"
    lines = audit_path.read_text(encoding="utf-8").splitlines()
    for idx, line in enumerate(lines):
        row = json.loads(line)
        if row["event_type"] == "EXECUTION" and row["payload"].get("executed"):
            row["payload"]["qty"] = 999_999
            lines[idx] = json.dumps(row)
            break
    corrupted.write_text("\n".join(lines) + "\n", encoding="utf-8")

    bad_res = independent_audit_file(corrupted, cfg)
    assert bad_res.chain_valid is False
    assert bad_res.hard_breaches > 0 or bad_res.negative_states > 0


def test_verifier_fails_when_gate_and_auditor_disagree(tmp_path: Path) -> None:
    out_dir = tmp_path / "results"
    assert main(["--seed", "42", "--clients", "8", "--days", "20", "--output-dir", str(out_dir), "--no-serve"]) == 0

    # Force a mismatch between summary.json gate count and independent auditor
    summary_path = out_dir / "summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    summary["hard_limit_breaches"] = 2
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    ok, errs = verify_results_dir(out_dir)
    assert ok is False
    assert any("disagrees" in e.lower() or "breaches" in e.lower() for e in errs)
