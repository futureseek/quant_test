"""回测成本、年化与风险配置。"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType

from quant.backtest.risk import RiskConfig
from quant.core._validation import (
    decimal_value,
    require_non_blank,
    require_non_negative,
    require_positive,
)
from quant.core.instruments import InstrumentSpec, MarketType


@dataclass(frozen=True, slots=True)
class BacktestConfig:
    """一轮回测必须显式记录的运行参数。"""

    initial_cash: Decimal
    quote_currency: str
    taker_fee_rate: Decimal
    slippage_bps: Decimal
    risk_config: RiskConfig
    instrument: InstrumentSpec | None = None
    risk_config_path: Path | None = None
    max_holding_hours: Decimal = Decimal("5")

    def __post_init__(self) -> None:
        for field_name in ("initial_cash", "taker_fee_rate", "slippage_bps"):
            value = decimal_value(getattr(self, field_name), field_name)
            object.__setattr__(self, field_name, value)
            require_non_negative(value, field_name)
        max_holding_hours = decimal_value(self.max_holding_hours, "max_holding_hours")
        require_positive(max_holding_hours, "max_holding_hours")
        object.__setattr__(self, "max_holding_hours", max_holding_hours)
        require_non_blank(self.quote_currency, "quote_currency")
        if self.instrument is not None and self.instrument.quote_currency != self.quote_currency:
            raise ValueError("InstrumentSpec 的 quote_currency 必须与回测配置一致")
        if self.risk_config.market.quote_currency != self.quote_currency:
            raise ValueError("风险配置的 quote_currency 必须与回测配置一致")

    @classmethod
    def from_risk_json(
        cls,
        *,
        initial_cash: Decimal | int | float | str,
        taker_fee_rate: Decimal | int | float | str,
        slippage_bps: Decimal | int | float | str,
        risk_config_path: Path,
        instrument: InstrumentSpec | None = None,
        max_holding_hours: Decimal | int | float | str = "5",
    ) -> BacktestConfig:
        """从风险 JSON 构建回测配置。"""
        risk_config = RiskConfig.from_json(risk_config_path)
        return cls(
            initial_cash=decimal_value(initial_cash, "initial_cash"),
            quote_currency=risk_config.market.quote_currency,
            taker_fee_rate=decimal_value(taker_fee_rate, "taker_fee_rate"),
            slippage_bps=decimal_value(slippage_bps, "slippage_bps"),
            risk_config=risk_config,
            instrument=instrument,
            risk_config_path=risk_config_path,
            max_holding_hours=decimal_value(max_holding_hours, "max_holding_hours"),
        )


@dataclass(frozen=True, slots=True)
class BacktestDataSelection:
    """一轮单标的、单周期回测的数据范围。"""

    symbol: str
    interval: str
    start: datetime
    end: datetime
    root: Path | None = None
    data_root: Path | None = None
    dataset_id: str | None = None
    warmup_bars: int = 0

    def __post_init__(self) -> None:
        require_non_blank(self.symbol, "symbol")
        require_non_blank(self.interval, "interval")
        if self.start.tzinfo is None or self.start.utcoffset() != UTC.utcoffset(self.start):
            raise ValueError("start 必须为 UTC 时间")
        if self.end.tzinfo is None or self.end.utcoffset() != UTC.utcoffset(self.end):
            raise ValueError("end 必须为 UTC 时间")
        if self.end < self.start:
            raise ValueError("end 不得早于 start")
        if isinstance(self.warmup_bars, bool) or self.warmup_bars < 0:
            raise ValueError("warmup_bars 必须是非负整数")
        legacy = self.root is not None
        formal = self.data_root is not None or self.dataset_id is not None
        if legacy == formal:
            raise ValueError("数据选择必须且只能使用 legacy root 或 dataset_id")
        if formal:
            if self.data_root is None or self.dataset_id is None:
                raise ValueError("正式数据选择必须同时提供 data_root 和 dataset_id")
            if re.fullmatch(r"sha256:[0-9a-f]{64}", self.dataset_id) is None:
                raise ValueError("dataset_id 必须是 sha256:<64位小写十六进制>")

    @property
    def is_dataset_bound(self) -> bool:
        """Whether this selection is bound to an immutable Dataset Manifest."""
        return self.dataset_id is not None


@dataclass(frozen=True, slots=True)
class BacktestOutputConfig:
    """回测原始记录的输出目录与文件命名规则。"""

    root: Path
    run_id: str
    kline_filename_template: str
    trade_record_filename: str
    order_record_filename: str
    overwrite: bool
    funding_record_filename: str = "fundingrecord.csv"
    account_summary_filename: str = "account_summary.json"
    intent_record_filename: str = "intentrecord.csv"
    risk_record_filename: str = "riskrecord.csv"
    fill_record_filename: str = "fillrecord.csv"

    def __post_init__(self) -> None:
        if self.overwrite:
            raise ValueError("backtest run directories are immutable; overwrite must be false")
        for field_name in (
            "run_id",
            "kline_filename_template",
            "trade_record_filename",
            "order_record_filename",
            "funding_record_filename",
            "account_summary_filename",
            "intent_record_filename",
            "risk_record_filename",
            "fill_record_filename",
        ):
            require_non_blank(getattr(self, field_name), field_name)
        if "{symbol}" not in self.kline_filename_template:
            raise ValueError("kline_filename_template 必须包含 {symbol}")
        if "{interval_code}" not in self.kline_filename_template:
            raise ValueError("kline_filename_template 必须包含 {interval_code}")

    @property
    def run_directory(self) -> Path:
        """本次运行独立的输出目录。"""
        return self.root / self.run_id

    def kline_filename(self, symbol: str, interval: str) -> str:
        """按标的和周期渲染 K 线记录文件名。"""
        return self.kline_filename_template.format(
            symbol=symbol,
            interval_code=_interval_code(interval),
        )


@dataclass(frozen=True, slots=True)
class BacktestJobConfig:
    """从 JSON 加载的完整回测任务定义。"""

    data: BacktestDataSelection
    strategy_name: str
    strategy_parameters: Mapping[str, object]
    execution: BacktestConfig
    output: BacktestOutputConfig

    def __post_init__(self) -> None:
        require_non_blank(self.strategy_name, "strategy_name")
        parameters = MappingProxyType(dict(self.strategy_parameters))
        object.__setattr__(self, "strategy_parameters", parameters)

    @classmethod
    def from_json(
        cls,
        path: Path,
        *,
        instrument: InstrumentSpec | None = None,
    ) -> BacktestJobConfig:
        """读取任务 JSON，并相对项目根目录解析文件路径。"""
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ValueError(f"无法读取回测任务配置：{path}") from error
        if payload.get("schema_version") != 1:
            raise ValueError("仅支持回测任务配置 schema_version=1")
        try:
            data = payload["data"]
            strategy = payload["strategy"]
            execution = payload["execution"]
            output = payload["output"]
            project_root = path.parent.parent
            symbol = str(data["symbol"]).upper()
            interval = str(data["interval"])
            start = _parse_utc_minute(data["start"], "data.start")
            end = _parse_utc_minute(data["end"], "data.end")
            warmup_bars = data.get("warmup_bars", 0)
            if isinstance(warmup_bars, bool) or not isinstance(warmup_bars, int):
                raise ValueError("data.warmup_bars 必须是整数")
            source = data.get("source")
            if source not in {None, "legacy", "dataset"}:
                raise ValueError("data.source 必须是 legacy 或 dataset")
            if source == "dataset" and "dataset_id" not in data:
                raise ValueError("dataset 数据源必须提供 dataset_id")
            if source == "legacy" and "dataset_id" in data:
                raise ValueError("legacy 数据源不得提供 dataset_id")
            if "dataset_id" in data:
                selection = BacktestDataSelection(
                    symbol=symbol,
                    interval=interval,
                    start=start,
                    end=end,
                    warmup_bars=warmup_bars,
                    data_root=_resolve_project_path(project_root, data["data_root"]),
                    dataset_id=str(data["dataset_id"]),
                )
            else:
                selection = BacktestDataSelection(
                    symbol=symbol,
                    interval=interval,
                    start=start,
                    end=end,
                    warmup_bars=warmup_bars,
                    root=_resolve_project_path(project_root, data["root"]),
                )
            resolved_instrument = instrument or _instrument_from_payload(payload.get("instrument"))
            backtest_config = BacktestConfig.from_risk_json(
                initial_cash=execution["initial_cash"],
                taker_fee_rate=execution["taker_fee_rate"],
                slippage_bps=execution["slippage_bps"],
                risk_config_path=_resolve_project_path(project_root, payload["risk_config_path"]),
                instrument=resolved_instrument,
                max_holding_hours=execution.get("max_holding_hours", "5"),
            )
            parameters = strategy.get("parameters", {})
            if not isinstance(parameters, dict):
                raise ValueError("strategy.parameters 必须是对象")
            return cls(
                data=selection,
                strategy_name=str(strategy["name"]),
                strategy_parameters=parameters,
                execution=backtest_config,
                output=BacktestOutputConfig(
                    root=_resolve_project_path(project_root, output["root"]),
                    run_id=str(output["run_id"]),
                    kline_filename_template=str(output["kline_filename_template"]),
                    trade_record_filename=str(output["trade_record_filename"]),
                    order_record_filename=str(output["order_record_filename"]),
                    overwrite=bool(output["overwrite"]),
                    funding_record_filename=str(
                        output.get("funding_record_filename", "fundingrecord.csv")
                    ),
                    account_summary_filename=str(
                        output.get("account_summary_filename", "account_summary.json")
                    ),
                    intent_record_filename=str(
                        output.get("intent_record_filename", "intentrecord.csv")
                    ),
                    risk_record_filename=str(output.get("risk_record_filename", "riskrecord.csv")),
                    fill_record_filename=str(output.get("fill_record_filename", "fillrecord.csv")),
                ),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("回测任务配置字段缺失或无效") from error


def _parse_utc_minute(value: object, field_name: str) -> datetime:
    if not isinstance(value, str) or len(value) != 12 or not value.isdigit():
        raise ValueError(f"{field_name} 必须为 YYYYMMDDHHMM 格式的 UTC 时间")
    try:
        return datetime.strptime(value, "%Y%m%d%H%M").replace(tzinfo=UTC)
    except ValueError as error:
        raise ValueError(f"{field_name} 不是有效 UTC 时间") from error


def _resolve_project_path(project_root: Path, value: object) -> Path:
    if not isinstance(value, str):
        raise ValueError("配置路径必须是字符串")
    configured_path = Path(value)
    return configured_path if configured_path.is_absolute() else project_root / configured_path


def _interval_code(interval: str) -> str:
    if interval.endswith("m") and interval[:-1].isdigit():
        return f"M{interval[:-1]}"
    if interval.endswith("h") and interval[:-1].isdigit():
        return f"H{interval[:-1]}"
    if interval.endswith("d") and interval[:-1].isdigit():
        return f"D{interval[:-1]}"
    return interval.upper()


def _instrument_from_payload(value: object) -> InstrumentSpec | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("instrument 必须是对象")
    try:
        return InstrumentSpec(
            symbol=str(value["symbol"]).upper(),
            base_currency=str(value["base_currency"]),
            quote_currency=str(value["quote_currency"]),
            market_type=MarketType(str(value["market_type"])),
            price_tick_size=value["price_tick_size"],
            quantity_step=value["quantity_step"],
            min_quantity=value["min_quantity"],
            min_notional=value["min_notional"],
            contract_type=(
                str(value["contract_type"]) if value.get("contract_type") is not None else None
            ),
            margin_asset=(
                str(value["margin_asset"]).upper()
                if value.get("margin_asset") is not None
                else None
            ),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("instrument 字段缺失或无效") from error
