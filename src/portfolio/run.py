"""CLI entrypoint for Autonomous Portfolio Management System."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Sequence

from rich.console import Console
from rich.table import Table

from portfolio.config import DEFAULT_LIMITS_PATH, load_config
from portfolio.reporting import verify_results_dir, write_results
from portfolio.simulator import run_simulation


def should_start_server(serve_flag: bool | None) -> bool:
    """Determine whether to start the FastAPI dashboard after simulation."""
    if serve_flag is False:
        return False
    serve_env = os.environ.get("SERVE", "").strip().lower()
    if serve_env in {"0", "false", "no"}:
        return False
    if os.environ.get("CI", "").strip().lower() in {"1", "true", "yes"}:
        return False
    if serve_flag is True:
        return True
    if serve_env in {"1", "true", "yes"}:
        return True
    return sys.stdin.isatty() and sys.stdout.isatty()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="portfolio.run",
        description="Autonomous Portfolio Management System simulator",
    )
    parser.add_argument("--seed", type=int, default=None, help="Random seed")
    parser.add_argument("--clients", type=int, default=None, help="Number of client accounts")
    parser.add_argument("--days", type=int, default=None, help="Number of trading days")
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_LIMITS_PATH,
        help="Path to limits YAML config",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("results"),
        help="Directory for simulation artifacts",
    )
    parser.add_argument(
        "--serve",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Start FastAPI dashboard after simulation (default: only when interactive TTY)",
    )
    parser.add_argument("--port", type=int, default=8000, help="FastAPI server port")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = load_config(args.config)

    seed = args.seed if args.seed is not None else cfg.simulation.default_seed
    clients = args.clients if args.clients is not None else cfg.simulation.default_clients
    days = args.days if args.days is not None else cfg.simulation.default_days

    out = run_simulation(
        seed=seed,
        n_clients=clients,
        days=days,
        config=cfg,
        config_path=str(args.config),
    )
    write_results(out, args.output_dir)

    verified, verify_errors = verify_results_dir(args.output_dir)

    s = out.summary
    console = Console()
    table = Table(title="Verity — Autonomous Portfolio Management Summary")
    table.add_column("Metric", style="cyan")
    table.add_column("Value", style="green")
    table.add_row("Seed / Horizon", f"Seed {s.seed} | {s.clients} clients x {s.days} days")
    table.add_row("Hard-Limit Breaches", f"{s.hard_limit_breaches} (Target: 0)")
    table.add_row("Audit Chain", f"{'VALID' if s.audit_chain_valid else 'INVALID'} ({s.audit_entry_count} entries)")
    table.add_row("Audit Head Hash", s.audit_head_hash[:16] + "...")
    table.add_row("Orders (Prop / App / Rej)", f"{s.orders_proposed} / {s.orders_approved} / {s.orders_rejected}")
    table.add_row("Chaos Blocked", f"{s.chaos_blocked} / {s.chaos_injected} (executed: {s.chaos_executed})")
    table.add_row("Strategy vs Baseline Return", f"{s.aggregate_return_pct:.2f}% vs {s.baseline_return_pct:.2f}%")
    table.add_row("Sharpe (Strategy / BH)", f"{s.aggregate_sharpe:.3f} vs {s.baseline_sharpe:.3f}")
    table.add_row("Max Drawdown (Strat / BH)", f"{s.aggregate_max_drawdown_pct:.2f}% vs {s.baseline_max_drawdown_pct:.2f}%")
    table.add_row(
        "Gate Latency",
        f"{s.gate_latency.decisions_per_sec:,.0f} dec/s (p50={s.gate_latency.p50_us}us, p99={s.gate_latency.p99_us}us)",
    )
    table.add_row("Wall Runtime", f"{s.runtime_seconds:.3f}s")
    table.add_row("Self-Verification", "PASSED" if verified else f"FAILED: {verify_errors}")
    console.print(table)

    if not verified:
        for err in verify_errors:
            console.print(f"[red]Verification Error:[/red] {err}")
        return 1

    if should_start_server(args.serve):
        import uvicorn

        from portfolio.server import create_app

        app = create_app(results_dir=args.output_dir)
        uvicorn.run(app, host="0.0.0.0", port=args.port, log_level="info")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
