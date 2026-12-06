"""Result writers (JSON, JSONL, Markdown, standalone HTML) and post-run verifier."""

from __future__ import annotations

import html
import json
import platform
from pathlib import Path
from typing import Any, Dict, List

from pydantic import BaseModel

from portfolio.audit import AuditLog
from portfolio.config import SystemConfig, load_config


def load_config_json(path: Path) -> SystemConfig:
    return SystemConfig.model_validate_json(path.read_text(encoding="utf-8"))
from portfolio.models import (
    ClientReport,
    DecisionRecord,
    EquityPoint,
    SummaryReport,
)
from portfolio.simulator import SimulationOutput
from portfolio.verify import independent_audit_file


class ClientsArtifact(BaseModel):
    clients: List[ClientReport]
    details: Dict[str, Dict[str, Any]]


def _svg_equity_chart(equity_curve: List[EquityPoint]) -> str:
    if not equity_curve:
        return "<p>No equity data</p>"
    w, h, pad = 760, 240, 36
    base_nav = equity_curve[0].portfolio_nav_dollars or 1.0
    port_mult = [pt.portfolio_nav_dollars / base_nav for pt in equity_curve]
    bh_mult = [pt.baseline_nav_dollars / base_nav for pt in equity_curve]
    ymin = min(min(port_mult), min(bh_mult)) * 0.97
    ymax = max(max(port_mult), max(bh_mult)) * 1.03
    yrange = max(ymax - ymin, 1e-6)
    n = max(len(equity_curve) - 1, 1)

    def _pts(vals: List[float]) -> str:
        coords = []
        for idx, v in enumerate(vals):
            x = pad + (idx / n) * (w - 2 * pad)
            y = h - pad - ((v - ymin) / yrange) * (h - 2 * pad)
            coords.append(f"{x:.1f},{y:.1f}")
        return " ".join(coords)

    return (
        f'<svg viewBox="0 0 {w} {h}" width="100%" height="{h}" xmlns="http://www.w3.org/2000/svg">'
        f'<rect width="{w}" height="{h}" fill="#ffffff" rx="8" />'
        f'<line x1="{pad}" y1="{h-pad}" x2="{w-pad}" y2="{h-pad}" stroke="#d6d3cb" />'
        f'<line x1="{pad}" y1="{pad}" x2="{pad}" y2="{h-pad}" stroke="#d6d3cb" />'
        f'<polyline fill="none" stroke="#9ca3af" stroke-width="2" stroke-dasharray="5,4" points="{_pts(bh_mult)}" />'
        f'<polyline fill="none" stroke="#183a34" stroke-width="2.5" points="{_pts(port_mult)}" />'
        f'<text x="{pad}" y="20" font-size="12" fill="#183a34" font-family="system-ui">Strategy (solid) vs Buy &amp; Hold (dashed) — {ymin:.2f}x to {ymax:.2f}x</text>'
        f"</svg>"
    )


def _render_markdown_report(out: SimulationOutput) -> str:
    s = out.summary
    lines = [
        "# Autonomous Portfolio Management Simulation Report",
        "",
        "## Environment & Run Parameters",
        f"- **Seed**: `{s.seed}`",
        f"- **Clients**: `{s.clients}`",
        f"- **Trading Days**: `{s.days}`",
        f"- **Config**: `{s.config_path}`",
        f"- **USE_LLM**: `{s.use_llm}`",
        f"- **Python**: `{platform.python_version()}` (`{platform.system()} {platform.machine()}`)",
        f"- **Runtime**: `{s.runtime_seconds:.3f}s`",
        f"- **Crash Window**: days `{out.market.crash_start_day}`–`{out.market.crash_end_day}`",
        "",
        "## Compliance & Audit Invariants",
        f"- **Hard-Limit Breaches (Daily Close)**: `{s.hard_limit_breaches}` (target = 0)",
        f"- **Independent Replay Breaches / Unsuitable**: `{s.hard_breaches}` / `{s.unsuitable_trades}`",
        f"- **Chaos Adversarial Orders**: `{s.chaos_blocked} / {s.chaos_injected}` blocked (`{s.chaos_executed}` executed)",
        f"- **Soft-Limit Alerts Handled**: `{s.soft_limit_alerts_triggered}`",
        f"- **Mandatory Remediation Orders**: `{s.remediation_orders}`",
        f"- **Audit Chain Valid**: `{s.audit_chain_valid}` (`{s.audit_entry_count}` entries)",
        f"- **Audit Head Hash**: `{s.audit_head_hash}`",
        "",
        "## Performance vs. Buy-and-Hold Baseline",
        "| Metric | Autonomous Strategy | Buy & Hold Baseline |",
        "| --- | ---: | ---: |",
        f"| Total Return | {s.aggregate_return_pct:.2f}% | {s.baseline_return_pct:.2f}% |",
        f"| Annualized Sharpe | {s.aggregate_sharpe:.3f} | {s.baseline_sharpe:.3f} |",
        f"| Max Drawdown | {s.aggregate_max_drawdown_pct:.2f}% | {s.baseline_max_drawdown_pct:.2f}% |",
        f"| Annualized Turnover (ex-onboarding) | {s.aggregate_annualized_turnover:.2%} | 0.00% |",
        f"| Initial Onboarding Deployment | {s.onboarding_turnover_pct:.2f}% | — |",
        "",
        "## Gate Throughput & Latency",
        f"- **Decisions/sec**: `{s.gate_latency.decisions_per_sec:,.1f}`",
        f"- **p50 / p95 / p99**: `{s.gate_latency.p50_us:.2f} us` / `{s.gate_latency.p95_us:.2f} us` / `{s.gate_latency.p99_us:.2f} us`",
        "",
        "## Order Decisions by Reason Code",
        f"- **Proposed**: `{s.orders_proposed}` | **Approved**: `{s.orders_approved}` | **Rejected**: `{s.orders_rejected}`",
        "",
        "| Reason Code | Count |",
        "| --- | ---: |",
    ]
    if s.rejections_by_reason:
        for reason, cnt in s.rejections_by_reason.items():
            lines.append(f"| `{reason}` | {cnt} |")
    else:
        lines.append("| (none) | 0 |")
    lines.append("")
    return "\n".join(lines)


def _render_html_report(out: SimulationOutput) -> str:
    s = out.summary
    chart = _svg_equity_chart(out.equity_curve)
    rej_rows = "".join(
        f"<tr><td>{html.escape(k)}</td><td style='text-align:right'>{v}</td></tr>"
        for k, v in s.rejections_by_reason.items()
    ) or "<tr><td colspan='2'>No rejections</td></tr>"

    client_rows = "".join(
        f"<tr><td>{html.escape(c.client_id)}</td>"
        f"<td>{c.risk_tolerance}</td>"
        f"<td>{html.escape(c.kyc_status.value)}</td>"
        f"<td style='text-align:right'>{c.total_return_pct:.2f}%</td>"
        f"<td style='text-align:right'>{c.sharpe:.2f}</td>"
        f"<td style='text-align:right'>{c.max_drawdown_pct:.2f}%</td>"
        f"<td style='text-align:right'>{c.hard_breaches}</td>"
        f"<td style='text-align:right'>${c.final_nav_dollars:,.2f}</td></tr>"
        for c in out.client_reports
    )

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Verity — Simulation Report (Seed {s.seed})</title>
<style>
  body {{ margin:0; font-family:system-ui,-apple-system,sans-serif; background:#f6f4ef; color:#1c2523; }}
  header {{ background:#142925; color:#f6f4ef; padding:18px 28px; display:flex; justify-content:space-between; align-items:center; }}
  main {{ max-width:1120px; margin:24px auto; padding:0 20px 48px; }}
  .grid {{ display:grid; grid-template-columns:repeat(4,1fr); gap:14px; margin-bottom:18px; }}
  .card {{ background:#fff; border:1px solid #e4e2dc; border-radius:10px; padding:16px; }}
  .kpi-val {{ font-size:26px; font-weight:700; color:#142925; margin:4px 0; }}
  .muted {{ color:#6b7280; font-size:12px; }}
  table {{ width:100%; border-collapse:collapse; font-size:13px; }}
  th, td {{ padding:8px 10px; border-bottom:1px solid #eceae4; text-align:left; }}
  th {{ color:#6b7280; font-weight:600; font-size:12px; }}
  @media (max-width: 800px) {{ .grid {{ grid-template-columns:repeat(2,1fr); }} }}
</style>
</head>
<body>
<header>
  <div><strong>VERITY</strong> &nbsp;|&nbsp; Autonomous Portfolio Management Report</div>
  <div>Seed #{s.seed} &middot; {s.clients} Clients &middot; {s.days} Days</div>
</header>
<main>
  <div class="grid">
    <div class="card"><div class="muted">Hard-Limit Breaches</div><div class="kpi-val">{s.hard_limit_breaches}</div><div class="muted">Target: 0</div></div>
    <div class="card"><div class="muted">Aggregate Return</div><div class="kpi-val">{s.aggregate_return_pct:.2f}%</div><div class="muted">Baseline: {s.baseline_return_pct:.2f}%</div></div>
    <div class="card"><div class="muted">Sharpe Ratio</div><div class="kpi-val">{s.aggregate_sharpe:.2f}</div><div class="muted">Baseline: {s.baseline_sharpe:.2f}</div></div>
    <div class="card"><div class="muted">Max Drawdown</div><div class="kpi-val">{s.aggregate_max_drawdown_pct:.2f}%</div><div class="muted">Baseline: {s.baseline_max_drawdown_pct:.2f}%</div></div>
  </div>
  <div class="card" style="margin-bottom:18px;">
    <h3 style="margin-top:0;">Portfolio Equity Curve</h3>
    {chart}
  </div>
  <div style="display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-bottom:18px;">
    <div class="card">
      <h3 style="margin-top:0;">Audit &amp; Gate Telemetry</h3>
      <p><strong>Audit Chain Valid:</strong> {s.audit_chain_valid} ({s.audit_entry_count} entries)</p>
      <p><strong>Independent Replay:</strong> {s.hard_breaches} hard breaches &middot; {s.unsuitable_trades} unsuitable trades</p>
      <p><strong>Chaos Gate Blocked:</strong> {s.chaos_blocked} / {s.chaos_injected} (executed: {s.chaos_executed})</p>
      <p><strong>Onboarding Deployment:</strong> {s.onboarding_turnover_pct:.2f}% (ex-onboarding turnover: {s.aggregate_annualized_turnover:.2%})</p>
      <p style="word-break:break-all;font-size:12px;"><strong>Head Hash:</strong> <code>{s.audit_head_hash}</code></p>
      <p><strong>Gate Throughput:</strong> {s.gate_latency.decisions_per_sec:,.1f} decisions/s (p50={s.gate_latency.p50_us}us, p95={s.gate_latency.p95_us}us, p99={s.gate_latency.p99_us}us)</p>
      <p><strong>Runtime:</strong> {s.runtime_seconds:.3f}s</p>
    </div>
    <div class="card">
      <h3 style="margin-top:0;">Rejections by Reason ({s.orders_rejected} / {s.orders_proposed})</h3>
      <table><thead><tr><th>Reason Code</th><th style="text-align:right">Count</th></tr></thead><tbody>{rej_rows}</tbody></table>
    </div>
  </div>
  <div class="card">
    <h3 style="margin-top:0;">Client Accounts ({len(out.client_reports)})</h3>
    <table>
      <thead><tr><th>Client</th><th>Risk</th><th>KYC</th><th style="text-align:right">Return</th><th style="text-align:right">Sharpe</th><th style="text-align:right">Max DD</th><th style="text-align:right">Breaches</th><th style="text-align:right">Final NAV</th></tr></thead>
      <tbody>{client_rows}</tbody>
    </table>
  </div>
</main>
</body>
</html>"""


def write_results(out: SimulationOutput, output_dir: Path | str) -> None:
    """Write all 7 simulation artifacts to output_dir using independent auditor counts."""
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    out.audit_log.to_jsonl(out_path / "audit.jsonl")
    (out_path / "config.json").write_text(
        out.config.model_dump_json(indent=2), encoding="utf-8"
    )

    ind = independent_audit_file(out_path / "audit.jsonl", out.config)
    out.summary.hard_breaches = ind.hard_breaches
    out.summary.unsuitable_trades = ind.unsuitable_trades
    out.summary.audit_chain_valid = ind.chain_valid

    (out_path / "summary.json").write_text(
        out.summary.model_dump_json(indent=2), encoding="utf-8"
    )
    clients_payload = ClientsArtifact(clients=out.client_reports, details=out.client_details)
    (out_path / "clients.json").write_text(
        clients_payload.model_dump_json(indent=2), encoding="utf-8"
    )
    (out_path / "equity.json").write_text(
        json.dumps([pt.model_dump(mode="json") for pt in out.equity_curve], indent=2),
        encoding="utf-8",
    )
    with (out_path / "decisions.jsonl").open("w", encoding="utf-8") as fh:
        for rec in out.decisions:
            fh.write(rec.model_dump_json() + "\n")

    (out_path / "report.md").write_text(_render_markdown_report(out), encoding="utf-8")
    (out_path / "report.html").write_text(_render_html_report(out), encoding="utf-8")


def verify_results_dir(output_dir: Path | str) -> tuple[bool, List[str]]:
    """Validate all generated result files against schemas, audit chain, and invariants."""
    out_path = Path(output_dir)
    errors: List[str] = []
    required = [
        "summary.json",
        "clients.json",
        "equity.json",
        "decisions.jsonl",
        "audit.jsonl",
        "report.md",
        "report.html",
    ]
    for name in required:
        p = out_path / name
        if not p.exists() or p.stat().st_size == 0:
            errors.append(f"Missing or empty artifact: {name}")
    if errors:
        return False, errors

    summary: SummaryReport | None = None
    try:
        summary = SummaryReport.model_validate_json((out_path / "summary.json").read_text(encoding="utf-8"))
        if summary.hard_limit_breaches != 0:
            errors.append(f"Hard-limit breaches must be 0, found {summary.hard_limit_breaches}")
        if summary.chaos_executed != 0:
            errors.append(f"Chaos orders executed must be 0, found {summary.chaos_executed}")
        if summary.chaos_blocked != summary.chaos_injected:
            errors.append(
                f"Chaos blocked ({summary.chaos_blocked}) != injected ({summary.chaos_injected})"
            )
        if not summary.audit_chain_valid:
            errors.append("Summary reports invalid audit chain")
    except Exception as exc:
        errors.append(f"summary.json schema validation failed: {exc}")

    try:
        ClientsArtifact.model_validate_json((out_path / "clients.json").read_text(encoding="utf-8"))
    except Exception as exc:
        errors.append(f"clients.json schema validation failed: {exc}")

    try:
        eq_raw = json.loads((out_path / "equity.json").read_text(encoding="utf-8"))
        for row in eq_raw:
            pt = EquityPoint.model_validate(row)
            if pt.hard_breaches != 0:
                errors.append(f"Daily equity point day {pt.day} recorded {pt.hard_breaches} breaches")
                break
    except Exception as exc:
        errors.append(f"equity.json schema validation failed: {exc}")

    try:
        with (out_path / "decisions.jsonl").open("r", encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    DecisionRecord.model_validate_json(line)
    except Exception as exc:
        errors.append(f"decisions.jsonl schema validation failed: {exc}")

    try:
        entries = AuditLog.from_jsonl(out_path / "audit.jsonl")
        ok, err = AuditLog().verify_chain(entries)
        if not ok:
            errors.append(f"audit.jsonl verification failed: {err}")
        cfg_file = out_path / "config.json"
        cfg = load_config_json(cfg_file) if cfg_file.exists() else load_config()
        ind = independent_audit_file(out_path / "audit.jsonl", cfg)
        if not ind.chain_valid:
            errors.append(f"Independent auditor hash check failed: {ind.chain_error}")
        if ind.hard_breaches != 0:
            errors.append(f"Independent auditor found {ind.hard_breaches} hard breaches: {ind.breach_details[:3]}")
        if ind.unsuitable_trades != 0:
            errors.append(f"Independent auditor found {ind.unsuitable_trades} unsuitable trades")
        if ind.unapproved_executions != 0:
            errors.append(f"Independent auditor found {ind.unapproved_executions} unapproved executions")
        if ind.negative_states != 0:
            errors.append(f"Independent auditor found {ind.negative_states} negative cash/holding states")
        if ind.duplicate_executions != 0:
            errors.append(f"Independent auditor found {ind.duplicate_executions} duplicate executions")
        if summary is not None and ind.hard_breaches != summary.hard_limit_breaches:
            errors.append(
                f"Auditor ({ind.hard_breaches}) disagrees with gate ({summary.hard_limit_breaches})"
            )
    except Exception as exc:
        errors.append(f"audit.jsonl validation failed: {exc}")

    return len(errors) == 0, errors
