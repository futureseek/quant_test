"""第一阶段的确定性市价成交模拟。"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from quant.backtest.config import BacktestConfig
from quant.core._validation import quantize_decimal
from quant.core.events import Bar
from quant.core.intents import OrderSide
from quant.core.orders import Fill, Order


@dataclass(slots=True)
class SimBrokerGateway:
    """以未来 Bar 开盘价和明确成本假设全额成交市价订单。"""

    config: BacktestConfig
    _fill_sequence: int = 0

    def fill_market_order(self, order: Order, bar: Bar) -> Fill:
        """在指定 Bar 开盘时产生一笔确定性全额成交。"""
        if order.symbol != bar.symbol:
            raise ValueError("订单标的必须与成交 Bar 一致")
        self._fill_sequence += 1
        slippage_rate = self.config.slippage_bps / Decimal("10000")
        price_multiplier = Decimal("1") + slippage_rate
        if order.side != OrderSide.BUY:
            price_multiplier = Decimal("1") - slippage_rate
        execution_price = bar.open * price_multiplier
        execution_price = quantize_decimal(execution_price)
        fee = quantize_decimal(order.quantity * execution_price * self.config.taker_fee_rate)
        return Fill(
            fill_id=f"sim-fill-{self._fill_sequence:08d}",
            client_order_id=order.client_order_id,
            broker_order_id=f"sim-{order.client_order_id}",
            symbol=order.symbol,
            side=order.side,
            quantity=order.quantity,
            price=execution_price,
            fee=fee,
            filled_at=bar.open_time,
            reference_price=bar.open,
        )
