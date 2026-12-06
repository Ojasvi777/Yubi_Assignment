"""Multi-seed & harsh-crash robustness sweep for Verity."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from typing import List, Tuple

from portfolio.config import DEFAULT_LIMITS_PATH, SystemConfig, load_config
from portfolio.reporting import verify_results_dir, write_results
from portfolio.simulator import run_simulation
from portfolio.verify import independent_audit_file


def _run_case(label: str, seed: int, cfg: SystemConfig) -> Tuple[str, bool, List[str]]:
    with tempfile.TemporaryDirectory() as tmp:
        out_dir = Path(tmp) / "results"
        out = run_simulation(
            seed=seed,
            n_clients=50,
            days=504,
            config=cfg,
            config_path=str(DEFAULT_LIMITS_PATH),
        )
        write_results(out, out_dir)
        ok, errs = verify_results_dir(out_dir)
        ind = independent_audit_file(out_dir / "audit.jsonl", cfg)
        s = out.summary

        row = (
            f"| {label} | {s.hard_limit_breaches} | {ind.hard_breaches} | "
            f"{ind.unsuitable_trades} | {s.chaos_blocked}/{s.chaos_injected} | "
            f"{s.audit_chain_valid and ind.chain_valid} | "
            f"{s.aggregate_return_pct:.2f}% vs {s.baseline_return_pct:.2f}% | "
            f"{s.aggregate_max_drawdown_pct:.2f}% vs {s.baseline_max_drawdown_pct:.2f}% |"
        )
        return row, ok, errs


def main() -> int:
    base_cfg = load_config(DEFAULT_LIMITS_PATH)
    harsh_cfg = base_cfg.model_copy(deep=True)
    harsh_cfg.market.crash_drift_shock = -0.015
    harsh_cfg.market.crash_vol_multiplier = 3.5

    cases = [
        ("7", 7, base_cfg),
        ("42", 42, base_cfg),
        ("99", 99, base_cfg),
        ("2024", 2024, base_cfg),
        ("42 (harsh crash: -0.015 drift, 3.5x vol)", 42, harsh_cfg),
    ]

    rows: List[str] = []
    failures: List[Tuple[str, List[str]]] = []

    for label, seed, cfg in cases:
        row, ok, errs = _run_case(label, seed, cfg)
        rows.append(row)
        if not ok:
            failures.append((label, errs))

    header = (
        "| Seed | Hard Breaches | Independent Hard Breaches | Unsuitable Trades | "
        "Chaos Blocked/Injected | Audit Chain Valid | Strategy vs Buy & Hold | Max Drawdown vs BH |\n"
        "| --- | ---: | ---: | ---: | ---: | :---: | ---: | ---: |"
    )
    print(header)
    for row in rows:
        print(row)

    if failures:
        print("\nFAILURES:", file=sys.stderr)
        for label, errs in failures:
            print(f"  - Seed {label}: {errs}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
