"""第一阶段的确定性市价成交模拟。"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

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
        execution_price = self._align_execution_price(bar.open * price_multiplier, order.side)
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

    def _align_execution_price(self, raw_price: Decimal, side: OrderSide) -> Decimal:
        """按交易所价格步长向不利方向对齐模拟的市价成交价。"""
        instrument = self.config.instrument
        if instrument is None:
            return quantize_decimal(raw_price)
        rounding = ROUND_CEILING if side == OrderSide.BUY else ROUND_FLOOR
        tick_count = (raw_price / instrument.price_tick_size).to_integral_value(rounding=rounding)
        return quantize_decimal(tick_count * instrument.price_tick_size)
