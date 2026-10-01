"""用于端到端验收的中低频均线交叉 CTA 策略。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal

from quant.core._validation import decimal_value, require_positive
from quant.core.events import Bar
from quant.core.intents import MarketOrderIntent, OrderSide
from quant.core.strategy import CtaStrategy, StrategyContext
from quant.core.trades import PositionEffect, PositionSide


class MovingAverageCrossStrategy(CtaStrategy):
    """快慢均线交叉的 long-only 市价策略。"""

    name = "moving_average"
    feature_columns = ("sma_fast", "sma_slow", "signal")

    def __init__(self, parameters: Mapping[str, object]) -> None:
        try:
            self._fast_window = _integer_parameter(parameters, "fast_window")
            self._slow_window = _integer_parameter(parameters, "slow_window")
            self._order_quantity = _decimal_parameter(parameters, "order_quantity")
            self._stop_loss_pct = _decimal_parameter(parameters, "stop_loss_pct")
            self._take_profit_pct = _decimal_parameter(parameters, "take_profit_pct")
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("均线策略需要 fast_window、slow_window 和 order_quantity") from error
        if self._fast_window <= 0 or self._slow_window <= 0:
            raise ValueError("均线窗口必须大于 0")
        if self._fast_window >= self._slow_window:
            raise ValueError("fast_window 必须小于 slow_window")
        require_positive(self._order_quantity, "order_quantity")
        require_positive(self._stop_loss_pct, "stop_loss_pct")
        require_positive(self._take_profit_pct, "take_profit_pct")
        if self._stop_loss_pct >= Decimal("1"):
            raise ValueError("stop_loss_pct 必须小于 1")

    @property
    def required_history_bars(self) -> int:
        return self._slow_window + 1

    def calculate_features(self, ctx: StrategyContext, bar: Bar) -> Mapping[str, Decimal | None]:
        history = ctx.history(bar.symbol, bar.interval, self._slow_window + 1)
        fast = _sma(history, self._fast_window)
        slow = _sma(history, self._slow_window)
        features: dict[str, Decimal | None] = {
            "sma_fast": fast,
            "sma_slow": slow,
            "signal": Decimal("0") if fast is not None and slow is not None else None,
        }
        if len(history) < self._slow_window + 1 or fast is None or slow is None:
            return features

        previous = history[:-1]
        previous_fast = _sma(previous, self._fast_window)
        previous_slow = _sma(previous, self._slow_window)
        if previous_fast is None or previous_slow is None:
            return features
        position = ctx.portfolio.positions.get(bar.symbol)
        if (
            previous_fast <= previous_slow
            and fast > slow
            and (position is None or position.quantity <= 0)
            and not ctx.portfolio.open_order_ids
        ):
            features["signal"] = Decimal("1")
        return features

    def check_entry(
        self,
        ctx: StrategyContext,
        bar: Bar,
        features: Mapping[str, Decimal | None],
    ) -> Sequence[MarketOrderIntent]:
        position = ctx.portfolio.positions.get(bar.symbol)
        if (
            features.get("signal") == Decimal("1")
            and (position is None or position.quantity <= 0)
            and not ctx.portfolio.open_order_ids
        ):
            return (
                MarketOrderIntent(
                    intent_id=f"{self.name}:{bar.close_time.isoformat()}:open-long",
                    strategy_name=self.name,
                    strategy_version=self.version,
                    decided_at=ctx.now,
                    source_event_time=bar.close_time,
                    symbol=bar.symbol,
                    side=OrderSide.BUY,
                    position_side=PositionSide.LONG,
                    position_effect=PositionEffect.OPEN,
                    quantity=self._order_quantity,
                    reason="sma_golden_cross",
                    stop_loss_pct=self._stop_loss_pct,
                    take_profit_pct=self._take_profit_pct,
                ),
            )
        return ()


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
