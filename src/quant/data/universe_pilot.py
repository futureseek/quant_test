"""Bounded and resumable historical pilot for proposed research universes."""

from __future__ import annotations

import json
import os
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import polars as pl

from quant.data.aggregation import aggregate_kline_frame, publish_aggregated_partition
from quant.data.standardization import StandardizationResult, standardize_usdm_month
from quant.data.usdm_quality import PASSED, QualityReportResult, validate_usdm_month
from quant.data.usdm_sources import UsdmRawDownloadResult, download_usdm_raw_month


@dataclass(frozen=True, slots=True)
class PilotMonthResult:
    symbol: str
    month: str
    status: str
    elapsed_seconds: float
    raw_reused_count: int
    standard_partition_count: int
    standard_row_count: int
    quality_status: str | None
    warning_count: int
    aggregate_partition_count: int
    aggregate_row_count: int
    quality_report_path: str | None = None
    blocking_issue_count: int = 0
    quality_issues: tuple[str, ...] = ()
    error_type: str | None = None
    error_message: str | None = None


@dataclass(frozen=True, slots=True)
class UniversePilotResult:
    universe_id: str
    status: str
    started_at: str
    finished_at: str
    result_path: Path
    success_count: int
    failure_count: int
    total_standard_rows: int
    total_aggregate_rows: int
    results: tuple[PilotMonthResult, ...]


def run_universe_pilot(
    *,
    data_root: Path,
    universe_id: str,
    pilot_plan_path: Path,
    output_root: Path,
    symbols: tuple[str, ...] | None = None,
    months: tuple[str, ...] | None = None,
    downloader: Callable[..., UsdmRawDownloadResult] = download_usdm_raw_month,
    standardizer: Callable[..., StandardizationResult] = standardize_usdm_month,
    quality_validator: Callable[..., QualityReportResult] = validate_usdm_month,
    download_timeout_seconds: float = 120.0,
    download_max_attempts: int = 6,
    inter_item_delay_seconds: float = 1.0,
) -> UniversePilotResult:
    """Run each symbol-month independently and persist progress after every item."""
    plan = _load_pilot_plan(pilot_plan_path)
    planned_symbols = tuple(_string_list(plan, "symbols"))
    planned_months = tuple(_string_list(plan, "months"))
    selected_symbols = planned_symbols if symbols is None else symbols
    selected_months = planned_months if months is None else months
    if not selected_symbols or not set(selected_symbols).issubset(planned_symbols):
        raise ValueError("symbols 必须是 pilot plan 的非空子集")
    if not selected_months or not set(selected_months).issubset(planned_months):
        raise ValueError("months 必须是 pilot plan 的非空子集")
    if not universe_id.startswith("sha256:"):
        raise ValueError("universe_id 格式无效")
    if download_timeout_seconds <= 0 or download_max_attempts < 1:
        raise ValueError("下载 timeout 和 max_attempts 必须为正数")
    if inter_item_delay_seconds < 0:
        raise ValueError("inter_item_delay_seconds 不能小于 0")

    digest = universe_id.removeprefix("sha256:")
    pilot_data_root = data_root.resolve() / "pilots" / digest
    result_directory = output_root.resolve() / digest
    result_path = result_directory / "pilot_summary.json"
    previous = _load_existing_results(result_path, universe_id)
    results_by_key = {(item.symbol, item.month): item for item in previous}
    started_at = _now()
    for symbol in selected_symbols:
        for month in selected_months:
            key = (symbol, month)
            if key in results_by_key and results_by_key[key].status == "SUCCESS":
                continue
            result = _run_month(
                data_root=pilot_data_root,
                universe_id=universe_id,
                symbol=symbol,
                month=month,
                downloader=downloader,
                standardizer=standardizer,
                quality_validator=quality_validator,
                download_timeout_seconds=download_timeout_seconds,
                download_max_attempts=download_max_attempts,
            )
            results_by_key[key] = result
            _write_summary(
                result_path=result_path,
                universe_id=universe_id,
                pilot_plan_path=pilot_plan_path,
                started_at=started_at,
                finished_at=_now(),
                results=tuple(results_by_key.values()),
            )
            if inter_item_delay_seconds:
                time.sleep(inter_item_delay_seconds)
    return _write_summary(
        result_path=result_path,
        universe_id=universe_id,
        pilot_plan_path=pilot_plan_path,
        started_at=started_at,
        finished_at=_now(),
        results=tuple(results_by_key.values()),
    )


def _run_month(
    *,
    data_root: Path,
    universe_id: str,
    symbol: str,
    month: str,
    downloader: Callable[..., UsdmRawDownloadResult],
    standardizer: Callable[..., StandardizationResult],
    quality_validator: Callable[..., QualityReportResult],
    download_timeout_seconds: float,
    download_max_attempts: int,
) -> PilotMonthResult:
    started = time.monotonic()
    try:
        raw = downloader(
            data_root=data_root,
            symbol=symbol,
            interval="1m",
            month=month,
            timeout_seconds=download_timeout_seconds,
            max_attempts=download_max_attempts,
        )
        standard = standardizer(data_root=data_root, symbol=symbol, interval="1m", month=month)
        quality = quality_validator(data_root=data_root, symbol=symbol, interval="1m", month=month)
        if quality.report.status != PASSED or quality.report.blocking_issue_count != 0:
            return PilotMonthResult(
                symbol=symbol,
                month=month,
                status="FAILED",
                elapsed_seconds=round(time.monotonic() - started, 3),
                raw_reused_count=_raw_reused_count(raw),
                standard_partition_count=len(standard.partitions),
                standard_row_count=sum(standard.row_counts.values()),
                quality_status=quality.report.status,
                warning_count=quality.report.warning_count,
                aggregate_partition_count=0,
                aggregate_row_count=0,
                quality_report_path=str(quality.path),
                blocking_issue_count=quality.report.blocking_issue_count,
                quality_issues=_quality_issues(quality),
                error_type="QualityError",
                error_message="试采集数据质量检查未通过",
            )
        aggregate_partition_count, aggregate_row_count = _aggregate_month(
            data_root=data_root,
            universe_id=universe_id,
            symbol=symbol,
            month=month,
        )
        return PilotMonthResult(
            symbol=symbol,
            month=month,
            status="SUCCESS",
            elapsed_seconds=round(time.monotonic() - started, 3),
            raw_reused_count=_raw_reused_count(raw),
            standard_partition_count=len(standard.partitions),
            standard_row_count=sum(standard.row_counts.values()),
            quality_status=quality.report.status,
            warning_count=quality.report.warning_count,
            aggregate_partition_count=aggregate_partition_count,
            aggregate_row_count=aggregate_row_count,
            quality_report_path=str(quality.path),
            blocking_issue_count=quality.report.blocking_issue_count,
            quality_issues=_quality_issues(quality),
        )
    except Exception as error:  # The summary intentionally captures each isolated failure.
        return PilotMonthResult(
            symbol=symbol,
            month=month,
            status="FAILED",
            elapsed_seconds=round(time.monotonic() - started, 3),
            raw_reused_count=0,
            standard_partition_count=0,
            standard_row_count=0,
            quality_status=None,
            warning_count=0,
            aggregate_partition_count=0,
            aggregate_row_count=0,
            error_type=type(error).__name__,
            error_message=str(error),
        )


def _raw_reused_count(raw: UsdmRawDownloadResult) -> int:
    artifacts = (
        raw.trade_klines,
        raw.mark_price_klines,
        raw.funding_rates,
        raw.funding_rate_history,
        raw.exchange_info,
    )
    return sum(item.reused for item in artifacts)


def _quality_issues(quality: QualityReportResult) -> tuple[str, ...]:
    return tuple(
        f"{rule.rule_id}: {issue.message}"
        for rule in quality.report.rules
        for issue in rule.issues
        if rule.severity == "blocking"
    )


def _aggregate_month(
    *, data_root: Path, universe_id: str, symbol: str, month: str
) -> tuple[int, int]:
    year, month_number = month.split("-")
    partition_count = 0
    row_count = 0
    for is_mark in (False, True):
        source_name = "mark_price_klines_1m" if is_mark else "klines_1m"
        source_root = (
            data_root
            / "processed"
            / "binance"
            / "usdm"
            / source_name
            / symbol
            / year
            / month_number
        )
        sources = sorted(source_root.glob("*/data.parquet"))
        if not sources:
            raise ValueError(f"试采集缺少 1m 标准分区：{source_root}")
        for interval in ("5m", "15m", "1h"):
            target_name = f"mark_price_klines_{interval}" if is_mark else f"klines_{interval}"
            for source in sources:
                frame = aggregate_kline_frame(pl.read_parquet(source), interval=interval)
                result = publish_aggregated_partition(
                    destination=(
                        data_root
                        / "processed"
                        / "binance"
                        / "usdm"
                        / target_name
                        / symbol
                        / year
                        / month_number
                        / source.parent.name
                    ),
                    frame=frame,
                    source_path=source,
                    source_dataset_id=universe_id,
                )
                partition_count += 1
                row_count += result.row_count
    return partition_count, row_count


def _write_summary(
    *,
    result_path: Path,
    universe_id: str,
    pilot_plan_path: Path,
    started_at: str,
    finished_at: str,
    results: tuple[PilotMonthResult, ...],
) -> UniversePilotResult:
    ordered = tuple(sorted(results, key=lambda item: (item.symbol, item.month)))
    success_count = sum(item.status == "SUCCESS" for item in ordered)
    failure_count = len(ordered) - success_count
    status = "SUCCESS" if ordered and failure_count == 0 else "PARTIAL"
    total_standard_rows = sum(item.standard_row_count for item in ordered)
    total_aggregate_rows = sum(item.aggregate_row_count for item in ordered)
    payload = {
        "schema_version": 1,
        "universe_id": universe_id,
        "status": status,
        "pilot_plan_path": str(pilot_plan_path.resolve()),
        "started_at": started_at,
        "finished_at": finished_at,
        "success_count": success_count,
        "failure_count": failure_count,
        "total_standard_rows": total_standard_rows,
        "total_aggregate_rows": total_aggregate_rows,
        "results": [asdict(item) for item in ordered],
    }
    _atomic_json(result_path, payload)
    return UniversePilotResult(
        universe_id=universe_id,
        status=status,
        started_at=started_at,
        finished_at=finished_at,
        result_path=result_path,
        success_count=success_count,
        failure_count=failure_count,
        total_standard_rows=total_standard_rows,
        total_aggregate_rows=total_aggregate_rows,
        results=ordered,
    )


def _load_pilot_plan(path: Path) -> Mapping[str, object]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"pilot plan 无效：{path}") from error
    if not isinstance(payload, dict) or payload.get("status") != "PLANNED":
        raise ValueError("pilot plan 必须是 PLANNED JSON 对象")
    return payload


def _load_existing_results(path: Path, universe_id: str) -> tuple[PilotMonthResult, ...]:
    if not path.is_file():
        return ()
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("universe_id") != universe_id:
        raise ValueError("已有 pilot summary 的 universe_id 不一致")
    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        raise ValueError("已有 pilot summary 缺少 results")
    results: list[PilotMonthResult] = []
    for item in raw_results:
        if not isinstance(item, dict):
            raise ValueError("pilot result 必须是对象")
        results.append(PilotMonthResult(**item))
    return tuple(results)


def _string_list(payload: Mapping[str, object], field: str) -> list[str]:
    value = payload.get(field)
    if not isinstance(value, list) or not value or not all(isinstance(item, str) for item in value):
        raise ValueError(f"pilot plan {field} 必须是非空字符串数组")
    return list(value)


def _atomic_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    os.close(descriptor)
    temporary = Path(name)
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, default=str) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")
