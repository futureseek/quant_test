"""回测运行时的交易级记录与保护性退出计划。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from quant.core._validation import decimal_value, require_non_blank, require_positive, require_utc
from quant.core.orders import Fill, Order
from quant.core.trades import TRADING_CONTRACT_SCHEMA_VERSION, PositionSide, TradeStatus


@dataclass(frozen=True, slots=True, kw_only=True)
class TradeRecord:
    """一笔入场交易及其可选的完整退出结果。"""

    trade_id: str
    symbol: str
    interval: str
    position_side: PositionSide
    status: TradeStatus
    entry_signal_bar_open_time: datetime
    entry_signal_bar_close_time: datetime
    entry_time: datetime
    entry_price: Decimal
    quantity: Decimal
    entry_fee: Decimal
    entry_reason: str
    stop_loss_price: Decimal
    take_profit_price: Decimal
    entry_intent_id: str
    entry_client_order_id: str
    entry_broker_order_id: str
    entry_fill_id: str
    exit_trigger_bar_open_time: datetime | None = None
    exit_time: datetime | None = None
    exit_price: Decimal | None = None
    exit_fee: Decimal | None = None
    exit_reason: str | None = None
    fill_assumption: str | None = None
    return_rate: Decimal | None = None
    holding_bars: int | None = None
    exit_intent_id: str | None = None
    exit_client_order_id: str | None = None
    exit_broker_order_id: str | None = None
    exit_fill_id: str | None = None
    delayed_reason: str | None = None
    delayed_from: datetime | None = None
    delayed_until: datetime | None = None
    delayed_seconds: int | None = None
    delayed_bars: int | None = None
    schema_version: int = TRADING_CONTRACT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != TRADING_CONTRACT_SCHEMA_VERSION:
            raise ValueError("TradeRecord schema_version 不受支持")
        for field_name in (
            "trade_id",
            "symbol",
            "interval",
            "entry_reason",
            "entry_intent_id",
            "entry_client_order_id",
            "entry_broker_order_id",
            "entry_fill_id",
        ):
            require_non_blank(getattr(self, field_name), field_name)
        object.__setattr__(self, "position_side", PositionSide(self.position_side))
        object.__setattr__(self, "status", TradeStatus(self.status))
        for field_name in (
            "entry_signal_bar_open_time",
            "entry_signal_bar_close_time",
            "entry_time",
        ):
            require_utc(getattr(self, field_name), field_name)
        for field_name in ("delayed_from", "delayed_until"):
            value = getattr(self, field_name)
            if value is not None:
                require_utc(value, field_name)
        if self.delayed_reason is not None:
            require_non_blank(self.delayed_reason, "delayed_reason")
        for field_name in ("delayed_seconds", "delayed_bars"):
            value = getattr(self, field_name)
            if value is not None and value < 0:
                raise ValueError(f"{field_name} must not be negative")
        for field_name in (
            "entry_price",
            "quantity",
            "entry_fee",
            "stop_loss_price",
            "take_profit_price",
        ):
            value = decimal_value(getattr(self, field_name), field_name)
            object.__setattr__(self, field_name, value)
        require_positive(self.entry_price, "entry_price")
        require_positive(self.quantity, "quantity")
        require_positive(self.stop_loss_price, "stop_loss_price")
        require_positive(self.take_profit_price, "take_profit_price")
        if self.position_side is PositionSide.LONG:
            if self.stop_loss_price >= self.entry_price:
                raise ValueError("long stop_loss_price 必须低于 entry_price")
            if self.take_profit_price <= self.entry_price:
                raise ValueError("long take_profit_price 必须高于 entry_price")
        else:
            if self.stop_loss_price <= self.entry_price:
                raise ValueError("short stop_loss_price 必须高于 entry_price")
            if self.take_profit_price >= self.entry_price:
                raise ValueError("short take_profit_price 必须低于 entry_price")
        if self.status == TradeStatus.OPEN:
            if any(
                value is not None
                for value in (
                    self.exit_trigger_bar_open_time,
                    self.exit_time,
                    self.exit_price,
                    self.exit_fee,
                    self.exit_reason,
                    self.fill_assumption,
                    self.return_rate,
                    self.holding_bars,
                    self.exit_intent_id,
                    self.exit_client_order_id,
                    self.exit_broker_order_id,
                    self.exit_fill_id,
                )
            ):
                raise ValueError("OPEN 交易不得包含退出结果")
            return
        if self.status != TradeStatus.CLOSED:
            raise ValueError("未知交易状态")
        required_exit_values = (
            self.exit_trigger_bar_open_time,
            self.exit_time,
            self.exit_price,
            self.exit_fee,
            self.exit_reason,
            self.fill_assumption,
            self.return_rate,
            self.holding_bars,
            self.exit_intent_id,
            self.exit_client_order_id,
            self.exit_broker_order_id,
            self.exit_fill_id,
        )
        if any(value is None for value in required_exit_values):
            raise ValueError("CLOSED 交易必须包含完整退出结果")
        exit_trigger_bar_open_time = self.exit_trigger_bar_open_time
        exit_time = self.exit_time
        exit_price = self.exit_price
        holding_bars = self.holding_bars
        assert exit_trigger_bar_open_time is not None
        assert exit_time is not None
        assert exit_price is not None
        assert holding_bars is not None
        require_utc(exit_trigger_bar_open_time, "exit_trigger_bar_open_time")
        require_utc(exit_time, "exit_time")
        for field_name in ("exit_price", "exit_fee", "return_rate"):
            value = decimal_value(getattr(self, field_name), field_name)
            object.__setattr__(self, field_name, value)
        require_positive(exit_price, "exit_price")
        if holding_bars < 0:
            raise ValueError("holding_bars 不得小于 0")


@dataclass(frozen=True, slots=True)
class TradePlan:
    """由真实入场成交创建、等待止损或止盈退出的运行时计划。"""

    record_index: int
    entry_order: Order
    entry_fill: Fill
    stop_loss_price: Decimal
    take_profit_price: Decimal
    entry_bar_sequence: int
