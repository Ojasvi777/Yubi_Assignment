# Verity — Autonomous Portfolio Management System

Production submission for the **Yubi Engineering Campus Challenge (Problem 5)**: continuous multi-agent asset management across 50 client accounts over a 504-trading-day horizon with **zero compliance breaches** and **zero unsuitable trades**.

---

## Core Design Principle

**Agents only propose; deterministic pure Python disposes.**  
The LangGraph multi-agent pipeline (`Strategist → Risk → Trader`) has zero direct write access to client balances or holdings. Every proposed order—whether deterministic or from an optional LLM (`USE_LLM=1`)—must pass through `compliance.py`, which projects the **post-trade portfolio atomically** and is the sole path to `ledger.py`.

---

## Architecture

```mermaid
flowchart LR
    M["Market Simulator<br/>(Cholesky GBM + Crash Regime)"] --> AG
    C["50-Client Generator<br/>(+ Mid-Sim Profile Events)"] --> L
    CFG["limits.yaml<br/>(All Hard/Soft Caps)"] --> CG

    subgraph AG["LangGraph Pipeline (src/portfolio/agents/)"]
        ST["Strategist<br/>Target Weights"] --> RK["Risk Agent<br/>VaR + Soft-Limit Alerts"] --> TR["Trader<br/>SELL-First Orders"]
    end

    TR -->|"Untrusted Proposal"| CG["Deterministic Compliance Gate<br/>(src/portfolio/compliance.py)"]
    CG -->|"APPROVE"| L["Exact Integer-Cent Ledger<br/>(src/portfolio/ledger.py)"]
    CG -->|"APPROVE / REJECT"| AU["SHA-256 Hash-Chained Audit Log<br/>(src/portfolio/audit.py)"]
    L --> AU
    L --> REM["Mandatory Daily-Close<br/>Remediation Loop"]
    REM --> CG
    AU --> OUT["results/ Artifacts + Self-Verifier<br/>(summary.json, report.html, ...)"]
    OUT -.->|"Optional TTY UI"| UI["FastAPI + Verity React Dashboard<br/>(:8000)"]
```

### Daily Execution Flow (`src/portfolio/simulator.py`)
1. **Market Open**: Reset daily turnover counters (`ledger.begin_day()`) and apply any scheduled mid-simulation `ProfileEvent`s (risk-tolerance changes, new client restrictions, KYC expirations/renewals, cash deposits/withdrawals).
2. **Multi-Agent Proposal (`LangGraph`)**:
   - `Strategist` computes risk-profiled, volatility-scaled target weights using only trailing market prices (`day <= t`).
   - `Risk` computes trailing VaR and checks `check_portfolio_soft_limits()` (proactive thresholds below hard limits).
   - `Trader` generates prioritized `SELL`-then-`BUY` orders (suppression of discretionary `BUY`s during active restriction/suitability remediation).
3. **Deterministic Compliance Gate (`evaluate_order`)**: Evaluates order validity, ticker existence, KYC validity, restricted lists, risk suitability, ADV liquidity, daily turnover, and **atomic post-trade** single-name, asset-class, and cash-buffer caps using exact `Decimal` cross-multiplication.
4. **Mandatory End-of-Day Remediation**: If market drift or profile events leave any portfolio near or over a hard limit, targeted `SELL` remediation orders are routed through the exact same compliance gate before market close.
5. **Daily-Close Audit & Conservation Check**: Verifies `check_portfolio_hard_limits() == []` across all 50 clients and `ledger.verify_conservation() == (True, None)`.
6. **Artifacts & Self-Verification**: Writes `results/` and validates all files against Pydantic schemas, verifies the full `audit.jsonl` SHA-256 chain, and asserts `hard_limit_breaches == 0` (exiting non-zero on any failure).

---

## Single Execution Command

```bash
make run
```

Works on both Linux/macOS and Windows (`GNU Make 4.4+` + Docker). Additional Make targets:
- `make run-headless`: builds the `runtime` image and runs the full simulation with `--network none` (`SERVE=0`), writing all verified artifacts to `results/`.
- `make serve`: builds the `runtime` image, runs the simulation, and starts the Verity dashboard on `http://localhost:8000`.
- `make test`: builds the `test` image and runs all 38 `pytest` + `hypothesis` tests with `--network none`.

What `make run` executes:
1. Builds the multi-stage Docker image (`node:24.18.0-slim` frontend build → `python:3.12.6-slim` runtime).
2. Runs the full headless 50-client × 504-day simulation with zero network calls and no API keys.
3. Self-verifies all output schemas, the SHA-256 audit chain, and `hard_limit_breaches == 0` (exiting non-zero if any check fails).
4. Writes all artifacts to `results/` and prints the summary table.
5. Starts the FastAPI + **Verity** React dashboard on `http://localhost:8000` **only if** an interactive TTY is attached (`SERVE != 0`, `CI != true`). Non-interactive / CI runs exit `0` immediately after step 4.

### Single-Line Docker Equivalent (without `make`)

Headless simulation & verification (non-interactive):
```bash
docker build --target runtime -t yubi-portfolio:latest . && mkdir -p results && docker run --rm --network none -e SERVE=0 -e CI=true -v "$(pwd)/results:/app/results" yubi-portfolio:latest
```

Interactive run with Verity Dashboard on port `8000`:
```bash
docker build --target runtime -t yubi-portfolio:latest . && mkdir -p results && docker run --rm -it -p 8000:8000 -v "$(pwd)/results:/app/results" yubi-portfolio:latest
```

---

## Testing & Development

Run the full containerized test suite (`pytest` + `hypothesis` + TypeScript typecheck & Vite production build):

```bash
make test
```

Local development commands (with Python 3.12 + Node 24):
```bash
python -m pytest -v
cd frontend && npm run build
python -m portfolio.run --seed 42 --clients 50 --days 504 --no-serve
```

---

## Configuration (`src/portfolio/limits.yaml`)

All compliance limits, risk-profile asset-class caps, market crash parameters, and agent tuning live in [limits.yaml](src/portfolio/limits.yaml) and can be overridden at runtime via `--config`:

```bash
python -m portfolio.run --seed 2026 --clients 50 --days 504 --config path/to/custom_limits.yaml --no-serve
```

Key configurable controls:
- `compliance.single_name_hard_cap` / `single_name_soft_cap`
- `compliance.min_cash_buffer_hard` / `min_cash_buffer_soft`
- `compliance.max_order_adv_pct` & `compliance.max_daily_turnover_pct`
- `compliance.asset_class_hard_caps` (per risk tolerance `1`–`5`) & `asset_class_soft_ratio`
- `compliance.restricted_tickers`
- `market.crash_start_day`, `crash_duration_days`, `crash_drift_shock`, `crash_vol_multiplier`
- Optional untrusted LLM proposals: `USE_LLM=1 OPENROUTER_API_KEY=...` (strictly Pydantic-validated and gated by `compliance.py`).

---

## Output Artifacts (`results/`)

| File | Description |
| --- | --- |
| `results/summary.json` | Aggregate KPIs, compliance counts, Sharpe, drawdown, turnover, gate latency (`p50`/`p95`/`p99`) |
| `results/clients.json` | Per-client metrics, final holdings, sampled equity/allocation history, and profile events |
| `results/equity.json` | Daily aggregate portfolio vs. buy-and-hold baseline NAV series |
| `results/decisions.jsonl` | Every proposed order, gate decision (`APPROVE`/`REJECT`), reason code, and latency |
| `results/audit.jsonl` | Append-only SHA-256 hash-chained log of all proposals, decisions, executions, and events |
| `results/report.md` | Markdown benchmark & environment report |
| `results/report.html` | Self-contained offline HTML report with embedded SVG equity chart |
