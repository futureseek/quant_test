"""第一阶段的确定性市价成交模拟。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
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
        return self._fill_at_reference_price(order, bar.open_time, bar.open)

    def fill_protective_exit(
        self,
        order: Order,
        bar: Bar,
        reference_price: Decimal,
    ) -> Fill:
        """按触发价或跳空开盘价模拟保护性卖出成交。"""
        if order.side != OrderSide.SELL:
            raise ValueError("保护性退出仅支持卖出订单")
        if order.symbol != bar.symbol:
            raise ValueError("订单标的必须与成交 Bar 一致")
        return self._fill_at_reference_price(order, bar.open_time, reference_price)

    def _fill_at_reference_price(
        self,
        order: Order,
        filled_at: datetime,
        reference_price: Decimal,
    ) -> Fill:
        self._fill_sequence += 1
        slippage_rate = self.config.slippage_bps / Decimal("10000")
        price_multiplier = Decimal("1") + slippage_rate
        if order.side != OrderSide.BUY:
            price_multiplier = Decimal("1") - slippage_rate
        execution_price = self._align_execution_price(
            reference_price * price_multiplier, order.side
        )
        fee = quantize_decimal(order.quantity * execution_price * self.config.taker_fee_rate)
        return Fill(
            fill_id=f"sim-fill-{self._fill_sequence:08d}",
            intent_id=order.intent_id,
            client_order_id=order.client_order_id,
            broker_order_id=f"sim-{order.client_order_id}",
            symbol=order.symbol,
            side=order.side,
            position_side=order.position_side,
            position_effect=order.position_effect,
            quantity=order.quantity,
            price=execution_price,
            fee=fee,
            filled_at=filled_at,
            trade_id=order.trade_id,
            reference_price=reference_price,
        )

    def _align_execution_price(self, raw_price: Decimal, side: OrderSide) -> Decimal:
        """按交易所价格步长向不利方向对齐模拟的市价成交价。"""
        instrument = self.config.instrument
        if instrument is None:
            return quantize_decimal(raw_price)
        rounding = ROUND_CEILING if side == OrderSide.BUY else ROUND_FLOOR
        tick_count = (raw_price / instrument.price_tick_size).to_integral_value(rounding=rounding)
        return quantize_decimal(tick_count * instrument.price_tick_size)
