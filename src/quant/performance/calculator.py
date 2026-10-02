"""long/short 单笔损益计算与交易级汇总。"""

from __future__ import annotations

import json
import math
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime
from decimal import Decimal

from quant.core._validation import quantize_decimal
from quant.core.trades import PositionSide, TradeStatus
from quant.performance.contracts import (
    LoadedRunMetadata,
    RawTradeRecord,
    TradePerformanceRecord,
    TradeResult,
)

_PROTECTIVE_REASONS = frozenset({"take_profit", "stop_loss"})


def calculate_trade_performance(record: RawTradeRecord) -> TradePerformanceRecord:
    """以持仓方向复算单笔已实现收益，并核对回测原始收益率。"""
    entry_notional = quantize_decimal(record.entry_price * record.quantity)
    if record.status == TradeStatus.OPEN:
        return TradePerformanceRecord(
            raw=record,
            entry_notional=entry_notional,
            exit_notional=None,
            gross_pnl=None,
            total_fee=None,
            net_pnl=None,
            calculated_return_rate=None,
            result=None,
            holding_seconds=None,
        )
    assert record.exit_price is not None
    assert record.exit_fee is not None
    assert record.reported_return_rate is not None
    assert record.exit_time is not None
    exit_notional = quantize_decimal(record.exit_price * record.quantity)
    if record.position_side == PositionSide.LONG:
        gross_pnl = quantize_decimal(exit_notional - entry_notional)
    else:
        gross_pnl = quantize_decimal(entry_notional - exit_notional)
    total_fee = quantize_decimal(record.entry_fee + record.exit_fee)
    net_pnl = quantize_decimal(gross_pnl - total_fee)
    entry_cost = record.entry_price * record.quantity + record.entry_fee
    calculated_return_rate = quantize_decimal(net_pnl / entry_cost)
    if calculated_return_rate != record.reported_return_rate:
        raise ValueError(
            f"交易 {record.trade_id} 的 return_rate 不一致："
            f"原始 {record.reported_return_rate}，复算 {calculated_return_rate}"
        )
    if net_pnl > 0:
        result = TradeResult.WIN
    elif net_pnl < 0:
        result = TradeResult.LOSS
    else:
        result = TradeResult.BREAKEVEN
    holding_seconds = int((record.exit_time - record.entry_time).total_seconds())
    return TradePerformanceRecord(
        raw=record,
        entry_notional=entry_notional,
        exit_notional=exit_notional,
        gross_pnl=gross_pnl,
        total_fee=total_fee,
        net_pnl=net_pnl,
        calculated_return_rate=calculated_return_rate,
        result=result,
        holding_seconds=holding_seconds,
    )


def calculate_summary_row(
    records: Sequence[TradePerformanceRecord],
    metadata: LoadedRunMetadata,
    *,
    source_type: str,
    generated_at: datetime,
    source_traderecord_sha256: str,
    metrics_spec_version: str,
    daily_equity_rows: Sequence[Mapping[str, object]] = (),
    turnover_notional: Decimal | None = None,
) -> dict[str, object]:
    """汇总已闭合交易；未闭合交易只计数，不参与收益统计。"""
    closed = [record for record in records if record.raw.status == TradeStatus.CLOSED]
    open_count = len(records) - len(closed)
    winners = [record for record in closed if record.result == TradeResult.WIN]
    losers = [record for record in closed if record.result == TradeResult.LOSS]
    breakeven = [record for record in closed if record.result == TradeResult.BREAKEVEN]
    exit_reasons = Counter(
        record.raw.exit_reason for record in closed if record.raw.exit_reason is not None
    )
    fill_assumptions = Counter(
        record.raw.fill_assumption for record in closed if record.raw.fill_assumption is not None
    )
    return_rates = [_decimal_required(record.calculated_return_rate) for record in closed]
    holding_bars = [_int_required(record.raw.holding_bars) for record in closed]
    gross_pnls = [_decimal_required(record.gross_pnl) for record in closed]
    fees = [_decimal_required(record.total_fee) for record in closed]
    net_pnls = [_decimal_required(record.net_pnl) for record in closed]
    winning_returns = [_decimal_required(record.calculated_return_rate) for record in winners]
    losing_returns = [_decimal_required(record.calculated_return_rate) for record in losers]
    long_closed_net_pnl = _sum_or_zero(
        [
            _decimal_required(record.net_pnl)
            for record in closed
            if record.raw.position_side == PositionSide.LONG
        ]
    )
    short_closed_net_pnl = _sum_or_zero(
        [
            _decimal_required(record.net_pnl)
            for record in closed
            if record.raw.position_side == PositionSide.SHORT
        ]
    )
    consecutive_wins, consecutive_losses = _max_consecutive_results(closed)
    total_losses = _sum_or_zero([_decimal_required(record.net_pnl) for record in losers])
    total_wins = _sum_or_zero([_decimal_required(record.net_pnl) for record in winners])
    account_metrics = calculate_account_metrics(
        daily_equity_rows, turnover_notional=turnover_notional
    )
    return {
        "run_id": metadata.run_id,
        "source_type": source_type,
        "metrics_spec_version": metrics_spec_version,
        "generated_at": generated_at,
        "symbol": metadata.symbol,
        "interval": metadata.interval,
        "quote_currency": metadata.quote_currency,
        "strategy_name": metadata.strategy_name,
        "strategy_parameters_json": metadata.strategy_parameters_json,
        "data_start": metadata.data_start,
        "data_end": metadata.data_end,
        "initial_cash": metadata.initial_cash,
        "trade_count": len(records),
        "closed_trade_count": len(closed),
        "open_trade_count": open_count,
        "winning_trade_count": len(winners),
        "losing_trade_count": len(losers),
        "breakeven_trade_count": len(breakeven),
        "take_profit_count": exit_reasons.get("take_profit", 0),
        "stop_loss_count": exit_reasons.get("stop_loss", 0),
        "other_exit_count": sum(
            count for reason, count in exit_reasons.items() if reason not in _PROTECTIVE_REASONS
        ),
        "closed_gross_pnl": _sum_or_zero(gross_pnls),
        "closed_total_fee": _sum_or_zero(fees),
        "closed_net_pnl": _sum_or_zero(net_pnls),
        "win_rate": _ratio_or_none(len(winners), len(closed)),
        "profit_factor": _profit_factor(total_wins, total_losses),
        "mean_return_rate": _mean_or_none(return_rates),
        "average_win_return_rate": _mean_or_none(winning_returns),
        "average_loss_return_rate": _mean_or_none(losing_returns),
        "win_loss_payoff_ratio": _payoff_ratio(winning_returns, losing_returns),
        "expectancy_net_pnl": _mean_or_none(net_pnls),
        "long_trade_count": sum(
            record.raw.position_side == PositionSide.LONG for record in records
        ),
        "short_trade_count": sum(
            record.raw.position_side == PositionSide.SHORT for record in records
        ),
        "long_closed_net_pnl": long_closed_net_pnl,
        "short_closed_net_pnl": short_closed_net_pnl,
        "max_consecutive_wins": consecutive_wins,
        "max_consecutive_losses": consecutive_losses,
        "median_return_rate": _median_or_none(return_rates),
        "min_return_rate": _min_or_none(return_rates),
        "max_return_rate": _max_or_none(return_rates),
        "mean_holding_bars": _mean_or_none(holding_bars),
        "median_holding_bars": _median_or_none(holding_bars),
        "min_holding_bars": min(holding_bars) if holding_bars else None,
        "max_holding_bars": max(holding_bars) if holding_bars else None,
        "exit_reason_counts_json": json.dumps(
            dict(sorted(exit_reasons.items())), ensure_ascii=False, separators=(",", ":")
        ),
        "fill_assumption_counts_json": json.dumps(
            dict(sorted(fill_assumptions.items())), ensure_ascii=False, separators=(",", ":")
        ),
        "source_traderecord_sha256": source_traderecord_sha256,
        **account_metrics,
    }


def calculate_account_metrics(
    rows: Sequence[Mapping[str, object]], *, turnover_notional: Decimal | None = None
) -> dict[str, Decimal | None]:
    """Calculate account-level metrics from UTC daily equity points."""
    if not rows:
        return {
            "ending_equity": None,
            "total_return": None,
            "annualized_return": None,
            "daily_volatility": None,
            "sharpe_ratio": None,
            "max_drawdown": None,
            "turnover": None,
        }
    equities = [Decimal(str(row["equity"])) for row in rows]
    initial = equities[0]
    ending = equities[-1]
    total_return = None if initial == 0 else quantize_decimal(ending / initial - Decimal("1"))
    daily_returns = [
        Decimal(str(row["daily_return"])) for row in rows[1:] if row["daily_return"] is not None
    ]
    volatility = _decimal_stddev(daily_returns)
    sharpe = None
    if volatility is not None and volatility > 0 and daily_returns:
        sharpe = quantize_decimal(
            (sum(daily_returns, Decimal("0")) / Decimal(len(daily_returns)))
            / volatility
            * Decimal(str(math.sqrt(365)))
        )
    annualized = None
    if total_return is not None and len(equities) > 1 and initial > 0 and ending > 0:
        annualized = quantize_decimal(
            Decimal(str((float(ending / initial)) ** (365 / (len(equities) - 1)) - 1))
        )
    drawdowns = [Decimal(str(row["drawdown"])) for row in rows if row["drawdown"] is not None]
    return {
        "ending_equity": quantize_decimal(ending),
        "total_return": total_return,
        "annualized_return": annualized,
        "daily_volatility": volatility,
        "sharpe_ratio": sharpe,
        "max_drawdown": min(drawdowns) if drawdowns else None,
        "turnover": (
            None
            if turnover_notional is None or not equities or sum(equities) == 0
            else quantize_decimal(turnover_notional / (sum(equities) / Decimal(len(equities))))
        ),
    }


def _decimal_stddev(values: Sequence[Decimal]) -> Decimal | None:
    if len(values) < 2:
        return None
    mean = sum(values, Decimal("0")) / Decimal(len(values))
    variance = sum((value - mean) ** 2 for value in values) / Decimal(len(values) - 1)
    return quantize_decimal(Decimal(str(math.sqrt(float(variance)))))


def _decimal_required(value: Decimal | None) -> Decimal:
    if value is None:
        raise RuntimeError("closed 交易缺少必要的 Decimal 派生字段")
    return value


def _int_required(value: int | None) -> int:
    if value is None:
        raise RuntimeError("closed 交易缺少必要的整数派生字段")
    return value


def _sum_or_zero(values: Sequence[Decimal | int]) -> Decimal:
    return Decimal(quantize_decimal(sum(values, Decimal("0"))))


def _ratio_or_none(numerator: int, denominator: int) -> Decimal | None:
    if denominator == 0:
        return None
    return Decimal(quantize_decimal(Decimal(numerator) / Decimal(denominator)))


def _profit_factor(total_wins: Decimal, total_losses: Decimal) -> Decimal | None:
    if total_losses >= 0:
        return None
    return Decimal(quantize_decimal(total_wins / abs(total_losses)))


def _mean_or_none(values: Sequence[Decimal | int]) -> Decimal | None:
    if not values:
        return None
    return Decimal(quantize_decimal(sum(values, Decimal("0")) / Decimal(len(values))))


def _median_or_none(values: Sequence[Decimal | int]) -> Decimal | None:
    if not values:
        return None
    sorted_values = sorted(values)
    midpoint = len(sorted_values) // 2
    if len(sorted_values) % 2:
        return Decimal(quantize_decimal(sorted_values[midpoint]))
    return Decimal(
        quantize_decimal((sorted_values[midpoint - 1] + sorted_values[midpoint]) / Decimal("2"))
    )


def _min_or_none(values: Sequence[Decimal]) -> Decimal | None:
    return None if not values else Decimal(quantize_decimal(min(values)))


def _max_or_none(values: Sequence[Decimal]) -> Decimal | None:
    return None if not values else Decimal(quantize_decimal(max(values)))


def _payoff_ratio(
    winning_returns: Sequence[Decimal], losing_returns: Sequence[Decimal]
) -> Decimal | None:
    if not winning_returns or not losing_returns:
        return None
    average_win = sum(winning_returns, Decimal("0")) / Decimal(len(winning_returns))
    average_loss = sum(losing_returns, Decimal("0")) / Decimal(len(losing_returns))
    if average_loss >= 0:
        return None
    return Decimal(quantize_decimal(average_win / abs(average_loss)))


def _max_consecutive_results(records: Sequence[TradePerformanceRecord]) -> tuple[int, int]:
    max_wins = max_losses = wins = losses = 0
    for record in records:
        if record.result == TradeResult.WIN:
            wins += 1
            losses = 0
        elif record.result == TradeResult.LOSS:
            losses += 1
            wins = 0
        else:
            wins = losses = 0
        max_wins = max(max_wins, wins)
        max_losses = max(max_losses, losses)
    return max_wins, max_losses
