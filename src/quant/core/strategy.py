"""CTA 策略生命周期及其受限上下文协议。"""

from __future__ import annotations

from abc import ABC
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Protocol

from quant.core.events import Bar, Tick
from quant.core.intents import Intent
from quant.core.orders import Fill, OrderUpdate
from quant.core.portfolio import AccountSnapshot


@dataclass(frozen=True, slots=True)
class BarDecision:
    """一次 on_bar 调用产生的特征快照与交易意图。"""

    intents: tuple[Intent, ...] = ()
    features: Mapping[str, Decimal | None] = field(default_factory=dict)


class StrategyContext(Protocol):
    """策略可见的只读平台视图；具体实现由运行引擎提供。"""

    @property
    def now(self) -> datetime:
        """当前 UTC 时间。"""

    @property
    def portfolio(self) -> AccountSnapshot:
        """当前账户快照。"""

    def history(self, symbol: str, interval: str, bars: int) -> Sequence[Bar]:
        """返回截至当前时点、仅包含已闭合数据的历史窗口。"""


class CtaStrategy(ABC):
    """CTA 策略的统一生命周期；策略只产生 Intent，不直接操作账户。"""

    name: str
    version: str = "1"
    feature_columns: tuple[str, ...] = ()

    def on_init(self, ctx: StrategyContext) -> None:
        """策略创建后的初始化回调。"""

    def on_start(self, ctx: StrategyContext) -> None:
        """行情开始派发前的回调。"""

    def on_bar(self, ctx: StrategyContext, bar: Bar) -> BarDecision | list[Intent]:
        """按退出、特征、入场顺序处理一根闭合 K 线。"""
        exit_intents = tuple(self.check_exit(ctx, bar))
        features = dict(self.calculate_features(ctx, bar))
        entry_intents = tuple(self.check_entry(ctx, bar, features))
        return BarDecision(intents=exit_intents + entry_intents, features=features)

    def check_exit(self, ctx: StrategyContext, bar: Bar) -> Sequence[Intent]:
        """检查已有持仓的策略退出；默认不产生退出意图。"""
        return ()

    def calculate_features(self, ctx: StrategyContext, bar: Bar) -> Mapping[str, Decimal | None]:
        """计算当前 Bar 的特征快照；默认没有特征。"""
        return {}

    def check_entry(
        self,
        ctx: StrategyContext,
        bar: Bar,
        features: Mapping[str, Decimal | None],
    ) -> Sequence[Intent]:
        """根据当前 Bar 特征产生进入意图；默认不产生进入意图。"""
        return ()

    def on_tick(self, ctx: StrategyContext, tick: Tick) -> BarDecision | list[Intent]:
        """真实 Tick 回调；第一阶段保留接口但不派发。"""
        return []

    def on_order(self, ctx: StrategyContext, update: OrderUpdate) -> None:
        """订单状态变化回调。"""

    def on_trade(self, ctx: StrategyContext, fill: Fill) -> None:
        """成交回调。"""

    def on_stop(self, ctx: StrategyContext) -> None:
        """运行停止前的清理回调。"""
