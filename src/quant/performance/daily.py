"""Daily (UTC) account equity reconstruction for PERF-002."""

from __future__ import annotations

import csv
from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from quant.core._validation import quantize_decimal
from quant.core.trades import PositionSide, TradeStatus
from quant.performance.contracts import LoadedRunMetadata, TradePerformanceRecord


def calculate_daily_equity(
    *,
    run_id: str,
    metadata: LoadedRunMetadata,
    trades: Sequence[TradePerformanceRecord],
    kline_path: Path,
    funding_path: Path | None = None,
) -> list[dict[str, object]]:
    """Reconstruct one account point per UTC calendar day from close prices."""
    prices = _daily_prices(kline_path)
    funding = (
        _daily_funding(funding_path) if funding_path is not None and funding_path.exists() else {}
    )
    rows: list[dict[str, object]] = []
    previous_equity = metadata.initial_cash
    high_water_mark = metadata.initial_cash
    for day, mark_price in sorted(prices.items()):
        day_end = datetime(day.year, day.month, day.day, 23, 59, 59, 999999, tzinfo=UTC)
        realized = Decimal("0")
        fees = Decimal("0")
        unrealized = Decimal("0")
        for performance in trades:
            raw = performance.raw
            if raw.entry_time > day_end:
                continue
            if (
                raw.status is TradeStatus.CLOSED
                and raw.exit_time is not None
                and raw.exit_time <= day_end
            ):
                realized += performance.net_pnl or Decimal("0")
                continue
            fees += raw.entry_fee
            price_delta = mark_price - raw.entry_price
            if raw.position_side is PositionSide.SHORT:
                price_delta = -price_delta
            unrealized += price_delta * raw.quantity
        funding_cash_flow = funding.get(day, Decimal("0"))
        equity = quantize_decimal(
            metadata.initial_cash + realized + unrealized + funding_cash_flow - fees
        )
        daily_return = (
            None
            if previous_equity == 0
            else quantize_decimal(equity / previous_equity - Decimal("1"))
        )
        high_water_mark = max(high_water_mark, equity)
        drawdown = (
            quantize_decimal(equity / high_water_mark - Decimal("1"))
            if high_water_mark > 0
            else None
        )
        rows.append(
            {
                "run_id": run_id,
                "date": day,
                "quote_currency": metadata.quote_currency,
                "initial_cash": metadata.initial_cash,
                "cash": quantize_decimal(
                    metadata.initial_cash + realized + funding_cash_flow - fees
                ),
                "unrealized_pnl": quantize_decimal(unrealized),
                "realized_pnl": quantize_decimal(realized),
                "fees": quantize_decimal(fees),
                "funding_cash_flow": quantize_decimal(funding_cash_flow),
                "equity": equity,
                "daily_return": daily_return,
                "high_water_mark": quantize_decimal(high_water_mark),
                "drawdown": drawdown,
            }
        )
        previous_equity = equity
    return rows


def _daily_prices(path: Path) -> dict[date, Decimal]:
    result: dict[date, Decimal] = {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            timestamp = _parse_timestamp(row.get("bar_close_time") or row.get("event_time"))
            result[timestamp.date()] = Decimal(row["close"])
    if not result:
        raise ValueError("Kline 产物没有可用于日末估值的价格")
    return result


def _daily_funding(path: Path) -> dict[date, Decimal]:
    result: dict[date, Decimal] = {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            timestamp = _parse_timestamp(row.get("funding_time"))
            result[timestamp.date()] = result.get(timestamp.date(), Decimal("0")) + Decimal(
                row.get("cash_flow") or "0"
            )
    return result


def _parse_timestamp(value: str | None) -> datetime:
    if not value:
        raise ValueError("日度权益输入缺少时间")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("日度权益时间必须为 UTC")
    return parsed.astimezone(UTC)
