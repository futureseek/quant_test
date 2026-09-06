from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal

from quant.core import AccountSnapshot, Bar, BarDecision, CtaStrategy, StrategyContext
from quant.core.intents import Intent


class EmptyContext:
    @property
    def now(self) -> datetime:
        return datetime(2026, 1, 1, tzinfo=UTC)

    @property
    def portfolio(self) -> AccountSnapshot:
        return AccountSnapshot(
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


def test_cta_strategy_runs_exit_features_entry_and_keeps_both_intents() -> None:
    events: list[str] = []

    class OrderedStrategy(CtaStrategy):
        def check_exit(self, ctx: StrategyContext, bar: Bar) -> tuple[Intent, ...]:
            events.append("exit")
            return (_intent("exit"),)

        def calculate_features(self, ctx: StrategyContext, bar: Bar) -> dict[str, Decimal]:
            events.append("features")
            return {"value": Decimal("1")}

        def check_entry(
            self,
            ctx: StrategyContext,
            bar: Bar,
            features: Mapping[str, Decimal | None],
        ) -> tuple[Intent, ...]:
            events.append(f"entry:{features['value']}")
            return (_intent("entry"),)

    decision = OrderedStrategy().on_bar(EmptyContext(), _bar())

    assert isinstance(decision, BarDecision)
    assert [intent.intent_id for intent in decision.intents] == ["exit", "entry"]
    assert events == ["exit", "features", "entry:1"]


def _intent(intent_id: str) -> Intent:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    return Intent(
        intent_id=intent_id,
        strategy_name="test",
        strategy_version="1",
        decided_at=now,
        source_event_time=now,
        symbol="BTCUSDT",
    )


def _bar() -> Bar:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    return Bar(
        symbol="BTCUSDT",
        interval="5m",
        open_time=now,
        close_time=now.replace(minute=5),
        open="100",
        high="101",
        low="99",
        close="100",
        volume="1",
    )
