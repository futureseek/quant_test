"""读取并严格校验回测交易记录与运行快照。"""

from __future__ import annotations

import csv
import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from quant.core._validation import (
    decimal_value,
    require_non_blank,
    require_non_negative,
    require_positive,
)
from quant.core.trades import PositionSide, TradeStatus
from quant.performance.contracts import (
    LoadedRunMetadata,
    RawTradeRecord,
)

_REQUIRED_TRADE_COLUMNS = frozenset(
    {
        "trade_id",
        "symbol",
        "interval",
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
    }
)
_VERSIONED_TRADE_COLUMNS = frozenset(
    {
        "schema_version",
        "position_side",
        "entry_order_side",
        "exit_order_side",
        "entry_intent_id",
        "entry_client_order_id",
        "entry_broker_order_id",
        "entry_fill_id",
        "exit_intent_id",
        "exit_client_order_id",
        "exit_broker_order_id",
        "exit_fill_id",
    }
)


def file_sha256(path: Path) -> str:
    """计算输入文件的 SHA-256，供派生产物追溯。"""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load_run_artifact_paths(manifest_path: Path, *, expected_run_id: str) -> dict[str, Path]:
    """Resolve and verify the immutable artifacts declared by a backtest manifest."""
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"无法读取运行 Manifest：{manifest_path}") from error
    if payload.get("run_id") != expected_run_id:
        raise ValueError("运行 Manifest 的 run_id 不一致")
    if payload.get("status", "SUCCESS") != "SUCCESS":
        raise ValueError("绩效模块只接受 SUCCESS 回测运行")
    declarations = payload.get("artifacts")
    if declarations is None:
        return {}
    if not isinstance(declarations, dict):
        raise ValueError("运行 Manifest artifacts 必须是对象")
    result: dict[str, Path] = {}
    run_directory = manifest_path.parent
    for name, declaration in declarations.items():
        if not isinstance(name, str) or not isinstance(declaration, dict):
            raise ValueError("运行 Manifest artifacts 声明无效")
        filename = declaration.get("filename")
        if not isinstance(filename, str) or Path(filename).name != filename:
            raise ValueError(f"运行产物文件名无效：{name}")
        path = run_directory / filename
        if not path.is_file():
            raise ValueError(f"运行产物缺失：{filename}")
        declared_hash = declaration.get("sha256")
        if not isinstance(declared_hash, str) or declared_hash != file_sha256(path):
            raise ValueError(f"运行产物哈希不一致：{filename}")
        declared_size = declaration.get("byte_size")
        if declared_size is not None and declared_size != path.stat().st_size:
            raise ValueError(f"运行产物大小不一致：{filename}")
        declared_rows = declaration.get("row_count")
        if declared_rows is not None and filename.endswith(".csv"):
            with path.open(encoding="utf-8-sig", newline="") as handle:
                actual_rows = sum(1 for _ in csv.DictReader(handle))
            if declared_rows != actual_rows:
                raise ValueError(f"运行产物行数不一致：{filename}")
        result[name] = path
    return result


def load_run_metadata(path: Path, *, expected_run_id: str) -> LoadedRunMetadata:
    """读取回测输出时固化的运行快照，拒绝依赖可变配置文件。"""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"无法读取回测运行快照：{path}") from error
    if payload.get("schema_version") != 1 or payload.get("artifact_type") != "backtest_run":
        raise ValueError("run_manifest.json 不是受支持的回测运行快照")
    if payload.get("status", "SUCCESS") != "SUCCESS":
        raise ValueError("绩效模块只接受 SUCCESS 回测运行")
    try:
        run_id = _required_text(payload, "run_id")
        if run_id != expected_run_id:
            raise ValueError("运行快照的 run_id 与绩效任务不一致")
        data = _required_object(payload, "data")
        instrument = _required_object(payload, "instrument")
        strategy = _required_object(payload, "strategy")
        execution = _required_object(payload, "execution")
        parameters = strategy.get("parameters")
        if not isinstance(parameters, dict):
            raise ValueError("运行快照 strategy.parameters 必须是对象")
        return LoadedRunMetadata(
            run_id=run_id,
            symbol=_required_text(data, "symbol").upper(),
            interval=_required_text(data, "interval"),
            quote_currency=_required_text(instrument, "quote_currency").upper(),
            strategy_name=_required_text(strategy, "name"),
            strategy_parameters_json=json.dumps(
                parameters,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
            data_start=_parse_timestamp(_required_text(data, "start"), "data.start"),
            data_end=_parse_timestamp(_required_text(data, "end"), "data.end"),
            initial_cash=_required_decimal(execution, "initial_cash", positive=False),
            manifest_sha256=file_sha256(path),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("回测运行快照字段缺失或无效") from error


def load_trade_records(path: Path, metadata: LoadedRunMetadata) -> tuple[RawTradeRecord, ...]:
    """读取一行一笔交易的 CSV，并验证其与运行快照的归属一致。"""
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames is None:
                raise ValueError("traderecord.csv 缺少表头")
            missing = _REQUIRED_TRADE_COLUMNS.difference(reader.fieldnames)
            if missing:
                names = ", ".join(sorted(missing))
                raise ValueError(f"traderecord.csv 缺少必要字段：{names}")
            versioned = "schema_version" in reader.fieldnames
            if versioned:
                if "direction" in reader.fieldnames:
                    raise ValueError("版本化 traderecord.csv 不得包含 legacy direction")
                missing_versioned = _VERSIONED_TRADE_COLUMNS.difference(reader.fieldnames)
                if missing_versioned:
                    names = ", ".join(sorted(missing_versioned))
                    raise ValueError(f"版本化 traderecord.csv 缺少必要字段：{names}")
            elif "direction" not in reader.fieldnames:
                raise ValueError("legacy traderecord.csv 必须提供 direction")
            records = tuple(
                _parse_trade_row(row, row_number, metadata, versioned=versioned)
                for row_number, row in enumerate(reader, 2)
            )
    except OSError as error:
        raise ValueError(f"无法读取交易记录：{path}") from error
    trade_ids = [record.trade_id for record in records]
    if len(trade_ids) != len(set(trade_ids)):
        raise ValueError("traderecord.csv 的 trade_id 必须唯一")
    return records


def _parse_trade_row(
    row: Mapping[str, str | None],
    row_number: int,
    metadata: LoadedRunMetadata,
    *,
    versioned: bool,
) -> RawTradeRecord:
    prefix = f"traderecord.csv 第 {row_number} 行"
    try:
        symbol = _row_text(row, "symbol").upper()
        interval = _row_text(row, "interval")
        if symbol != metadata.symbol or interval != metadata.interval:
            raise ValueError("标的或周期与 run_manifest.json 不一致")
        if versioned and _row_text(row, "schema_version") != "1":
            raise ValueError("不支持的交易记录 schema_version")
        position_side, entry_order_side, exit_order_side = _resolve_sides(row, legacy=not versioned)
        status = TradeStatus(_row_text(row, "status"))
        record = RawTradeRecord(
            trade_id=_row_text(row, "trade_id"),
            symbol=symbol,
            interval=interval,
            position_side=position_side,
            entry_order_side=entry_order_side,
            exit_order_side=exit_order_side,
            status=status,
            entry_signal_bartime=_parse_timestamp(
                _row_text(row, "entry_signal_bartime"), "entry_signal_bartime"
            ),
            entry_time=_parse_timestamp(_row_text(row, "entry_time"), "entry_time"),
            entry_price=_row_decimal(row, "entry_price", positive=True),
            quantity=_row_decimal(row, "quantity", positive=True),
            entry_fee=_row_decimal(row, "entry_fee", positive=False),
            entry_reason=_row_text(row, "entry_reason"),
            stop_loss_price=_row_optional_decimal(row, "stop_loss_price", positive=True),
            take_profit_price=_row_optional_decimal(row, "take_profit_price", positive=True),
            exit_trigger_bartime=_row_optional_timestamp(row, "exit_trigger_bartime"),
            exit_time=_row_optional_timestamp(row, "exit_time"),
            exit_price=_row_optional_decimal(row, "exit_price", positive=True),
            exit_fee=_row_optional_decimal(row, "exit_fee", positive=False),
            exit_reason=_row_optional_text(row, "exit_reason"),
            fill_assumption=_row_optional_text(row, "fill_assumption"),
            reported_return_rate=_row_optional_decimal(row, "return_rate", positive=None),
            holding_bars=_row_optional_int(row, "holding_bars"),
        )
        _validate_trade_state(record)
        if versioned:
            _validate_versioned_identity(row, status)
        return record
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(f"{prefix} 无效：{error}") from error


def _validate_trade_state(record: RawTradeRecord) -> None:
    if record.status == TradeStatus.OPEN:
        exit_values = (
            record.exit_trigger_bartime,
            record.exit_time,
            record.exit_price,
            record.exit_fee,
            record.exit_reason,
            record.fill_assumption,
            record.reported_return_rate,
            record.holding_bars,
        )
        if any(value is not None for value in exit_values):
            raise ValueError("open 交易不得填写退出或收益字段")
        return
    required_exit_values = (
        record.exit_trigger_bartime,
        record.exit_time,
        record.exit_price,
        record.exit_fee,
        record.exit_reason,
        record.fill_assumption,
        record.reported_return_rate,
        record.holding_bars,
    )
    if any(value is None for value in required_exit_values):
        raise ValueError("closed 交易必须填写完整退出与收益字段")
    assert record.exit_time is not None
    assert record.holding_bars is not None
    if record.exit_time < record.entry_time:
        raise ValueError("exit_time 不得早于 entry_time")
    if record.holding_bars < 0:
        raise ValueError("holding_bars 不得小于 0")


def _resolve_sides(row: Mapping[str, str | None], *, legacy: bool) -> tuple[PositionSide, str, str]:
    explicit_position_side = _row_optional_text(row, "position_side")
    legacy_direction = _row_optional_text(row, "direction")
    if legacy:
        if explicit_position_side is not None:
            raise ValueError("legacy 记录不得混入 position_side")
        if legacy_direction is None:
            raise ValueError("legacy 记录必须提供 direction")
        direction = legacy_direction.lower()
        if direction == "buy":
            position_side = PositionSide.LONG
        elif direction == "sell":
            position_side = PositionSide.SHORT
        else:
            raise ValueError("direction 只能为 buy 或 sell")
    else:
        if legacy_direction is not None:
            raise ValueError("版本化记录不得使用 legacy direction")
        if explicit_position_side is None:
            raise ValueError("版本化记录必须提供 position_side")
        position_side = PositionSide(explicit_position_side.lower())
    expected_entry = "buy" if position_side == PositionSide.LONG else "sell"
    expected_exit = "sell" if position_side == PositionSide.LONG else "buy"
    entry_order_side = (_row_optional_text(row, "entry_order_side") or expected_entry).lower()
    exit_order_side = (_row_optional_text(row, "exit_order_side") or expected_exit).lower()
    if entry_order_side != expected_entry or exit_order_side != expected_exit:
        raise ValueError("持仓方向与开平仓订单方向不一致")
    return position_side, entry_order_side, exit_order_side


def _validate_versioned_identity(row: Mapping[str, str | None], status: TradeStatus) -> None:
    for field_name in ("entry_intent_id", "entry_client_order_id", "entry_fill_id"):
        _row_text(row, field_name)
    exit_fields = ("exit_intent_id", "exit_client_order_id", "exit_fill_id")
    exit_values = tuple(_row_optional_text(row, field_name) for field_name in exit_fields)
    if status is TradeStatus.OPEN and any(value is not None for value in exit_values):
        raise ValueError("open 交易不得包含退出身份")
    if status is TradeStatus.CLOSED and any(value is None for value in exit_values):
        raise ValueError("closed 交易必须包含完整退出身份")


def _row_text(row: Mapping[str, str | None], field_name: str) -> str:
    value = _row_optional_text(row, field_name)
    if value is None:
        raise ValueError(f"{field_name} 不得为空")
    return value


def _row_optional_text(row: Mapping[str, str | None], field_name: str) -> str | None:
    value = row.get(field_name)
    if value is None:
        return None
    normalized = value.strip()
    return normalized or None


def _row_decimal(row: Mapping[str, str | None], field_name: str, *, positive: bool) -> Decimal:
    value = Decimal(decimal_value(_row_text(row, field_name), field_name))
    if positive:
        require_positive(value, field_name)
    else:
        require_non_negative(value, field_name)
    return value


def _row_optional_decimal(
    row: Mapping[str, str | None], field_name: str, *, positive: bool | None
) -> Decimal | None:
    value = _row_optional_text(row, field_name)
    if value is None:
        return None
    converted = decimal_value(value, field_name)
    if positive is True:
        require_positive(converted, field_name)
    elif positive is False:
        require_non_negative(converted, field_name)
    return Decimal(converted)


def _row_optional_timestamp(row: Mapping[str, str | None], field_name: str) -> datetime | None:
    value = _row_optional_text(row, field_name)
    return None if value is None else _parse_timestamp(value, field_name)


def _row_optional_int(row: Mapping[str, str | None], field_name: str) -> int | None:
    value = _row_optional_text(row, field_name)
    if value is None:
        return None
    try:
        converted = int(value)
    except ValueError as error:
        raise ValueError(f"{field_name} 必须是整数") from error
    if str(converted) != value or converted < 0:
        raise ValueError(f"{field_name} 必须是非负整数")
    return converted


def _parse_timestamp(value: str, field_name: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"{field_name} 必须是 ISO-8601 UTC 时间") from error
    if parsed.tzinfo is None or parsed.utcoffset() != UTC.utcoffset(parsed):
        raise ValueError(f"{field_name} 必须是 UTC 时间")
    return parsed.astimezone(UTC)


def _required_object(payload: Mapping[str, Any], field_name: str) -> Mapping[str, Any]:
    value = payload[field_name]
    if not isinstance(value, dict):
        raise ValueError(f"{field_name} 必须是对象")
    return value


def _required_text(payload: Mapping[str, Any], field_name: str) -> str:
    value = payload[field_name]
    if not isinstance(value, str):
        raise ValueError(f"{field_name} 必须是字符串")
    require_non_blank(value, field_name)
    return value


def _required_decimal(payload: Mapping[str, Any], field_name: str, *, positive: bool) -> Decimal:
    value = Decimal(decimal_value(payload[field_name], field_name))
    if positive:
        require_positive(value, field_name)
    else:
        require_non_negative(value, field_name)
    return value
