"""策略提交给交易运行内核的意图模型。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from quant.core._validation import (
    decimal_value,
    require_non_blank,
    require_positive,
    require_utc,
)
from quant.core.trades import (
    TRADING_CONTRACT_SCHEMA_VERSION,
    PositionEffect,
    PositionSide,
    expected_order_side,
)


class OrderSide(StrEnum):
    """交易方向。"""

    BUY = "buy"
    SELL = "sell"


@dataclass(frozen=True, slots=True, kw_only=True)
class Intent:
    """所有策略意图的公共审计字段。"""

    intent_id: str
    strategy_name: str
    strategy_version: str
    decided_at: datetime
    source_event_time: datetime
    symbol: str
    reason: str | None = None
    schema_version: int = TRADING_CONTRACT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != TRADING_CONTRACT_SCHEMA_VERSION:
            raise ValueError("Intent schema_version 不受支持")
        require_non_blank(self.intent_id, "intent_id")
        require_non_blank(self.strategy_name, "strategy_name")
        require_non_blank(self.strategy_version, "strategy_version")
        require_non_blank(self.symbol, "symbol")
        require_utc(self.decided_at, "decided_at")
        require_utc(self.source_event_time, "source_event_time")
        if self.decided_at < self.source_event_time:
            raise ValueError("decided_at 不得早于 source_event_time")


@dataclass(frozen=True, slots=True, kw_only=True)
class MarketOrderIntent(Intent):
    """请求以市价买入或卖出指定数量。"""

    side: OrderSide
    position_side: PositionSide
    position_effect: PositionEffect
    quantity: Decimal
    stop_loss_pct: Decimal | None = None
    take_profit_pct: Decimal | None = None
    execution_algorithm: str = "immediate_market"

    def __post_init__(self) -> None:
        Intent.__post_init__(self)
        object.__setattr__(self, "side", OrderSide(self.side))
        object.__setattr__(self, "position_side", PositionSide(self.position_side))
        object.__setattr__(self, "position_effect", PositionEffect(self.position_effect))
        converted = decimal_value(self.quantity, "quantity")
        object.__setattr__(self, "quantity", converted)
        require_positive(converted, "quantity")
        require_non_blank(self.execution_algorithm, "execution_algorithm")
        if self.side.value != expected_order_side(self.position_side, self.position_effect):
            raise ValueError("持仓方向、开平仓语义与订单方向不一致")
        if (self.stop_loss_pct is None) != (self.take_profit_pct is None):
            raise ValueError("stop_loss_pct 与 take_profit_pct 必须同时提供")
        if self.stop_loss_pct is None or self.take_profit_pct is None:
            return
        if self.position_effect is not PositionEffect.OPEN:
            raise ValueError("止损止盈保护参数仅允许用于开仓意图")
        for field_name in ("stop_loss_pct", "take_profit_pct"):
            value = decimal_value(getattr(self, field_name), field_name)
            object.__setattr__(self, field_name, value)
            require_positive(value, field_name)
        if self.stop_loss_pct >= Decimal("1"):
            raise ValueError("stop_loss_pct 必须小于 1")


@dataclass(frozen=True, slots=True, kw_only=True)
class TargetPositionIntent(Intent):
    """请求将标的仓位调整至目标数量；零表示平仓。"""

    target_quantity: Decimal

    def __post_init__(self) -> None:
        Intent.__post_init__(self)
        converted = decimal_value(self.target_quantity, "target_quantity")
        object.__setattr__(self, "target_quantity", converted)
