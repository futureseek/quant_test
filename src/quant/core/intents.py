"""策略提交给交易运行内核的意图模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from uuid import uuid4

from quant.core._validation import (
    decimal_value,
    require_non_blank,
    require_positive,
    require_utc,
)


class OrderSide(StrEnum):
    """交易方向。"""

    BUY = "buy"
    SELL = "sell"


@dataclass(frozen=True, slots=True, kw_only=True)
class Intent:
    """所有策略意图的公共审计字段。"""

    strategy_name: str
    decided_at: datetime
    symbol: str
    reason: str | None = None
    intent_id: str = field(default_factory=lambda: uuid4().hex)

    def __post_init__(self) -> None:
        require_non_blank(self.intent_id, "intent_id")
        require_non_blank(self.strategy_name, "strategy_name")
        require_non_blank(self.symbol, "symbol")
        require_utc(self.decided_at, "decided_at")


@dataclass(frozen=True, slots=True, kw_only=True)
class MarketOrderIntent(Intent):
    """请求以市价买入或卖出指定数量。"""

    side: OrderSide
    quantity: Decimal
    stop_loss_pct: Decimal | None = None
    take_profit_pct: Decimal | None = None

    def __post_init__(self) -> None:
        Intent.__post_init__(self)
        converted = decimal_value(self.quantity, "quantity")
        object.__setattr__(self, "quantity", converted)
        require_positive(converted, "quantity")
        if (self.stop_loss_pct is None) != (self.take_profit_pct is None):
            raise ValueError("stop_loss_pct 与 take_profit_pct 必须同时提供")
        if self.stop_loss_pct is None or self.take_profit_pct is None:
            return
        if self.side != OrderSide.BUY:
            raise ValueError("止损止盈退出参数仅支持入场买单")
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
