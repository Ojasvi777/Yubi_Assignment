export interface GateLatencyMetrics {
  decisions_per_sec: number;
  p50_us: number;
  p95_us: number;
  p99_us: number;
}

export interface SummaryReport {
  status: string;
  generated_at?: string;
  seed: number;
  clients: number;
  days: number;
  config_path: string;
  use_llm: boolean;
  runtime_seconds: number;
  hard_limit_breaches: number;
  hard_breaches?: number;
  unsuitable_trades?: number;
  soft_limit_alerts_triggered: number;
  remediation_orders: number;
  audit_chain_valid: boolean;
  audit_head_hash: string;
  audit_entry_count: number;
  orders_proposed: number;
  orders_approved: number;
  orders_rejected: number;
  chaos_injected?: number;
  chaos_blocked?: number;
  chaos_executed?: number;
  rejections_by_reason: Record<string, number>;
  aggregate_return_pct: number;
  baseline_return_pct: number;
  excess_return_pct: number;
  aggregate_sharpe: number;
  baseline_sharpe: number;
  aggregate_max_drawdown_pct: number;
  baseline_max_drawdown_pct: number;
  aggregate_annualized_turnover: number;
  onboarding_turnover_pct?: number;
  gate_latency: GateLatencyMetrics;
}

export interface EquityPoint {
  day: number;
  portfolio_nav_dollars: number;
  baseline_nav_dollars: number;
  portfolio_return_pct: number;
  baseline_return_pct: number;
  hard_breaches: number;
}

export interface ClientReport {
  client_id: string;
  risk_tolerance: number;
  horizon_years: number;
  kyc_status: string;
  initial_nav_dollars: number;
  final_nav_dollars: number;
  cash_dollars: number;
  total_return_pct: number;
  baseline_return_pct: number;
  sharpe: number;
  max_drawdown_pct: number;
  annualized_turnover: number;
  onboarding_turnover_pct?: number;
  orders_approved: number;
  orders_rejected: number;
  hard_breaches: number;
  holdings: Record<string, number>;
}

export interface ClientHistoryPoint {
  day: number;
  nav_dollars: number;
  baseline_dollars: number;
  equity: number;
  bond: number;
  commodity: number;
  cash_like: number;
  cash: number;
}

export interface HoldingRow {
  ticker: string;
  name: string;
  asset_class: string;
  risk_rating: number;
  qty: number;
  price_dollars: number;
  value_dollars: number;
  weight_pct: number;
}

export interface ProfileEventItem {
  day: number;
  client_id: string;
  event_type: string;
  value: string | number;
}

export interface ClientDetailPayload {
  client: ClientReport;
  detail: {
    restrictions: string[];
    holdings_detail: HoldingRow[];
    history: ClientHistoryPoint[];
    profile_events: ProfileEventItem[];
  };
  decisions: DecisionRecord[];
}

export interface DecisionRecord {
  day: number;
  order_id: string;
  client_id: string;
  ticker: string;
  side: "BUY" | "SELL";
  qty: number;
  proposed_by: string;
  proposer: "strategist" | "risk_remediation" | "chaos" | "onboarding";
  status: "APPROVE" | "REJECT";
  reason_code: string;
  detail: string;
  price_cents: number;
  latency_ns: number;
}

export interface AuditEntry {
  seq: number;
  day: number;
  event_type: string;
  payload: Record<string, unknown>;
  prev_hash: string;
  entry_hash: string;
}

export interface SystemConfigPayload {
  simulation: {
    default_seed: number;
    default_clients: number;
    default_days: number;
    trading_days_per_year: number;
    base_currency: string;
  };
  compliance: {
    single_name_hard_cap: number;
    single_name_soft_cap: number;
    min_cash_buffer_hard: number;
    min_cash_buffer_soft: number;
    max_order_adv_pct: number;
    max_daily_turnover_pct: number;
    asset_class_soft_ratio: number;
    restricted_tickers: string[];
    asset_class_hard_caps: Record<
      string,
      { equity: number; bond: number; commodity: number; cash_like: number }
    >;
  };
  market: {
    n_instruments: number;
    crash_start_day: number;
    crash_duration_days: number;
    crash_drift_shock: number;
    crash_vol_multiplier: number;
  };
}
