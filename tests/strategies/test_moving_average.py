from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from quant.core import AccountSnapshot, Bar, OrderSide, Position, PositionSide
from quant.core.strategy import StrategyContext
from quant.strategies import create_strategy
from quant.strategies.moving_average import MovingAverageCrossStrategy


class _Context(StrategyContext):
    def __init__(
        self,
        bars: tuple[Bar, ...],
        quantity: Decimal = Decimal("0"),
        open_order_ids: tuple[str, ...] = (),
    ) -> None:
        self._bars = bars
        self._now = bars[-1].close_time
        positions = (
            {
                "BTCUSDT": Position(
                    "BTCUSDT",
                    quantity,
                    PositionSide.LONG,
                    average_entry_price="100",
                )
            }
            if quantity > 0
            else {}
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
        matching_bars = tuple(
            bar for bar in self._bars if bar.symbol == symbol and bar.interval == interval
        )
        return matching_bars[-bars:]


def test_moving_average_strategy_emits_buy_on_confirmed_golden_cross() -> None:
    bars = _bars("3", "2", "2", "4")
    strategy = MovingAverageCrossStrategy(_parameters())

    decision = strategy.on_bar(_Context(bars), bars[-1])

    assert decision.features == {
        "sma_fast": Decimal("3.000000"),
        "sma_slow": Decimal("2.666667"),
        "signal": Decimal("1"),
    }
    assert len(decision.intents) == 1
    assert decision.intents[0].side == OrderSide.BUY
    assert decision.intents[0].quantity == Decimal("0.001000")


def test_moving_average_strategy_does_not_emit_reverse_signal_exit() -> None:
    bars = _bars("2", "3", "3", "1")
    strategy = MovingAverageCrossStrategy(_parameters())

    decision = strategy.on_bar(_Context(bars, Decimal("0.001")), bars[-1])

    assert decision.features["signal"] == Decimal("0")
    assert decision.intents == ()


def test_moving_average_strategy_does_not_duplicate_pending_entry() -> None:
    bars = _bars("3", "2", "2", "4")
    strategy = MovingAverageCrossStrategy(_parameters())

    decision = strategy.on_bar(_Context(bars, open_order_ids=("pending-entry",)), bars[-1])

    assert decision.features["signal"] == Decimal("0")
    assert decision.intents == ()


def test_strategy_registry_and_parameter_validation() -> None:
    assert isinstance(create_strategy("moving_average", _parameters()), MovingAverageCrossStrategy)
    with pytest.raises(ValueError, match="fast_window"):
        MovingAverageCrossStrategy(
            {
                "fast_window": 3,
                "slow_window": 3,
                "order_quantity": "1",
                "stop_loss_pct": "0.1",
                "take_profit_pct": "0.1",
            }
        )
    with pytest.raises(ValueError, match="未知策略"):
        create_strategy("missing", {})


def _parameters() -> dict[str, object]:
    return {
        "fast_window": 2,
        "slow_window": 3,
        "order_quantity": "0.001",
        "stop_loss_pct": "0.1",
        "take_profit_pct": "0.1",
    }


def _bars(*closes: str) -> tuple[Bar, ...]:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    return tuple(
        Bar(
            symbol="BTCUSDT",
            interval="5m",
            open_time=start + timedelta(minutes=index * 5),
            close_time=start + timedelta(minutes=(index + 1) * 5),
            open=close,
            high=close,
            low=close,
            close=close,
            volume="1",
        )
        for index, close in enumerate(closes)
    )
