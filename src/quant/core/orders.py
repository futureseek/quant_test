"""订单、成交与订单状态机领域模型。"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from quant.core._validation import (
    decimal_value,
    require_non_blank,
    require_non_negative,
    require_positive,
    require_utc,
)
from quant.core.intents import OrderSide
from quant.core.trades import (
    TRADING_CONTRACT_SCHEMA_VERSION,
    PositionEffect,
    PositionSide,
    expected_order_side,
)


class OrderType(StrEnum):
    """订单类型；首版仅执行市价单。"""

    MARKET = "market"
    LIMIT = "limit"


class OrderStatus(StrEnum):
    """统一的内部订单状态。"""

    CREATED = "created"
    SUBMITTED = "submitted"
    ACCEPTED = "accepted"
    PARTIALLY_FILLED = "partially_filled"
    FILLED = "filled"
    REJECTED = "rejected"
    CANCEL_PENDING = "cancel_pending"
    CANCELED = "canceled"
    EXPIRED = "expired"


TERMINAL_ORDER_STATUSES = frozenset(
    {OrderStatus.FILLED, OrderStatus.REJECTED, OrderStatus.CANCELED, OrderStatus.EXPIRED}
)
ALLOWED_ORDER_TRANSITIONS: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.CREATED: frozenset({OrderStatus.SUBMITTED}),
    OrderStatus.SUBMITTED: frozenset(
        {OrderStatus.ACCEPTED, OrderStatus.REJECTED, OrderStatus.EXPIRED}
    ),
    OrderStatus.ACCEPTED: frozenset(
        {
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.FILLED,
            OrderStatus.REJECTED,
            OrderStatus.CANCEL_PENDING,
            OrderStatus.EXPIRED,
        }
    ),
    OrderStatus.PARTIALLY_FILLED: frozenset(
        {
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.FILLED,
            OrderStatus.CANCEL_PENDING,
            OrderStatus.EXPIRED,
        }
    ),
    OrderStatus.CANCEL_PENDING: frozenset(
        {OrderStatus.CANCELED, OrderStatus.PARTIALLY_FILLED, OrderStatus.FILLED}
    ),
    OrderStatus.FILLED: frozenset(),
    OrderStatus.REJECTED: frozenset(),
    OrderStatus.CANCELED: frozenset(),
    OrderStatus.EXPIRED: frozenset(),
}


def validate_order_transition(current: OrderStatus, target: OrderStatus) -> None:
    """验证订单状态转换；仅部分成交状态允许重复回报。"""
    if target not in ALLOWED_ORDER_TRANSITIONS[current]:
        raise ValueError(f"不允许订单状态从 {current} 转换为 {target}")


@dataclass(frozen=True, slots=True)
class Order:
    """提交至 Gateway 的内部订单。"""

    intent_id: str
    client_order_id: str
    symbol: str
    side: OrderSide
    position_side: PositionSide
    position_effect: PositionEffect
    quantity: Decimal
    created_at: datetime
    order_type: OrderType = OrderType.MARKET
    broker_order_id: str | None = None
    status: OrderStatus = OrderStatus.CREATED
    filled_quantity: Decimal = Decimal("0")
    source_bar_open_time: datetime | None = None
    source_bar_close_time: datetime | None = None
    source_interval: str | None = None
    reason: str | None = None
    trade_id: str | None = None
    stop_loss_pct: Decimal | None = None
    take_profit_pct: Decimal | None = None
    execution_algorithm: str = "immediate_market"
    delayed_reason: str | None = None
    delayed_seconds: int | None = None
    delayed_bars: int | None = None
    strategy_name: str | None = None
    strategy_version: str | None = None
    decided_at: datetime | None = None
    source_event_time: datetime | None = None
    requested_quantity: Decimal | None = None
    schema_version: int = TRADING_CONTRACT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != TRADING_CONTRACT_SCHEMA_VERSION:
            raise ValueError("Order schema_version 不受支持")
        require_non_blank(self.intent_id, "intent_id")
        require_non_blank(self.symbol, "symbol")
        require_utc(self.created_at, "created_at")
        if self.source_bar_open_time is not None:
            require_utc(self.source_bar_open_time, "source_bar_open_time")
        if self.source_bar_close_time is not None:
            require_utc(self.source_bar_close_time, "source_bar_close_time")
        if self.source_bar_open_time is not None and self.source_bar_close_time is not None:
            if self.source_bar_close_time <= self.source_bar_open_time:
                raise ValueError("source_bar_close_time 必须晚于 source_bar_open_time")
        if self.source_interval is not None and not self.source_interval.strip():
            raise ValueError("source_interval 不得为空")
        if self.trade_id is not None:
            require_non_blank(self.trade_id, "trade_id")
        for field_name in ("strategy_name", "strategy_version"):
            value = getattr(self, field_name)
            if value is not None:
                require_non_blank(value, field_name)
        for field_name in ("decided_at", "source_event_time"):
            value = getattr(self, field_name)
            if value is not None:
                require_utc(value, field_name)
        require_non_blank(self.client_order_id, "client_order_id")
        require_non_blank(self.execution_algorithm, "execution_algorithm")
        if self.delayed_reason is not None:
            require_non_blank(self.delayed_reason, "delayed_reason")
        for field_name in ("delayed_seconds", "delayed_bars"):
            value = getattr(self, field_name)
            if value is not None and value < 0:
                raise ValueError(f"{field_name} must not be negative")
        object.__setattr__(self, "side", OrderSide(self.side))
        object.__setattr__(self, "position_side", PositionSide(self.position_side))
        object.__setattr__(self, "position_effect", PositionEffect(self.position_effect))
        object.__setattr__(self, "status", OrderStatus(self.status))
        if self.side.value != expected_order_side(self.position_side, self.position_effect):
            raise ValueError("持仓方向、开平仓语义与订单方向不一致")
        for field_name in ("quantity", "filled_quantity"):
            converted = decimal_value(getattr(self, field_name), field_name)
            object.__setattr__(self, field_name, converted)
        require_positive(self.quantity, "quantity")
        if self.requested_quantity is not None:
            requested_quantity = decimal_value(self.requested_quantity, "requested_quantity")
            object.__setattr__(self, "requested_quantity", requested_quantity)
            require_positive(requested_quantity, "requested_quantity")
        require_non_negative(self.filled_quantity, "filled_quantity")
        if (self.stop_loss_pct is None) != (self.take_profit_pct is None):
            raise ValueError("stop_loss_pct 与 take_profit_pct 必须同时提供")
        for field_name in ("stop_loss_pct", "take_profit_pct"):
            value = getattr(self, field_name)
            if value is not None:
                normalized = decimal_value(value, field_name)
                object.__setattr__(self, field_name, normalized)
                require_positive(normalized, field_name)
        if self.filled_quantity > self.quantity:
            raise ValueError("filled_quantity 不得大于 quantity")
        if self.status == OrderStatus.FILLED and self.filled_quantity != self.quantity:
            raise ValueError("FILLED 订单的 filled_quantity 必须等于 quantity")


@dataclass(frozen=True, slots=True)
class OrderUpdate:
    """Gateway 返回的订单状态变化。"""

    client_order_id: str
    status: OrderStatus
    updated_at: datetime
    broker_order_id: str | None = None
    filled_quantity: Decimal = Decimal("0")
    reason: str | None = None
    schema_version: int = TRADING_CONTRACT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != TRADING_CONTRACT_SCHEMA_VERSION:
            raise ValueError("OrderUpdate schema_version 不受支持")
        require_non_blank(self.client_order_id, "client_order_id")
        object.__setattr__(self, "status", OrderStatus(self.status))
        require_utc(self.updated_at, "updated_at")
        converted = decimal_value(self.filled_quantity, "filled_quantity")
        object.__setattr__(self, "filled_quantity", converted)
        require_non_negative(converted, "filled_quantity")


@dataclass(frozen=True, slots=True)
class Fill:
    """一笔已发生的成交。"""

    intent_id: str
    client_order_id: str
    symbol: str
    side: OrderSide
    position_side: PositionSide
    position_effect: PositionEffect
    quantity: Decimal
    price: Decimal
    fee: Decimal
    filled_at: datetime
    fill_id: str
    broker_order_id: str
    trade_id: str | None = None
    reference_price: Decimal | None = None
    schema_version: int = TRADING_CONTRACT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != TRADING_CONTRACT_SCHEMA_VERSION:
            raise ValueError("Fill schema_version 不受支持")
        for field_name in ("intent_id", "client_order_id", "fill_id", "symbol"):
            require_non_blank(getattr(self, field_name), field_name)
        require_non_blank(self.broker_order_id, "broker_order_id")
        object.__setattr__(self, "side", OrderSide(self.side))
        object.__setattr__(self, "position_side", PositionSide(self.position_side))
        object.__setattr__(self, "position_effect", PositionEffect(self.position_effect))
        require_utc(self.filled_at, "filled_at")
        if self.side.value != expected_order_side(self.position_side, self.position_effect):
            raise ValueError("持仓方向、开平仓语义与成交方向不一致")
        if self.trade_id is not None:
            require_non_blank(self.trade_id, "trade_id")
        for field_name in ("quantity", "price", "fee"):
            converted = decimal_value(getattr(self, field_name), field_name)
            object.__setattr__(self, field_name, converted)
        require_positive(self.quantity, "quantity")
        require_positive(self.price, "price")
        require_non_negative(self.fee, "fee")
        if self.reference_price is not None:
            reference_price = decimal_value(self.reference_price, "reference_price")
            object.__setattr__(self, "reference_price", reference_price)
            require_positive(reference_price, "reference_price")


def apply_order_update(order: Order, update: OrderUpdate) -> Order:
    """将合法更新应用到不可变订单，供未来 OrderManager 复用。"""
    if order.client_order_id != update.client_order_id:
        raise ValueError("订单与更新的 client_order_id 不一致")
    validate_order_transition(order.status, update.status)
    if update.updated_at < order.created_at:
        raise ValueError("订单更新不得早于订单创建时间")
    if update.filled_quantity < order.filled_quantity or update.filled_quantity > order.quantity:
        raise ValueError("订单更新的 filled_quantity 非法")
    if update.status == OrderStatus.FILLED and update.filled_quantity != order.quantity:
        raise ValueError("FILLED 更新的 filled_quantity 必须等于 quantity")
    return replace(
        order,
        status=update.status,
        broker_order_id=update.broker_order_id or order.broker_order_id,
        filled_quantity=update.filled_quantity,
    )
