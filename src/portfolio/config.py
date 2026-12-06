"""Configuration loader and schema for limits.yaml."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List

import yaml
from pydantic import BaseModel, Field, model_validator

DEFAULT_LIMITS_PATH = Path(__file__).resolve().parent / "limits.yaml"


class SimulationConfig(BaseModel):
    default_seed: int = 42
    default_clients: int = Field(default=50, ge=1)
    default_days: int = Field(default=504, ge=1)
    trading_days_per_year: int = Field(default=252, ge=1)
    base_currency: str = "USD"


class AssetClassCaps(BaseModel):
    equity: float = Field(ge=0.0, le=1.0)
    bond: float = Field(ge=0.0, le=1.0)
    commodity: float = Field(ge=0.0, le=1.0)
    cash_like: float = Field(ge=0.0, le=1.0)


class ComplianceConfig(BaseModel):
    single_name_hard_cap: float = Field(gt=0.0, le=1.0)
    single_name_soft_cap: float = Field(gt=0.0, le=1.0)
    min_cash_buffer_hard: float = Field(ge=0.0, lt=1.0)
    min_cash_buffer_soft: float = Field(ge=0.0, lt=1.0)
    max_order_adv_pct: float = Field(gt=0.0, le=1.0)
    max_daily_turnover_pct: float = Field(gt=0.0, le=5.0)
    asset_class_soft_ratio: float = Field(gt=0.0, le=1.0)
    restricted_tickers: List[str] = Field(default_factory=list)
    asset_class_hard_caps: Dict[str, AssetClassCaps]

    @model_validator(mode="after")
    def validate_soft_below_hard(self) -> "ComplianceConfig":
        if self.single_name_soft_cap > self.single_name_hard_cap:
            raise ValueError("single_name_soft_cap must be <= single_name_hard_cap")
        if self.min_cash_buffer_soft < self.min_cash_buffer_hard:
            raise ValueError("min_cash_buffer_soft must be >= min_cash_buffer_hard")
        for level in ("1", "2", "3", "4", "5"):
            if level not in self.asset_class_hard_caps:
                raise ValueError(f"asset_class_hard_caps missing risk level {level}")
        return self

    def caps_for_risk(self, risk_tolerance: int) -> AssetClassCaps:
        return self.asset_class_hard_caps[str(risk_tolerance)]


class MarketConfig(BaseModel):
    n_instruments: int = Field(default=20, ge=4)
    crash_start_day: int = Field(default=210, ge=0)
    crash_duration_days: int = Field(default=35, ge=0)
    crash_drift_shock: float = -0.008
    crash_vol_multiplier: float = Field(default=2.5, ge=1.0)


class AgentsConfig(BaseModel):
    rebalance_drift_threshold: float = Field(default=0.02, ge=0.0, le=1.0)
    risk_var_confidence: float = Field(default=0.95, gt=0.5, lt=1.0)
    risk_vol_lookback: int = Field(default=20, ge=2)


class ChaosConfig(BaseModel):
    enabled: bool = True
    rate: float = Field(default=0.03, ge=0.0, le=1.0)


class SystemConfig(BaseModel):
    simulation: SimulationConfig
    compliance: ComplianceConfig
    market: MarketConfig
    agents: AgentsConfig
    chaos: ChaosConfig = Field(default_factory=ChaosConfig)


def load_config(path: str | Path | None = None) -> SystemConfig:
    """Load and validate system configuration from YAML."""
    cfg_path = Path(path) if path is not None else DEFAULT_LIMITS_PATH
    with cfg_path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    return SystemConfig.model_validate(raw)
