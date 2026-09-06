"""可选择的确定性下单算法。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from quant.backtest.config import BacktestConfig
from quant.core._validation import decimal_value, quantize_decimal, require_positive
from quant.core.intents import OrderSide
from quant.core.orders import Order


@dataclass(frozen=True, slots=True)
class ExecutionDecision:
    """下单算法根据当时可见行情给出的成交计算结果。"""

    reference_price: Decimal
    execution_price: Decimal
    quantity: Decimal
    fee: Decimal
    executable_at: datetime


class ExecutionAlgorithm(ABC):
    """将订单与可见行情解析为确定性成交参数。"""

    name: str

    def __init__(self, config: BacktestConfig) -> None:
        self.config = config

    @abstractmethod
    def resolve(
        self,
        order: Order,
        *,
        executable_at: datetime,
        reference_price: Decimal,
    ) -> ExecutionDecision:
        """计算订单在指定可成交时点的价格、数量和费用。"""


class ImmediateMarketExecution(ExecutionAlgorithm):
    """在首个有效行情时点按对价近似尽快全额成交。"""

    name = "immediate_market"

    def resolve(
        self,
        order: Order,
        *,
        executable_at: datetime,
        reference_price: Decimal,
    ) -> ExecutionDecision:
        reference = decimal_value(reference_price, "reference_price")
        require_positive(reference, "reference_price")
        slippage_rate = self.config.slippage_bps / Decimal("10000")
        multiplier = Decimal("1") + slippage_rate
        if order.side is OrderSide.SELL:
            multiplier = Decimal("1") - slippage_rate
        execution_price = self._align_price(reference * multiplier, order.side)
        instrument = self.config.instrument
        if instrument is not None:
            instrument.validate_quantity(order.quantity)
            instrument.validate_price(execution_price)
            instrument.validate_notional(order.quantity, execution_price)
        fee = quantize_decimal(order.quantity * execution_price * self.config.taker_fee_rate)
        return ExecutionDecision(
            reference_price=reference,
            execution_price=execution_price,
            quantity=order.quantity,
            fee=fee,
            executable_at=executable_at,
        )

    def _align_price(self, raw_price: Decimal, side: OrderSide) -> Decimal:
        instrument = self.config.instrument
        if instrument is None:
            return quantize_decimal(raw_price)
        rounding = ROUND_CEILING if side is OrderSide.BUY else ROUND_FLOOR
        ticks = (raw_price / instrument.price_tick_size).to_integral_value(rounding=rounding)
        return quantize_decimal(ticks * instrument.price_tick_size)


def create_execution_algorithm(name: str, config: BacktestConfig) -> ExecutionAlgorithm:
    """按稳定名称创建下单算法。"""
    if name == ImmediateMarketExecution.name:
        return ImmediateMarketExecution(config)
    raise ValueError(f"未知下单算法：{name}")
