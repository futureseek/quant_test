"""Small, typed orchestration services for CLI and Streamlit callers."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from quant.application.data_updates import (
    DataUpdatePreview,
    DataUpdateRequest,
    DataUpdateResult,
    UsdmDataUpdateService,
)
from quant.performance import PerformanceJobConfig, update_performance


class ApplicationError(ValueError):
    """User-facing, structured application error."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class ApplicationResult:
    """Stable result DTO; core engine objects never cross this boundary."""

    status: str
    run_id: str | None
    artifacts: Mapping[str, Path]
    error_code: str | None = None
    error_message: str | None = None

    @property
    def success(self) -> bool:
        return self.status == "SUCCESS"


@dataclass(frozen=True, slots=True)
class BacktestRequest:
    config_path: Path


@dataclass(frozen=True, slots=True)
class PerformanceRequest:
    config_path: Path


class BacktestApplicationService:
    """Validate and orchestrate one configured backtest."""

    def __init__(self, runner: Callable[[Path], dict[str, Path]] | None = None) -> None:
        self._runner = runner

    def run(self, request: BacktestRequest) -> ApplicationResult:
        try:
            config_path = _validate_config_path(request.config_path, "backtest")
        except ApplicationError as error:
            return ApplicationResult("FAILED", None, {}, error.code, error.message)
        try:
            runner = self._runner or _default_backtest_runner
            artifacts = runner(config_path)
            run_id = _run_id_from_artifacts(artifacts)
            return ApplicationResult("SUCCESS", run_id, dict(artifacts))
        except ApplicationError:
            raise
        except (OSError, ValueError, RuntimeError) as error:
            return ApplicationResult("FAILED", None, {}, "BACKTEST_FAILED", str(error))


class PerformanceApplicationService:
    """Validate and orchestrate one performance update."""

    def update(self, request: PerformanceRequest) -> ApplicationResult:
        try:
            config_path = _validate_config_path(request.config_path, "performance")
        except ApplicationError as error:
            return ApplicationResult("FAILED", None, {}, error.code, error.message)
        try:
            config = PerformanceJobConfig.from_json(config_path)
            result = update_performance(config)
            return ApplicationResult("SUCCESS", config.source.run_id, result.paths)
        except (OSError, ValueError, RuntimeError) as error:
            return ApplicationResult("FAILED", None, {}, "PERFORMANCE_FAILED", str(error))


class DataApplicationService:
    """Typed boundary for the controlled USD-M monthly update."""

    def __init__(
        self,
        data_root: Path = Path("data"),
        updater: Callable[[DataUpdateRequest], DataUpdateResult] | None = None,
    ) -> None:
        self._service = UsdmDataUpdateService(data_root)
        self._updater = updater

    def preview(self, request: DataUpdateRequest) -> DataUpdatePreview:
        return self._service.preview(request)

    def run(self, request: DataUpdateRequest) -> ApplicationResult:
        try:
            result = (self._updater or self._service.update)(request)
            return ApplicationResult("SUCCESS", result.dataset_id, result.artifacts)
        except (OSError, ValueError, RuntimeError) as error:
            return ApplicationResult("FAILED", None, {}, "DATA_FAILED", str(error))


def _validate_config_path(path: Path, kind: str) -> Path:
    resolved = path.resolve()
    if not resolved.is_file() or resolved.suffix.lower() != ".json":
        raise ApplicationError("INVALID_CONFIG", f"{kind} config must be an existing JSON file")
    return resolved


def _default_backtest_runner(path: Path) -> dict[str, Path]:
    """Package-level runner shared by CLI and Streamlit."""
    from quant.backtest.service import run_backtest

    return run_backtest(path)


def _run_id_from_artifacts(artifacts: Mapping[str, Path]) -> str | None:
    manifest = artifacts.get("run_manifest")
    if manifest is None:
        return None
    import json

    payload = json.loads(manifest.read_text(encoding="utf-8"))
    value = payload.get("run_id")
    return value if isinstance(value, str) else None
