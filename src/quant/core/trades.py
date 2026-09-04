"""Versioned perpetual trade direction and lifecycle contracts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from quant.core._validation import decimal_value, require_non_blank, require_positive, require_utc

TRADING_CONTRACT_SCHEMA_VERSION = 1


class PositionSide(StrEnum):
    """Net position direction, independent from a single order side."""

    LONG = "long"
    SHORT = "short"


class PositionEffect(StrEnum):
    """Whether an order opens or closes the declared position side."""

    OPEN = "open"
    CLOSE = "close"


class TradeStatus(StrEnum):
    """Lifecycle of one entry batch and its eventual exit."""

    OPEN = "open"
    CLOSED = "closed"


@dataclass(frozen=True, slots=True, kw_only=True)
class Trade:
    """Minimal immutable trade fact shared by trading, reporting, and UI."""

    trade_id: str
    symbol: str
    position_side: PositionSide
    entry_intent_id: str
    entry_client_order_id: str
    entry_broker_order_id: str
    entry_fill_id: str
    opened_at: datetime
    quantity: Decimal
    entry_price: Decimal
    status: TradeStatus = TradeStatus.OPEN
    exit_intent_id: str | None = None
    exit_client_order_id: str | None = None
    exit_broker_order_id: str | None = None
    exit_fill_id: str | None = None
    closed_at: datetime | None = None
    exit_price: Decimal | None = None
    schema_version: int = TRADING_CONTRACT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != TRADING_CONTRACT_SCHEMA_VERSION:
            raise ValueError("Trade schema_version 不受支持")
        for field_name in (
            "trade_id",
            "symbol",
            "entry_intent_id",
            "entry_client_order_id",
            "entry_broker_order_id",
            "entry_fill_id",
        ):
            require_non_blank(getattr(self, field_name), field_name)
        object.__setattr__(self, "position_side", PositionSide(self.position_side))
        object.__setattr__(self, "status", TradeStatus(self.status))
        require_utc(self.opened_at, "opened_at")
        for field_name in ("quantity", "entry_price"):
            value = decimal_value(getattr(self, field_name), field_name)
            object.__setattr__(self, field_name, value)
            require_positive(value, field_name)
        if self.exit_price is not None:
            exit_price = decimal_value(self.exit_price, "exit_price")
            object.__setattr__(self, "exit_price", exit_price)
            require_positive(exit_price, "exit_price")
        exit_values = (
            self.exit_intent_id,
            self.exit_client_order_id,
            self.exit_broker_order_id,
            self.exit_fill_id,
            self.closed_at,
            self.exit_price,
        )
        if self.status is TradeStatus.OPEN:
            if any(value is not None for value in exit_values):
                raise ValueError("OPEN Trade 不得包含退出身份或结果")
            return
        if self.status is not TradeStatus.CLOSED or any(value is None for value in exit_values):
            raise ValueError("CLOSED Trade 必须包含完整退出身份和结果")
        assert self.closed_at is not None
        require_utc(self.closed_at, "closed_at")
        if self.closed_at < self.opened_at:
            raise ValueError("closed_at 不得早于 opened_at")


def expected_order_side(position_side: PositionSide, effect: PositionEffect) -> str:
    """Return the only valid buy/sell side for a position action."""
    if position_side is PositionSide.LONG:
        return "buy" if effect is PositionEffect.OPEN else "sell"
    return "sell" if effect is PositionEffect.OPEN else "buy"
