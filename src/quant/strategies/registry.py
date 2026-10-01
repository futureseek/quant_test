"""Controlled strategy registry shared by config, application service and UI."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from quant.core.strategy import CtaStrategy
from quant.strategies.moving_average import MovingAverageCrossStrategy
from quant.strategies.trend_breakout import TrendBreakoutStrategy


@dataclass(frozen=True, slots=True)
class StrategyParameterDefinition:
    name: str
    label: str
    kind: str
    default: object
    minimum: int | None = None


@dataclass(frozen=True, slots=True)
class StrategyDefinition:
    name: str
    display_name: str
    description: str
    strategy_factory: Callable[[Mapping[str, object]], CtaStrategy]
    parameters: tuple[StrategyParameterDefinition, ...]
    supported_intervals: tuple[str, ...]
    recommended_interval: str
    default_warmup_bars: int


_DEFINITIONS = (
    StrategyDefinition(
        name=MovingAverageCrossStrategy.name,
        display_name="双均线交叉（工程验收）",
        description="用于回归链路的 long-only 示例策略。",
        strategy_factory=MovingAverageCrossStrategy,
        parameters=(
            StrategyParameterDefinition("fast_window", "fast_window", "integer", 20, 1),
            StrategyParameterDefinition("slow_window", "slow_window", "integer", 60, 1),
            StrategyParameterDefinition("order_quantity", "order_quantity", "decimal", "0.001"),
            StrategyParameterDefinition("stop_loss_pct", "stop_loss_pct", "decimal", "0.02"),
            StrategyParameterDefinition("take_profit_pct", "take_profit_pct", "decimal", "0.02"),
        ),
        supported_intervals=("1m", "5m", "15m", "1h"),
        recommended_interval="5m",
        default_warmup_bars=60,
    ),
    StrategyDefinition(
        name=TrendBreakoutStrategy.name,
        display_name="短周期趋势通道突破",
        description="5m long/short 通道突破，使用 EMA、ATR、K 线强度和成交量过滤。",
        strategy_factory=TrendBreakoutStrategy,
        parameters=(
            StrategyParameterDefinition("channel_window", "channel_window", "integer", 24, 1),
            StrategyParameterDefinition("ema_fast_window", "ema_fast_window", "integer", 20, 1),
            StrategyParameterDefinition("ema_slow_window", "ema_slow_window", "integer", 60, 1),
            StrategyParameterDefinition("atr_window", "atr_window", "integer", 14, 1),
            StrategyParameterDefinition("volume_window", "volume_window", "integer", 20, 1),
            StrategyParameterDefinition("order_quantity", "order_quantity", "decimal", "0.001"),
            StrategyParameterDefinition("min_volume_ratio", "min_volume_ratio", "decimal", "1.2"),
            StrategyParameterDefinition("min_body_ratio", "min_body_ratio", "decimal", "0.5"),
            StrategyParameterDefinition(
                "long_close_location", "long_close_location", "decimal", "0.7"
            ),
            StrategyParameterDefinition(
                "short_close_location", "short_close_location", "decimal", "0.3"
            ),
            StrategyParameterDefinition("min_breakout_atr", "min_breakout_atr", "decimal", "0.05"),
            StrategyParameterDefinition("max_breakout_atr", "max_breakout_atr", "decimal", "1.0"),
            StrategyParameterDefinition("min_atr_pct", "min_atr_pct", "decimal", "0.001"),
            StrategyParameterDefinition("max_atr_pct", "max_atr_pct", "decimal", "0.05"),
            StrategyParameterDefinition("stop_loss_pct", "stop_loss_pct", "decimal", "0.015"),
            StrategyParameterDefinition("take_profit_pct", "take_profit_pct", "decimal", "0.03"),
        ),
        supported_intervals=("5m",),
        recommended_interval="5m",
        default_warmup_bars=300,
    ),
)

_BY_NAME = {definition.name: definition for definition in _DEFINITIONS}


def strategy_definitions() -> tuple[StrategyDefinition, ...]:
    return _DEFINITIONS


def strategy_definition(name: str) -> StrategyDefinition:
    try:
        return _BY_NAME[name]
    except KeyError as error:
        available = ", ".join(sorted(_BY_NAME))
        raise ValueError(f"未知策略：{name}；可用策略：{available}") from error


def resolve_strategy_parameters(name: str, parameters: Mapping[str, object]) -> dict[str, object]:
    definition = strategy_definition(name)
    allowed = {parameter.name for parameter in definition.parameters}
    extra = sorted(set(parameters).difference(allowed))
    if extra:
        raise ValueError(f"策略 {name} 包含未知参数：{extra}")
    resolved = {parameter.name: parameter.default for parameter in definition.parameters}
    resolved.update(parameters)
    return resolved


def create_strategy(name: str, parameters: Mapping[str, object]) -> CtaStrategy:
    definition = strategy_definition(name)
    return definition.strategy_factory(resolve_strategy_parameters(name, parameters))


def required_history_bars(name: str, parameters: Mapping[str, object]) -> int:
    strategy = create_strategy(name, parameters)
    value = getattr(strategy, "required_history_bars", None)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"策略 {name} 未声明合法 required_history_bars")
    return value
