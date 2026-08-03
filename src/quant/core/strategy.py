"""CTA 策略生命周期及其受限上下文协议。"""

from __future__ import annotations

from abc import ABC
from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from quant.core.events import Bar, Tick
from quant.core.intents import Intent
from quant.core.orders import Fill, OrderUpdate
from quant.core.portfolio import PortfolioSnapshot


class StrategyContext(Protocol):
    """策略可见的只读平台视图；具体实现由运行引擎提供。"""

    @property
    def now(self) -> datetime:
        """当前 UTC 时间。"""

    @property
    def portfolio(self) -> PortfolioSnapshot:
        """当前账户快照。"""

    def history(self, symbol: str, interval: str, bars: int) -> Sequence[Bar]:
        """返回截至当前时点、仅包含已闭合数据的历史窗口。"""


class CtaStrategy(ABC):
    """CTA 策略的统一生命周期；策略只产生 Intent，不直接操作账户。"""

    name: str

    def on_init(self, ctx: StrategyContext) -> None:
        """策略创建后的初始化回调。"""

    def on_start(self, ctx: StrategyContext) -> None:
        """行情开始派发前的回调。"""

    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Intent]:
        """闭合 K 线回调；首版策略应重写此方法。"""
        return []

    def on_tick(self, ctx: StrategyContext, tick: Tick) -> list[Intent]:
        """真实 Tick 回调；第一阶段保留接口但不派发。"""
        return []

    def on_order(self, ctx: StrategyContext, update: OrderUpdate) -> None:
        """订单状态变化回调。"""

    def on_trade(self, ctx: StrategyContext, fill: Fill) -> None:
        """成交回调。"""

    def on_stop(self, ctx: StrategyContext) -> None:
        """运行停止前的清理回调。"""
