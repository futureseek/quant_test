"""File-backed synchronous job lifecycle for the local control console."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from quant.application.services import ApplicationResult


class JobStatus(StrEnum):
    CREATED = "CREATED"
    VALIDATING = "VALIDATING"
    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"


class JobType(StrEnum):
    DATA = "data"
    BACKTEST = "backtest"
    PERFORMANCE = "performance"


@dataclass(frozen=True, slots=True)
class JobRecord:
    job_id: str
    job_type: JobType
    status: JobStatus
    request: dict[str, Any]
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    parent_job_id: str | None = None
    result_id: str | None = None
    result: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None


class JobService:
    """Persist task state and execute an injected application handler once."""

    def __init__(self, root: Path) -> None:
        self._root = root.resolve()
        self._root.mkdir(parents=True, exist_ok=True)

    def create(
        self,
        job_id: str,
        job_type: JobType,
        request: dict[str, Any],
        handler: Any,
        *,
        parent_job_id: str | None = None,
        resolved_config: dict[str, Any] | None = None,
        request_key: str | None = None,
    ) -> JobRecord:
        self.directory(job_id)
        with self._request_lock(request_key, job_id):
            return self._create_unlocked(
                job_id,
                job_type,
                request,
                handler,
                parent_job_id=parent_job_id,
                resolved_config=resolved_config,
            )

    def _create_unlocked(
        self,
        job_id: str,
        job_type: JobType,
        request: dict[str, Any],
        handler: Any,
        *,
        parent_job_id: str | None,
        resolved_config: dict[str, Any] | None,
    ) -> JobRecord:
        directory = self._root / job_id
        if directory.exists():
            raise ValueError(f"job already exists: {job_id}")
        record = JobRecord(
            job_id=job_id,
            job_type=JobType(job_type),
            status=JobStatus.CREATED,
            request=dict(request),
            created_at=_now(),
            parent_job_id=parent_job_id,
        )
        self._write(record, resolved_config=resolved_config)
        self._append_log(record.job_id, "stdout.log", f"{_now()} CREATED")
        record = self._transition(record, JobStatus.VALIDATING)
        record = self._transition(record, JobStatus.RUNNING)
        try:
            result = handler()
            if not isinstance(result, ApplicationResult):
                raise TypeError("job handler must return ApplicationResult")
            status = JobStatus.SUCCESS if result.success else JobStatus.FAILED
            record = JobRecord(
                **{
                    **asdict(record),
                    "status": status,
                    "finished_at": _now(),
                    "result_id": result.run_id,
                    "result": {key: str(value) for key, value in result.artifacts.items()},
                    "error_code": result.error_code,
                    "error_message": result.error_message,
                    "job_type": record.job_type,
                }
            )
        except Exception as error:
            record = JobRecord(
                **{
                    **asdict(record),
                    "status": JobStatus.FAILED,
                    "finished_at": _now(),
                    "error_code": "JOB_FAILED",
                    "error_message": str(error),
                    "job_type": record.job_type,
                }
            )
        self._write(record)
        log_name = "stdout.log" if record.status is JobStatus.SUCCESS else "stderr.log"
        detail = record.error_message or record.result_id or "completed"
        self._append_log(record.job_id, log_name, f"{_now()} {record.status.value} {detail}")
        _atomic_json(
            self._root / record.job_id / "result.json",
            {"result_id": record.result_id, "artifacts": record.result or {}},
        )
        return record

    @contextmanager
    def _request_lock(self, request_key: str | None, job_id: str) -> Iterator[None]:
        if request_key is None:
            yield
            return
        if not request_key:
            raise ValueError("request_key must be non-empty")
        digest = hashlib.sha256(request_key.encode("utf-8")).hexdigest()
        lock_path = self._root / f"request-lock-{digest}"
        try:
            lock_path.mkdir()
        except (FileExistsError, PermissionError) as error:
            raise ValueError("matching job is already running") from error
        try:
            _atomic_json(
                lock_path / "owner.json",
                {"job_id": job_id, "request_key": request_key},
            )
            yield
        finally:
            try:
                (lock_path / "owner.json").unlink()
            except FileNotFoundError:
                pass
            try:
                lock_path.rmdir()
            except OSError:
                pass

    def load(self, job_id: str) -> JobRecord:
        path = self.directory(job_id) / "status.json"
        if not path.is_file():
            raise FileNotFoundError(f"job not found: {job_id}")
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["job_type"] = JobType(payload["job_type"])
        payload["status"] = JobStatus(payload["status"])
        return JobRecord(**payload)

    def directory(self, job_id: str) -> Path:
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", job_id) is None:
            raise ValueError("job_id must be a safe local identifier")
        return self._root / job_id

    def read_logs(self, job_id: str) -> tuple[str, str]:
        directory = self.directory(job_id)
        if not directory.is_dir():
            raise FileNotFoundError(f"job not found: {job_id}")
        return (
            (directory / "stdout.log").read_text(encoding="utf-8"),
            (directory / "stderr.log").read_text(encoding="utf-8"),
        )

    def _transition(self, record: JobRecord, status: JobStatus) -> JobRecord:
        allowed = {
            JobStatus.CREATED: JobStatus.VALIDATING,
            JobStatus.VALIDATING: JobStatus.RUNNING,
        }
        if allowed.get(record.status) is not status:
            raise ValueError(f"invalid job transition: {record.status} -> {status}")
        updated = JobRecord(
            **{
                **asdict(record),
                "status": status,
                "started_at": record.started_at
                or (_now() if status is JobStatus.RUNNING else None),
                "job_type": record.job_type,
            }
        )
        self._write(updated)
        self._append_log(record.job_id, "stdout.log", f"{_now()} {status.value}")
        return updated

    def _write(self, record: JobRecord, *, resolved_config: dict[str, Any] | None = None) -> None:
        directory = self._root / record.job_id
        directory.mkdir(parents=True, exist_ok=True)
        payload = asdict(record)
        payload["job_type"] = record.job_type.value
        payload["status"] = record.status.value
        _atomic_json(directory / "status.json", payload)
        _atomic_json(directory / "request.json", record.request)
        resolved_path = directory / "resolved_config.json"
        if resolved_config is not None:
            _atomic_json(resolved_path, resolved_config)
        elif not resolved_path.exists():
            _atomic_json(resolved_path, record.request)
        for name in ("stdout.log", "stderr.log"):
            path = directory / name
            if not path.exists():
                path.touch()

    def _append_log(self, job_id: str, name: str, message: str) -> None:
        path = self._root / job_id / name
        with path.open("a", encoding="utf-8") as handle:
            handle.write(message + "\n")


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _atomic_json(path: Path, payload: object) -> None:
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    os.close(descriptor)
    temporary = Path(name)
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
        )
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()
