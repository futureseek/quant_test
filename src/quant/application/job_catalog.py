"""Read-only file-backed task history for the local console."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from quant.application.jobs import JobRecord, JobStatus, JobType


@dataclass(frozen=True, slots=True)
class InvalidJob:
    job_id: str
    reason: str


@dataclass(frozen=True, slots=True)
class JobCatalog:
    jobs: tuple[JobRecord, ...]
    invalid: tuple[InvalidJob, ...]


class JobCatalogService:
    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    def discover(self) -> JobCatalog:
        if not self._root.is_dir():
            return JobCatalog((), ())
        jobs: list[JobRecord] = []
        invalid: list[InvalidJob] = []
        for directory in sorted(self._root.iterdir()):
            if (
                not directory.is_dir()
                or directory.name.startswith(".")
                or directory.name.startswith("request-lock-")
            ):
                continue
            try:
                status = _read_object(directory / "status.json")
                request = _read_object(directory / "request.json")
                if status.get("job_id") != directory.name or status.get("request") != request:
                    raise ValueError("任务身份或请求快照不一致")
                status["job_type"] = JobType(status["job_type"])
                status["status"] = JobStatus(status["status"])
                job = JobRecord(**status)
                _timestamp(job.created_at)
                if job.started_at is not None:
                    _timestamp(job.started_at)
                if job.finished_at is not None:
                    _timestamp(job.finished_at)
                jobs.append(job)
            except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as error:
                invalid.append(InvalidJob(directory.name, str(error)))
        return JobCatalog(
            tuple(sorted(jobs, key=lambda job: (job.created_at, job.job_id), reverse=True)),
            tuple(invalid),
        )


def duration_seconds(job: JobRecord) -> int | None:
    if job.started_at is None or job.finished_at is None:
        return None
    return max(0, int((_timestamp(job.finished_at) - _timestamp(job.started_at)).total_seconds()))


def _read_object(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"任务 JSON 不是对象：{path.name}")
    return payload


def _timestamp(value: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError("任务时间必须是字符串")
    timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if timestamp.tzinfo is None:
        raise ValueError("任务时间缺少时区")
    return timestamp
