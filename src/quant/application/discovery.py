"""Read-only discovery and validation of datasets, backtests, and performance outputs."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from quant.backtest.records import validate_run_directory
from quant.data.dataset_manifest import load_verified_dataset
from quant.performance.dashboard import PerformanceRun, read_summary, read_trades


@dataclass(frozen=True, slots=True)
class DatasetSummary:
    dataset_id: str
    alias: str
    symbol: str
    interval: str
    month: str
    coverage_start: str
    coverage_end: str
    partition_count: int
    row_count: int
    warning_count: int
    created_at: str = ""


@dataclass(frozen=True, slots=True)
class BacktestRunSummary:
    run_id: str
    dataset_id: str | None
    symbol: str
    interval: str
    strategy_name: str
    strategy_version: str
    data_start: str
    data_end: str
    created_at: str
    artifact_count: int


@dataclass(frozen=True, slots=True)
class PerformanceRunSummary:
    run_id: str
    performance_version: str | None
    source_run_id: str | None
    has_daily_equity: bool
    has_diagnostics: bool
    has_attribution: bool
    legacy: bool
    verification_status: str
    generated_at: str = ""


@dataclass(frozen=True, slots=True)
class InvalidArtifactSummary:
    artifact_type: str
    candidate_id: str
    path: Path
    reason: str


@dataclass(frozen=True, slots=True)
class ArtifactStatusSummary:
    verified_dataset_count: int
    successful_backtest_count: int
    verified_performance_count: int
    legacy_performance_count: int
    invalid_candidate_count: int


@dataclass(frozen=True, slots=True)
class ArtifactCatalog:
    datasets: tuple[DatasetSummary, ...]
    backtests: tuple[BacktestRunSummary, ...]
    performance_runs: tuple[PerformanceRunSummary, ...]
    invalid: tuple[InvalidArtifactSummary, ...]
    status: ArtifactStatusSummary


class ArtifactDiscoveryService:
    """Discover only independently usable artifacts without mutating the filesystem."""

    def __init__(
        self,
        *,
        data_root: Path,
        backtest_root: Path,
        performance_root: Path,
    ) -> None:
        self._data_root = data_root.resolve()
        self._backtest_root = backtest_root.resolve()
        self._performance_root = performance_root.resolve()

    def discover(self) -> ArtifactCatalog:
        invalid: list[InvalidArtifactSummary] = []
        datasets = self._discover_datasets(invalid)
        backtests = self._discover_backtests(invalid)
        performance = self._discover_performance(invalid)
        status = ArtifactStatusSummary(
            verified_dataset_count=len(datasets),
            successful_backtest_count=len(backtests),
            verified_performance_count=sum(not item.legacy for item in performance),
            legacy_performance_count=sum(item.legacy for item in performance),
            invalid_candidate_count=len(invalid),
        )
        return ArtifactCatalog(datasets, backtests, performance, tuple(invalid), status)

    def _discover_datasets(
        self, invalid: list[InvalidArtifactSummary]
    ) -> tuple[DatasetSummary, ...]:
        root = self._data_root / "metadata" / "datasets"
        results: list[DatasetSummary] = []
        for directory in _candidate_directories(root, exclude={"aliases"}):
            dataset_id = f"sha256:{directory.name}"
            try:
                verified = load_verified_dataset(data_root=self._data_root, dataset_id=dataset_id)
                manifest = verified.manifest
                coverage = manifest.coverage
                coverage_start = coverage.get("start")
                coverage_end = coverage.get("end")
                if not coverage_start or not coverage_end:
                    raise ValueError("dataset coverage must contain start and end")
                results.append(
                    DatasetSummary(
                        dataset_id=manifest.dataset_id,
                        alias=manifest.alias,
                        symbol=manifest.symbol,
                        interval=manifest.interval,
                        month=manifest.month,
                        coverage_start=coverage_start,
                        coverage_end=coverage_end,
                        partition_count=verified.verification.partition_count,
                        row_count=verified.verification.row_count,
                        warning_count=verified.verification.warning_count,
                        created_at=getattr(manifest, "created_at", ""),
                    )
                )
            except (OSError, ValueError, TypeError, KeyError) as error:
                invalid.append(_invalid("dataset", directory, error))
        return tuple(
            sorted(results, key=lambda item: (item.created_at, item.dataset_id), reverse=True)
        )

    def _discover_backtests(
        self, invalid: list[InvalidArtifactSummary]
    ) -> tuple[BacktestRunSummary, ...]:
        results: list[BacktestRunSummary] = []
        for directory in _candidate_directories(self._backtest_root):
            try:
                manifest = validate_run_directory(directory)
                run_id = _required_string(manifest, "run_id")
                if run_id != directory.name:
                    raise ValueError("run_id does not match directory")
                data = _required_object(manifest, "data")
                strategy = _required_object(manifest, "strategy")
                artifacts = _required_object(manifest, "artifacts")
                dataset_id = data.get("dataset_id")
                if dataset_id is not None and not isinstance(dataset_id, str):
                    raise ValueError("dataset_id must be a string")
                results.append(
                    BacktestRunSummary(
                        run_id=run_id,
                        dataset_id=dataset_id,
                        symbol=_required_string(data, "symbol"),
                        interval=_required_string(data, "interval"),
                        strategy_name=_required_string(strategy, "name"),
                        strategy_version=_required_string(strategy, "version"),
                        data_start=_required_string(data, "start"),
                        data_end=_required_string(data, "end"),
                        created_at=_required_string(manifest, "created_at"),
                        artifact_count=len(artifacts),
                    )
                )
            except (OSError, ValueError, TypeError, KeyError) as error:
                invalid.append(_invalid("backtest", directory, error))
        return tuple(sorted(results, key=lambda item: (item.created_at, item.run_id), reverse=True))

    def _discover_performance(
        self, invalid: list[InvalidArtifactSummary]
    ) -> tuple[PerformanceRunSummary, ...]:
        if not self._performance_root.is_dir():
            return ()
        results: list[PerformanceRunSummary] = []
        for directory in sorted(
            (path for path in self._performance_root.iterdir() if path.is_dir()),
            key=lambda path: path.name,
        ):
            candidates = (
                [directory]
                if (directory / "manifest.json").is_file()
                or (directory / "performance_summary.parquet").is_file()
                else []
            )
            version_root = directory / "versions"
            if version_root.is_dir():
                candidates.extend(path for path in version_root.iterdir() if path.is_dir())
            if not candidates:
                invalid.append(_invalid("performance", directory, ValueError("缺少绩效产物")))
            for candidate in candidates:
                try:
                    manifest_path = candidate / "manifest.json"
                    if manifest_path.is_file():
                        results.append(self._verified_performance(candidate, manifest_path))
                    else:
                        results.append(self._legacy_performance(candidate))
                except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as error:
                    invalid.append(_invalid("performance", candidate, error))
        return tuple(
            sorted(results, key=lambda item: (item.generated_at, item.run_id), reverse=True)
        )

    def _verified_performance(self, directory: Path, manifest_path: Path) -> PerformanceRunSummary:
        manifest = _read_json_object(manifest_path)
        if manifest.get("artifact_type") != "performance_update":
            raise ValueError("unsupported performance artifact_type")
        if manifest.get("schema_version") != 1:
            raise ValueError("unsupported performance schema_version")
        run_id = _required_string(manifest, "run_id")
        expected_run_id = (
            directory.parent.parent.name if directory.parent.name == "versions" else directory.name
        )
        if run_id != expected_run_id:
            raise ValueError("performance run_id does not match directory")
        if directory.parent.name == "versions" and directory.name != manifest.get(
            "performance_version"
        ):
            raise ValueError("performance version does not match directory")
        source = _required_object(manifest, "source")
        source_run_id = _required_string(source, "run_id", fallback=run_id)
        if source_run_id != run_id:
            raise ValueError("performance source run_id does not match directory")
        backtest_directory = self._backtest_root / source_run_id
        validate_run_directory(backtest_directory)
        source_manifest = backtest_directory / "run_manifest.json"
        if source.get("run_manifest_sha256") != _sha256(source_manifest):
            raise ValueError("source run manifest hash mismatch")
        output = _required_object(manifest, "output")
        summary_path = _declared_output(directory, output, "summary_path")
        trade_path = _declared_output(directory, output, "trade_path")
        run = PerformanceRun(run_id, summary_path, trade_path)
        read_summary(run)
        trades = read_trades(run)
        if trades.height and set(trades.get_column("run_id").unique().to_list()) != {run_id}:
            raise ValueError("trade performance run_id does not match directory")
        daily = _optional_output(directory, output, "daily_equity_path")
        diagnostics = _optional_output(directory, output, "diagnostics_path")
        attribution = _optional_output(directory, output, "attribution_path")
        return PerformanceRunSummary(
            run_id=run_id,
            performance_version=_required_string(manifest, "performance_version"),
            source_run_id=source_run_id,
            has_daily_equity=daily is not None,
            has_diagnostics=diagnostics is not None,
            has_attribution=attribution is not None,
            legacy=False,
            verification_status="VERIFIED",
            generated_at=manifest.get("generated_at", "")
            if isinstance(manifest.get("generated_at", ""), str)
            else "",
        )

    def _legacy_performance(self, directory: Path) -> PerformanceRunSummary:
        summary = directory / "performance_summary.parquet"
        trades = directory / "trade_performance.parquet"
        run = PerformanceRun(directory.name, summary, trades)
        read_summary(run)
        trade_frame = read_trades(run)
        if trade_frame.height and set(trade_frame.get_column("run_id").unique().to_list()) != {
            directory.name
        }:
            raise ValueError("legacy trade run_id does not match directory")
        return PerformanceRunSummary(
            run_id=directory.name,
            performance_version=None,
            source_run_id=None,
            has_daily_equity=(directory / "daily_equity.parquet").is_file(),
            has_diagnostics=(directory / "diagnostics.parquet").is_file(),
            has_attribution=(directory / "attribution.parquet").is_file(),
            legacy=True,
            verification_status="LEGACY_UNVERIFIED",
            generated_at="",
        )


def _candidate_directories(root: Path, *, exclude: set[str] | None = None) -> tuple[Path, ...]:
    if not root.is_dir():
        return ()
    excluded = exclude or set()
    return tuple(
        sorted(
            (
                path
                for path in root.iterdir()
                if path.is_dir() and path.name not in excluded and not path.name.startswith(".")
            ),
            key=lambda path: path.name,
        )
    )


def _declared_output(directory: Path, output: dict[str, Any], key: str) -> Path:
    value = _required_string(output, key)
    path = directory / Path(value).name
    if not path.is_file():
        raise ValueError(f"missing performance output: {path.name}")
    return path


def _optional_output(directory: Path, output: dict[str, Any], key: str) -> Path | None:
    value = output.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise ValueError(f"invalid performance output declaration: {key}")
    path = directory / Path(value).name
    if not path.is_file():
        raise ValueError(f"missing performance output: {path.name}")
    return path


def _read_json_object(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"JSON root must be an object: {path}")
    return payload


def _required_object(payload: dict[str, Any], key: str) -> dict[str, Any]:
    value = payload.get(key)
    if not isinstance(value, dict):
        raise ValueError(f"{key} must be an object")
    return value


def _required_string(payload: dict[str, Any], key: str, *, fallback: str | None = None) -> str:
    value = payload.get(key, fallback)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{key} must be a non-empty string")
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _invalid(kind: str, directory: Path, error: Exception) -> InvalidArtifactSummary:
    return InvalidArtifactSummary(kind, directory.name, directory, str(error))
