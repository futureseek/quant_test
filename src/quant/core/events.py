"""市场事件领域模型。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from types import MappingProxyType

from quant.core._validation import (
    decimal_value,
    require_non_blank,
    require_non_negative,
    require_positive,
    require_utc,
)


@dataclass(frozen=True, slots=True)
class Bar:
    """一根已经闭合的 UTC OHLCV K 线。"""

    symbol: str
    interval: str
    open_time: datetime
    close_time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal

    def __post_init__(self) -> None:
        require_non_blank(self.symbol, "symbol")
        require_non_blank(self.interval, "interval")
        require_utc(self.open_time, "open_time")
        require_utc(self.close_time, "close_time")
        if self.close_time <= self.open_time:
            raise ValueError("close_time 必须晚于 open_time")
        for field_name in ("open", "high", "low", "close", "volume"):
            converted = decimal_value(getattr(self, field_name), field_name)
            object.__setattr__(self, field_name, converted)
        require_positive(self.open, "open")
        require_positive(self.high, "high")
        require_positive(self.low, "low")
        require_positive(self.close, "close")
        require_non_negative(self.volume, "volume")
        if self.high < max(self.open, self.close, self.low):
            raise ValueError("high 不得低于 open、close 或 low")
        if self.low > min(self.open, self.close, self.high):
            raise ValueError("low 不得高于 open、close 或 high")


@dataclass(frozen=True, slots=True)
class Tick:
    """一条真实的逐笔行情；第一阶段仅保留契约，不回放此事件。"""

    symbol: str
    timestamp: datetime
    price: Decimal
    quantity: Decimal

    def __post_init__(self) -> None:
        require_non_blank(self.symbol, "symbol")
        require_utc(self.timestamp, "timestamp")
        for field_name in ("price", "quantity"):
            converted = decimal_value(getattr(self, field_name), field_name)
            object.__setattr__(self, field_name, converted)
            require_positive(converted, field_name)


@dataclass(frozen=True, slots=True)
class MarketSlice:
    """同一时点可见的行情集合，为未来多标的 CTA 预留。"""

    timestamp: datetime
    bars: Mapping[str, Bar]
    ticks: Mapping[str, tuple[Tick, ...]] = MappingProxyType({})

    def __post_init__(self) -> None:
        require_utc(self.timestamp, "timestamp")
        normalized_bars = dict(self.bars)
        normalized_ticks = {symbol: tuple(events) for symbol, events in self.ticks.items()}
        for symbol, bar in normalized_bars.items():
            if symbol != bar.symbol:
                raise ValueError("bars 的键必须与 Bar.symbol 一致")
            if bar.close_time > self.timestamp:
                raise ValueError("MarketSlice 不能包含尚未闭合的 Bar")
        for symbol, events in normalized_ticks.items():
            if any(event.symbol != symbol for event in events):
                raise ValueError("ticks 的键必须与 Tick.symbol 一致")
            if any(event.timestamp > self.timestamp for event in events):
                raise ValueError("MarketSlice 不能包含未来 Tick")
        object.__setattr__(self, "bars", MappingProxyType(normalized_bars))
        object.__setattr__(self, "ticks", MappingProxyType(normalized_ticks))
