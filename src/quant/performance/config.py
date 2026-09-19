"""绩效更新任务的配置与路径解析。"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from quant.core._validation import require_non_blank


@dataclass(frozen=True, slots=True)
class PerformanceSourceConfig:
    """一轮绩效更新所依赖的回测原始输出。"""

    source_type: str
    root: Path
    run_id: str
    trade_record_filename: str
    run_manifest_filename: str
    intent_record_filename: str = "intentrecord.csv"
    risk_record_filename: str = "riskrecord.csv"
    order_record_filename: str = "orderrecord.csv"
    fill_record_filename: str = "fillrecord.csv"
    funding_record_filename: str = "fundingrecord.csv"
    account_summary_filename: str = "account_summary.json"

    def __post_init__(self) -> None:
        require_non_blank(self.source_type, "source_type")
        require_non_blank(self.run_id, "run_id")
        for field_name in (
            "trade_record_filename",
            "run_manifest_filename",
            "intent_record_filename",
            "risk_record_filename",
            "order_record_filename",
            "fill_record_filename",
            "funding_record_filename",
            "account_summary_filename",
        ):
            _require_filename(getattr(self, field_name), field_name)
        if self.source_type != "backtest":
            raise ValueError("当前仅支持 source.type=backtest")

    @property
    def run_directory(self) -> Path:
        return self.root / self.run_id

    @property
    def trade_record_path(self) -> Path:
        return self.run_directory / self.trade_record_filename

    @property
    def run_manifest_path(self) -> Path:
        return self.run_directory / self.run_manifest_filename


@dataclass(frozen=True, slots=True)
class PerformanceOutputConfig:
    """绩效派生产物的输出位置与固定文件名。"""

    root: Path
    summary_filename: str
    trade_filename: str
    manifest_filename: str
    performance_version: str = "1.0"
    versioned_directory: bool = False

    def __post_init__(self) -> None:
        if re.fullmatch(r"[0-9][0-9A-Za-z._-]*", self.performance_version) is None:
            raise ValueError("performance_version 必须是安全的版本标识符")
        for field_name in ("summary_filename", "trade_filename", "manifest_filename"):
            _require_filename(getattr(self, field_name), field_name)
        for field_name in ("summary_filename", "trade_filename"):
            if not getattr(self, field_name).endswith(".parquet"):
                raise ValueError(f"{field_name} 必须使用 .parquet 后缀")
        if not self.manifest_filename.endswith(".json"):
            raise ValueError("manifest_filename 必须使用 .json 后缀")

    def run_directory(self, run_id: str) -> Path:
        directory = self.root / run_id
        return (
            directory / "versions" / self.performance_version
            if self.versioned_directory
            else directory
        )


@dataclass(frozen=True, slots=True)
class PerformanceJobConfig:
    """从 JSON 文件读取的完整绩效更新任务。"""

    config_path: Path
    source: PerformanceSourceConfig
    output: PerformanceOutputConfig
    raw_payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "raw_payload", MappingProxyType(dict(self.raw_payload)))

    @classmethod
    def from_json(cls, path: Path) -> PerformanceJobConfig:
        """读取配置，并以项目根目录为基准解析相对路径。"""
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ValueError(f"无法读取绩效任务配置：{path}") from error
        if payload.get("schema_version") != 1:
            raise ValueError("仅支持绩效任务配置 schema_version=1")
        try:
            source = payload["source"]
            output = payload["output"]
            project_root = path.parent.parent
            return cls(
                config_path=path,
                source=PerformanceSourceConfig(
                    source_type=str(source["type"]),
                    root=_resolve_project_path(project_root, source["root"]),
                    run_id=str(source["run_id"]),
                    trade_record_filename=str(
                        source.get("trade_record_filename", "traderecord.csv")
                    ),
                    run_manifest_filename=str(
                        source.get("run_manifest_filename", "run_manifest.json")
                    ),
                    intent_record_filename=str(
                        source.get("intent_record_filename", "intentrecord.csv")
                    ),
                    risk_record_filename=str(source.get("risk_record_filename", "riskrecord.csv")),
                    order_record_filename=str(
                        source.get("order_record_filename", "orderrecord.csv")
                    ),
                    fill_record_filename=str(source.get("fill_record_filename", "fillrecord.csv")),
                    funding_record_filename=str(
                        source.get("funding_record_filename", "fundingrecord.csv")
                    ),
                    account_summary_filename=str(
                        source.get("account_summary_filename", "account_summary.json")
                    ),
                ),
                output=PerformanceOutputConfig(
                    root=_resolve_project_path(project_root, output["root"]),
                    summary_filename=str(
                        output.get("summary_filename", "performance_summary.parquet")
                    ),
                    trade_filename=str(output.get("trade_filename", "trade_performance.parquet")),
                    manifest_filename=str(output.get("manifest_filename", "manifest.json")),
                    performance_version=str(output.get("performance_version", "1.0")),
                    versioned_directory=output.get("versioned_directory", False) is True,
                ),
                raw_payload=payload,
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("绩效任务配置字段缺失或无效") from error


def _resolve_project_path(project_root: Path, value: object) -> Path:
    if not isinstance(value, str):
        raise ValueError("配置路径必须是字符串")
    configured_path = Path(value)
    return configured_path if configured_path.is_absolute() else project_root / configured_path


def _require_filename(value: str, field_name: str) -> None:
    require_non_blank(value, field_name)
    path = Path(value)
    if path.name != value:
        raise ValueError(f"{field_name} 必须是文件名，不能包含目录")
