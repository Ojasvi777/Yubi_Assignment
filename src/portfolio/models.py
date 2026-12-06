"""Domain, compliance, audit, and output-schema Pydantic models."""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Literal

from pydantic import BaseModel, Field


class AssetClass(str, Enum):
    EQUITY = "equity"
    BOND = "bond"
    COMMODITY = "commodity"
    CASH_LIKE = "cash_like"


class OrderSide(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class KYCStatus(str, Enum):
    VALID = "VALID"
    EXPIRED = "EXPIRED"
    PENDING = "PENDING"


class DecisionStatus(str, Enum):
    APPROVE = "APPROVE"
    REJECT = "REJECT"


class ReasonCode(str, Enum):
    APPROVED = "APPROVED"
    INVALID_ORDER = "INVALID_ORDER"
    UNKNOWN_TICKER = "UNKNOWN_TICKER"
    UNKNOWN_CLIENT = "UNKNOWN_CLIENT"
    KYC_INVALID = "KYC_INVALID"
    RESTRICTED_INSTRUMENT = "RESTRICTED_INSTRUMENT"
    UNSUITABLE_RISK = "UNSUITABLE_RISK"
    INSUFFICIENT_CASH = "INSUFFICIENT_CASH"
    INSUFFICIENT_HOLDINGS = "INSUFFICIENT_HOLDINGS"
    SINGLE_NAME_CAP_BREACH = "SINGLE_NAME_CAP_BREACH"
    ASSET_CLASS_CAP_BREACH = "ASSET_CLASS_CAP_BREACH"
    CASH_BUFFER_BREACH = "CASH_BUFFER_BREACH"
    LIQUIDITY_ADV_BREACH = "LIQUIDITY_ADV_BREACH"
    TURNOVER_LIMIT_BREACH = "TURNOVER_LIMIT_BREACH"
    DUPLICATE_ORDER_ID = "DUPLICATE_ORDER_ID"


class Instrument(BaseModel):
    ticker: str = Field(min_length=1)
    name: str = ""
    asset_class: AssetClass
    risk_rating: int = Field(ge=1, le=5)
    adv_shares: int = Field(gt=0)
    initial_price_cents: int = Field(default=10_000, gt=0)
    annual_drift: float = 0.06
    annual_vol: float = 0.15
    restricted: bool = False


class Client(BaseModel):
    client_id: str = Field(min_length=1)
    name: str = ""
    risk_tolerance: int = Field(ge=1, le=5)
    horizon_years: int = Field(ge=1)
    kyc_status: KYCStatus = KYCStatus.VALID
    kyc_expiry_day: int = Field(ge=0)
    restrictions: List[str] = Field(default_factory=list)
    cash_cents: int = Field(ge=0)
    holdings: Dict[str, int] = Field(default_factory=dict)


ProposerType = Literal["strategist", "risk_remediation", "chaos", "onboarding"]


class Order(BaseModel):
    order_id: str = Field(min_length=1)
    client_id: str = Field(min_length=1)
    ticker: str = Field(min_length=1)
    side: OrderSide
    qty: int
    proposed_by: str = "trader"
    proposer: ProposerType = "strategist"
    origin: str = "strategist"


class Decision(BaseModel):
    order_id: str
    client_id: str
    ticker: str
    side: OrderSide
    qty: int
    status: DecisionStatus
    reason_code: ReasonCode
    detail: str = ""
    latency_ns: int = Field(default=0, ge=0)


class ProfileEvent(BaseModel):
    day: int = Field(ge=0)
    client_id: str
    event_type: Literal[
        "RISK_TOLERANCE_CHANGE",
        "ADD_RESTRICTION",
        "KYC_STATUS_CHANGE",
        "CASH_DEPOSIT",
        "CASH_WITHDRAWAL",
    ]
    value: Any


class ComplianceBreach(BaseModel):
    day: int
    client_id: str
    breach_type: str
    detail: str
    observed_value: float
    limit_value: float


class SoftLimitAlert(BaseModel):
    client_id: str
    alert_type: str
    ticker: str | None = None
    asset_class: AssetClass | None = None
    observed_value: float
    soft_limit: float
    hard_limit: float


AuditEventType = Literal[
    "UNIVERSE_SNAPSHOT",
    "CLIENT_INIT",
    "MARKET_PRICES",
    "PROPOSAL",
    "DECISION",
    "EXECUTION",
    "PROFILE_EVENT",
    "REMEDIATION",
]


class AuditEntry(BaseModel):
    seq: int = Field(ge=0)
    day: int = Field(ge=0)
    event_type: AuditEventType
    payload: Dict[str, Any]
    prev_hash: str
    entry_hash: str


# --- Output Artifact Schemas (for self-verification & API responses) ---


class GateLatencyMetrics(BaseModel):
    decisions_per_sec: float = Field(ge=0.0)
    p50_us: float = Field(ge=0.0)
    p95_us: float = Field(ge=0.0)
    p99_us: float = Field(ge=0.0)


class SummaryReport(BaseModel):
    status: str
    seed: int
    clients: int
    days: int
    config_path: str
    use_llm: bool = False
    runtime_seconds: float = Field(ge=0.0)
    hard_limit_breaches: int = Field(ge=0)
    hard_breaches: int = Field(default=0, ge=0)
    unsuitable_trades: int = Field(default=0, ge=0)
    soft_limit_alerts_triggered: int = Field(ge=0)
    remediation_orders: int = Field(ge=0)
    audit_chain_valid: bool
    audit_head_hash: str
    audit_entry_count: int = Field(ge=0)
    orders_proposed: int = Field(ge=0)
    orders_approved: int = Field(ge=0)
    orders_rejected: int = Field(ge=0)
    chaos_injected: int = Field(default=0, ge=0)
    chaos_blocked: int = Field(default=0, ge=0)
    chaos_executed: int = Field(default=0, ge=0)
    rejections_by_reason: Dict[str, int] = Field(default_factory=dict)
    aggregate_return_pct: float
    baseline_return_pct: float
    excess_return_pct: float
    aggregate_sharpe: float
    baseline_sharpe: float
    aggregate_max_drawdown_pct: float
    baseline_max_drawdown_pct: float
    aggregate_annualized_turnover: float
    onboarding_turnover_pct: float = 0.0
    gate_latency: GateLatencyMetrics


class ClientReport(BaseModel):
    client_id: str
    risk_tolerance: int = Field(ge=1, le=5)
    horizon_years: int
    kyc_status: KYCStatus
    initial_nav_dollars: float
    final_nav_dollars: float
    cash_dollars: float
    total_return_pct: float
    baseline_return_pct: float
    sharpe: float
    max_drawdown_pct: float
    annualized_turnover: float
    onboarding_turnover_pct: float = 0.0
    orders_approved: int
    orders_rejected: int
    hard_breaches: int = Field(ge=0)
    holdings: Dict[str, int] = Field(default_factory=dict)


class EquityPoint(BaseModel):
    day: int
    portfolio_nav_dollars: float
    baseline_nav_dollars: float
    portfolio_return_pct: float
    baseline_return_pct: float
    hard_breaches: int = Field(ge=0)


class DecisionRecord(BaseModel):
    day: int
    order_id: str
    client_id: str
    ticker: str
    side: OrderSide
    qty: int
    proposed_by: str
    proposer: ProposerType = "strategist"
    status: DecisionStatus
    reason_code: ReasonCode
    detail: str
    price_cents: int
    latency_ns: int
