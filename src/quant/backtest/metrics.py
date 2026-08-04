"""遵循 research/performance-metrics-spec.md 的纯绩效计算。"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from math import sqrt
from statistics import mean, stdev
from typing import Protocol

from quant.core._validation import quantize_decimal
from quant.core.orders import Fill

METRICS_SPEC_VERSION = "0.1"


@dataclass(frozen=True, slots=True)
class PerformanceMetrics:
    """基础绩效结果；None 表示该指标数学上不可计算。"""

    total_return: Decimal | None
    annualized_return: Decimal | None
    annualized_volatility: Decimal | None
    sharpe_ratio: Decimal | None
    maximum_drawdown: Decimal | None
    turnover: Decimal | None
    trade_count: int
    win_rate: Decimal | None
    period_returns: tuple[Decimal, ...]


class _EquityPointLike(Protocol):
    @property
    def equity(self) -> Decimal:
        """权益值。"""
        ...


def calculate_metrics(
    equity_curve: tuple[_EquityPointLike, ...],
    fills: tuple[Fill, ...],
    periods_per_year: int,
) -> PerformanceMetrics:
    """按统一口径从权益和成交计算基础绩效。"""
    if periods_per_year <= 0:
        raise ValueError("periods_per_year 必须大于 0")
    equities = tuple(point.equity for point in equity_curve)
    returns = tuple(
        quantize_decimal(equities[index] / equities[index - 1] - Decimal("1"))
        for index in range(1, len(equities))
        if equities[index - 1] > 0
    )
    total_return = _total_return(equities)
    annualized_return = _annualized_return(equities, periods_per_year, len(returns))
    annualized_volatility, sharpe_ratio = _risk_adjusted_metrics(returns, periods_per_year)
    turnover = _turnover(equities, fills)
    return PerformanceMetrics(
        total_return=total_return,
        annualized_return=annualized_return,
        annualized_volatility=annualized_volatility,
        sharpe_ratio=sharpe_ratio,
        maximum_drawdown=_maximum_drawdown(equities),
        turnover=turnover,
        trade_count=len(fills),
        win_rate=_win_rate(fills),
        period_returns=returns,
    )


def _total_return(equities: tuple[Decimal, ...]) -> Decimal | None:
    if not equities or equities[0] <= 0:
        return None
    return quantize_decimal(equities[-1] / equities[0] - Decimal("1"))


def _annualized_return(
    equities: tuple[Decimal, ...], periods_per_year: int, return_count: int
) -> Decimal | None:
    if not equities or equities[0] <= 0 or equities[-1] <= 0 or return_count == 0:
        return None
    try:
        value = float(equities[-1] / equities[0]) ** (periods_per_year / return_count) - 1
    except OverflowError:
        return None
    return quantize_decimal(value)


def _risk_adjusted_metrics(
    returns: tuple[Decimal, ...], periods_per_year: int
) -> tuple[Decimal | None, Decimal | None]:
    if len(returns) < 2:
        return None, None
    values = [float(value) for value in returns]
    sample_standard_deviation = stdev(values)
    if sample_standard_deviation == 0:
        return None, None
    annualized_volatility = quantize_decimal(sample_standard_deviation * sqrt(periods_per_year))
    sharpe_value = mean(values) / sample_standard_deviation * sqrt(periods_per_year)
    sharpe_ratio = quantize_decimal(sharpe_value)
    return annualized_volatility, sharpe_ratio


def _maximum_drawdown(equities: tuple[Decimal, ...]) -> Decimal | None:
    if not equities:
        return None
    peak = equities[0]
    if peak <= 0:
        return None
    drawdowns: list[Decimal] = []
    for equity in equities:
        peak = max(peak, equity)
        if peak <= 0:
            return None
        drawdowns.append(quantize_decimal(equity / peak - Decimal("1")))
    return min(drawdowns)


def _turnover(equities: tuple[Decimal, ...], fills: tuple[Fill, ...]) -> Decimal | None:
    if not equities:
        return None
    total_equity = sum(equities, Decimal("0"))
    average_equity = total_equity / Decimal(len(equities))
    if average_equity <= 0:
        return None
    filled_notional = sum((fill.quantity * fill.price for fill in fills), Decimal("0"))
    return quantize_decimal(filled_notional / average_equity)


def _win_rate(fills: tuple[Fill, ...]) -> Decimal | None:
    """按单标的 long-only FIFO 配对的已平仓胜率。"""
    lots: list[tuple[Decimal, Decimal, Decimal]] = []
    closed_trade_count = 0
    winning_trade_count = 0
    for fill in fills:
        if fill.side.value == "buy":
            lots.append((fill.quantity, fill.price, fill.fee))
            continue
        remaining = fill.quantity
        while remaining > 0 and lots:
            lot_quantity, lot_price, lot_fee = lots.pop(0)
            matched = remaining if remaining <= lot_quantity else lot_quantity
            sell_fee = quantize_decimal(fill.fee * matched / fill.quantity)
            buy_fee = quantize_decimal(lot_fee * matched / lot_quantity)
            pnl = (fill.price - lot_price) * matched - buy_fee - sell_fee
            closed_trade_count += 1
            if pnl > 0:
                winning_trade_count += 1
            remaining -= matched
            if lot_quantity > matched:
                lots.insert(0, (lot_quantity - matched, lot_price, lot_fee - buy_fee))
    if closed_trade_count == 0:
        return None
    return quantize_decimal(Decimal(winning_trade_count) / Decimal(closed_trade_count))
