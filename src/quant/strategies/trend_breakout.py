"""Auditable 5-minute trend-filtered channel breakout strategy."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal
from statistics import median

from quant.core._validation import decimal_value, require_positive
from quant.core.events import Bar
from quant.core.intents import MarketOrderIntent, OrderSide
from quant.core.strategy import CtaStrategy, StrategyContext
from quant.core.trades import PositionEffect, PositionSide


class TrendBreakoutStrategy(CtaStrategy):
    """Enter confirmed channel breakouts aligned with a slow EMA trend."""

    name = "trend_breakout"
    version = "1"
    feature_columns = (
        "channel_high",
        "channel_low",
        "ema_fast",
        "ema_slow",
        "ema_slow_slope",
        "atr",
        "atr_pct",
        "long_breakout_strength",
        "short_breakout_strength",
        "close_location",
        "body_ratio",
        "volume_median",
        "volume_ratio",
        "trend_long_ok",
        "trend_short_ok",
        "volatility_ok",
        "volume_ok",
        "candle_strength_ok",
        "long_signal",
        "short_signal",
    )

    def __init__(self, parameters: Mapping[str, object]) -> None:
        try:
            self._channel_window = _integer_parameter(parameters, "channel_window")
            self._ema_fast_window = _integer_parameter(parameters, "ema_fast_window")
            self._ema_slow_window = _integer_parameter(parameters, "ema_slow_window")
            self._atr_window = _integer_parameter(parameters, "atr_window")
            self._volume_window = _integer_parameter(parameters, "volume_window")
            self._order_quantity = _decimal_parameter(parameters, "order_quantity")
            self._min_volume_ratio = _decimal_parameter(parameters, "min_volume_ratio")
            self._min_body_ratio = _decimal_parameter(parameters, "min_body_ratio")
            self._long_close_location = _decimal_parameter(parameters, "long_close_location")
            self._short_close_location = _decimal_parameter(parameters, "short_close_location")
            self._min_breakout_atr = _decimal_parameter(parameters, "min_breakout_atr")
            self._max_breakout_atr = _decimal_parameter(parameters, "max_breakout_atr")
            self._min_atr_pct = _decimal_parameter(parameters, "min_atr_pct")
            self._max_atr_pct = _decimal_parameter(parameters, "max_atr_pct")
            self._stop_loss_pct = _decimal_parameter(parameters, "stop_loss_pct")
            self._take_profit_pct = _decimal_parameter(parameters, "take_profit_pct")
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("trend_breakout 策略参数缺失或无效") from error
        self._validate_parameters()

    @property
    def required_history_bars(self) -> int:
        """Closed bars required for stable, stateless feature calculation."""
        return max(
            self._channel_window + 1,
            self._ema_slow_window * 3 + 1,
            self._atr_window + 1,
            self._volume_window + 1,
        )

    def calculate_features(self, ctx: StrategyContext, bar: Bar) -> Mapping[str, Decimal | None]:
        history = tuple(ctx.history(bar.symbol, bar.interval, self.required_history_bars))
        empty = _empty_features()
        if len(history) < self.required_history_bars:
            return empty
        current = history[-1]
        previous = history[:-1]
        channel_bars = previous[-self._channel_window :]
        channel_high = max(item.high for item in channel_bars)
        channel_low = min(item.low for item in channel_bars)
        closes = [item.close for item in history]
        ema_fast = _ema(closes, self._ema_fast_window)
        ema_slow = _ema(closes, self._ema_slow_window)
        previous_ema_slow = _ema(closes[:-1], self._ema_slow_window)
        atr = _wilder_atr(history, self._atr_window)
        if ema_fast is None or ema_slow is None or previous_ema_slow is None or atr is None:
            return empty
        ema_slow_slope = ema_slow - previous_ema_slow
        atr_pct = atr / current.close
        long_breakout_strength = (current.close - channel_high) / atr
        short_breakout_strength = (channel_low - current.close) / atr
        candle_range = current.high - current.low
        close_location = None
        body_ratio = None
        if candle_range > 0:
            close_location = (current.close - current.low) / candle_range
            body_ratio = abs(current.close - current.open) / candle_range
        volume_median = Decimal(median(item.volume for item in previous[-self._volume_window :]))
        volume_ratio = None if volume_median <= 0 else current.volume / volume_median

        trend_long_ok = ema_fast > ema_slow and ema_slow_slope > 0
        trend_short_ok = ema_fast < ema_slow and ema_slow_slope < 0
        volatility_ok = self._min_atr_pct <= atr_pct <= self._max_atr_pct
        volume_ok = volume_ratio is not None and volume_ratio >= self._min_volume_ratio
        body_ok = body_ratio is not None and body_ratio >= self._min_body_ratio
        long_candle_ok = (
            body_ok
            and current.close > current.open
            and close_location is not None
            and close_location >= self._long_close_location
        )
        short_candle_ok = (
            body_ok
            and current.close < current.open
            and close_location is not None
            and close_location <= self._short_close_location
        )
        long_breakout_ok = (
            current.close > channel_high
            and self._min_breakout_atr <= long_breakout_strength <= self._max_breakout_atr
        )
        short_breakout_ok = (
            current.close < channel_low
            and self._min_breakout_atr <= short_breakout_strength <= self._max_breakout_atr
        )
        long_signal = (
            trend_long_ok and volatility_ok and volume_ok and long_candle_ok and long_breakout_ok
        )
        short_signal = (
            trend_short_ok and volatility_ok and volume_ok and short_candle_ok and short_breakout_ok
        )
        return {
            "channel_high": channel_high,
            "channel_low": channel_low,
            "ema_fast": ema_fast,
            "ema_slow": ema_slow,
            "ema_slow_slope": ema_slow_slope,
            "atr": atr,
            "atr_pct": atr_pct,
            "long_breakout_strength": long_breakout_strength,
            "short_breakout_strength": short_breakout_strength,
            "close_location": close_location,
            "body_ratio": body_ratio,
            "volume_median": volume_median,
            "volume_ratio": volume_ratio,
            "trend_long_ok": _flag(trend_long_ok),
            "trend_short_ok": _flag(trend_short_ok),
            "volatility_ok": _flag(volatility_ok),
            "volume_ok": _flag(volume_ok),
            "candle_strength_ok": _flag(body_ok),
            "long_signal": _flag(long_signal),
            "short_signal": _flag(short_signal),
        }

    def check_entry(
        self,
        ctx: StrategyContext,
        bar: Bar,
        features: Mapping[str, Decimal | None],
    ) -> Sequence[MarketOrderIntent]:
        position = ctx.portfolio.positions.get(bar.symbol)
        if (position is not None and position.quantity > 0) or ctx.portfolio.open_order_ids:
            return ()
        if features.get("long_signal") == Decimal("1"):
            return (self._entry_intent(ctx, bar, PositionSide.LONG),)
        if features.get("short_signal") == Decimal("1"):
            return (self._entry_intent(ctx, bar, PositionSide.SHORT),)
        return ()

    def _entry_intent(
        self, ctx: StrategyContext, bar: Bar, position_side: PositionSide
    ) -> MarketOrderIntent:
        is_long = position_side is PositionSide.LONG
        direction = "long" if is_long else "short"
        return MarketOrderIntent(
            intent_id=(
                f"{self.name}:{self.version}:{bar.symbol}:"
                f"{bar.close_time.isoformat()}:open-{direction}"
            ),
            strategy_name=self.name,
            strategy_version=self.version,
            decided_at=ctx.now,
            source_event_time=bar.close_time,
            symbol=bar.symbol,
            side=OrderSide.BUY if is_long else OrderSide.SELL,
            position_side=position_side,
            position_effect=PositionEffect.OPEN,
            quantity=self._order_quantity,
            reason=f"channel_breakout_{direction}",
            stop_loss_pct=self._stop_loss_pct,
            take_profit_pct=self._take_profit_pct,
        )

    def _validate_parameters(self) -> None:
        for name in (
            "_channel_window",
            "_ema_fast_window",
            "_ema_slow_window",
            "_atr_window",
            "_volume_window",
        ):
            if getattr(self, name) <= 0:
                raise ValueError("策略窗口必须为正整数")
        if self._ema_fast_window >= self._ema_slow_window:
            raise ValueError("ema_fast_window 必须小于 ema_slow_window")
        for name in (
            "_order_quantity",
            "_min_volume_ratio",
            "_stop_loss_pct",
            "_take_profit_pct",
        ):
            require_positive(getattr(self, name), name.removeprefix("_"))
        if not Decimal("0") <= self._min_body_ratio <= Decimal("1"):
            raise ValueError("min_body_ratio 必须在 [0, 1] 范围内")
        if not Decimal("0.5") <= self._long_close_location <= Decimal("1"):
            raise ValueError("long_close_location 必须在 [0.5, 1] 范围内")
        if not Decimal("0") <= self._short_close_location <= Decimal("0.5"):
            raise ValueError("short_close_location 必须在 [0, 0.5] 范围内")
        if self._min_breakout_atr < 0 or self._max_breakout_atr <= self._min_breakout_atr:
            raise ValueError("breakout ATR 区间无效")
        if self._min_atr_pct < 0 or self._max_atr_pct <= self._min_atr_pct:
            raise ValueError("ATR 百分比区间无效")
        if self._stop_loss_pct >= Decimal("1") or self._take_profit_pct >= Decimal("1"):
            raise ValueError("止盈止损比例必须小于 1")


def _empty_features() -> dict[str, Decimal | None]:
    return {name: None for name in TrendBreakoutStrategy.feature_columns}


def _ema(values: Sequence[Decimal], window: int) -> Decimal | None:
    if len(values) < window:
        return None
    alpha = Decimal("2") / Decimal(window + 1)
    result = sum(values[:window], Decimal("0")) / Decimal(window)
    for value in values[window:]:
        result = value * alpha + result * (Decimal("1") - alpha)
    return result


def _wilder_atr(history: Sequence[Bar], window: int) -> Decimal | None:
    if len(history) < window + 1:
        return None
    true_ranges = [
        max(
            current.high - current.low,
            abs(current.high - previous.close),
            abs(current.low - previous.close),
        )
        for previous, current in zip(history, history[1:])
    ]
    if len(true_ranges) < window:
        return None
    result = sum(true_ranges[:window], Decimal("0")) / Decimal(window)
    for value in true_ranges[window:]:
        result = (result * Decimal(window - 1) + value) / Decimal(window)
    return result


def _flag(value: bool) -> Decimal:
    return Decimal("1") if value else Decimal("0")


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
