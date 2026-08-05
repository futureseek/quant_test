"""用于端到端验收的中低频均线交叉 CTA 策略。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal

from quant.core._validation import decimal_value, require_positive
from quant.core.events import Bar
from quant.core.intents import MarketOrderIntent, OrderSide
from quant.core.strategy import BarDecision, CtaStrategy, StrategyContext


class MovingAverageCrossStrategy(CtaStrategy):
    """快慢均线交叉的 long-only 市价策略。"""

    name = "moving_average"
    feature_columns = ("sma_fast", "sma_slow", "signal")

    def __init__(self, parameters: Mapping[str, object]) -> None:
        try:
            self._fast_window = _integer_parameter(parameters, "fast_window")
            self._slow_window = _integer_parameter(parameters, "slow_window")
            self._order_quantity = _decimal_parameter(parameters, "order_quantity")
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("均线策略需要 fast_window、slow_window 和 order_quantity") from error
        if self._fast_window <= 0 or self._slow_window <= 0:
            raise ValueError("均线窗口必须大于 0")
        if self._fast_window >= self._slow_window:
            raise ValueError("fast_window 必须小于 slow_window")
        require_positive(self._order_quantity, "order_quantity")

    def on_bar(self, ctx: StrategyContext, bar: Bar) -> BarDecision:
        history = ctx.history(bar.symbol, bar.interval, self._slow_window + 1)
        fast = _sma(history, self._fast_window)
        slow = _sma(history, self._slow_window)
        features: dict[str, Decimal | None] = {
            "sma_fast": fast,
            "sma_slow": slow,
            "signal": Decimal("0") if fast is not None and slow is not None else None,
        }
        if len(history) < self._slow_window + 1 or fast is None or slow is None:
            return BarDecision(features=features)

        previous = history[:-1]
        previous_fast = _sma(previous, self._fast_window)
        previous_slow = _sma(previous, self._slow_window)
        if previous_fast is None or previous_slow is None:
            return BarDecision(features=features)
        position = ctx.portfolio.positions.get(bar.symbol)
        if previous_fast <= previous_slow and fast > slow and (
            position is None or position.quantity <= 0
        ):
            features["signal"] = Decimal("1")
            return BarDecision(
                intents=(
                    MarketOrderIntent(
                        strategy_name=self.name,
                        decided_at=ctx.now,
                        symbol=bar.symbol,
                        side=OrderSide.BUY,
                        quantity=self._order_quantity,
                        reason="sma_golden_cross",
                    ),
                ),
                features=features,
            )
        if (
            previous_fast >= previous_slow
            and fast < slow
            and position is not None
            and position.quantity > 0
        ):
            features["signal"] = Decimal("-1")
            return BarDecision(
                intents=(
                    MarketOrderIntent(
                        strategy_name=self.name,
                        decided_at=ctx.now,
                        symbol=bar.symbol,
                        side=OrderSide.SELL,
                        quantity=position.quantity,
                        reason="sma_death_cross",
                    ),
                ),
                features=features,
            )
        return BarDecision(features=features)


def _sma(history: Sequence[Bar], window: int) -> Decimal | None:
    if len(history) < window:
        return None
    return decimal_value(sum(bar.close for bar in history[-window:]) / Decimal(window), "sma")


def _integer_parameter(parameters: Mapping[str, object], name: str) -> int:
    value = parameters[name]
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError(f"{name} 必须是整数")
    return int(value)


def _decimal_parameter(parameters: Mapping[str, object], name: str) -> Decimal:
    value = parameters[name]
    if not isinstance(value, (Decimal, int, float, str)):
        raise ValueError(f"{name} 必须是数值")
    return decimal_value(value, name)
