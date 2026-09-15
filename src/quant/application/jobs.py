"""File-backed synchronous job lifecycle for the local control console."""

from __future__ import annotations

import json
import os
import tempfile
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
    ) -> JobRecord:
        if not job_id or Path(job_id).name != job_id:
            raise ValueError("job_id must be a non-empty local identifier")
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
        self._write(record)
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
        return record

    def load(self, job_id: str) -> JobRecord:
        path = self._root / job_id / "status.json"
        if not path.is_file():
            raise FileNotFoundError(f"job not found: {job_id}")
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["job_type"] = JobType(payload["job_type"])
        payload["status"] = JobStatus(payload["status"])
        return JobRecord(**payload)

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
        return updated

    def _write(self, record: JobRecord) -> None:
        directory = self._root / record.job_id
        directory.mkdir(parents=True, exist_ok=True)
        payload = asdict(record)
        payload["job_type"] = record.job_type.value
        payload["status"] = record.status.value
        _atomic_json(directory / "status.json", payload)
        _atomic_json(directory / "request.json", record.request)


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
