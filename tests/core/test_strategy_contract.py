from datetime import UTC, datetime
from decimal import Decimal

from quant.core import Bar, BarDecision, CtaStrategy, PortfolioSnapshot, StrategyContext


class EmptyContext:
    @property
    def now(self) -> datetime:
        return datetime(2026, 1, 1, tzinfo=UTC)

    @property
    def portfolio(self) -> PortfolioSnapshot:
        return PortfolioSnapshot(
            timestamp=self.now,
            quote_currency="USDT",
            cash=Decimal("100"),
            equity=Decimal("100"),
        )

    def history(self, symbol: str, interval: str, bars: int) -> list[Bar]:
        return []


def test_cta_strategy_default_callbacks_are_safe() -> None:
    strategy = CtaStrategy()
    context: StrategyContext = EmptyContext()
    bar = Bar(
        symbol="BTCUSDT",
        interval="5m",
        open_time=datetime(2025, 12, 31, 23, 55, tzinfo=UTC),
        close_time=context.now,
        open="100",
        high="101",
        low="99",
        close="100",
        volume="1",
    )
    strategy.on_init(context)
    strategy.on_start(context)
    assert strategy.on_bar(context, bar) == BarDecision()
    strategy.on_stop(context)
