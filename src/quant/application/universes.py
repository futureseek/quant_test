"""Read-only discovery of proposed/formal universes and historical pilot status."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import polars as pl

from quant.data.universe import verify_universe_manifest


@dataclass(frozen=True, slots=True)
class UniverseSummary:
    universe_id: str
    status: str
    role: str
    observed_at: str
    policy_id: str
    member_count: int
    benchmark_count: int
    eligible_count: int
    watch_count: int
    excluded_count: int
    insufficient_history_count: int
    manifest_path: Path
    candidates_path: Path


@dataclass(frozen=True, slots=True)
class PilotSummary:
    universe_id: str
    status: str
    success_count: int
    failure_count: int
    total_standard_rows: int
    total_aggregate_rows: int
    results: tuple[dict[str, object], ...]
    path: Path


@dataclass(frozen=True, slots=True)
class UniverseCatalog:
    universes: tuple[UniverseSummary, ...]
    pilots: tuple[PilotSummary, ...]
    invalid: tuple[str, ...]

    @property
    def latest_proposal(self) -> UniverseSummary | None:
        return next((item for item in self.universes if item.status == "PROPOSED"), None)

    @property
    def latest_formal(self) -> UniverseSummary | None:
        return next((item for item in self.universes if item.status == "VERIFIED"), None)

    def pilot_for(self, universe_id: str) -> PilotSummary | None:
        return next((item for item in self.pilots if item.universe_id == universe_id), None)


class UniverseCatalogService:
    def __init__(self, *, data_root: Path, pilot_root: Path) -> None:
        self._data_root = data_root.resolve()
        self._pilot_root = pilot_root.resolve()

    def discover(self) -> UniverseCatalog:
        invalid: list[str] = []
        universes = self._discover_universes(invalid)
        pilots = self._discover_pilots(invalid)
        return UniverseCatalog(universes, pilots, tuple(invalid))

    def candidate_rows(
        self, universe: UniverseSummary, *, limit: int = 100
    ) -> tuple[dict[str, object], ...]:
        if limit < 1:
            raise ValueError("limit 必须大于 0")
        frame = pl.read_parquet(universe.candidates_path)
        preferred = frame.filter(
            pl.col("classification").is_in(["BENCHMARK", "ELIGIBLE", "WATCH"])
        ).sort(
            ["classification", "quote_volume_24h", "symbol"],
            descending=[False, True, False],
            nulls_last=True,
        )
        return tuple(preferred.head(limit).to_dicts())

    def _discover_universes(self, invalid: list[str]) -> tuple[UniverseSummary, ...]:
        root = self._data_root / "metadata" / "universes"
        if not root.is_dir():
            return ()
        results: list[UniverseSummary] = []
        for directory in sorted(root.iterdir()):
            if not directory.is_dir() or directory.name == "aliases":
                continue
            universe_id = f"sha256:{directory.name}"
            try:
                verification = verify_universe_manifest(
                    data_root=self._data_root, universe_id=universe_id
                )
                manifest = _read_object(verification.manifest_path)
                identity = _required_object(manifest, "identity")
                artifacts = _required_object(manifest, "artifacts")
                policy = _required_object(identity, "policy")
                counts = manifest.get("classification_counts", {})
                if not isinstance(counts, dict):
                    raise ValueError("classification_counts 必须是对象")
                candidates = _required_object(artifacts, "candidates")
                candidates_path = self._data_root / _required_string(candidates, "path")
                results.append(
                    UniverseSummary(
                        universe_id=universe_id,
                        status=_required_string(identity, "status"),
                        role=_required_string(identity, "role"),
                        observed_at=_required_string(identity, "observed_at"),
                        policy_id=_required_string(policy, "policy_id"),
                        member_count=verification.member_count,
                        benchmark_count=len(_required_string_list(identity, "benchmark_symbols")),
                        eligible_count=_count(counts, "ELIGIBLE"),
                        watch_count=_count(counts, "WATCH"),
                        excluded_count=_count(counts, "EXCLUDED"),
                        insufficient_history_count=_count(counts, "INSUFFICIENT_HISTORY"),
                        manifest_path=verification.manifest_path,
                        candidates_path=candidates_path,
                    )
                )
            except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as error:
                invalid.append(f"universe {universe_id}: {error}")
        return tuple(
            sorted(results, key=lambda item: (item.observed_at, item.universe_id), reverse=True)
        )

    def _discover_pilots(self, invalid: list[str]) -> tuple[PilotSummary, ...]:
        if not self._pilot_root.is_dir():
            return ()
        results: list[PilotSummary] = []
        for path in sorted(self._pilot_root.glob("*/pilot_summary.json")):
            try:
                payload = _read_object(path)
                raw_results = payload.get("results")
                if not isinstance(raw_results, list) or not all(
                    isinstance(item, dict) for item in raw_results
                ):
                    raise ValueError("pilot results 必须是对象数组")
                results.append(
                    PilotSummary(
                        universe_id=_required_string(payload, "universe_id"),
                        status=_required_string(payload, "status"),
                        success_count=_required_int(payload, "success_count"),
                        failure_count=_required_int(payload, "failure_count"),
                        total_standard_rows=_required_int(payload, "total_standard_rows"),
                        total_aggregate_rows=_required_int(payload, "total_aggregate_rows"),
                        results=tuple(raw_results),
                        path=path,
                    )
                )
            except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as error:
                invalid.append(f"pilot {path.parent.name}: {error}")
        return tuple(sorted(results, key=lambda item: item.universe_id, reverse=True))


def _read_object(path: Path) -> dict[str, object]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"JSON root 必须是对象：{path}")
    return payload


def _required_object(payload: dict[str, object], key: str) -> dict[str, object]:
    value = payload.get(key)
    if not isinstance(value, dict):
        raise ValueError(f"{key} 必须是对象")
    return value


def _required_string(payload: dict[str, object], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{key} 必须是非空字符串")
    return value


def _required_string_list(payload: dict[str, object], key: str) -> list[str]:
    value = payload.get(key)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{key} 必须是字符串数组")
    return value


def _required_int(payload: dict[str, object], key: str) -> int:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{key} 必须是整数")
    return value


def _count(payload: dict[str, object], key: str) -> int:
    value = payload.get(key, 0)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"classification count {key} 必须是整数")
    return value
