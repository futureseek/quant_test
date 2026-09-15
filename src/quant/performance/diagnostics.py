"""Signal, execution-cost and attribution summaries for PERF-003."""

from __future__ import annotations

import csv
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any

from quant.core._validation import quantize_decimal
from quant.performance.contracts import TradePerformanceRecord


def read_rows(path: Path | None) -> list[dict[str, str]]:
    if path is None or not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def calculate_diagnostics(
    *,
    trades: tuple[TradePerformanceRecord, ...],
    intent_rows: list[dict[str, str]],
    risk_rows: list[dict[str, str]],
    order_rows: list[dict[str, str]],
    fill_rows: list[dict[str, str]],
    funding_rows: list[dict[str, str]],
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """Return one signal-funnel row and grouped attribution rows."""
    risk_reasons: Counter[str] = Counter(
        row.get("final_reason", "") for row in intent_rows if row.get("final_status") == "rejected"
    )
    delayed_orders = sum(1 for row in order_rows if row.get("delayed_reason"))
    slippage_cost = Decimal("0")
    for row in fill_rows:
        reference = row.get("reference_price")
        price = row.get("price")
        quantity = row.get("quantity")
        if reference and price and quantity:
            direction = Decimal("1") if row.get("side") == "buy" else Decimal("-1")
            slippage_cost += (Decimal(price) - Decimal(reference)) * Decimal(quantity) * direction
    signal_row = {
        "signal_count": len(intent_rows),
        "risk_decision_count": len(risk_rows),
        "filled_order_count": sum(1 for row in order_rows if row.get("status") == "filled"),
        "fill_count": len(fill_rows),
        "trade_count": len(trades),
        "rejected_signal_count": sum(
            1 for row in intent_rows if row.get("final_status") == "rejected"
        ),
        "delayed_order_count": delayed_orders,
        "funding_event_count": len(funding_rows),
        "slippage_cost": quantize_decimal(slippage_cost),
        "funding_cash_flow": quantize_decimal(
            sum((Decimal(row.get("cash_flow") or "0") for row in funding_rows), Decimal("0"))
        ),
        "rejection_reasons_json": str(dict(sorted(risk_reasons.items()))),
    }
    groups: dict[tuple[str, str, str], dict[str, Any]] = defaultdict(
        lambda: {
            "trade_count": 0,
            "closed_trade_count": 0,
            "net_pnl": Decimal("0"),
            "fees": Decimal("0"),
        }
    )
    for record in trades:
        key = (record.raw.position_side.value, record.raw.symbol, record.raw.exit_reason or "open")
        group = groups[key]
        group["trade_count"] += 1
        if record.net_pnl is not None:
            group["closed_trade_count"] += 1
            group["net_pnl"] += record.net_pnl
            group["fees"] += record.total_fee or Decimal("0")
    attribution = [
        {
            "position_side": side,
            "symbol": symbol,
            "exit_reason": reason,
            "trade_count": values["trade_count"],
            "closed_trade_count": values["closed_trade_count"],
            "net_pnl": quantize_decimal(values["net_pnl"]),
            "fees": quantize_decimal(values["fees"]),
        }
        for (side, symbol, reason), values in sorted(groups.items())
    ]
    return [signal_row], attribution
