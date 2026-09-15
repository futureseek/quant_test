"""Small, typed orchestration services for CLI and Streamlit callers."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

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


@dataclass(frozen=True, slots=True)
class DataRequest:
    operation: str
    config_path: Path | None = None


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
            result = update_performance(PerformanceJobConfig.from_json(config_path))
            return ApplicationResult(
                "SUCCESS", result.paths.get("manifest", Path()).parent.name, result.paths
            )
        except (OSError, ValueError, RuntimeError) as error:
            return ApplicationResult("FAILED", None, {}, "PERFORMANCE_FAILED", str(error))


class DataApplicationService:
    """Typed boundary for future data jobs; no shell command is accepted."""

    def __init__(self, handler: Callable[[DataRequest], Mapping[str, Path]] | None = None) -> None:
        self._handler = handler

    def run(self, request: DataRequest) -> ApplicationResult:
        if request.operation not in {"download", "standardize", "validate", "publish"}:
            return ApplicationResult("FAILED", None, {}, "INVALID_OPERATION", request.operation)
        if self._handler is None:
            return ApplicationResult(
                "FAILED", None, {}, "NOT_IMPLEMENTED", "data service handler is not configured"
            )
        try:
            artifacts = dict(self._handler(request))
            return ApplicationResult("SUCCESS", None, artifacts)
        except (OSError, ValueError, RuntimeError) as error:
            return ApplicationResult("FAILED", None, {}, "DATA_FAILED", str(error))


def _validate_config_path(path: Path, kind: str) -> Path:
    resolved = path.resolve()
    if not resolved.is_file() or resolved.suffix.lower() != ".json":
        raise ApplicationError("INVALID_CONFIG", f"{kind} config must be an existing JSON file")
    return resolved


def _default_backtest_runner(path: Path) -> dict[str, Path]:
    """Lazy bridge kept for backwards-compatible CLI behavior."""
    from scripts.run_backtest import run_backtest

    return run_backtest(path)


def _run_id_from_artifacts(artifacts: Mapping[str, Path]) -> str | None:
    manifest = artifacts.get("run_manifest")
    if manifest is None:
        return None
    import json

    payload = json.loads(manifest.read_text(encoding="utf-8"))
    value = payload.get("run_id")
    return value if isinstance(value, str) else None
