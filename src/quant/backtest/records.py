"""回测与实盘共用的原始 K 线、订单和成交记录输出。"""

from __future__ import annotations

import csv
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

from quant.backtest.config import BacktestOutputConfig
from quant.core._validation import quantize_decimal
from quant.core.events import Bar
from quant.core.orders import Fill, Order

if TYPE_CHECKING:
    from quant.backtest.runner import BacktestResult


@dataclass(frozen=True, slots=True)
class KlineRecord:
    """一次 on_bar 推送时可见的 K 线与特征快照。"""

    event_sequence: int
    bar: Bar
    features: Mapping[str, Decimal | None]


class BacktestRecordWriter:
    """将一次回测的原始事实写入隔离运行目录。"""

    def write(
        self,
        result: BacktestResult,
        output: BacktestOutputConfig,
        *,
        symbol: str,
        interval: str,
        feature_columns: Sequence[str] = (),
    ) -> dict[str, Path]:
        run_directory = output.run_directory
        if run_directory.exists() and not output.overwrite:
            raise FileExistsError(f"输出目录已存在且 overwrite=false：{run_directory}")
        run_directory.mkdir(parents=True, exist_ok=True)
        kline_path = run_directory / output.kline_filename(symbol, interval)
        trade_path = run_directory / output.trade_record_filename
        order_path = run_directory / output.order_record_filename
        self._write_klines(kline_path, result.kline_records, feature_columns)
        self._write_trades(trade_path, result, output.run_id)
        self._write_orders(order_path, result, output.run_id)
        return {"kline": kline_path, "traderecord": trade_path, "orderrecord": order_path}

    @staticmethod
    def _write_klines(
        path: Path, records: Sequence[KlineRecord], feature_columns: Sequence[str]
    ) -> None:
        fields = [
            "event_sequence",
            "symbol",
            "interval",
            "bar_open_time",
            "bar_close_time",
            "event_time",
            "open",
            "high",
            "low",
            "close",
            "volume",
        ] + [f"feature__{name}" for name in feature_columns]
        rows = []
        for record in records:
            bar = record.bar
            row: dict[str, object] = {
                "event_sequence": record.event_sequence,
                "symbol": bar.symbol,
                "interval": bar.interval,
                "bar_open_time": _timestamp(bar.open_time),
                "bar_close_time": _timestamp(bar.close_time),
                "event_time": _timestamp(bar.close_time),
                "open": _number(bar.open),
                "high": _number(bar.high),
                "low": _number(bar.low),
                "close": _number(bar.close),
                "volume": _number(bar.volume),
            }
            for name in feature_columns:
                row[f"feature__{name}"] = _number(record.features.get(name))
            rows.append(row)
        _write_csv(path, fields, rows)

    @staticmethod
    def _write_trades(path: Path, result: BacktestResult, run_id: str) -> None:
        fields = [
            "run_id",
            "trade_id",
            "intent_id",
            "client_order_id",
            "broker_order_id",
            "signal_bar_open_time",
            "signal_bar_close_time",
            "order_submitted_time",
            "execution_time",
            "symbol",
            "side",
            "interval",
            "requested_quantity",
            "filled_quantity",
            "reference_price",
            "execution_price",
            "notional",
            "fee",
            "reason",
        ]
        orders = {order.client_order_id: order for order in result.orders}
        rows = []
        for fill in result.fills:
            order = orders[fill.client_order_id]
            rows.append(_trade_row(fill, order, run_id))
        _write_csv(path, fields, rows)

    @staticmethod
    def _write_orders(path: Path, result: BacktestResult, run_id: str) -> None:
        fields = [
            "run_id",
            "intent_id",
            "client_order_id",
            "broker_order_id",
            "symbol",
            "side",
            "interval",
            "requested_quantity",
            "status",
            "updated_time",
            "filled_quantity",
            "reason",
            "source_bar_open_time",
            "source_bar_close_time",
        ]
        orders = {order.client_order_id: order for order in result.orders}
        rows = []
        for update in result.order_updates:
            order = orders[update.client_order_id]
            rows.append(
                {
                    "run_id": run_id,
                    "intent_id": order.intent_id,
                    "client_order_id": order.client_order_id,
                    "broker_order_id": update.broker_order_id or order.broker_order_id or "",
                    "symbol": order.symbol,
                    "side": order.side.value,
                    "interval": order.source_interval or "",
                    "requested_quantity": _number(order.quantity),
                    "status": update.status.value,
                    "updated_time": _timestamp(update.updated_at),
                    "filled_quantity": _number(update.filled_quantity),
                    "reason": update.reason or order.reason or "",
                    "source_bar_open_time": _timestamp(order.source_bar_open_time),
                    "source_bar_close_time": _timestamp(order.source_bar_close_time),
                }
            )
        _write_csv(path, fields, rows)


def _trade_row(fill: Fill, order: Order, run_id: str) -> dict[str, object]:
    notional = quantize_decimal(fill.quantity * fill.price)
    return {
        "run_id": run_id,
        "trade_id": fill.fill_id,
        "intent_id": order.intent_id,
        "client_order_id": fill.client_order_id,
        "broker_order_id": fill.broker_order_id or "",
        "signal_bar_open_time": _timestamp(order.source_bar_open_time),
        "signal_bar_close_time": _timestamp(order.source_bar_close_time),
        "order_submitted_time": _timestamp(order.submitted_at),
        "execution_time": _timestamp(fill.filled_at),
        "symbol": fill.symbol,
        "side": fill.side.value,
        "interval": order.source_interval or "",
        "requested_quantity": _number(order.quantity),
        "filled_quantity": _number(fill.quantity),
        "reference_price": _number(fill.reference_price),
        "execution_price": _number(fill.price),
        "notional": _number(notional),
        "fee": _number(fill.fee),
        "reason": order.reason or "",
    }


def _write_csv(path: Path, fields: Sequence[str], rows: Sequence[Mapping[str, object]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fields), extrasaction="raise")
        writer.writeheader()
        writer.writerows(rows)


def _timestamp(value: datetime | None) -> str:
    if value is None:
        return ""
    return value.isoformat().replace("+00:00", "Z")


def _number(value: Decimal | None) -> str:
    return "" if value is None else f"{quantize_decimal(value):f}"
