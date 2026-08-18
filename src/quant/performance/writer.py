"""向独立绩效目录写入稳定 Parquet 产物。"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import polars as pl

from quant.performance.contracts import (
    PERFORMANCE_SUMMARY_SCHEMA,
    TRADE_PERFORMANCE_SCHEMA,
    PolarsSchemaType,
)


def dataframe_from_rows(
    rows: list[Mapping[str, object]], schema: Mapping[str, PolarsSchemaType]
) -> pl.DataFrame:
    """按显式 schema 创建 DataFrame，保证空结果也具备稳定字段。"""
    return pl.DataFrame(rows, schema=dict(schema), strict=True)


def write_performance_artifacts(
    *,
    output_directory: Path,
    summary_filename: str,
    trade_filename: str,
    manifest_filename: str,
    summary_row: Mapping[str, object],
    trade_rows: list[Mapping[str, object]],
    manifest: Mapping[str, Any],
) -> dict[str, Path]:
    """先在同目录写临时文件，再逐文件原子替换正式产物。"""
    output_directory.mkdir(parents=True, exist_ok=True)
    summary_path = output_directory / summary_filename
    trade_path = output_directory / trade_filename
    manifest_path = output_directory / manifest_filename
    temporary_paths: list[Path] = []
    try:
        summary_temp = _temporary_path(output_directory, summary_filename)
        temporary_paths.append(summary_temp)
        dataframe_from_rows([summary_row], PERFORMANCE_SUMMARY_SCHEMA).write_parquet(summary_temp)
        trade_temp = _temporary_path(output_directory, trade_filename)
        temporary_paths.append(trade_temp)
        dataframe_from_rows(trade_rows, TRADE_PERFORMANCE_SCHEMA).write_parquet(trade_temp)
        manifest_temp = _temporary_path(output_directory, manifest_filename)
        temporary_paths.append(manifest_temp)
        manifest_temp.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(summary_temp, summary_path)
        temporary_paths.remove(summary_temp)
        os.replace(trade_temp, trade_path)
        temporary_paths.remove(trade_temp)
        os.replace(manifest_temp, manifest_path)
        temporary_paths.remove(manifest_temp)
    finally:
        for path in temporary_paths:
            if path.exists():
                path.unlink()
    return {"summary": summary_path, "trades": trade_path, "manifest": manifest_path}


def _temporary_path(directory: Path, filename: str) -> Path:
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{filename}.", suffix=".tmp", dir=directory
    )
    os.close(descriptor)
    return Path(temporary_name)
