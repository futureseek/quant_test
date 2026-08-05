"""策略名称到策略实现的受控注册表。"""

from __future__ import annotations

from collections.abc import Mapping

from quant.core.strategy import CtaStrategy
from quant.strategies.moving_average import MovingAverageCrossStrategy

_STRATEGIES = {MovingAverageCrossStrategy.name: MovingAverageCrossStrategy}


def create_strategy(name: str, parameters: Mapping[str, object]) -> CtaStrategy:
    """按配置名称创建策略，未知名称明确失败。"""
    try:
        strategy_class = _STRATEGIES[name]
    except KeyError as error:
        available = ", ".join(sorted(_STRATEGIES))
        raise ValueError(f"未知策略：{name}；可用策略：{available}") from error
    return strategy_class(parameters)
