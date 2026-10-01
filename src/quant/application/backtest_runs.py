"""Typed construction and preview of formal dataset-bound backtest jobs."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import polars as pl

from quant.backtest.risk import RiskConfig
from quant.data.contracts import StandardDataType
from quant.data.dataset_manifest import DatasetManifest, load_verified_dataset
from quant.strategies import (
    create_strategy,
    required_history_bars,
    resolve_strategy_parameters,
    strategy_definition,
)

_RUN_ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9._-]{0,99}")


@dataclass(frozen=True, slots=True)
class BacktestRunRequest:
    dataset_id: str
    start: str
    end: str
    run_id: str
    strategy_name: str = "moving_average"
    strategy_parameters: dict[str, object] = field(default_factory=dict)
    interval: str = "1m"
    initial_cash: str = "10000"
    taker_fee_rate: str = "0.0005"
    slippage_bps: str = "5"
    max_holding_hours: str = "5"
    warmup_bars: int = 60

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> BacktestRunRequest:
        """Load current requests and migrate persisted APP-005 moving-average jobs."""
        values = dict(payload)
        if "strategy_parameters" not in values and "fast_window" in values:
            values["strategy_name"] = "moving_average"
            values["strategy_parameters"] = {
                "fast_window": values.pop("fast_window"),
                "slow_window": values.pop("slow_window"),
                "order_quantity": values.pop("order_quantity"),
                "stop_loss_pct": values.pop("stop_loss_pct"),
                "take_profit_pct": values.pop("take_profit_pct"),
            }
            values.setdefault("interval", "1m")
        return cls(**values)


@dataclass(frozen=True, slots=True)
class BacktestPreview:
    run_id: str
    dataset_id: str
    symbol: str
    interval: str
    coverage_start: str
    coverage_end: str
    requested_start: str
    requested_end: str
    strategy_name: str
    output_directory: Path
    resolved_config: dict[str, Any]


class BacktestControlService:
    """Validate UI inputs and create the exact config consumed by the CLI runner."""

    def __init__(
        self,
        *,
        data_root: Path,
        backtest_root: Path,
        risk_config_path: Path,
    ) -> None:
        self._data_root = data_root.resolve()
        self._backtest_root = backtest_root.resolve()
        self._risk_config_path = risk_config_path.resolve()

    def preview(self, request: BacktestRunRequest) -> BacktestPreview:
        self._validate_request(request)
        verified = load_verified_dataset(
            data_root=self._data_root,
            dataset_id=request.dataset_id,
        )
        manifest = verified.manifest
        start = _parse_utc_minute(request.start, "start")
        end = _parse_utc_minute(request.end, "end")
        coverage_start = datetime.fromisoformat(manifest.coverage["start"]).astimezone(UTC)
        coverage_end = datetime.fromisoformat(manifest.coverage["end"]).astimezone(UTC)
        if start < coverage_start or end > coverage_end or end < start:
            raise ValueError("回测时间必须位于 Dataset 覆盖范围内")
        interval_minutes = _interval_minutes(request.interval)
        warmup_start = start - timedelta(minutes=request.warmup_bars * interval_minutes)
        if warmup_start < coverage_start:
            raise ValueError("Dataset 覆盖不足以满足 warmup_bars")
        output_directory = self._backtest_root / request.run_id
        if output_directory.exists():
            raise ValueError(f"run_id 已存在：{request.run_id}")
        risk = RiskConfig.from_json(self._risk_config_path)
        if risk.market.market_type.value != "perpetual" or risk.market.cash_only:
            raise ValueError("APP-005 必须使用 USD-M 永续风险配置")
        strategy_parameters = resolve_strategy_parameters(
            request.strategy_name, request.strategy_parameters
        )
        create_strategy(request.strategy_name, strategy_parameters)
        instrument = _instrument_payload(self._data_root, manifest)
        config: dict[str, Any] = {
            "schema_version": 1,
            "data": {
                "source": "dataset",
                "data_root": str(self._data_root),
                "dataset_id": request.dataset_id,
                "symbol": manifest.symbol,
                "interval": request.interval,
                "start": request.start,
                "end": request.end,
                "warmup_bars": request.warmup_bars,
            },
            "instrument": instrument,
            "strategy": {"name": request.strategy_name, "parameters": strategy_parameters},
            "execution": {
                "initial_cash": request.initial_cash,
                "taker_fee_rate": request.taker_fee_rate,
                "slippage_bps": request.slippage_bps,
                "max_holding_hours": request.max_holding_hours,
            },
            "risk_config_path": str(self._risk_config_path),
            "output": {
                "root": str(self._backtest_root),
                "run_id": request.run_id,
                "kline_filename_template": "{symbol}_{interval_code}_Kline.csv",
                "trade_record_filename": "traderecord.csv",
                "order_record_filename": "orderrecord.csv",
                "intent_record_filename": "intentrecord.csv",
                "risk_record_filename": "riskrecord.csv",
                "fill_record_filename": "fillrecord.csv",
                "funding_record_filename": "fundingrecord.csv",
                "account_summary_filename": "account_summary.json",
                "overwrite": False,
            },
        }
        return BacktestPreview(
            run_id=request.run_id,
            dataset_id=request.dataset_id,
            symbol=manifest.symbol,
            interval=request.interval,
            coverage_start=manifest.coverage["start"],
            coverage_end=manifest.coverage["end"],
            requested_start=start.isoformat(),
            requested_end=end.isoformat(),
            strategy_name=request.strategy_name,
            output_directory=output_directory,
            resolved_config=config,
        )

    def _validate_request(self, request: BacktestRunRequest) -> None:
        if _RUN_ID_PATTERN.fullmatch(request.run_id) is None:
            raise ValueError("run_id 必须是安全的本地标识符")
        definition = strategy_definition(request.strategy_name)
        if request.interval not in definition.supported_intervals:
            raise ValueError(
                f"策略 {request.strategy_name} 不支持周期 {request.interval}；"
                f"允许：{definition.supported_intervals}"
            )
        parameters = resolve_strategy_parameters(request.strategy_name, request.strategy_parameters)
        minimum_history = required_history_bars(request.strategy_name, parameters)
        if isinstance(request.warmup_bars, bool) or request.warmup_bars < minimum_history - 1:
            raise ValueError(f"warmup_bars 不得小于策略最低要求 {minimum_history - 1}")
        for name, value, allow_zero in (
            ("initial_cash", request.initial_cash, False),
            ("taker_fee_rate", request.taker_fee_rate, True),
            ("slippage_bps", request.slippage_bps, True),
            ("max_holding_hours", request.max_holding_hours, False),
        ):
            number = _decimal(value, name)
            if number < 0 or (number == 0 and not allow_zero):
                raise ValueError(f"{name} 必须为{'非负' if allow_zero else '正'}数")


def _instrument_payload(data_root: Path, manifest: DatasetManifest) -> dict[str, object]:
    candidates = sorted(
        (
            partition
            for partition in manifest.partitions
            if partition.data_type == StandardDataType.INSTRUMENTS.value
        ),
        key=lambda item: item.max_event_time,
    )
    if not candidates:
        raise ValueError("Dataset Manifest 缺少合约规则")
    relative = Path(candidates[-1].path)
    path = (data_root.parent / relative).resolve()
    if not path.is_relative_to((data_root / "processed").resolve()) or not path.is_file():
        raise ValueError("Dataset 合约规则路径无效")
    frame = pl.read_parquet(path)
    if frame.height != 1:
        raise ValueError("合约规则分区必须恰好包含一行")
    row = frame.row(0, named=True)
    if row["symbol"] != manifest.symbol or row["market_type"] != "perpetual":
        raise ValueError("合约规则与 Dataset 身份不一致")
    return {
        "symbol": row["symbol"],
        "base_currency": row["base_asset"],
        "quote_currency": row["quote_asset"],
        "market_type": "perpetual",
        "price_tick_size": str(row["price_tick"]),
        "quantity_step": str(row["quantity_step"]),
        "min_quantity": str(row["min_quantity"]),
        "min_notional": str(row["min_notional"]),
        "contract_type": row["contract_type"],
        "margin_asset": row["margin_asset"],
    }


def _parse_utc_minute(value: str, name: str) -> datetime:
    if len(value) != 12 or not value.isdigit():
        raise ValueError(f"{name} 必须为 YYYYMMDDHHMM UTC 时间")
    try:
        return datetime.strptime(value, "%Y%m%d%H%M").replace(tzinfo=UTC)
    except ValueError as error:
        raise ValueError(f"{name} 不是有效 UTC 时间") from error


def _decimal(value: str, name: str) -> Decimal:
    try:
        number = Decimal(value)
    except (InvalidOperation, ValueError) as error:
        raise ValueError(f"{name} 必须是十进制数") from error
    if not number.is_finite():
        raise ValueError(f"{name} 必须是有限十进制数")
    return number


def _interval_minutes(interval: str) -> int:
    mapping = {"1m": 1, "5m": 5, "15m": 15, "1h": 60}
    try:
        return mapping[interval]
    except KeyError as error:
        raise ValueError(f"不支持的回测周期：{interval}") from error
