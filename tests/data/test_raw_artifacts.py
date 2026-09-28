from __future__ import annotations

import hashlib
import io
import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from quant.data import raw_artifacts
from quant.data.raw_artifacts import (
    HttpArtifactResponse,
    fetch_http_artifact,
    publish_archive,
    publish_json_snapshot,
)


def zip_bytes(filename: str, contents: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(filename, contents)
    return buffer.getvalue()


class FakeFetcher:
    def __init__(self, responses: dict[str, bytes], attempt_count: int = 1) -> None:
        self.responses = responses
        self.attempt_count = attempt_count
        self.calls: list[str] = []

    def __call__(self, url: str, _timeout: float, _max_attempts: int) -> HttpArtifactResponse:
        self.calls.append(url)
        if url not in self.responses:
            raise OSError(f"unexpected URL: {url}")
        return HttpArtifactResponse(
            url=url,
            content=self.responses[url],
            status_code=200,
            headers={"etag": "fixture"},
            attempt_count=self.attempt_count,
        )


class FakeRequestsResponse:
    status_code = 200
    headers = {"ETag": "fixture"}
    content = b"downloaded"

    def raise_for_status(self) -> None:
        return None


def test_http_fetch_retries_and_records_actual_attempt(monkeypatch) -> None:
    attempts = 0

    def fake_get(url, *, headers, timeout):
        nonlocal attempts
        assert url == "https://example.test"
        assert headers["Accept-Encoding"] == "identity"
        assert timeout == (5, 5)
        attempts += 1
        if attempts == 1:
            raise raw_artifacts.requests.ConnectionError("temporary")
        return FakeRequestsResponse()

    monkeypatch.setattr(raw_artifacts.requests, "get", fake_get)
    monkeypatch.setattr(raw_artifacts.time, "sleep", lambda _seconds: None)

    response = fetch_http_artifact("https://example.test", timeout_seconds=5, max_attempts=3)

    assert response.content == b"downloaded"
    assert response.attempt_count == 2
    assert response.headers == {"etag": "fixture"}


def test_archive_publication_preserves_exact_bytes_and_provenance(tmp_path: Path) -> None:
    archive = zip_bytes("data.csv", b"a,b\n1,2\n")
    checksum = f"{hashlib.sha256(archive).hexdigest()}  data.zip\n".encode()
    fetcher = FakeFetcher({"archive": archive, "checksum": checksum}, attempt_count=2)

    result = publish_archive(
        destination=tmp_path / "published",
        archive_filename="data.zip",
        source_url="archive",
        checksum_url="checksum",
        observation_cutoff="2026-07-31T23:59:59.999999+00:00",
        inspect_archive=lambda _contents: {"row_count": 1},
        fetcher=fetcher,
        downloaded_at=datetime(2026, 8, 22, tzinfo=UTC),
    )

    assert result.content_path.read_bytes() == archive
    assert (result.directory / "data.zip.CHECKSUM").read_bytes() == checksum
    metadata = json.loads(result.metadata_path.read_text(encoding="utf-8"))
    assert metadata["sha256"] == hashlib.sha256(archive).hexdigest()
    assert metadata["archive_response"]["retry_count"] == 1
    assert metadata["inspection"] == {"row_count": 1}


def test_archive_publication_is_idempotent_without_refetching(tmp_path: Path) -> None:
    archive = zip_bytes("data.csv", b"a\n1\n")
    checksum = f"{hashlib.sha256(archive).hexdigest()} data.zip\n".encode()
    destination = tmp_path / "published"
    first_fetcher = FakeFetcher({"archive": archive, "checksum": checksum})
    kwargs = {
        "destination": destination,
        "archive_filename": "data.zip",
        "source_url": "archive",
        "checksum_url": "checksum",
        "observation_cutoff": "cutoff",
        "inspect_archive": lambda _contents: {"row_count": 1},
        "downloaded_at": datetime(2026, 8, 22, tzinfo=UTC),
    }
    first = publish_archive(**kwargs, fetcher=first_fetcher)
    fail_fetcher = FakeFetcher({})
    second = publish_archive(**kwargs, fetcher=fail_fetcher)

    assert not first.reused
    assert second.reused
    assert second.sha256 == first.sha256
    assert fail_fetcher.calls == []


def test_checksum_failure_does_not_publish_partition(tmp_path: Path) -> None:
    destination = tmp_path / "published"
    fetcher = FakeFetcher({"archive": b"wrong", "checksum": ("0" * 64).encode()})
    with pytest.raises(ValueError, match="SHA-256 校验失败"):
        publish_archive(
            destination=destination,
            archive_filename="data.zip",
            source_url="archive",
            checksum_url="checksum",
            observation_cutoff="cutoff",
            inspect_archive=lambda _contents: {},
            fetcher=fetcher,
        )
    assert not destination.exists()


def test_invalid_json_does_not_publish_snapshot(tmp_path: Path) -> None:
    destination = tmp_path / "snapshot"
    fetcher = FakeFetcher({"rest": b"not-json"})
    with pytest.raises(ValueError, match="不是有效 JSON"):
        publish_json_snapshot(
            destination=destination,
            filename="response.json",
            source_url="rest",
            observation_cutoff="cutoff",
            validate_payload=lambda _payload: {},
            fetcher=fetcher,
        )
    assert not destination.exists()


def test_existing_corrupt_partition_is_never_overwritten(tmp_path: Path) -> None:
    destination = tmp_path / "published"
    destination.mkdir()
    (destination / "data.zip").write_bytes(b"changed")
    (destination / "metadata.json").write_text('{"sha256":"bad"}', encoding="utf-8")
    with pytest.raises(ValueError, match="哈希不一致"):
        publish_archive(
            destination=destination,
            archive_filename="data.zip",
            source_url="archive",
            checksum_url="checksum",
            observation_cutoff="cutoff",
            inspect_archive=lambda _contents: {},
            fetcher=FakeFetcher({}),
        )


def test_existing_partition_with_different_source_is_not_reused(tmp_path: Path) -> None:
    archive = zip_bytes("data.csv", b"a\n1\n")
    digest = hashlib.sha256(archive).hexdigest()
    destination = tmp_path / "published"
    destination.mkdir()
    (destination / "data.zip").write_bytes(archive)
    (destination / "data.zip.CHECKSUM").write_text(f"{digest} data.zip", encoding="utf-8")
    (destination / "metadata.json").write_text(
        json.dumps({"sha256": digest, "source_url": "old"}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="来源不同"):
        publish_archive(
            destination=destination,
            archive_filename="data.zip",
            source_url="new",
            checksum_url="checksum",
            observation_cutoff="cutoff",
            inspect_archive=lambda _contents: {},
            fetcher=FakeFetcher({}),
        )
