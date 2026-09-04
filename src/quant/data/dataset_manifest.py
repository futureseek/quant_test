"""Content-addressed Dataset Manifest publication and independent verification."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import polars as pl

from quant.data.binance import validate_month
from quant.data.contracts import (
    DATASET_MANIFEST_VERSION,
    FUNDING_RATE_CONTRACT,
    INSTRUMENT_CONTRACT,
    MARK_PRICE_KLINE_CONTRACT,
    TRADE_KLINE_CONTRACT,
    StandardDataContract,
    StandardDataType,
    validate_standard_frame,
)
from quant.data.paths import UsdmDataPaths
from quant.data.usdm_quality import validate_usdm_month

VERIFIED: Final = "verified"
_DATASET_ID_PATTERN = re.compile(r"sha256:([0-9a-f]{64})")
_ALIAS_PATTERN = re.compile(r"[a-z0-9][a-z0-9._-]{0,99}")
_UNIVERSE_PATTERN = re.compile(r"[a-z0-9][a-z0-9._-]{0,99}")


@dataclass(frozen=True, slots=True)
class DatasetPartition:
    """One exact standardized partition bound into a dataset identity."""

    data_type: str
    path: str
    sha256: str
    normalization_path: str
    normalization_sha256: str
    row_count: int
    event_time_column: str
    min_event_time: str
    max_event_time: str


@dataclass(frozen=True, slots=True)
class DatasetQualityReference:
    """The immutable passing quality decision used for publication."""

    path: str
    sha256: str
    status: str
    blocking_issue_count: int
    warning_count: int


@dataclass(frozen=True, slots=True)
class DatasetManifest:
    """A versioned content-addressed dataset publication."""

    schema_version: int
    dataset_id: str
    alias: str
    created_at: str
    observation_cutoff: str | None
    exchange: str
    market_type: str
    symbol: str
    interval: str
    month: str
    universe_id: str
    status: str
    coverage: dict[str, str]
    partitions: tuple[DatasetPartition, ...]
    quality_report: DatasetQualityReference


@dataclass(frozen=True, slots=True)
class DatasetPublicationResult:
    """The published or idempotently reused dataset plus alias location."""

    manifest: DatasetManifest
    manifest_path: Path
    manifest_sha256: str
    alias_path: Path
    reused: bool


@dataclass(frozen=True, slots=True)
class DatasetVerificationResult:
    """Independent verification details for a published dataset."""

    dataset_id: str
    manifest_path: Path
    manifest_sha256: str
    partition_count: int
    row_count: int
    warning_count: int


@dataclass(frozen=True, slots=True)
class VerifiedDataset:
    """A fully verified manifest together with its independent verification result."""

    manifest: DatasetManifest
    verification: DatasetVerificationResult


def publish_usdm_dataset(
    *,
    data_root: Path,
    symbol: str,
    interval: str,
    month: str,
    universe_id: str,
    alias: str,
    quality_report_path: Path | None = None,
    created_at: datetime | None = None,
) -> DatasetPublicationResult:
    """Publish one passing DATA-004 month as an immutable Dataset Manifest."""
    validate_month(month)
    normalized_symbol = _validate_symbol(symbol)
    normalized_alias = _validate_alias(alias)
    normalized_universe = _validate_universe_id(universe_id)
    if interval != "1m":
        raise ValueError("DATA-005 首版仅发布 1m 主事实")
    timestamp = _utc_now(created_at)
    paths = UsdmDataPaths(data_root)
    fresh_quality = validate_usdm_month(
        data_root=data_root,
        symbol=normalized_symbol,
        interval=interval,
        month=month,
    )
    if quality_report_path is not None:
        requested_quality = quality_report_path.resolve()
        if requested_quality != fresh_quality.path.resolve():
            raise ValueError("指定质量报告不是当前标准分区的最新确定性校验结果")
    quality_report_path = fresh_quality.path
    _, quality_payload, quality_reference = _load_quality_report(
        paths,
        normalized_symbol,
        interval,
        month,
        quality_report_path,
    )
    partitions = _collect_partitions(paths, normalized_symbol, month)
    _match_quality_report(quality_payload, partitions)
    coverage = _dataset_coverage(partitions)
    observation_cutoff = _observation_cutoff(paths, partitions)
    identity = _identity_payload(
        exchange="binance",
        market_type="perpetual",
        symbol=normalized_symbol,
        interval=interval,
        month=month,
        universe_id=normalized_universe,
        status=VERIFIED,
        coverage=coverage,
        partitions=partitions,
        quality_report=quality_reference,
    )
    digest = hashlib.sha256(_canonical_json(identity)).hexdigest()
    dataset_id = f"sha256:{digest}"
    manifest = DatasetManifest(
        schema_version=DATASET_MANIFEST_VERSION,
        dataset_id=dataset_id,
        alias=normalized_alias,
        created_at=timestamp.isoformat(),
        observation_cutoff=observation_cutoff,
        exchange="binance",
        market_type="perpetual",
        symbol=normalized_symbol,
        interval=interval,
        month=month,
        universe_id=normalized_universe,
        status=VERIFIED,
        coverage=coverage,
        partitions=partitions,
        quality_report=quality_reference,
    )
    datasets_root = paths.metadata_directory("datasets")
    destination = datasets_root / digest
    manifest_path = destination / "manifest.json"
    reused = destination.exists()
    if reused:
        existing = _read_manifest(manifest_path)
        _require_same_identity(existing, manifest)
        manifest = existing
    else:
        _publish_dataset_directory(destination, manifest)
    verification = verify_dataset(data_root=data_root, dataset_id=dataset_id)
    alias_path = _publish_alias(
        datasets_root,
        normalized_alias,
        dataset_id,
        _relative_path(manifest_path, data_root),
        verification.manifest_sha256,
    )
    return DatasetPublicationResult(
        manifest,
        manifest_path,
        verification.manifest_sha256,
        alias_path,
        reused,
    )


def verify_dataset(*, data_root: Path, dataset_id: str) -> DatasetVerificationResult:
    """Recompute identity and validate every path, hash, row count and time range."""
    digest = _dataset_digest(dataset_id)
    paths = UsdmDataPaths(data_root)
    manifest_path = paths.metadata_directory("datasets") / digest / "manifest.json"
    manifest = _read_manifest(manifest_path)
    if manifest.dataset_id != dataset_id:
        raise ValueError("Manifest dataset_id 与请求不一致")
    if manifest.schema_version != DATASET_MANIFEST_VERSION:
        raise ValueError("Manifest schema_version 不受支持")
    if manifest.status != VERIFIED:
        raise ValueError("正式 Dataset Manifest 必须是 verified")
    _validate_manifest_identity(manifest)
    for partition in manifest.partitions:
        _verify_partition(paths, partition)
    quality_payload = _verify_quality_reference(paths, manifest.quality_report)
    _match_quality_report(quality_payload, manifest.partitions)
    identity = _identity_payload(
        exchange=manifest.exchange,
        market_type=manifest.market_type,
        symbol=manifest.symbol,
        interval=manifest.interval,
        month=manifest.month,
        universe_id=manifest.universe_id,
        status=manifest.status,
        coverage=manifest.coverage,
        partitions=manifest.partitions,
        quality_report=manifest.quality_report,
    )
    actual_id = f"sha256:{hashlib.sha256(_canonical_json(identity)).hexdigest()}"
    if actual_id != manifest.dataset_id:
        raise ValueError("Manifest 内容重算 dataset_id 不一致")
    actual_coverage = _dataset_coverage(manifest.partitions)
    if actual_coverage != manifest.coverage:
        raise ValueError("Manifest coverage 与分区范围不一致")
    manifest_sha256 = _file_sha256(manifest_path)
    return DatasetVerificationResult(
        dataset_id,
        manifest_path,
        manifest_sha256,
        len(manifest.partitions),
        sum(partition.row_count for partition in manifest.partitions),
        manifest.quality_report.warning_count,
    )


def load_verified_dataset(*, data_root: Path, dataset_id: str) -> VerifiedDataset:
    """Verify every bound artifact, then return the typed immutable manifest."""
    verification = verify_dataset(data_root=data_root, dataset_id=dataset_id)
    return VerifiedDataset(_read_manifest(verification.manifest_path), verification)


def resolve_dataset_alias(*, data_root: Path, alias: str) -> str:
    """Resolve a human-friendly alias without treating it as content identity."""
    normalized = _validate_alias(alias)
    path = (
        UsdmDataPaths(data_root).metadata_directory("datasets") / "aliases" / f"{normalized}.json"
    )
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        dataset_id = payload["dataset_id"]
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError) as error:
        raise ValueError(f"Dataset alias 无效：{normalized}") from error
    if not isinstance(dataset_id, str):
        raise ValueError(f"Dataset alias 无效：{normalized}")
    _dataset_digest(dataset_id)
    return dataset_id


def _collect_partitions(
    paths: UsdmDataPaths, symbol: str, month: str
) -> tuple[DatasetPartition, ...]:
    year, month_number = month.split("-")
    cases = (
        (TRADE_KLINE_CONTRACT, year, month_number),
        (MARK_PRICE_KLINE_CONTRACT, year, month_number),
        (FUNDING_RATE_CONTRACT, year, month_number),
    )
    records: list[DatasetPartition] = []
    for contract, partition_year, partition_month in cases:
        root = (
            paths.processed_directory(contract.data_type)
            / symbol
            / partition_year
            / partition_month
        )
        parquet_paths = sorted(root.glob("*/data.parquet"))
        if not parquet_paths:
            raise ValueError(f"缺少 {contract.data_type.value} 标准分区")
        records.extend(_partition_record(paths, contract, path) for path in parquet_paths)
    instrument_root = paths.processed_directory(StandardDataType.INSTRUMENTS) / symbol
    instrument_paths = sorted(instrument_root.glob("*/*/*/data.parquet"))
    if not instrument_paths:
        raise ValueError("缺少 instruments 标准分区")
    records.extend(_partition_record(paths, INSTRUMENT_CONTRACT, path) for path in instrument_paths)
    records.sort(key=lambda item: (item.data_type, item.path))
    if len({record.path for record in records}) != len(records):
        raise ValueError("Dataset 分区路径重复")
    return tuple(records)


def _partition_record(
    paths: UsdmDataPaths, contract: StandardDataContract, parquet_path: Path
) -> DatasetPartition:
    processed_root = paths.processed_root.resolve()
    resolved = parquet_path.resolve()
    if not resolved.is_relative_to(processed_root):
        raise ValueError(f"分区越出 processed 根目录：{parquet_path}")
    frame = pl.read_parquet(parquet_path)
    validate_standard_frame(frame, contract)
    event_column = _event_column(contract.data_type)
    if frame.height == 0:
        raise ValueError(f"标准分区不能为空：{parquet_path}")
    times = frame.get_column(event_column).to_list()
    normalization_path = parquet_path.parent / "normalization.json"
    normalization = _read_json_object(normalization_path, "normalization.json")
    if (
        normalization.get("row_count") != frame.height
        or normalization.get("min_event_time") != min(times).isoformat()
        or normalization.get("max_event_time") != max(times).isoformat()
    ):
        raise ValueError(f"标准分区与 normalization.json 不一致：{parquet_path}")
    return DatasetPartition(
        data_type=contract.data_type.value,
        path=_relative_path(parquet_path, paths.data_root),
        sha256=_file_sha256(parquet_path),
        normalization_path=_relative_path(normalization_path, paths.data_root),
        normalization_sha256=_file_sha256(normalization_path),
        row_count=frame.height,
        event_time_column=event_column,
        min_event_time=min(times).isoformat(),
        max_event_time=max(times).isoformat(),
    )


def _load_quality_report(
    paths: UsdmDataPaths,
    symbol: str,
    interval: str,
    month: str,
    requested_path: Path | None,
) -> tuple[Path, dict[str, object], DatasetQualityReference]:
    year, month_number = month.split("-")
    quality_root = paths.metadata_directory("quality").resolve()
    if requested_path is None:
        directory = quality_root / "binance" / "usdm" / symbol / year / month_number
        candidates = sorted(directory.glob("quality-report-*.json"))
        matching: list[tuple[Path, dict[str, object]]] = []
        for candidate in candidates:
            payload = _read_json_object(candidate, "质量报告")
            if (
                _quality_matches(payload, symbol, interval, month)
                and payload.get("status") == "PASSED"
            ):
                matching.append((candidate, payload))
        if len(matching) != 1:
            raise ValueError("必须显式指定唯一的 PASSED DATA-004 质量报告")
        path, payload = matching[0]
    else:
        path = requested_path.resolve()
        if not path.is_relative_to(quality_root):
            raise ValueError("质量报告必须位于 data/metadata/quality")
        payload = _read_json_object(path, "质量报告")
    if not _quality_matches(payload, symbol, interval, month):
        raise ValueError("质量报告与待发布标的、周期或月份不一致")
    if payload.get("status") != "PASSED" or payload.get("blocking_issue_count") != 0:
        raise ValueError("质量报告未通过，拒绝 verified 发布")
    warning_count = payload.get("warning_count")
    if not isinstance(warning_count, int) or warning_count < 0:
        raise ValueError("质量报告 warning_count 无效")
    reference = DatasetQualityReference(
        path=_relative_path(path, paths.data_root),
        sha256=_file_sha256(path),
        status="PASSED",
        blocking_issue_count=0,
        warning_count=warning_count,
    )
    return path, payload, reference


def _match_quality_report(
    payload: dict[str, object], partitions: tuple[DatasetPartition, ...]
) -> None:
    declared_count = payload.get("partition_count")
    if declared_count != len(partitions):
        raise ValueError("质量报告 partition_count 与 Dataset 分区不一致")
    row_counts = payload.get("row_counts")
    if not isinstance(row_counts, dict):
        raise ValueError("质量报告缺少 row_counts")
    actual: dict[str, int] = {}
    for partition in partitions:
        actual[partition.data_type] = actual.get(partition.data_type, 0) + partition.row_count
    required_types = {
        StandardDataType.TRADE_KLINES.value,
        StandardDataType.MARK_PRICE_KLINES.value,
        StandardDataType.FUNDING_RATES.value,
        StandardDataType.INSTRUMENTS.value,
    }
    if {key: row_counts.get(key) for key in required_types} != {
        key: actual.get(key, 0) for key in required_types
    }:
        raise ValueError("质量报告 row_counts 与 Dataset 分区不一致")


def _verify_partition(paths: UsdmDataPaths, partition: DatasetPartition) -> None:
    parquet_path = _resolve_data_path(paths, partition.path, paths.processed_root)
    normalization_path = _resolve_data_path(
        paths, partition.normalization_path, paths.processed_root
    )
    if _file_sha256(parquet_path) != partition.sha256:
        raise ValueError(f"分区 SHA-256 不一致：{partition.path}")
    if _file_sha256(normalization_path) != partition.normalization_sha256:
        raise ValueError(f"分区来源摘要 SHA-256 不一致：{partition.normalization_path}")
    contract = _contract(StandardDataType(partition.data_type))
    frame = pl.read_parquet(parquet_path)
    validate_standard_frame(frame, contract)
    times = frame.get_column(partition.event_time_column).to_list()
    if (
        frame.height != partition.row_count
        or min(times).isoformat() != partition.min_event_time
        or max(times).isoformat() != partition.max_event_time
    ):
        raise ValueError(f"分区行数或覆盖范围不一致：{partition.path}")
    normalization = _read_json_object(normalization_path, "normalization.json")
    if (
        normalization.get("row_count") != partition.row_count
        or normalization.get("min_event_time") != partition.min_event_time
        or normalization.get("max_event_time") != partition.max_event_time
    ):
        raise ValueError(f"分区来源摘要内容不一致：{partition.normalization_path}")


def _verify_quality_reference(
    paths: UsdmDataPaths, reference: DatasetQualityReference
) -> dict[str, object]:
    path = _resolve_data_path(paths, reference.path, paths.metadata_directory("quality"))
    if _file_sha256(path) != reference.sha256:
        raise ValueError("质量报告 SHA-256 不一致")
    payload = _read_json_object(path, "质量报告")
    if (
        payload.get("status") != reference.status
        or payload.get("blocking_issue_count") != reference.blocking_issue_count
        or payload.get("warning_count") != reference.warning_count
        or reference.status != "PASSED"
        or reference.blocking_issue_count != 0
    ):
        raise ValueError("质量报告状态与 Manifest 不一致")
    return payload


def _publish_dataset_directory(destination: Path, manifest: DatasetManifest) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{destination.name}.staging-", dir=destination.parent))
    try:
        _write_json(staging / "manifest.json", asdict(manifest))
        staged = _read_manifest(staging / "manifest.json")
        _require_same_identity(staged, manifest)
        _atomic_promote_directory(staging, destination)
    except BaseException:
        if staging.exists():
            shutil.rmtree(staging)
        raise


def _atomic_promote_directory(staging: Path, destination: Path) -> None:
    os.rename(staging, destination)


def _publish_alias(
    datasets_root: Path,
    alias: str,
    dataset_id: str,
    manifest_path: str,
    manifest_sha256: str,
) -> Path:
    alias_directory = datasets_root / "aliases"
    alias_directory.mkdir(parents=True, exist_ok=True)
    destination = alias_directory / f"{alias}.json"
    payload = {
        "schema_version": DATASET_MANIFEST_VERSION,
        "alias": alias,
        "dataset_id": dataset_id,
        "manifest_path": manifest_path,
        "manifest_sha256": manifest_sha256,
    }
    contents = _json_bytes(payload)
    if destination.exists():
        existing = _read_json_object(destination, "Dataset alias")
        if existing.get("dataset_id") != dataset_id:
            raise ValueError(f"Dataset alias 已指向其他内容，拒绝覆盖：{alias}")
        if destination.read_bytes() != contents:
            raise ValueError(f"Dataset alias 内容冲突：{alias}")
        return destination
    handle, temporary_name = tempfile.mkstemp(
        prefix=f".{alias}.", suffix=".json", dir=alias_directory
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(handle, "wb") as output:
            output.write(contents)
        os.replace(temporary, destination)
    except BaseException:
        if temporary.exists():
            temporary.unlink()
        raise
    return destination


def _read_manifest(path: Path) -> DatasetManifest:
    payload = _read_json_object(path, "Dataset Manifest")
    try:
        raw_partitions = payload["partitions"]
        raw_quality = payload["quality_report"]
        raw_coverage = payload["coverage"]
        if not isinstance(raw_partitions, list) or not all(
            isinstance(item, dict) for item in raw_partitions
        ):
            raise TypeError("partitions")
        if not isinstance(raw_quality, dict) or not isinstance(raw_coverage, dict):
            raise TypeError("quality/coverage")
        partitions = tuple(
            DatasetPartition(
                data_type=_required_str(item, "data_type"),
                path=_required_str(item, "path"),
                sha256=_required_str(item, "sha256"),
                normalization_path=_required_str(item, "normalization_path"),
                normalization_sha256=_required_str(item, "normalization_sha256"),
                row_count=_required_int(item, "row_count"),
                event_time_column=_required_str(item, "event_time_column"),
                min_event_time=_required_str(item, "min_event_time"),
                max_event_time=_required_str(item, "max_event_time"),
            )
            for item in raw_partitions
        )
        quality = DatasetQualityReference(
            path=_required_str(raw_quality, "path"),
            sha256=_required_str(raw_quality, "sha256"),
            status=_required_str(raw_quality, "status"),
            blocking_issue_count=_required_int(raw_quality, "blocking_issue_count"),
            warning_count=_required_int(raw_quality, "warning_count"),
        )
        observation_cutoff = payload.get("observation_cutoff")
        if observation_cutoff is not None and not isinstance(observation_cutoff, str):
            raise TypeError("observation_cutoff")
        return DatasetManifest(
            schema_version=_required_int(payload, "schema_version"),
            dataset_id=_required_str(payload, "dataset_id"),
            alias=_required_str(payload, "alias"),
            created_at=_required_str(payload, "created_at"),
            observation_cutoff=observation_cutoff,
            exchange=_required_str(payload, "exchange"),
            market_type=_required_str(payload, "market_type"),
            symbol=_required_str(payload, "symbol"),
            interval=_required_str(payload, "interval"),
            month=_required_str(payload, "month"),
            universe_id=_required_str(payload, "universe_id"),
            status=_required_str(payload, "status"),
            coverage={
                "start": _required_str(raw_coverage, "start"),
                "end": _required_str(raw_coverage, "end"),
            },
            partitions=partitions,
            quality_report=quality,
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(f"Dataset Manifest 结构无效：{path}") from error


def _validate_manifest_identity(manifest: DatasetManifest) -> None:
    _dataset_digest(manifest.dataset_id)
    _validate_symbol(manifest.symbol)
    _validate_alias(manifest.alias)
    _validate_universe_id(manifest.universe_id)
    if manifest.exchange != "binance" or manifest.market_type != "perpetual":
        raise ValueError("Manifest 市场身份无效")
    if manifest.interval != "1m":
        raise ValueError("Manifest 周期无效")
    validate_month(manifest.month)
    partition_keys = [(partition.data_type, partition.path) for partition in manifest.partitions]
    if not partition_keys or partition_keys != sorted(partition_keys):
        raise ValueError("Manifest 分区必须非空且规范排序")
    paths = [partition.path for partition in manifest.partitions]
    if len(paths) != len(set(paths)):
        raise ValueError("Manifest 分区路径重复")


def _require_same_identity(left: DatasetManifest, right: DatasetManifest) -> None:
    left_identity = _identity_payload_from_manifest(left)
    right_identity = _identity_payload_from_manifest(right)
    if left.dataset_id != right.dataset_id or left_identity != right_identity:
        raise ValueError("dataset_id 目录已存在但身份内容冲突")


def _identity_payload_from_manifest(manifest: DatasetManifest) -> dict[str, object]:
    return _identity_payload(
        exchange=manifest.exchange,
        market_type=manifest.market_type,
        symbol=manifest.symbol,
        interval=manifest.interval,
        month=manifest.month,
        universe_id=manifest.universe_id,
        status=manifest.status,
        coverage=manifest.coverage,
        partitions=manifest.partitions,
        quality_report=manifest.quality_report,
    )


def _identity_payload(
    *,
    exchange: str,
    market_type: str,
    symbol: str,
    interval: str,
    month: str,
    universe_id: str,
    status: str,
    coverage: dict[str, str],
    partitions: tuple[DatasetPartition, ...],
    quality_report: DatasetQualityReference,
) -> dict[str, object]:
    return {
        "schema_version": DATASET_MANIFEST_VERSION,
        "exchange": exchange,
        "market_type": market_type,
        "symbol": symbol,
        "interval": interval,
        "month": month,
        "universe_id": universe_id,
        "status": status,
        "coverage": coverage,
        "partitions": [asdict(partition) for partition in partitions],
        "quality_report": asdict(quality_report),
    }


def _dataset_coverage(partitions: tuple[DatasetPartition, ...]) -> dict[str, str]:
    klines = [
        partition
        for partition in partitions
        if partition.data_type
        in {
            StandardDataType.TRADE_KLINES.value,
            StandardDataType.MARK_PRICE_KLINES.value,
        }
    ]
    if not klines:
        raise ValueError("Dataset 缺少 K 线覆盖范围")
    return {
        "start": min(partition.min_event_time for partition in klines),
        "end": max(partition.max_event_time for partition in klines),
    }


def _observation_cutoff(
    paths: UsdmDataPaths, partitions: tuple[DatasetPartition, ...]
) -> str | None:
    values: list[str] = []
    for partition in partitions:
        # The summary hash participates in identity; downloaded_at is display-only.
        path = _resolve_data_path(paths, partition.normalization_path, paths.processed_root)
        metadata = _read_json_object(path, "normalization.json")
        sources = metadata.get("sources")
        if isinstance(sources, list):
            for source in sources:
                if isinstance(source, dict) and isinstance(source.get("downloaded_at"), str):
                    values.append(source["downloaded_at"])
    return max(values) if values else None


def _quality_matches(payload: dict[str, object], symbol: str, interval: str, month: str) -> bool:
    return (
        payload.get("exchange") == "binance"
        and payload.get("market_type") == "perpetual"
        and payload.get("symbol") == symbol
        and payload.get("interval") == interval
        and payload.get("month") == month
    )


def _resolve_data_path(paths: UsdmDataPaths, relative: str, allowed_root: Path) -> Path:
    workspace_root = paths.data_root.resolve().parent
    resolved = (workspace_root / relative).resolve()
    if not resolved.is_relative_to(allowed_root.resolve()) or not resolved.is_file():
        raise ValueError(f"Manifest 引用路径无效或越界：{relative}")
    return resolved


def _relative_path(path: Path, data_root: Path) -> str:
    return path.resolve().relative_to(data_root.resolve().parent).as_posix()


def _contract(data_type: StandardDataType) -> StandardDataContract:
    return {
        StandardDataType.TRADE_KLINES: TRADE_KLINE_CONTRACT,
        StandardDataType.MARK_PRICE_KLINES: MARK_PRICE_KLINE_CONTRACT,
        StandardDataType.FUNDING_RATES: FUNDING_RATE_CONTRACT,
        StandardDataType.INSTRUMENTS: INSTRUMENT_CONTRACT,
    }[data_type]


def _event_column(data_type: StandardDataType) -> str:
    return {
        StandardDataType.TRADE_KLINES: "open_time",
        StandardDataType.MARK_PRICE_KLINES: "open_time",
        StandardDataType.FUNDING_RATES: "funding_time",
        StandardDataType.INSTRUMENTS: "observed_at",
    }[data_type]


def _dataset_digest(dataset_id: str) -> str:
    match = _DATASET_ID_PATTERN.fullmatch(dataset_id)
    if match is None:
        raise ValueError("dataset_id 必须是 sha256:<64位小写十六进制>")
    return match.group(1)


def _validate_symbol(symbol: str) -> str:
    normalized = symbol.upper()
    if not normalized.isascii() or not normalized.isalnum():
        raise ValueError("symbol 必须是 Binance 大写字母数字标的")
    return normalized


def _validate_alias(alias: str) -> str:
    normalized = alias.lower()
    if _ALIAS_PATTERN.fullmatch(normalized) is None:
        raise ValueError("alias 只能包含小写字母、数字、点、下划线和连字符")
    return normalized


def _validate_universe_id(universe_id: str) -> str:
    normalized = universe_id.lower()
    if _UNIVERSE_PATTERN.fullmatch(normalized) is None:
        raise ValueError("universe_id 格式无效")
    return normalized


def _utc_now(value: datetime | None) -> datetime:
    timestamp = datetime.now(UTC) if value is None else value
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("created_at 必须包含时区")
    return timestamp.astimezone(UTC)


def _canonical_json(payload: object) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _json_bytes(payload: object) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()


def _write_json(path: Path, payload: object) -> None:
    path.write_bytes(_json_bytes(payload))


def _read_json_object(path: Path, label: str) -> dict[str, object]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"{label} 无效：{path}") from error
    if not isinstance(payload, dict):
        raise ValueError(f"{label} 必须是 JSON 对象：{path}")
    return payload


def _required_str(payload: dict[str, object], field: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str):
        raise TypeError(field)
    return value


def _required_int(payload: dict[str, object], field: str) -> int:
    value = payload.get(field)
    if not isinstance(value, int):
        raise TypeError(field)
    return value


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()
