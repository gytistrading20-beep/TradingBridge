from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class WebhookPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    action: str = Field(..., description="Trade action: buy, sell, close_buy, close_sell, close_all, close_part")
    symbol: Optional[str] = Field(None, description="Trading symbol (e.g. EURUSD)")
    sl: Optional[float] = Field(None, description="Stop Loss price")
    tp: Optional[float] = Field(None, description="Take Profit price")
    risk: Optional[float] = Field(None, description="Risk percentage for calculating lot size")
    lot: Optional[float] = Field(None, description="Fixed lot size. Overrides config fixed lot if provided.")
    trade_id: Optional[int] = Field(None, description="MT5 position ticket for partial-close commands")
    part: Optional[float] = Field(None, description="Fraction or lots to close for partial-close commands")
    market_position: Optional[str] = Field(None, description="TradingView strategy market position")
    prev_market_position: Optional[str] = Field(None, description="TradingView strategy previous market position")
    contracts: Optional[str] = Field(None, description="TradingView strategy order contracts")

    @model_validator(mode="before")
    @classmethod
    def alias_ticker(cls, values: Any) -> Any:
        if isinstance(values, dict):
            if values.get("action") is not None:
                values["action"] = str(values["action"]).strip()

            for alias in ("tradeid", "ticket", "position"):
                if alias in values and values.get("trade_id") is None:
                    values["trade_id"] = values[alias]

            for alias in ("slprice", "stop", "stoploss", "stop_loss"):
                if alias in values and values.get("sl") is None:
                    values["sl"] = values[alias]

            for alias in ("tpprice", "target", "takeprofit", "take_profit"):
                if alias in values and values.get("tp") is None:
                    values["tp"] = values[alias]

            if "ticker" in values and not values.get("symbol"):
                values["symbol"] = values["ticker"]

            if values.get("symbol") and isinstance(values.get("symbol"), str):
                symbol = values["symbol"].strip()
                values["symbol"] = symbol.split(":")[-1] if symbol else None

            for key in ("market_position", "prev_market_position"):
                if values.get(key) is not None:
                    normalized = str(values[key]).strip().lower()
                    values[key] = normalized or None

            if values.get("contracts") is not None:
                contracts = str(values["contracts"]).strip()
                values["contracts"] = contracts or None

        return values


@dataclass(slots=True)
class ExecutionSignal:
    action: str
    symbol: Optional[str]
    raw_symbol: Optional[str]
    sl: Optional[float] = None
    tp: Optional[float] = None
    risk: Optional[float] = None
    lot: Optional[float] = None
    trade_id: Optional[int] = None
    part: Optional[float] = None
    market_position: Optional[str] = None
    prev_market_position: Optional[str] = None
    contracts: Optional[str] = None
    payload_hash: Optional[str] = None
    source: str = "webhook"
    raw_payload: dict[str, Any] = field(default_factory=dict)
    received_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(slots=True)
class ProtectionPlan:
    sl: Optional[float]
    tp: Optional[float]
    auto_sl_applied: bool = False
    auto_tp_applied: bool = False
    notes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class LotSizingDecision:
    lot: float
    mode: str
    rationale: str
    risk_amount: Optional[float] = None


@dataclass(slots=True)
class ValidationDecision:
    allowed: bool
    reasons: list[str] = field(default_factory=list)


@dataclass(slots=True)
class TrailingDecision:
    should_update: bool
    sl: Optional[float] = None
    tp: Optional[float] = None
    reason: str = ""
