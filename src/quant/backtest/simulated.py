"""确定性模拟 Broker Gateway。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from quant.backtest.config import BacktestConfig
from quant.backtest.execution import ExecutionAlgorithm, create_execution_algorithm
from quant.core.events import Bar
from quant.core.orders import Fill, Order


@dataclass(slots=True)
class SimBrokerGateway:
    """使用订单指定的下单算法生成确定性全额成交。"""

    config: BacktestConfig
    _fill_sequence: int = 0
    _algorithms: dict[str, ExecutionAlgorithm] = field(default_factory=dict)
    _filled_orders: dict[str, tuple[Order, Fill]] = field(default_factory=dict)

    def fill_market_order(self, order: Order, bar: Bar) -> Fill:
        """在订单创建后的首个有效 Bar 开盘执行。"""
        if order.symbol != bar.symbol:
            raise ValueError("订单标的必须与成交 Bar 一致")
        if bar.open_time < order.created_at:
            raise ValueError("成交时点不得早于订单创建时间")
        return self._fill(order, bar.open_time, bar.open)

    def fill_protective_exit(
        self,
        order: Order,
        bar: Bar,
        reference_price: Decimal,
    ) -> Fill:
        """按当时可见的触发价或跳空开盘价执行保护退出。"""
        if order.symbol != bar.symbol:
            raise ValueError("订单标的必须与成交 Bar 一致")
        return self._fill(order, bar.open_time, reference_price)

    def _fill(self, order: Order, executable_at: datetime, reference_price: Decimal) -> Fill:
        cached = self._filled_orders.get(order.client_order_id)
        if cached is not None:
            cached_order, fill = cached
            if cached_order != order:
                raise ValueError("client_order_id 对应的订单内容冲突")
            return fill
        algorithm = self._algorithms.get(order.execution_algorithm)
        if algorithm is None:
            algorithm = create_execution_algorithm(order.execution_algorithm, self.config)
            self._algorithms[order.execution_algorithm] = algorithm
        decision = algorithm.resolve(
            order,
            executable_at=executable_at,
            reference_price=reference_price,
        )
        self._fill_sequence += 1
        fill = Fill(
            fill_id=f"sim-fill-{self._fill_sequence:08d}",
            intent_id=order.intent_id,
            client_order_id=order.client_order_id,
            broker_order_id=f"sim-{order.client_order_id}",
            symbol=order.symbol,
            side=order.side,
            position_side=order.position_side,
            position_effect=order.position_effect,
            quantity=decision.quantity,
            price=decision.execution_price,
            fee=decision.fee,
            filled_at=decision.executable_at,
            trade_id=order.trade_id,
            reference_price=decision.reference_price,
        )
        self._filled_orders[order.client_order_id] = (order, fill)
        return fill
