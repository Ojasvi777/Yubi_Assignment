# Submission Header

- **Problem Number & Title**: Problem 5 - Autonomous Portfolio Management System
- **Candidate Name**: Ojasvi
- **Institution & Roll Identifier**: VIT Vellore ; 23BBS0012
- **GitHub Repository Link**: https://github.com/Ojasvi777/Yubi_Assignment
- **Target Commit Hash**: 824d114e1fbd8aed7cb5d383e2c39c0051d79bea

## 1. Problem Definition

Continuous rebalancing across **50 client accounts** over **504 trading days** with **zero compliance breaches** and **zero unsuitable trades**, despite risk tiers `1–5`, restrictions, KYC expiries, mid-run profile shocks, a correlated crash (days `210–245`), and adversarial proposals.

## 2. Solution Approach with Use Case

**Principle:** *Agents only propose; deterministic pure Python disposes.*
1. Run `make run` (`make run-headless` / `make serve`) in offline Docker (`--network none`).
2. Market and client generators initialize 20 correlated assets and 50 accounts (`$50K–$950K`).
3. Daily, LangGraph (`Strategist → Risk → Trader`) proposes `SELL`-first orders from trailing prices (`day <= t`), while `ChaosProposer` injects adversarial orders.
4. `evaluate_order()` gates every order atomically before `PortfolioLedger` executes approvals; daily close remediation clears residual breaches.
5. `verify.py` audits `audit.jsonl`, `verify_results_dir()` validates 7 outputs, and Verity serves `:8000`.

**Rationale:** Decoupling untrusted proposals from deterministic `Decimal` gating lets optional LLMs (`USE_LLM=1`) run safely with zero write access.

## 3. User Interface Design

React 18 + TypeScript + Vite SPA served by FastAPI (`server.py`), plus offline `report.html`/`report.md`:
- **Overview**: `Run <head_hash[:8]>`, `Results loaded · <generated_at>`, `0` breaches, `0` unsuitable trades, crash-shaded equity curve, copyable head hash.
- **Clients**: Filterable 50-client table with 5-tab drill-down (`Overview`, `Allocation`, `Holdings`, `Trades`, `Profile Events`).
- **Compliance**: Filtered feed (`proposer`, `reason_code`, `status`, `client_id`, `day`), **Export CSV**, split **Organic Rejections** bars vs. **Chaos Blocked** card.
- **Stress Lab, Audit & Config**: Crash telemetry, latency percentiles, **Tamper-Evident Audit Log** (`/api/audit/verify`), and `limits.yaml` viewer.

## 4. System Architecture & Technical Approach

- **Market (`market.py`)**: Cholesky-correlated GBM in integer cents (`np.ndarray`) with crash regime (`-0.008` drift, `2.5x` vol).
- **Agents (`graph.py`, `policies.py`, `chaos.py`)**: LangGraph `StateGraph` for trailing-vol weights and VaR; `ChaosProposer` injects 9 violation classes (`rate=0.03`).
- **Gate & Ledger (`compliance.py`, `ledger.py`)**: Exact `Decimal` cross-multiplication on projected post-trade NAV/holdings; integer-cent `PortfolioLedger` enforces idempotent `order_id`s and conservation.
- **Audit (`audit.py`, `verify.py`)**: SHA-256 hash-chained `audit.jsonl`; `verify.py` has **zero imports** from `compliance.py`/`ledger.py` and replays every event.

## 5. Invariants, Concurrency & Edge Conditions

- **Invariants**: Integer-cent conservation (`verify_conservation()`), zero unapproved or duplicate executions, post-trade ceilings (`20%` single-name, `>=5%` cash buffer, tier asset caps, `5%` ADV, `25%` daily turnover), unbroken SHA-256 chain.
- **Edge cases & tests**: Day-0 `onboarding` turnover exemption; `SELL` remediation exemption for restricted/downgraded assets (1-step downgrades preserve turnover feasibility); Hypothesis (`250` examples), `test_fuzz_gate.py` (`40,000` random orders), `test_remediation.py` (`38/38` passing in `make test`).

## 6. Empirical Benchmarks & Performance Metrics

Docker `--network none` (`python:3.12.6-slim`, `USE_LLM=false`, `50×504`, passive risk-matched buy-and-hold baseline):
Seed `42`: `0` breaches, `0` unsuitable, `6` remediation orders, `820/820` chaos blocked, `15,518` valid audit entries (`8fab26ed...`), `-4.41%` vs. `-7.44%` BH (`+3.02%` excess), Sharpe `-0.534` vs. `-0.740`, max DD `-9.44%` vs. `-12.92%`, `11,020` dec/s (`p50=56.3us`, `p99=299.7us`), `31.4s`.

|Seed|Breaches|Unsuitable|Chaos Blocked|Strategy vs BH|Max DD vs BH|
|---|---:|---:|---:|---:|---:|
|7|0/0|0|740/740|-6.81% vs -8.65%|-9.04% vs -11.05%|
|42|0/0|0|820/820|-4.41% vs -7.44%|-9.44% vs -12.92%|
|99|0/0|0|776/776|-5.17% vs -8.43%|-11.23% vs -15.50%|
|2024|0/0|0|776/776|8.59% vs 9.58%|-3.79% vs -5.58%|
|42 harsh|0/0|0|820/820|-8.63% vs -13.57%|-13.39% vs -18.68%|

## 7. Trade-Off Analysis & Scalability Limits

- **Trade-offs & limits**: `Decimal` trades raw float speed for exact rounding; vol throttling caps upside to cut drawdowns; SHA-256 chain is tamper-evident (needs external head anchoring to be tamper-proof); `verify.py` catches code bugs, not shared spec misreads; synthetic GBM omits slippage.
- **10× scale bottlenecks**: At `500×5,040`, full-portfolio scans, single-process `PortfolioLedger`, and per-request JSONL scans in `server.py` (`audit.jsonl` ~69MB) bottleneck; fix via incremental exposure caches, client-sharded queues, and SQLite-indexed pagination.

## 8. AI Assistance Audit Log (Mandatory)

- **Tools & role**: Gemini / Antigravity CLI reviewed architecture, configured Windows/Docker tooling, added verification tests, polished UI, and drafted docs.
- **Flawed AI output & fix**: The AI initially wrote an 1,859-word `SUBMISSION.md` (violating the 800-word cap), missed `proposer="risk_remediation"` attribution (`remediation_orders=0` on seed 42), and conflated chaos vs. organic rejections in the UI. After I flagged these gaps, I directed the fixes to tag incompatible `SELL`s as `risk_remediation`, split UI rejections, and compact docs under 800 words.
