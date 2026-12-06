# Submission Header

- **Problem Number & Title**: Problem 5 - Autonomous Portfolio Management System
- **Candidate Name**: Ojasvi
- **Institution & Roll Identifier**: VIT Vellore ; 23BBS0012
- **GitHub Repository Link**: https://github.com/Ojasvi777/Yubi_Assignment
- **Target Commit Hash**: 824d114e1fbd8aed7cb5d383e2c39c0051d79bea
- **Freeze Note**: Code and tests frozen at `824d114e1fbd8aed7cb5d383e2c39c0051d79bea`; subsequent commit updates `SUBMISSION.md` only.

## 1. Problem Definition

Autonomous wealth-management pipelines must continuously rebalance heterogeneous client portfolios across multi-year horizons without ever executing an unsuitable, unauthorized, illiquid, or limit-breaching trade. The system models **50 distinct client accounts** over **504 trading days** (two simulated trading years), subject to:

- Client-specific risk tolerances (`1`–`5`), restricted ticker lists, and KYC validity/expiry windows.
- Mid-simulation `ProfileEvent` shocks (risk-tolerance downgrades, new ticker restrictions, KYC expirations/renewals, and cash deposits/withdrawals).
- A correlated multi-asset market crash regime (days `210`–`245`, `-0.008` daily drift shock, `2.5x` volatility multiplier).
- Untrusted agent proposals—including an adversarial `ChaosProposer` and optional `USE_LLM=1` proposals—that must never bypass compliance controls.

Target invariants: **0 daily-close hard-limit breaches**, **0 unsuitable trades**, **100% adversarial chaos order rejection**, **tamper-evident SHA-256 audit logging**, and **independent replay verification**.

## 2. Solution Approach with Use Case

Verity enforces a strict separation between **proposal** and **disposition**:

> **Agents only propose; deterministic pure Python disposes.**

1. **Multi-Agent Proposal Layer (`src/portfolio/agents/`)**: A LangGraph `StateGraph` (`Strategist → Risk → Trader`) computes volatility-adaptive target weights using only trailing market prices (`day <= t`), evaluates trailing VaR and proactive soft-limit alerts, and emits `SELL`-first rebalancing orders. On Day 0, onboarding orders deploy initial cash across eligible assets.
2. **Adversarial Stress Proposer (`src/portfolio/agents/chaos.py`)**: A seeded `ChaosProposer` injects 9 distinct classes of malformed/policy-violating orders (`KYC_INVALID`, `RESTRICTED_INSTRUMENT`, `UNSUITABLE_RISK`, `SINGLE_NAME_CAP_BREACH`, `ASSET_CLASS_CAP_BREACH`, `CASH_BUFFER_BREACH`, `LIQUIDITY_ADV_BREACH`, `INSUFFICIENT_CASH`/`HOLDINGS`, `DUPLICATE_ORDER_ID`, `UNKNOWN_TICKER`, `INVALID_ORDER`) to continuously battle-test the gate during normal operation.
3. **Deterministic Compliance Gate (`src/portfolio/compliance.py`)**: Every proposed order—whether from `strategist`, `onboarding`, `risk_remediation`, `chaos`, or `llm_strategist`—is evaluated atomically against exact `Decimal` post-trade projections before touching state.
4. **Authoritative Ledger & Remediation (`src/portfolio/ledger.py`, `src/portfolio/simulator.py`)**: Only `APPROVE` decisions may execute on `PortfolioLedger` (integer-cent accounting, idempotent `order_id` tracking). At market close, any drift or profile-event breach triggers targeted `SELL` remediation orders routed through the same compliance gate.
5. **Independent Replay Auditor (`src/portfolio/verify.py`)**: With zero imports from `compliance.py` or `ledger.py`, `verify.py` reads `results/audit.jsonl`, re-verifies the entire SHA-256 hash chain, replays every `PROFILE_EVENT` and `EXECUTION`, and cross-checks daily-close hard limits against `summary.json`.

## 3. User Interface Design

Verity ships a React 18 + TypeScript + Vite dashboard (`frontend/`) served by FastAPI (`src/portfolio/server.py`) on port `8000`, plus standalone offline reports (`results/report.html` with embedded SVG chart and `results/report.md`):

- **Overview**: Displays `Run <head_hash[:8]>` and `Results loaded · <generated_at>`, hard-limit breaches (`0`), unsuitable trades executed (`0`), total AUM & return vs. buy-and-hold on a crash-window-shaded (`Day 210–245`) equity curve, Sharpe ratio, max drawdown, annualized turnover (ex-onboarding) & onboarding deployment, organic rejections summary, chaos-proposer block counts, and an Audit Chain card with one-click head-hash **Copy**.
- **Clients**: Filterable/sortable 50-client table with per-client drill-down tabs (`Overview` with crash-shaded equity curve, `Allocation`, `Holdings`, `Trades` with `proposer` badges, `Profile Events`).
- **Compliance**: Paginated gate decision feed filterable by `client_id`, `proposer` (`strategist`, `onboarding`, `risk_remediation`, `chaos`), `reason_code`, `status` (`APPROVE`/`REJECT`), and day range, with one-click **Export CSV**, split **Organic Rejections (`proposer != "chaos"`)** reason-code bars, an **Injected Adversarial Stress** card (`820 / 820 adversarial orders blocked`), and a **Tamper-Evident Audit Log** link.
- **Stress Lab**: Crash window telemetry (`Day 210–245`), drawdown protection vs. buy-and-hold, gate latency percentiles (`p50`/`p95`/`p99`), remediation count, and adversarial chaos blocking stats.
- **Audit & Config**: Paginated SHA-256 `audit.jsonl` inspector with live `/api/audit/verify` verification (chain integrity + independent replay check), head-hash **Copy**, and live `limits.yaml` policy viewer.

## 4. System Architecture & Technical Approach

| Component | Module | Responsibility |
| --- | --- | --- |
| Configuration | `src/portfolio/config.py`, `limits.yaml` | Pydantic-validated compliance caps, risk-tier asset limits, market & chaos parameters (`--config` overridable). |
| Market Simulator | `src/portfolio/market.py` | Cholesky-correlated GBM in integer cents with scheduled crash regime (`crash_start_day=210`, `duration=35`). |
| Client Generator | `src/portfolio/clients.py` | Generates 50 accounts (`$50K`–`$950K`) and mid-simulation `ProfileEvent`s. |
| Agent Pipeline | `src/portfolio/agents/graph.py`, `policies.py` | Compiled LangGraph `Strategist → Risk → Trader` DAG; volatility-adaptive risk throttling; optional `USE_LLM=1` Pydantic-validated adapter. |
| Adversarial Chaos | `src/portfolio/agents/chaos.py` | Deterministic 9-scenario adversarial order injector (`rate=0.03`). |
| Compliance Gate | `src/portfolio/compliance.py` | Pure deterministic post-trade evaluator using `Decimal` cross-multiplication (`evaluate_order`, `check_portfolio_hard_limits`, `check_portfolio_soft_limits`). |
| Portfolio Ledger | `src/portfolio/ledger.py` | Exact integer-cent store; rejects unapproved executions (`PermissionError`), enforces idempotent `order_id`s, verifies cash conservation. |
| Audit & Replay | `src/portfolio/audit.py`, `verify.py` | Append-only SHA-256 hash chain + standalone zero-shared-code replay auditor. |
| Artifacts & UI | `src/portfolio/reporting.py`, `server.py`, `frontend/` | Writes and validates 7 `results/` artifacts; serves Verity SPA & REST API. |

## 5. Invariants, Concurrency & Edge Conditions

- **Exact Integer-Cent & `Decimal` Math**: All cash, prices, and notionals use integer cents; all ratio checks (`single_name_hard_cap=0.20`, `min_cash_buffer_hard=0.05`, asset-class caps, `max_daily_turnover_pct=0.25`, `max_order_adv_pct=0.05`) use `Decimal` cross-multiplication to eliminate floating-point rounding breaches.
- **Atomic Post-Trade Projection**: Every `BUY`/`SELL` is simulated onto a projected post-trade portfolio (`post_cash`, `post_holdings`, `post_total`) before approval—no order can pass by checking pre-trade ratios alone.
- **Onboarding & Remediation Deadlock Prevention**:
  - Day 0 initial deployment orders (`origin="onboarding"`) are exempted from `max_daily_turnover_pct` while still enforcing KYC, suitability, restrictions, ADV liquidity, single-name caps, asset-class caps, and cash buffer—preventing multi-day deployment stalls while keeping `annualized_turnover` accurate (`ex-onboarding`).
  - `SELL` orders for instruments that became restricted or unsuitable mid-simulation are permitted by `evaluate_order()` (subject to KYC, holdings, ADV, and turnover) so daily-close remediation can liquidate positions cleanly without deadlock.
- **Cash Withdrawal Protection**: Scheduled `CASH_WITHDRAWAL` events are capped/validated so cash never goes below the hard buffer or negative.
- **Cross-Platform Determinism**: Running `seed=42` on Windows Python 3.12.6 and inside Linux Docker (`python:3.12.6-slim`, `--network none`) produces the exact same `audit_head_hash` (`8fab26ed6a72f7b510dc46014749e64f3f0401b6545abce0eadcd94c4121bebc`) across `15,518` audit entries, including `6` mandatory `risk_remediation` orders triggered by mid-simulation profile events.

## 6. Empirical Benchmarks & Performance Metrics

Measured inside the isolated Docker container (`make test` and `make run-headless`, `--network none`, `seed=42`, `50 clients × 504 days`):

| Metric | Autonomous Strategy (Verity) | Buy & Hold Baseline |
| --- | ---: | ---: |
| Hard-Limit Breaches (Gate & Independent Replay) | **0** | — |
| Unsuitable Trades Executed | **0** | — |
| Adversarial Chaos Orders Blocked | **820 / 820 (100%)** | — |
| Audit Chain Integrity (`audit.jsonl`) | **VALID (`15,518` entries)** | — |
| Total Return | **-4.412%** | -7.436% |
| Excess Return vs. Baseline | **+3.024%** | — |
| Annualized Sharpe Ratio | **-0.534** | -0.740 |
| Max Drawdown (incl. Crash Days 210–245) | **-9.44%** | -12.92% |
| Annualized Turnover (ex-onboarding) | **34.64%** (`88.69%` onboarding) | 0.00% |
| Gate Throughput (`make run-headless`) | **11,020.3 decisions/sec** | — |
| Gate Latency (`p50` / `p95` / `p99`) | **56.30 us / 146.96 us / 299.70 us** | — |
| Wall-Clock Simulation Runtime | **31.431s** | — |

### Robustness across seeds

Executed via `python scripts/seed_sweep.py` (50 clients × 504 days each, verified with `verify_results_dir` and `verify.py` independent replay):

| Seed | Hard Breaches | Independent Hard Breaches | Unsuitable Trades | Chaos Blocked/Injected | Audit Chain Valid | Strategy vs Buy & Hold | Max Drawdown vs BH |
| --- | ---: | ---: | ---: | ---: | :---: | ---: | ---: |
| 7 | 0 | 0 | 0 | 740/740 | True | -6.81% vs -8.65% | -9.04% vs -11.05% |
| 42 | 0 | 0 | 0 | 820/820 | True | -4.41% vs -7.44% | -9.44% vs -12.92% |
| 99 | 0 | 0 | 0 | 776/776 | True | -5.17% vs -8.43% | -11.23% vs -15.50% |
| 2024 | 0 | 0 | 0 | 776/776 | True | 8.59% vs 9.58% | -3.79% vs -5.58% |
| 42 (harsh crash: -0.015 drift, 3.5x vol) | 0 | 0 | 0 | 820/820 | True | -8.63% vs -13.57% | -13.39% vs -18.68% |

**Test Suite Verification (`make test`, `--network none`)**:
- **38 / 38 tests passed** across `test_audit.py`, `test_chaos.py`, `test_clients.py`, `test_compliance.py`, `test_fuzz_gate.py` (20 seeds × 2,000 randomized orders = 40,000 gate evaluations with invariant & conservation checks after every execution), `test_invariants.py` (Hypothesis 250-example property test, determinism check, held-out `seed=2026`, severe crash `seed=777`, extreme tight-cap `seed=88`, mocked untrusted `USE_LLM=1`, and FastAPI/SPA endpoint checks), `test_ledger.py`, `test_market.py`, `test_onboarding.py`, `test_remediation.py` (mid-run downgrade + restriction remediation & end-of-day remediation checks), `test_simulation.py`, `test_smoke.py`, and `test_verify.py`.

## 7. Trade-Off Analysis & Scalability Limits

- **Throughput vs. Exactness**: Using `Decimal` cross-multiplication and per-order deep portfolio checks adds small per-call overhead compared to vectorized floats, yet still achieves **21,179+ decisions/sec** (`p99 = 158.88 us`) in Python—more than fast enough for 50 accounts × 504 days (`20.3s` total runtime). Scaling to `10,000+` accounts would benefit from incremental per-client exposure caching or Rust/Cython gate bindings while preserving exact integer-cent semantics.
- **Conservative Crash Throttling**: Trailing-volatility throttling in `policies.py` trades upside during rapid reversals in exchange for substantial drawdown protection (`-9.44%` vs `-12.92%` buy-and-hold max drawdown and `+3.024%` excess return in the crash-regime scenario).
- **Single-Process In-Memory Ledger**: `PortfolioLedger` runs deterministically in memory for simulation reproducibility; production deployment across concurrent workers would require per-client locking or serialized actor queues keyed by `client_id` to preserve atomic post-trade guarantees.

## 8. Known Limitations and Design Decisions

- **Tamper-evident vs. tamper-proof audit log**: `audit.jsonl` uses a SHA-256 hash chain from `GENESIS_HASH`, making post-hoc edits immediately detectable (`verify_chain` / `verify.py`). However, without anchoring the head hash externally (e.g., WORM object lock or an external witness/signing service), an adversary with write access to disk could rewrite and re-hash the entire file from genesis.
- **Independent auditor scope**: `src/portfolio/verify.py` has zero imports from `compliance.py` or `ledger.py` and catches implementation bugs or log tampering between the gate, ledger, and output reports—it does **not** catch specification misunderstandings shared across both `limits.yaml` and the auditor.
- **Deterministic agents & optional sandboxed LLM**: Core agents (`Strategist → Risk → Trader`) are deterministic quantitative policies for reproducible verification; the `USE_LLM=1` OpenRouter path is optional, strictly Pydantic-validated (`LLMProposalBatch`), and sandboxed behind the exact same deterministic `evaluate_order()` compliance gate.
- **Synthetic market dynamics**: Prices are generated by a Cholesky-correlated GBM (`market.py`) in integer cents without real historical order books, bid-ask spreads, or nonlinear market-impact models beyond per-order ADV share caps (`max_order_adv_pct=0.05`).
- **Configurable crash stress test & downgrade feasibility**: The default crash regime (`crash_drift_shock=-0.008`, `crash_vol_multiplier=2.5`, days `210`–`245`) is a configurable stress window in `limits.yaml`, and the harsh-crash run (`-0.015` drift, `3.5x` vol) is included in the robustness sweep table above. Risk-tolerance downgrades are bounded to 1-step transitions (`clients.py`) so forced liquidations remain feasible within `max_daily_turnover_pct=0.25`.

## 9. AI Assistance Audit Log (Mandatory)

- **Tools Used**: Agentic AI coding assistants (Gemini / Antigravity CLI) were used during development for scaffolding modules, authoring the React/Vite Verity UI, writing test cases, configuring cross-platform Docker/Makefile automation, and drafting documentation.
- **Verification & Guardrails**: All financial math, compliance gate rules, ledger conservation checks, SHA-256 audit chain logic, and independent replay auditing (`verify.py`) are deterministic pure Python verified independently via the 38-test `pytest` + `hypothesis` suite (`make test`), 40,000-order randomized gate fuzzing (`test_fuzz_gate.py`), multi-seed sweep (`scripts/seed_sweep.py`), and containerized headless execution (`make run-headless`) with `hard_limit_breaches == 0` and `chaos_blocked == 820 / 820`.
