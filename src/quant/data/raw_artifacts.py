"""Traceable and atomic publication of immutable raw HTTP artifacts."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import requests

from quant.data.binance import expected_sha256, verify_sha256


@dataclass(frozen=True, slots=True)
class HttpArtifactResponse:
    """Exact response bytes plus the transport facts needed for provenance."""

    url: str
    content: bytes
    status_code: int
    headers: dict[str, str]
    attempt_count: int


class ArtifactFetcher(Protocol):
    def __call__(
        self, url: str, timeout_seconds: float, max_attempts: int
    ) -> HttpArtifactResponse: ...


@dataclass(frozen=True, slots=True)
class RawArtifactResult:
    """A published raw partition or an idempotently reused one."""

    directory: Path
    content_path: Path
    metadata_path: Path
    sha256: str
    reused: bool


def fetch_http_artifact(
    url: str,
    timeout_seconds: float = 30.0,
    max_attempts: int = 3,
) -> HttpArtifactResponse:
    """Fetch public bytes with bounded retries and transport metadata."""
    if max_attempts < 1:
        raise ValueError("max_attempts 必须大于等于 1")
    last_error: requests.RequestException | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            response = requests.get(
                url,
                headers={
                    "User-Agent": "quant-research/0.1",
                    "Accept-Encoding": "identity",
                },
                timeout=(min(timeout_seconds, 15.0), timeout_seconds),
            )
            response.raise_for_status()
            return HttpArtifactResponse(
                url=url,
                content=response.content,
                status_code=response.status_code,
                headers={key.lower(): value for key, value in response.headers.items()},
                attempt_count=attempt,
            )
        except requests.RequestException as error:
            last_error = error
            if attempt < max_attempts:
                time.sleep(min(2 ** (attempt - 1), 8))
    assert last_error is not None
    raise last_error


def publish_archive(
    *,
    destination: Path,
    archive_filename: str,
    source_url: str,
    checksum_url: str,
    observation_cutoff: str,
    inspect_archive: Callable[[bytes], Mapping[str, object]],
    fetcher: ArtifactFetcher = fetch_http_artifact,
    timeout_seconds: float = 30.0,
    max_attempts: int = 3,
    downloaded_at: datetime | None = None,
) -> RawArtifactResult:
    """Verify and atomically publish one checksummed Binance archive."""
    existing = _load_existing(destination, archive_filename)
    if existing is not None:
        _require_existing_source(existing.metadata_path, source_url)
        checksum_path = destination / f"{archive_filename}.CHECKSUM"
        if not checksum_path.is_file():
            raise ValueError(f"原始分区缺少 CHECKSUM，拒绝复用：{destination}")
        contents = existing.content_path.read_bytes()
        verify_sha256(contents, expected_sha256(checksum_path.read_bytes()))
        inspect_archive(contents)
        return existing

    archive_response = fetcher(source_url, timeout_seconds, max_attempts)
    checksum_response = fetcher(checksum_url, timeout_seconds, max_attempts)
    checksum = expected_sha256(checksum_response.content)
    sha256 = verify_sha256(archive_response.content, checksum)
    inspection = dict(inspect_archive(archive_response.content))
    timestamp = _utc_now(downloaded_at)
    metadata = {
        "schema_version": 1,
        "source_type": "binance_public_archive",
        "source_url": source_url,
        "checksum_url": checksum_url,
        "downloaded_at": timestamp.isoformat(),
        "observation_cutoff": observation_cutoff,
        "sha256": sha256,
        "archive_filename": archive_filename,
        "checksum_filename": f"{archive_filename}.CHECKSUM",
        "archive_response": _response_metadata(archive_response),
        "checksum_response": _response_metadata(checksum_response),
        "inspection": inspection,
    }
    files = {
        archive_filename: archive_response.content,
        f"{archive_filename}.CHECKSUM": checksum_response.content,
        "metadata.json": _json_bytes(metadata),
    }
    _atomic_publish(destination, files)
    return RawArtifactResult(
        destination, destination / archive_filename, destination / "metadata.json", sha256, False
    )


def publish_json_snapshot(
    *,
    destination: Path,
    filename: str,
    source_url: str,
    observation_cutoff: str,
    validate_payload: Callable[[Any], Mapping[str, object]],
    fetcher: ArtifactFetcher = fetch_http_artifact,
    timeout_seconds: float = 30.0,
    max_attempts: int = 3,
    downloaded_at: datetime | None = None,
) -> RawArtifactResult:
    """Validate and atomically publish one exact REST JSON response."""
    existing = _load_existing(destination, filename)
    if existing is not None:
        _require_existing_source(existing.metadata_path, source_url)
        try:
            payload = json.loads(existing.content_path.read_bytes())
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError(f"已有 REST 原始响应无效：{destination}") from error
        validate_payload(payload)
        return existing

    response = fetcher(source_url, timeout_seconds, max_attempts)
    try:
        payload = json.loads(response.content)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("REST 响应不是有效 JSON") from error
    inspection = dict(validate_payload(payload))
    sha256 = hashlib.sha256(response.content).hexdigest()
    timestamp = _utc_now(downloaded_at)
    metadata = {
        "schema_version": 1,
        "source_type": "binance_rest_snapshot",
        "source_url": source_url,
        "downloaded_at": timestamp.isoformat(),
        "observation_cutoff": observation_cutoff,
        "sha256": sha256,
        "content_filename": filename,
        "response": _response_metadata(response),
        "inspection": inspection,
    }
    _atomic_publish(
        destination,
        {filename: response.content, "metadata.json": _json_bytes(metadata)},
    )
    return RawArtifactResult(
        destination, destination / filename, destination / "metadata.json", sha256, False
    )


def _load_existing(destination: Path, filename: str) -> RawArtifactResult | None:
    if not destination.exists():
        return None
    content_path = destination / filename
    metadata_path = destination / "metadata.json"
    if not content_path.is_file() or not metadata_path.is_file():
        raise ValueError(f"原始分区已存在但不完整，拒绝覆盖：{destination}")
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        expected = str(metadata["sha256"])
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as error:
        raise ValueError(f"原始分区 metadata 无效，拒绝覆盖：{destination}") from error
    actual = hashlib.sha256(content_path.read_bytes()).hexdigest()
    if actual != expected:
        raise ValueError(f"原始分区内容哈希不一致，拒绝覆盖：{destination}")
    return RawArtifactResult(destination, content_path, metadata_path, actual, True)


def _atomic_publish(destination: Path, files: Mapping[str, bytes]) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{destination.name}.staging-", dir=destination.parent))
    try:
        for filename, contents in files.items():
            (staging / filename).write_bytes(contents)
        if destination.exists():
            raise ValueError(f"目标原始分区已存在，拒绝覆盖：{destination}")
        os.replace(staging, destination)
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def _require_existing_source(metadata_path: Path, source_url: str) -> None:
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    if metadata.get("source_url") != source_url:
        raise ValueError(f"已有原始分区来源不同，拒绝复用：{metadata_path.parent}")


def _response_metadata(response: HttpArtifactResponse) -> dict[str, object]:
    return {
        "status_code": response.status_code,
        "headers": dict(sorted(response.headers.items())),
        "attempt_count": response.attempt_count,
        "retry_count": response.attempt_count - 1,
    }


def _utc_now(value: datetime | None) -> datetime:
    timestamp = datetime.now(UTC) if value is None else value
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("downloaded_at 必须包含 UTC 时区")
    return timestamp.astimezone(UTC)


def _json_bytes(payload: Mapping[str, object]) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
