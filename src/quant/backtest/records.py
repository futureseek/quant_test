"""回测与实盘共用的原始 K 线、订单和成交记录输出。"""

from __future__ import annotations

import csv
import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

from quant.backtest.config import BacktestOutputConfig
from quant.backtest.trades import TradeRecord
from quant.core._validation import quantize_decimal
from quant.core.events import Bar
from quant.core.ledger import FundingRecord
from quant.core.orders import OrderStatus, OrderUpdate

if TYPE_CHECKING:
    from quant.backtest.runner import BacktestResult


@dataclass(frozen=True, slots=True)
class KlineRecord:
    """一次 on_bar 推送时可见的 K 线与特征快照。"""

    event_sequence: int
    bar: Bar
    features: Mapping[str, Decimal | None]
    is_warmup: bool = False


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
        funding_path = run_directory / output.funding_record_filename
        account_summary_path = run_directory / output.account_summary_filename
        intent_path = run_directory / output.intent_record_filename
        risk_path = run_directory / output.risk_record_filename
        fill_path = run_directory / output.fill_record_filename
        self._write_klines(kline_path, result.kline_records, feature_columns)
        self._write_trades(trade_path, result.trade_records)
        self._write_orders(order_path, result, output.run_id)
        self._write_funding(funding_path, result.funding_records)
        self._write_account_summary(account_summary_path, result)
        self._write_intents(intent_path, result)
        self._write_risk_decisions(risk_path, result)
        self._write_fills(fill_path, result)
        return {
            "kline": kline_path,
            "traderecord": trade_path,
            "orderrecord": order_path,
            "fundingrecord": funding_path,
            "account_summary": account_summary_path,
            "intentrecord": intent_path,
            "riskrecord": risk_path,
            "fillrecord": fill_path,
        }

    @staticmethod
    def _write_intents(path: Path, result: BacktestResult) -> None:
        fields = [
            "schema_version",
            "intent_id",
            "strategy_name",
            "strategy_version",
            "decided_at",
            "source_event_time",
            "symbol",
            "position_side",
            "position_effect",
            "side",
            "requested_quantity",
            "approved_quantity",
            "reason",
            "client_order_id",
            "trade_id",
            "final_status",
            "final_reason",
        ]
        final_reasons = {
            update.client_order_id: update.reason or "" for update in result.order_updates
        }
        rows = [
            {
                "schema_version": order.schema_version,
                "intent_id": order.intent_id,
                "strategy_name": order.strategy_name or "platform",
                "strategy_version": order.strategy_version or "1",
                "decided_at": _timestamp(order.decided_at or order.created_at),
                "source_event_time": _timestamp(order.source_event_time or order.created_at),
                "symbol": order.symbol,
                "position_side": order.position_side.value,
                "position_effect": order.position_effect.value,
                "side": order.side.value,
                "requested_quantity": _number(order.requested_quantity or order.quantity),
                "approved_quantity": _number(order.quantity),
                "reason": order.reason or "",
                "client_order_id": order.client_order_id,
                "trade_id": order.trade_id or "",
                "final_status": order.status.value,
                "final_reason": final_reasons.get(order.client_order_id, ""),
            }
            for order in result.orders
        ]
        _write_csv(path, fields, rows)

    @staticmethod
    def _write_risk_decisions(path: Path, result: BacktestResult) -> None:
        fields = [
            "schema_version",
            "decision_sequence",
            "intent_id",
            "client_order_id",
            "decision_status",
            "reason",
            "requested_quantity",
            "approved_quantity",
            "evaluated_at",
        ]
        updates: dict[str, list[OrderUpdate]] = {
            order.client_order_id: [] for order in result.orders
        }
        for update in result.order_updates:
            updates[update.client_order_id].append(update)
        rows = []
        for sequence, order in enumerate(result.orders, start=1):
            rejected = next(
                (
                    update
                    for update in updates[order.client_order_id]
                    if update.status is OrderStatus.REJECTED
                ),
                None,
            )
            evaluated_at = (
                rejected.updated_at
                if rejected is not None
                else updates[order.client_order_id][0].updated_at
            )
            rows.append(
                {
                    "schema_version": order.schema_version,
                    "decision_sequence": sequence,
                    "intent_id": order.intent_id,
                    "client_order_id": order.client_order_id,
                    "decision_status": "rejected" if rejected is not None else "approved",
                    "reason": rejected.reason or "" if rejected is not None else "",
                    "requested_quantity": _number(order.requested_quantity or order.quantity),
                    "approved_quantity": _number(None if rejected is not None else order.quantity),
                    "evaluated_at": _timestamp(evaluated_at),
                }
            )
        _write_csv(path, fields, rows)

    @staticmethod
    def _write_fills(path: Path, result: BacktestResult) -> None:
        fields = [
            "schema_version",
            "fill_id",
            "intent_id",
            "client_order_id",
            "broker_order_id",
            "trade_id",
            "symbol",
            "side",
            "position_side",
            "position_effect",
            "quantity",
            "reference_price",
            "price",
            "fee",
            "filled_at",
        ]
        rows = [
            {
                "schema_version": fill.schema_version,
                "fill_id": fill.fill_id,
                "intent_id": fill.intent_id,
                "client_order_id": fill.client_order_id,
                "broker_order_id": fill.broker_order_id,
                "trade_id": fill.trade_id or "",
                "symbol": fill.symbol,
                "side": fill.side.value,
                "position_side": fill.position_side.value,
                "position_effect": fill.position_effect.value,
                "quantity": _number(fill.quantity),
                "reference_price": _number(fill.reference_price),
                "price": _number(fill.price),
                "fee": _number(fill.fee),
                "filled_at": _timestamp(fill.filled_at),
            }
            for fill in result.fills
        ]
        _write_csv(path, fields, rows)

    @staticmethod
    def write_run_manifest(
        output: BacktestOutputConfig,
        manifest: Mapping[str, object],
        *,
        filename: str = "run_manifest.json",
    ) -> Path:
        """固化本轮回测的不可变输入快照，供后续绩效模块追溯。"""
        if Path(filename).name != filename or not filename.endswith(".json"):
            raise ValueError("运行快照文件名必须是当前目录下的 .json 文件")
        path = output.run_directory / filename
        path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return path

    @staticmethod
    def write_input_snapshot(
        output: BacktestOutputConfig,
        source: Path,
        filename: str,
    ) -> Path:
        """Freeze one configuration input inside the immutable run directory."""
        if Path(filename).name != filename:
            raise ValueError("input snapshot filename must be local to the run directory")
        path = output.run_directory / filename
        if path.exists():
            raise FileExistsError(f"input snapshot already exists: {path}")
        path.write_bytes(source.read_bytes())
        return path

    @staticmethod
    def _write_klines(
        path: Path, records: Sequence[KlineRecord], feature_columns: Sequence[str]
    ) -> None:
        fields = [
            "event_sequence",
            "is_warmup",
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
                "is_warmup": record.is_warmup,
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
    def _write_trades(path: Path, records: Sequence[TradeRecord]) -> None:
        fields = [
            "schema_version",
            "trade_id",
            "symbol",
            "interval",
            "position_side",
            "entry_order_side",
            "exit_order_side",
            "status",
            "entry_signal_bartime",
            "entry_time",
            "entry_price",
            "quantity",
            "entry_fee",
            "entry_reason",
            "stop_loss_price",
            "take_profit_price",
            "exit_trigger_bartime",
            "exit_time",
            "exit_price",
            "exit_fee",
            "exit_reason",
            "fill_assumption",
            "return_rate",
            "holding_bars",
            "delayed_reason",
            "delayed_from",
            "delayed_until",
            "delayed_seconds",
            "delayed_bars",
            "entry_intent_id",
            "entry_client_order_id",
            "entry_broker_order_id",
            "entry_fill_id",
            "exit_intent_id",
            "exit_client_order_id",
            "exit_broker_order_id",
            "exit_fill_id",
        ]
        rows = [_trade_row(record) for record in records]
        _write_csv(path, fields, rows)

    @staticmethod
    def _write_orders(path: Path, result: BacktestResult, run_id: str) -> None:
        fields = [
            "schema_version",
            "run_id",
            "intent_id",
            "client_order_id",
            "broker_order_id",
            "symbol",
            "side",
            "position_side",
            "position_effect",
            "execution_algorithm",
            "interval",
            "requested_quantity",
            "status",
            "updated_time",
            "filled_quantity",
            "reason",
            "trade_id",
            "fill_id",
            "source_bar_open_time",
            "source_bar_close_time",
            "delayed_reason",
            "delayed_seconds",
            "delayed_bars",
        ]
        orders = {order.client_order_id: order for order in result.orders}
        fills = {fill.client_order_id: fill for fill in result.fills}
        rows = []
        for update in result.order_updates:
            order = orders[update.client_order_id]
            fill = fills.get(update.client_order_id)
            rows.append(
                {
                    "schema_version": order.schema_version,
                    "run_id": run_id,
                    "intent_id": order.intent_id,
                    "client_order_id": order.client_order_id,
                    "broker_order_id": update.broker_order_id or "",
                    "symbol": order.symbol,
                    "side": order.side.value,
                    "position_side": order.position_side.value,
                    "position_effect": order.position_effect.value,
                    "execution_algorithm": order.execution_algorithm,
                    "interval": order.source_interval or "",
                    "requested_quantity": _number(order.quantity),
                    "status": update.status.value,
                    "updated_time": _timestamp(update.updated_at),
                    "filled_quantity": _number(update.filled_quantity),
                    "reason": update.reason or order.reason or "",
                    "trade_id": order.trade_id or "",
                    "fill_id": (
                        fill.fill_id
                        if fill is not None and update.status is OrderStatus.FILLED
                        else ""
                    ),
                    "source_bar_open_time": _timestamp(order.source_bar_open_time),
                    "source_bar_close_time": _timestamp(order.source_bar_close_time),
                    "delayed_reason": order.delayed_reason or "",
                    "delayed_seconds": (
                        "" if order.delayed_seconds is None else order.delayed_seconds
                    ),
                    "delayed_bars": "" if order.delayed_bars is None else order.delayed_bars,
                }
            )
        _write_csv(path, fields, rows)

    @staticmethod
    def _write_funding(path: Path, records: Sequence[FundingRecord]) -> None:
        fields = [
            "schema_version",
            "funding_id",
            "symbol",
            "funding_time",
            "funding_rate",
            "mark_price",
            "position_side",
            "position_quantity",
            "notional",
            "cash_flow",
        ]
        rows = [
            {
                "schema_version": record.schema_version,
                "funding_id": record.funding_id,
                "symbol": record.symbol,
                "funding_time": _timestamp(record.funding_time),
                "funding_rate": _number(record.funding_rate),
                "mark_price": _number(record.mark_price),
                "position_side": (
                    "" if record.position_side is None else record.position_side.value
                ),
                "position_quantity": _number(record.position_quantity),
                "notional": _number(record.notional),
                "cash_flow": _number(record.cash_flow),
            }
            for record in records
        ]
        _write_csv(path, fields, rows)

    @staticmethod
    def _write_account_summary(path: Path, result: BacktestResult) -> None:
        snapshot = result.final_portfolio
        payload = {
            "schema_version": snapshot.schema_version,
            "initial_cash": _number(result.config.initial_cash),
            "timestamp": _timestamp(snapshot.timestamp),
            "quote_currency": snapshot.quote_currency,
            "cash": _number(snapshot.cash),
            "equity": _number(snapshot.equity),
            "realized_pnl": _number(snapshot.realized_pnl),
            "unrealized_pnl": _number(snapshot.unrealized_pnl),
            "cumulative_fee": _number(snapshot.cumulative_fee),
            "funding_income": _number(snapshot.funding_income),
            "funding_expense": _number(snapshot.funding_expense),
            "net_funding": _number(snapshot.net_funding),
            "margin_used": _number(snapshot.margin_used),
            "available_margin": _number(snapshot.available_margin),
            "notional_exposure": _number(snapshot.notional_exposure),
            "positions": {
                symbol: {
                    "position_side": position.position_side.value,
                    "quantity": _number(position.quantity),
                    "average_entry_price": _number(position.average_entry_price),
                    "realized_pnl": _number(position.realized_pnl),
                    "unrealized_pnl": _number(position.unrealized_pnl),
                }
                for symbol, position in snapshot.positions.items()
            },
        }
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )


def _trade_row(record: TradeRecord) -> dict[str, object]:
    return {
        "schema_version": record.schema_version,
        "trade_id": record.trade_id,
        "symbol": record.symbol,
        "interval": record.interval,
        "position_side": record.position_side.value,
        "entry_order_side": "buy" if record.position_side.value == "long" else "sell",
        "exit_order_side": "sell" if record.position_side.value == "long" else "buy",
        "status": record.status.value,
        "entry_signal_bartime": _timestamp(record.entry_signal_bar_close_time),
        "entry_time": _timestamp(record.entry_time),
        "entry_price": _number(record.entry_price),
        "quantity": _number(record.quantity),
        "entry_fee": _number(record.entry_fee),
        "entry_reason": record.entry_reason,
        "stop_loss_price": _number(record.stop_loss_price),
        "take_profit_price": _number(record.take_profit_price),
        "exit_trigger_bartime": _timestamp(record.exit_trigger_bar_open_time),
        "exit_time": _timestamp(record.exit_time),
        "exit_price": _number(record.exit_price),
        "exit_fee": _number(record.exit_fee),
        "exit_reason": record.exit_reason or "",
        "fill_assumption": record.fill_assumption or "",
        "return_rate": _number(record.return_rate),
        "holding_bars": "" if record.holding_bars is None else record.holding_bars,
        "delayed_reason": record.delayed_reason or "",
        "delayed_from": _timestamp(record.delayed_from),
        "delayed_until": _timestamp(record.delayed_until),
        "delayed_seconds": "" if record.delayed_seconds is None else record.delayed_seconds,
        "delayed_bars": "" if record.delayed_bars is None else record.delayed_bars,
        "entry_intent_id": record.entry_intent_id,
        "entry_client_order_id": record.entry_client_order_id,
        "entry_broker_order_id": record.entry_broker_order_id or "",
        "entry_fill_id": record.entry_fill_id,
        "exit_intent_id": record.exit_intent_id or "",
        "exit_client_order_id": record.exit_client_order_id or "",
        "exit_broker_order_id": record.exit_broker_order_id or "",
        "exit_fill_id": record.exit_fill_id or "",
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


def validate_run_directory(run_directory: Path) -> dict[str, object]:
    """Validate a successful immutable run and every declared artifact."""
    manifest_path = run_directory / "run_manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("run_manifest.json is missing or invalid") from error
    if not isinstance(manifest, dict) or manifest.get("status") != "SUCCESS":
        raise ValueError("only SUCCESS backtest runs are publishable")
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict) or not artifacts:
        raise ValueError("run manifest has no artifact declarations")
    for name, value in artifacts.items():
        if not isinstance(name, str) or not isinstance(value, dict):
            raise ValueError("invalid artifact declaration")
        filename = value.get("filename")
        if not isinstance(filename, str) or Path(filename).name != filename:
            raise ValueError(f"invalid artifact filename: {name}")
        path = run_directory / filename
        if not path.is_file():
            raise ValueError(f"missing run artifact: {filename}")
        if value.get("sha256") != _file_sha256(path):
            raise ValueError(f"run artifact hash mismatch: {filename}")
        if value.get("byte_size") != path.stat().st_size:
            raise ValueError(f"run artifact size mismatch: {filename}")
        if filename.endswith(".csv"):
            with path.open(encoding="utf-8-sig", newline="") as handle:
                row_count = sum(1 for _ in csv.DictReader(handle))
        else:
            row_count = 1
        if value.get("row_count") != row_count:
            raise ValueError(f"run artifact row count mismatch: {filename}")
    return manifest


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()
