"""策略可读的账户与持仓快照模型。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from types import MappingProxyType

from quant.core._validation import (
    decimal_value,
    require_non_blank,
    require_non_negative,
    require_utc,
)
from quant.core.trades import TRADING_CONTRACT_SCHEMA_VERSION, PositionSide


@dataclass(frozen=True, slots=True)
class Position:
    """某标的的持仓快照。"""

    symbol: str
    quantity: Decimal
    position_side: PositionSide
    average_entry_price: Decimal | None = None
    realized_pnl: Decimal = Decimal("0")
    unrealized_pnl: Decimal = Decimal("0")
    schema_version: int = TRADING_CONTRACT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != TRADING_CONTRACT_SCHEMA_VERSION:
            raise ValueError("Position schema_version 不受支持")
        require_non_blank(self.symbol, "symbol")
        object.__setattr__(self, "position_side", PositionSide(self.position_side))
        quantity = decimal_value(self.quantity, "quantity")
        object.__setattr__(self, "quantity", quantity)
        for field_name in ("realized_pnl", "unrealized_pnl"):
            value = decimal_value(getattr(self, field_name), field_name)
            object.__setattr__(self, field_name, value)
        if self.average_entry_price is not None:
            average_entry_price = decimal_value(self.average_entry_price, "average_entry_price")
            object.__setattr__(self, "average_entry_price", average_entry_price)
            require_non_negative(average_entry_price, "average_entry_price")
        if quantity == 0 and self.average_entry_price not in (None, Decimal("0")):
            raise ValueError("空仓不得保留 average_entry_price")


@dataclass(frozen=True, slots=True)
class AccountSnapshot:
    """Versioned, read-only account snapshot; margin facts arrive in TRADE-003."""

    timestamp: datetime
    quote_currency: str
    cash: Decimal
    equity: Decimal
    positions: Mapping[str, Position] = field(default_factory=dict)
    open_order_ids: tuple[str, ...] = ()
    margin_used: Decimal = Decimal("0")
    available_margin: Decimal = Decimal("0")
    notional_exposure: Decimal = Decimal("0")
    realized_pnl: Decimal = Decimal("0")
    unrealized_pnl: Decimal = Decimal("0")
    cumulative_fee: Decimal = Decimal("0")
    funding_income: Decimal = Decimal("0")
    funding_expense: Decimal = Decimal("0")
    net_funding: Decimal = Decimal("0")
    schema_version: int = TRADING_CONTRACT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != TRADING_CONTRACT_SCHEMA_VERSION:
            raise ValueError("AccountSnapshot schema_version 不受支持")
        require_utc(self.timestamp, "timestamp")
        require_non_blank(self.quote_currency, "quote_currency")
        for field_name in ("cash", "equity"):
            converted = decimal_value(getattr(self, field_name), field_name)
            object.__setattr__(self, field_name, converted)
            require_non_negative(converted, field_name)
        for field_name in ("margin_used", "available_margin", "notional_exposure"):
            converted = decimal_value(getattr(self, field_name), field_name)
            object.__setattr__(self, field_name, converted)
            require_non_negative(converted, field_name)
        for field_name in (
            "realized_pnl",
            "unrealized_pnl",
            "net_funding",
        ):
            converted = decimal_value(getattr(self, field_name), field_name)
            object.__setattr__(self, field_name, converted)
        for field_name in ("cumulative_fee", "funding_income", "funding_expense"):
            converted = decimal_value(getattr(self, field_name), field_name)
            object.__setattr__(self, field_name, converted)
            require_non_negative(converted, field_name)
        normalized_positions = dict(self.positions)
        if any(symbol != position.symbol for symbol, position in normalized_positions.items()):
            raise ValueError("positions 的键必须与 Position.symbol 一致")
        if any(not order_id.strip() for order_id in self.open_order_ids):
            raise ValueError("open_order_ids 不得包含空值")
        object.__setattr__(self, "positions", MappingProxyType(normalized_positions))
