"""Read-only preview for an explicitly requested performance version."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from quant.backtest.records import validate_run_directory

SUPPORTED_PERFORMANCE_VERSIONS = ("1.0",)


@dataclass(frozen=True, slots=True)
class PerformanceUpdateRequest:
    run_id: str
    performance_version: str = "1.0"


@dataclass(frozen=True, slots=True)
class PerformanceUpdatePreview:
    run_id: str
    performance_version: str
    source_manifest_sha256: str
    source_artifact_count: int
    output_directory: Path
    resolved_config: dict[str, Any]


class PerformanceControlService:
    def __init__(self, *, backtest_root: Path, performance_root: Path) -> None:
        self._backtest_root = backtest_root.resolve()
        self._performance_root = performance_root.resolve()

    def preview(self, request: PerformanceUpdateRequest) -> PerformanceUpdatePreview:
        if request.performance_version not in SUPPORTED_PERFORMANCE_VERSIONS:
            raise ValueError("绩效版本不受支持")
        if not request.run_id or Path(request.run_id).name != request.run_id:
            raise ValueError("run_id 无效")
        run_directory = self._backtest_root / request.run_id
        manifest = validate_run_directory(run_directory)
        if manifest.get("run_id") != request.run_id:
            raise ValueError("回测 run_id 与目录不一致")
        output_directory = (
            self._performance_root / request.run_id / "versions" / request.performance_version
        )
        legacy_manifest = self._performance_root / request.run_id / "manifest.json"
        if legacy_manifest.is_file():
            try:
                legacy = json.loads(legacy_manifest.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as error:
                raise ValueError("已有绩效 Manifest 无法读取") from error
            if legacy.get("performance_version") == request.performance_version:
                raise ValueError("该回测的同一绩效版本已存在")
        if output_directory.exists():
            raise ValueError("该回测的同一绩效版本已存在")
        source_manifest = run_directory / "run_manifest.json"
        digest = hashlib.sha256(source_manifest.read_bytes()).hexdigest()
        artifacts = manifest.get("artifacts")
        if not isinstance(artifacts, dict):
            raise ValueError("回测 Manifest 缺少产物声明")
        config: dict[str, Any] = {
            "schema_version": 1,
            "source": {
                "type": "backtest",
                "root": str(self._backtest_root),
                "run_id": request.run_id,
                "trade_record_filename": "traderecord.csv",
                "run_manifest_filename": "run_manifest.json",
            },
            "output": {
                "root": str(self._performance_root),
                "summary_filename": "performance_summary.parquet",
                "trade_filename": "trade_performance.parquet",
                "manifest_filename": "manifest.json",
                "performance_version": request.performance_version,
                "versioned_directory": True,
            },
        }
        return PerformanceUpdatePreview(
            request.run_id,
            request.performance_version,
            digest,
            len(artifacts),
            output_directory,
            config,
        )
