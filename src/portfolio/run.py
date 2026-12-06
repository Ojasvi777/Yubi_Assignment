"""CLI entrypoint for Autonomous Portfolio Management System."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Sequence

from rich.console import Console
from rich.table import Table

from portfolio.config import DEFAULT_LIMITS_PATH, load_config


def should_start_server(serve_flag: bool | None) -> bool:
    """Determine whether to start the FastAPI dashboard after simulation."""
    if serve_flag is False:
        return False
    if os.environ.get("SERVE", "").strip() == "0":
        return False
    if os.environ.get("CI", "").strip().lower() in {"1", "true", "yes"}:
        return False
    if serve_flag is True:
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

    args.output_dir.mkdir(parents=True, exist_ok=True)
    stub_summary = {
        "status": "phase1_stub",
        "seed": seed,
        "clients": clients,
        "days": days,
        "config_path": str(args.config),
        "hard_limit_breaches": 0,
    }
    (args.output_dir / "summary.json").write_text(
        json.dumps(stub_summary, indent=2),
        encoding="utf-8",
    )

    console = Console()
    table = Table(title="Autonomous Portfolio Management System (Phase 1 Stub)")
    table.add_column("Parameter", style="cyan")
    table.add_column("Value", style="green")
    table.add_row("Seed", str(seed))
    table.add_row("Clients", str(clients))
    table.add_row("Trading Days", str(days))
    table.add_row("Single-Name Hard Cap", f"{cfg.compliance.single_name_hard_cap:.0%}")
    table.add_row("Min Cash Buffer (Hard)", f"{cfg.compliance.min_cash_buffer_hard:.0%}")
    table.add_row("Status", "Phase 1 Skeleton Ready")
    console.print(table)

    if should_start_server(args.serve):
        import uvicorn

        from portfolio.server import create_app

        app = create_app(results_dir=args.output_dir)
        uvicorn.run(app, host="0.0.0.0", port=args.port, log_level="info")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
