from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from quant.core import AccountSnapshot, Bar, OrderSide, Position, PositionSide
from quant.core.strategy import StrategyContext
from quant.strategies import (
    create_strategy,
    required_history_bars,
    strategy_definitions,
)
from quant.strategies.trend_breakout import TrendBreakoutStrategy


class _Context(StrategyContext):
    def __init__(
        self,
        bars: tuple[Bar, ...],
        *,
        now: datetime | None = None,
        position_side: PositionSide | None = None,
        open_order_ids: tuple[str, ...] = (),
    ) -> None:
        self._bars = bars
        self._now = now or bars[-1].close_time
        positions = {}
        if position_side is not None:
            positions["ALTUSDT"] = Position(
                symbol="ALTUSDT",
                quantity="1",
                position_side=position_side,
                average_entry_price="100",
            )
        self._portfolio = AccountSnapshot(
            timestamp=self._now,
            quote_currency="USDT",
            cash="10000",
            equity="10000",
            positions=positions,
            open_order_ids=open_order_ids,
        )

    @property
    def now(self) -> datetime:
        return self._now

    @property
    def portfolio(self) -> AccountSnapshot:
        return self._portfolio

    def history(self, symbol: str, interval: str, bars: int) -> tuple[Bar, ...]:
        visible = tuple(
            item
            for item in self._bars
            if item.symbol == symbol and item.interval == interval and item.close_time <= self._now
        )
        return visible[-bars:]


def test_long_breakout_emits_auditable_open_intent() -> None:
    bars = _trend_bars(long=True)
    strategy = TrendBreakoutStrategy(_parameters())

    decision = strategy.on_bar(_Context(bars), bars[-1])

    assert decision.features["long_signal"] == Decimal("1")
    assert decision.features["short_signal"] == Decimal("0")
    assert decision.features["volume_ratio"] == Decimal("2")
    assert len(decision.intents) == 1
    intent = decision.intents[0]
    assert intent.side is OrderSide.BUY
    assert intent.position_side is PositionSide.LONG
    assert intent.reason == "channel_breakout_long"
    assert intent.stop_loss_pct == Decimal("0.015")
    assert intent.take_profit_pct == Decimal("0.03")
    assert "open-long" in intent.intent_id


def test_short_breakout_emits_symmetric_open_intent() -> None:
    bars = _trend_bars(long=False)
    strategy = TrendBreakoutStrategy(_parameters())

    decision = strategy.on_bar(_Context(bars), bars[-1])

    assert decision.features["short_signal"] == Decimal("1")
    assert decision.features["long_signal"] == Decimal("0")
    assert len(decision.intents) == 1
    intent = decision.intents[0]
    assert intent.side is OrderSide.SELL
    assert intent.position_side is PositionSide.SHORT
    assert intent.reason == "channel_breakout_short"
    assert "open-short" in intent.intent_id


def test_warmup_and_volume_filter_do_not_enter() -> None:
    strategy = TrendBreakoutStrategy(_parameters())
    bars = _trend_bars(long=True)

    warmup = strategy.on_bar(_Context(bars[:-1]), bars[-2])
    assert all(value is None for value in warmup.features.values())
    assert warmup.intents == ()

    low_volume = bars[:-1] + (_replace_volume(bars[-1], "5"),)
    decision = strategy.on_bar(_Context(low_volume), low_volume[-1])
    assert decision.features["volume_ok"] == Decimal("0")
    assert decision.features["long_signal"] == Decimal("0")
    assert decision.intents == ()


def test_position_and_pending_order_block_entry_without_changing_market_signal() -> None:
    bars = _trend_bars(long=True)
    strategy = TrendBreakoutStrategy(_parameters())

    positioned = strategy.on_bar(_Context(bars, position_side=PositionSide.LONG), bars[-1])
    pending = strategy.on_bar(_Context(bars, open_order_ids=("pending-entry",)), bars[-1])

    assert positioned.features["long_signal"] == Decimal("1")
    assert positioned.intents == ()
    assert pending.features["long_signal"] == Decimal("1")
    assert pending.intents == ()


def test_future_bar_does_not_change_current_features_or_intent() -> None:
    bars = _trend_bars(long=True)
    future = _replace_prices(
        bars[-1],
        open_time=bars[-1].open_time + timedelta(minutes=5),
        close_time=bars[-1].close_time + timedelta(minutes=5),
        open_price="50",
        high="51",
        low="49",
        close="50",
    )
    strategy = TrendBreakoutStrategy(_parameters())
    now = bars[-1].close_time

    left = strategy.on_bar(_Context(bars, now=now), bars[-1])
    right = strategy.on_bar(_Context(bars + (future,), now=now), bars[-1])

    assert left.features == right.features
    assert left.intents == right.intents


def test_registry_parameters_and_validation() -> None:
    definitions = {item.name: item for item in strategy_definitions()}
    assert set(definitions) == {"moving_average", "trend_breakout"}
    assert definitions["trend_breakout"].recommended_interval == "5m"
    assert isinstance(create_strategy("trend_breakout", _parameters()), TrendBreakoutStrategy)
    assert required_history_bars("trend_breakout", _parameters()) == 13

    with pytest.raises(ValueError, match="ema_fast_window"):
        TrendBreakoutStrategy({**_parameters(), "ema_fast_window": 5, "ema_slow_window": 4})
    with pytest.raises(ValueError, match="未知参数"):
        create_strategy("trend_breakout", {**_parameters(), "unknown": 1})


def _parameters() -> dict[str, object]:
    return {
        "channel_window": 3,
        "ema_fast_window": 2,
        "ema_slow_window": 4,
        "atr_window": 3,
        "volume_window": 3,
        "order_quantity": "0.001",
        "min_volume_ratio": "1.2",
        "min_body_ratio": "0.5",
        "long_close_location": "0.7",
        "short_close_location": "0.3",
        "min_breakout_atr": "0.05",
        "max_breakout_atr": "10",
        "min_atr_pct": "0.001",
        "max_atr_pct": "0.2",
        "stop_loss_pct": "0.015",
        "take_profit_pct": "0.03",
    }


def _trend_bars(*, long: bool) -> tuple[Bar, ...]:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    closes = [Decimal(100 + index) for index in range(12)]
    if not long:
        closes = [Decimal(120 - index) for index in range(12)]
    bars = [
        Bar(
            symbol="ALTUSDT",
            interval="5m",
            open_time=start + timedelta(minutes=index * 5),
            close_time=start + timedelta(minutes=(index + 1) * 5),
            open=close - Decimal("0.5") if long else close + Decimal("0.5"),
            high=close + Decimal("0.2") if long else close + Decimal("0.7"),
            low=close - Decimal("0.7") if long else close - Decimal("0.2"),
            close=close,
            volume="10",
        )
        for index, close in enumerate(closes)
    ]
    final_close = Decimal("114") if long else Decimal("106")
    bars.append(
        Bar(
            symbol="ALTUSDT",
            interval="5m",
            open_time=start + timedelta(minutes=60),
            close_time=start + timedelta(minutes=65),
            open="111" if long else "109",
            high="114.2" if long else "109.2",
            low="110.8" if long else "105.8",
            close=final_close,
            volume="20",
        )
    )
    return tuple(bars)


def _replace_volume(bar: Bar, volume: str) -> Bar:
    return Bar(
        symbol=bar.symbol,
        interval=bar.interval,
        open_time=bar.open_time,
        close_time=bar.close_time,
        open=bar.open,
        high=bar.high,
        low=bar.low,
        close=bar.close,
        volume=volume,
    )


def _replace_prices(
    bar: Bar,
    *,
    open_time: datetime,
    close_time: datetime,
    open_price: str,
    high: str,
    low: str,
    close: str,
) -> Bar:
    return Bar(
        symbol=bar.symbol,
        interval=bar.interval,
        open_time=open_time,
        close_time=close_time,
        open=open_price,
        high=high,
        low=low,
        close=close,
        volume=bar.volume,
    )
