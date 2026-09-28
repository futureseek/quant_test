"""Versioned Binance USD-M market observations and research-universe proposals."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from pathlib import Path
from typing import Final
from urllib.parse import urlencode

import polars as pl

from quant.data.contracts import (
    DECIMAL_38_18,
    UNIVERSE_MANIFEST_VERSION,
    UTC_DATETIME,
    SchemaType,
)
from quant.data.paths import UsdmDataPaths
from quant.data.raw_artifacts import ArtifactFetcher, HttpArtifactResponse, fetch_http_artifact

EXCHANGE_INFO_URL: Final = "https://fapi.binance.com/fapi/v1/exchangeInfo"
TICKER_24H_URL: Final = "https://fapi.binance.com/fapi/v1/ticker/24hr"
BOOK_TICKER_URL: Final = "https://fapi.binance.com/fapi/v1/ticker/bookTicker"
PREMIUM_INDEX_URL: Final = "https://fapi.binance.com/fapi/v1/premiumIndex"
OPEN_INTEREST_URL: Final = "https://fapi.binance.com/fapi/v1/openInterest"
_SUPPORTED_SYMBOL_PATTERN: Final = re.compile(r"[A-Z0-9]+")
_UNIVERSE_ALIAS_PATTERN: Final = re.compile(r"[a-z0-9][a-z0-9._-]{0,99}")

UNIVERSE_OBSERVATION_SCHEMA: Final[dict[str, SchemaType]] = {
    "observed_at": UTC_DATETIME,
    "exchange": pl.String,
    "market_type": pl.String,
    "symbol": pl.String,
    "status": pl.String,
    "contract_type": pl.String,
    "onboard_date": UTC_DATETIME,
    "base_asset": pl.String,
    "quote_asset": pl.String,
    "margin_asset": pl.String,
    "price_tick": DECIMAL_38_18,
    "quantity_step": DECIMAL_38_18,
    "min_quantity": DECIMAL_38_18,
    "min_notional": DECIMAL_38_18,
    "mark_price": DECIMAL_38_18,
    "last_funding_rate": DECIMAL_38_18,
    "next_funding_time": UTC_DATETIME,
    "quote_volume_24h": DECIMAL_38_18,
    "trade_count_24h": pl.Int64,
    "high_price_24h": DECIMAL_38_18,
    "low_price_24h": DECIMAL_38_18,
    "range_bps_24h": DECIMAL_38_18,
    "bid_price": DECIMAL_38_18,
    "ask_price": DECIMAL_38_18,
    "spread_bps": DECIMAL_38_18,
    "open_interest_quantity": DECIMAL_38_18,
    "open_interest_value": DECIMAL_38_18,
    "minimum_order_notional": DECIMAL_38_18,
    "supported_order_types": pl.List(pl.String),
    "raw_observation_sha256": pl.String,
}

UNIVERSE_CANDIDATE_SCHEMA: Final[dict[str, SchemaType]] = {
    "observed_at": UTC_DATETIME,
    "symbol": pl.String,
    "classification": pl.String,
    "benchmark": pl.Boolean,
    "reasons": pl.List(pl.String),
    "listing_days": pl.Int64,
    "quote_volume_24h": DECIMAL_38_18,
    "spread_bps": DECIMAL_38_18,
    "range_bps_24h": DECIMAL_38_18,
    "last_funding_rate": DECIMAL_38_18,
    "open_interest_value": DECIMAL_38_18,
    "minimum_order_notional": DECIMAL_38_18,
}


class CandidateClassification(StrEnum):
    """Transparent research-universe classifications."""

    BENCHMARK = "BENCHMARK"
    ELIGIBLE = "ELIGIBLE"
    WATCH = "WATCH"
    EXCLUDED = "EXCLUDED"
    INSUFFICIENT_HISTORY = "INSUFFICIENT_HISTORY"


@dataclass(frozen=True, slots=True)
class UniversePolicy:
    """Explicit exploration thresholds; none are hidden in scoring code."""

    policy_id: str
    min_listing_days: int
    min_quote_volume_24h: Decimal
    max_spread_bps: Decimal
    min_range_bps_24h: Decimal
    max_abs_funding_rate: Decimal
    min_open_interest_value: Decimal
    max_minimum_order_notional: Decimal
    pilot_symbol_count: int
    pilot_month_count: int
    min_successful_pilot_months: int
    benchmark_symbols: tuple[str, ...] = ("BTCUSDT",)

    def __post_init__(self) -> None:
        if not self.policy_id or self.policy_id.lower() != self.policy_id:
            raise ValueError("policy_id 必须是非空小写标识符")
        if self.min_listing_days < 0:
            raise ValueError("min_listing_days 不能小于 0")
        for name in (
            "min_quote_volume_24h",
            "max_spread_bps",
            "min_range_bps_24h",
            "max_abs_funding_rate",
            "min_open_interest_value",
            "max_minimum_order_notional",
        ):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} 不能小于 0")
        if self.pilot_symbol_count < 1 or self.pilot_month_count < 1:
            raise ValueError("pilot_symbol_count 和 pilot_month_count 必须大于 0")
        if not 1 <= self.min_successful_pilot_months <= self.pilot_month_count:
            raise ValueError("min_successful_pilot_months 必须在 1 和 pilot_month_count 之间")
        if not self.benchmark_symbols:
            raise ValueError("至少需要一个 benchmark symbol")
        if any(
            symbol != symbol.upper() or not symbol.endswith("USDT")
            for symbol in self.benchmark_symbols
        ):
            raise ValueError("benchmark_symbols 必须是大写 USDT 标的")

    @classmethod
    def from_json(cls, path: Path) -> UniversePolicy:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("Universe policy 必须是 JSON 对象")
        return cls(
            policy_id=_required_string(payload, "policy_id"),
            min_listing_days=_required_int(payload, "min_listing_days"),
            min_quote_volume_24h=_required_decimal(payload, "min_quote_volume_24h"),
            max_spread_bps=_required_decimal(payload, "max_spread_bps"),
            min_range_bps_24h=_required_decimal(payload, "min_range_bps_24h"),
            max_abs_funding_rate=_required_decimal(payload, "max_abs_funding_rate"),
            min_open_interest_value=_required_decimal(payload, "min_open_interest_value"),
            max_minimum_order_notional=_required_decimal(payload, "max_minimum_order_notional"),
            pilot_symbol_count=_required_int(payload, "pilot_symbol_count"),
            pilot_month_count=_required_int(payload, "pilot_month_count"),
            min_successful_pilot_months=_required_int(payload, "min_successful_pilot_months"),
            benchmark_symbols=tuple(_required_string_list(payload, "benchmark_symbols")),
        )

    def identity_payload(self) -> dict[str, object]:
        return {
            "policy_id": self.policy_id,
            "min_listing_days": self.min_listing_days,
            "min_quote_volume_24h": str(self.min_quote_volume_24h),
            "max_spread_bps": str(self.max_spread_bps),
            "min_range_bps_24h": str(self.min_range_bps_24h),
            "max_abs_funding_rate": str(self.max_abs_funding_rate),
            "min_open_interest_value": str(self.min_open_interest_value),
            "max_minimum_order_notional": str(self.max_minimum_order_notional),
            "pilot_symbol_count": self.pilot_symbol_count,
            "pilot_month_count": self.pilot_month_count,
            "min_successful_pilot_months": self.min_successful_pilot_months,
            "benchmark_symbols": list(self.benchmark_symbols),
        }


@dataclass(frozen=True, slots=True)
class UniverseObservationResult:
    """Published observation, candidate analysis and proposed universe manifest."""

    universe_id: str
    observed_at: datetime
    raw_directory: Path
    observation_path: Path
    candidates_path: Path
    pilot_plan_path: Path
    manifest_path: Path
    observation_count: int
    eligible_count: int
    watch_count: int
    excluded_count: int
    pilot_symbols: tuple[str, ...]
    reused: bool


@dataclass(frozen=True, slots=True)
class UniverseVerificationResult:
    universe_id: str
    manifest_path: Path
    observation_count: int
    candidate_count: int
    member_count: int


@dataclass(frozen=True, slots=True)
class ResearchUniversePublicationResult:
    universe_id: str
    manifest_path: Path
    alias_path: Path
    members: tuple[str, ...]
    benchmark_symbols: tuple[str, ...]
    reused: bool


@dataclass(frozen=True, slots=True)
class _RawBundle:
    directory: Path
    observed_at: datetime
    observation_sha256: str
    source_hashes: dict[str, str]
    reused: bool


def build_usdm_universe_observation(
    *,
    data_root: Path,
    policy: UniversePolicy,
    observed_at: datetime | None = None,
    fetcher: ArtifactFetcher = fetch_http_artifact,
    timeout_seconds: float = 30.0,
    max_attempts: int = 3,
    open_interest_workers: int = 12,
) -> UniverseObservationResult:
    """Fetch, normalize, classify and publish one immutable market observation."""
    observed = _require_utc(datetime.now(UTC) if observed_at is None else observed_at)
    observed = observed.replace(microsecond=0)
    paths = UsdmDataPaths(data_root.resolve())
    paths.initialize()
    raw = _publish_raw_observation(
        paths=paths,
        observed_at=observed,
        fetcher=fetcher,
        timeout_seconds=timeout_seconds,
        max_attempts=max_attempts,
        open_interest_workers=open_interest_workers,
    )
    observation = normalize_universe_observation(raw.directory, raw)
    candidates = classify_universe_candidates(observation, policy)
    pilot_plan = build_pilot_plan(candidates, policy, observed)
    return _publish_universe_outputs(
        paths=paths,
        raw=raw,
        policy=policy,
        observation=observation,
        candidates=candidates,
        pilot_plan=pilot_plan,
    )


def normalize_universe_observation(raw_directory: Path, raw: _RawBundle) -> pl.DataFrame:
    """Join exact REST snapshots into a deterministic cross-sectional market frame."""
    exchange_info = _read_json(raw_directory / "exchangeInfo.json")
    tickers = _indexed_payload(_read_json(raw_directory / "ticker24hr.json"), "ticker24hr")
    books = _indexed_payload(_read_json(raw_directory / "bookTicker.json"), "bookTicker")
    premiums = _indexed_payload(_read_json(raw_directory / "premiumIndex.json"), "premiumIndex")
    if not isinstance(exchange_info, dict) or not isinstance(exchange_info.get("symbols"), list):
        raise ValueError("exchangeInfo 缺少 symbols 数组")

    rows: list[dict[str, object]] = []
    for item in exchange_info["symbols"]:
        if not isinstance(item, dict):
            raise ValueError("exchangeInfo symbols 项必须是对象")
        if item.get("contractType") != "PERPETUAL":
            continue
        if item.get("quoteAsset") != "USDT" or item.get("marginAsset") != "USDT":
            continue
        symbol = _required_string(item, "symbol")
        filters = item.get("filters")
        if not isinstance(filters, list):
            raise ValueError(f"{symbol} filters 必须是数组")
        by_type = {
            value["filterType"]: value
            for value in filters
            if isinstance(value, dict) and isinstance(value.get("filterType"), str)
        }
        price_filter = _required_filter(by_type, "PRICE_FILTER", symbol)
        lot_filter = _required_filter(by_type, "LOT_SIZE", symbol)
        notional_filter = by_type.get("MIN_NOTIONAL") or by_type.get("NOTIONAL")
        if notional_filter is None:
            raise ValueError(f"{symbol} 缺少 MIN_NOTIONAL/NOTIONAL filter")
        ticker = tickers.get(symbol)
        book = books.get(symbol)
        premium = premiums.get(symbol)
        oi_path = raw_directory / "open_interest" / f"{symbol}.json"
        open_interest = _read_json(oi_path) if oi_path.is_file() else None

        mark_price = _optional_decimal(premium, "markPrice")
        min_quantity = _required_decimal(lot_filter, "minQty")
        min_notional = _required_decimal_value(
            notional_filter.get("notional", notional_filter.get("minNotional")),
            "minNotional",
        )
        bid = _optional_decimal(book, "bidPrice")
        ask = _optional_decimal(book, "askPrice")
        high = _optional_decimal(ticker, "highPrice")
        low = _optional_decimal(ticker, "lowPrice")
        open_interest_quantity = _optional_decimal(open_interest, "openInterest")
        row = {
            "observed_at": raw.observed_at,
            "exchange": "binance",
            "market_type": "perpetual",
            "symbol": symbol,
            "status": _required_string(item, "status"),
            "contract_type": "PERPETUAL",
            "onboard_date": _epoch_milliseconds(item.get("onboardDate"), "onboardDate"),
            "base_asset": _required_string(item, "baseAsset"),
            "quote_asset": "USDT",
            "margin_asset": "USDT",
            "price_tick": _required_decimal(price_filter, "tickSize"),
            "quantity_step": _required_decimal(lot_filter, "stepSize"),
            "min_quantity": min_quantity,
            "min_notional": min_notional,
            "mark_price": mark_price,
            "last_funding_rate": _optional_decimal(premium, "lastFundingRate"),
            "next_funding_time": _optional_epoch_milliseconds(premium, "nextFundingTime"),
            "quote_volume_24h": _optional_decimal(ticker, "quoteVolume"),
            "trade_count_24h": _optional_int(ticker, "count"),
            "high_price_24h": high,
            "low_price_24h": low,
            "range_bps_24h": _range_bps(high, low),
            "bid_price": bid,
            "ask_price": ask,
            "spread_bps": _spread_bps(bid, ask),
            "open_interest_quantity": open_interest_quantity,
            "open_interest_value": _multiply_optional(open_interest_quantity, mark_price),
            "minimum_order_notional": max(
                min_notional,
                min_quantity * mark_price if mark_price is not None else min_notional,
            ),
            "supported_order_types": _required_string_list(item, "orderTypes"),
            "raw_observation_sha256": raw.observation_sha256,
        }
        rows.append(row)
    frame = pl.DataFrame(rows, schema=UNIVERSE_OBSERVATION_SCHEMA, strict=True).sort("symbol")
    if frame.is_empty():
        raise ValueError("观察快照没有 USDⓈ-M 永续合约")
    if frame.get_column("symbol").n_unique() != frame.height:
        raise ValueError("观察快照包含重复 symbol")
    return frame


def classify_universe_candidates(observation: pl.DataFrame, policy: UniversePolicy) -> pl.DataFrame:
    """Classify symbols with explicit thresholds and human-readable reason codes."""
    if dict(observation.schema) != UNIVERSE_OBSERVATION_SCHEMA:
        raise ValueError("Universe observation schema 不匹配")
    rows: list[dict[str, object]] = []
    benchmarks = set(policy.benchmark_symbols)
    for item in observation.iter_rows(named=True):
        symbol = str(item["symbol"])
        observed_at = item["observed_at"]
        onboard_date = item["onboard_date"]
        if not isinstance(observed_at, datetime) or not isinstance(onboard_date, datetime):
            raise ValueError("观察时间和上市时间必须是 datetime")
        listing_days = max(0, (observed_at.date() - onboard_date.date()).days)
        hard_reasons: list[str] = []
        watch_reasons: list[str] = []
        if _SUPPORTED_SYMBOL_PATTERN.fullmatch(symbol) is None:
            hard_reasons.append("unsupported_symbol_identifier")
        if item["status"] != "TRADING":
            hard_reasons.append("not_trading")
        quote_volume = _decimal_or_none(item["quote_volume_24h"])
        spread = _decimal_or_none(item["spread_bps"])
        price_range = _decimal_or_none(item["range_bps_24h"])
        funding = _decimal_or_none(item["last_funding_rate"])
        open_interest = _decimal_or_none(item["open_interest_value"])
        minimum_order = _decimal_or_none(item["minimum_order_notional"])
        if quote_volume is None or quote_volume < policy.min_quote_volume_24h:
            hard_reasons.append("insufficient_quote_volume")
        if spread is None or spread > policy.max_spread_bps:
            hard_reasons.append("spread_too_wide")
        if open_interest is None or open_interest < policy.min_open_interest_value:
            hard_reasons.append("insufficient_open_interest")
        if minimum_order is None or minimum_order > policy.max_minimum_order_notional:
            hard_reasons.append("minimum_order_too_large")
        if price_range is None or price_range < policy.min_range_bps_24h:
            watch_reasons.append("low_observed_range")
        if funding is None or abs(funding) > policy.max_abs_funding_rate:
            watch_reasons.append("extreme_or_missing_funding")

        if symbol in benchmarks:
            classification = CandidateClassification.BENCHMARK
            reasons = ["system_benchmark", *hard_reasons, *watch_reasons]
        elif hard_reasons:
            classification = CandidateClassification.EXCLUDED
            reasons = hard_reasons + watch_reasons
        elif listing_days < policy.min_listing_days:
            classification = CandidateClassification.INSUFFICIENT_HISTORY
            reasons = ["insufficient_listing_history", *watch_reasons]
        elif watch_reasons:
            classification = CandidateClassification.WATCH
            reasons = watch_reasons
        else:
            classification = CandidateClassification.ELIGIBLE
            reasons = ["meets_exploration_policy"]
        rows.append(
            {
                "observed_at": observed_at,
                "symbol": symbol,
                "classification": classification.value,
                "benchmark": symbol in benchmarks,
                "reasons": reasons,
                "listing_days": listing_days,
                "quote_volume_24h": quote_volume,
                "spread_bps": spread,
                "range_bps_24h": price_range,
                "last_funding_rate": funding,
                "open_interest_value": open_interest,
                "minimum_order_notional": minimum_order,
            }
        )
    return pl.DataFrame(rows, schema=UNIVERSE_CANDIDATE_SCHEMA, strict=True).sort(
        ["classification", "quote_volume_24h", "symbol"],
        descending=[False, True, False],
        nulls_last=True,
    )


def build_pilot_plan(
    candidates: pl.DataFrame, policy: UniversePolicy, observed_at: datetime
) -> dict[str, object]:
    """Build a bounded pilot plan without downloading historical archives automatically."""
    if dict(candidates.schema) != UNIVERSE_CANDIDATE_SCHEMA:
        raise ValueError("Universe candidate schema 不匹配")
    eligible = candidates.filter(pl.col("classification") == CandidateClassification.ELIGIBLE.value)
    selected = eligible.sort("quote_volume_24h", descending=True, nulls_last=True).head(
        policy.pilot_symbol_count
    )
    candidate_symbols = [str(value) for value in selected.get_column("symbol").to_list()]
    symbols = list(dict.fromkeys([*policy.benchmark_symbols, *candidate_symbols]))
    return {
        "schema_version": 1,
        "status": "PLANNED",
        "observed_at": _iso(observed_at),
        "policy_id": policy.policy_id,
        "symbols": symbols,
        "candidate_symbols": candidate_symbols,
        "benchmark_symbols": list(policy.benchmark_symbols),
        "months": _previous_complete_months(observed_at, policy.pilot_month_count),
        "min_successful_months": policy.min_successful_pilot_months,
        "data_types": [
            "trade_klines_1m",
            "mark_price_klines_1m",
            "funding_rates",
            "instruments",
            "derived_5m_15m_1h",
        ],
        "requires_human_confirmation": True,
    }


def verify_universe_manifest(*, data_root: Path, universe_id: str) -> UniverseVerificationResult:
    """Independently verify one proposed research-universe publication."""
    if not universe_id.startswith("sha256:") or len(universe_id) != 71:
        raise ValueError("universe_id 格式无效")
    digest = universe_id.removeprefix("sha256:")
    manifest_path = (
        UsdmDataPaths(data_root.resolve()).metadata_directory("universes")
        / digest
        / "manifest.json"
    )
    payload = _read_json(manifest_path)
    if not isinstance(payload, dict):
        raise ValueError("Universe Manifest 必须是 JSON 对象")
    identity = payload.get("identity")
    if not isinstance(identity, dict):
        raise ValueError("Universe Manifest 缺少 identity")
    recalculated = "sha256:" + _canonical_sha256(identity)
    if recalculated != universe_id or payload.get("universe_id") != universe_id:
        raise ValueError("Universe Manifest 内容身份不一致")
    artifacts = payload.get("artifacts")
    if not isinstance(artifacts, dict):
        raise ValueError("Universe Manifest 缺少 artifacts")
    verified: dict[str, tuple[Path, int]] = {}
    required_artifacts = ["observation", "candidates", "pilot_plan"]
    if "pilot_summary" in artifacts:
        required_artifacts.append("pilot_summary")
    for name in required_artifacts:
        item = artifacts.get(name)
        if not isinstance(item, dict):
            raise ValueError(f"Universe Manifest 缺少 {name} artifact")
        relative = _required_string(item, "path")
        path = data_root.resolve() / relative
        if not path.is_file():
            raise ValueError(f"Universe artifact 不存在：{path}")
        if _sha256_file(path) != _required_string(item, "sha256"):
            raise ValueError(f"Universe artifact 哈希不一致：{path}")
        verified[name] = (path, _required_int(item, "row_count"))
    observation = pl.read_parquet(verified["observation"][0])
    candidates = pl.read_parquet(verified["candidates"][0])
    if observation.height != verified["observation"][1]:
        raise ValueError("Universe observation 行数不一致")
    if candidates.height != verified["candidates"][1]:
        raise ValueError("Universe candidates 行数不一致")
    members = identity.get("members")
    if not isinstance(members, list) or not all(isinstance(value, str) for value in members):
        raise ValueError("Universe identity members 无效")
    return UniverseVerificationResult(
        universe_id=universe_id,
        manifest_path=manifest_path,
        observation_count=observation.height,
        candidate_count=candidates.height,
        member_count=len(members),
    )


def publish_research_universe(
    *,
    data_root: Path,
    proposal_universe_id: str,
    pilot_summary_path: Path,
    members: Sequence[str],
    alias: str,
) -> ResearchUniversePublicationResult:
    """Publish a human-reviewed formal universe after real pilot validation."""
    root = data_root.resolve()
    proposal_verification = verify_universe_manifest(
        data_root=root, universe_id=proposal_universe_id
    )
    proposal = _read_json(proposal_verification.manifest_path)
    if not isinstance(proposal, dict):
        raise ValueError("proposal Universe Manifest 必须是对象")
    proposal_identity = proposal.get("identity")
    proposal_artifacts = proposal.get("artifacts")
    if not isinstance(proposal_identity, dict) or not isinstance(proposal_artifacts, dict):
        raise ValueError("proposal Universe Manifest 不完整")
    if proposal_identity.get("status") != "PROPOSED":
        raise ValueError("来源 Universe 必须是 PROPOSED")
    candidates_path = _artifact_path(root, proposal_artifacts, "candidates")
    pilot_plan_path = _artifact_path(root, proposal_artifacts, "pilot_plan")
    candidates = pl.read_parquet(candidates_path)
    pilot_plan = _read_json(pilot_plan_path)
    pilot_summary = _read_json(pilot_summary_path.resolve())
    if not isinstance(pilot_plan, dict) or not isinstance(pilot_summary, dict):
        raise ValueError("pilot plan 和 summary 必须是 JSON 对象")
    if pilot_summary.get("universe_id") != proposal_universe_id:
        raise ValueError("pilot summary 的 universe_id 与 proposal 不一致")
    required_successes = _required_int(pilot_plan, "min_successful_months")
    eligible = set(
        candidates.filter(pl.col("classification") == CandidateClassification.ELIGIBLE.value)
        .get_column("symbol")
        .to_list()
    )
    selected = tuple(sorted(set(members)))
    if not selected:
        raise ValueError("正式研究白名单不能为空")
    invalid = sorted(set(selected).difference(eligible))
    if invalid:
        raise ValueError(f"正式成员必须来自 ELIGIBLE：{invalid}")
    pilot_successes = _pilot_success_counts(pilot_summary)
    insufficient = {
        symbol: pilot_successes.get(symbol, 0)
        for symbol in selected
        if pilot_successes.get(symbol, 0) < required_successes
    }
    if insufficient:
        raise ValueError(f"正式成员试采集成功月份不足：{insufficient}")
    normalized_alias = _validate_universe_alias(alias)
    benchmarks_raw = proposal_identity.get("benchmark_symbols")
    if not isinstance(benchmarks_raw, list) or not all(
        isinstance(value, str) for value in benchmarks_raw
    ):
        raise ValueError("proposal benchmark_symbols 无效")
    benchmarks = tuple(sorted(benchmarks_raw))
    pilot_summary_bytes = pilot_summary_path.resolve().read_bytes()
    pilot_summary_sha256 = hashlib.sha256(pilot_summary_bytes).hexdigest()
    identity = {
        "schema_version": UNIVERSE_MANIFEST_VERSION,
        "status": "VERIFIED",
        "role": "formal_research",
        "source_proposal_universe_id": proposal_universe_id,
        "observed_at": proposal_identity.get("observed_at"),
        "policy": proposal_identity.get("policy"),
        "members": list(selected),
        "benchmark_symbols": list(benchmarks),
        "required_successful_pilot_months": required_successes,
        "pilot_success_counts": {symbol: pilot_successes[symbol] for symbol in selected},
        "pilot_summary_sha256": pilot_summary_sha256,
    }
    universe_id = "sha256:" + _canonical_sha256(identity)
    digest = universe_id.removeprefix("sha256:")
    directory = UsdmDataPaths(root).metadata_directory("universes") / digest
    manifest_path = directory / "manifest.json"
    artifacts = dict(proposal_artifacts)
    formal_summary_path = directory / "pilot_summary.json"
    artifacts["pilot_summary"] = {
        "path": formal_summary_path.relative_to(root).as_posix(),
        "sha256": pilot_summary_sha256,
        "byte_size": len(pilot_summary_bytes),
        "row_count": 1,
    }
    manifest = {
        "schema_version": UNIVERSE_MANIFEST_VERSION,
        "universe_id": universe_id,
        "created_at": _iso(datetime.now(UTC)),
        "identity": identity,
        "artifacts": artifacts,
        "source_hashes": proposal.get("source_hashes", {}),
        "classification_counts": proposal.get("classification_counts", {}),
    }
    reused = False
    if manifest_path.exists():
        existing = _read_json(manifest_path)
        if not isinstance(existing, dict) or existing.get("identity") != identity:
            raise ValueError(f"正式 Universe Manifest 已存在但内容冲突：{directory}")
        reused = True
    else:
        _atomic_publish_directory(
            directory,
            {
                "manifest.json": _json_bytes(manifest),
                "pilot_summary.json": pilot_summary_bytes,
            },
        )
    verify_universe_manifest(data_root=root, universe_id=universe_id)
    alias_path = (
        UsdmDataPaths(root).metadata_directory("universes") / "aliases" / f"{normalized_alias}.json"
    )
    alias_payload = {
        "schema_version": 1,
        "alias": normalized_alias,
        "universe_id": universe_id,
        "role": "formal_research",
    }
    if alias_path.exists():
        existing_alias = _read_json(alias_path)
        if existing_alias != alias_payload:
            raise ValueError(f"Universe alias 已存在且指向不同内容：{normalized_alias}")
    else:
        alias_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = alias_path.with_suffix(".tmp")
        temporary.write_bytes(_json_bytes(alias_payload))
        os.replace(temporary, alias_path)
    return ResearchUniversePublicationResult(
        universe_id=universe_id,
        manifest_path=manifest_path,
        alias_path=alias_path,
        members=selected,
        benchmark_symbols=benchmarks,
        reused=reused,
    )


def _publish_raw_observation(
    *,
    paths: UsdmDataPaths,
    observed_at: datetime,
    fetcher: ArtifactFetcher,
    timeout_seconds: float,
    max_attempts: int,
    open_interest_workers: int,
) -> _RawBundle:
    if open_interest_workers < 1 or open_interest_workers > 32:
        raise ValueError("open_interest_workers 必须在 1 到 32 之间")
    relative = Path(observed_at.strftime("%Y/%m/%d/%H%M%SZ"))
    destination = paths.raw_universe_observations_root / relative
    if destination.exists():
        return _load_raw_bundle(destination, reused=True)

    responses: dict[str, tuple[str, HttpArtifactResponse]] = {}
    for filename, url in (
        ("exchangeInfo.json", EXCHANGE_INFO_URL),
        ("ticker24hr.json", TICKER_24H_URL),
        ("bookTicker.json", BOOK_TICKER_URL),
        ("premiumIndex.json", PREMIUM_INDEX_URL),
    ):
        response = fetcher(url, timeout_seconds, max_attempts)
        _require_success(response)
        _read_json_bytes(response.content, filename)
        responses[filename] = (url, response)

    exchange_info = _read_json_bytes(responses["exchangeInfo.json"][1].content, "exchangeInfo")
    symbols = _active_usdt_perpetual_symbols(exchange_info)

    def fetch_open_interest(symbol: str) -> tuple[str, str, HttpArtifactResponse]:
        query = urlencode({"symbol": symbol})
        url = f"{OPEN_INTEREST_URL}?{query}"
        response = fetcher(url, timeout_seconds, max_attempts)
        _require_success(response)
        payload = _read_json_bytes(response.content, f"openInterest {symbol}")
        if not isinstance(payload, dict) or payload.get("symbol") != symbol:
            raise ValueError(f"openInterest 响应标的不匹配：{symbol}")
        return symbol, url, response

    open_interest_results: dict[str, tuple[str, HttpArtifactResponse]] = {}
    with ThreadPoolExecutor(max_workers=min(open_interest_workers, len(symbols))) as executor:
        futures = {executor.submit(fetch_open_interest, symbol): symbol for symbol in symbols}
        for future in as_completed(futures):
            symbol, url, response = future.result()
            open_interest_results[symbol] = (url, response)
    for symbol in symbols:
        url, response = open_interest_results[symbol]
        responses[f"open_interest/{symbol}.json"] = (url, response)

    sources: list[dict[str, object]] = []
    files: dict[str, bytes] = {}
    for filename, (url, response) in sorted(responses.items()):
        digest = hashlib.sha256(response.content).hexdigest()
        files[filename] = response.content
        sources.append(
            {
                "filename": filename,
                "url": url,
                "sha256": digest,
                "status_code": response.status_code,
                "attempt_count": response.attempt_count,
            }
        )
    observation_sha256 = _canonical_sha256({"observed_at": _iso(observed_at), "sources": sources})
    raw_manifest = {
        "schema_version": 1,
        "observed_at": _iso(observed_at),
        "observation_sha256": observation_sha256,
        "source_count": len(sources),
        "open_interest_symbol_count": len(symbols),
        "sources": sources,
    }
    files["raw_manifest.json"] = _json_bytes(raw_manifest)
    _atomic_publish_directory(destination, files)
    return _load_raw_bundle(destination, reused=False)


def _load_raw_bundle(directory: Path, *, reused: bool) -> _RawBundle:
    manifest_path = directory / "raw_manifest.json"
    payload = _read_json(manifest_path)
    if not isinstance(payload, dict) or not isinstance(payload.get("sources"), list):
        raise ValueError(f"Universe raw manifest 无效：{manifest_path}")
    source_hashes: dict[str, str] = {}
    for item in payload["sources"]:
        if not isinstance(item, dict):
            raise ValueError("Universe raw source 必须是对象")
        filename = _required_string(item, "filename")
        expected = _required_string(item, "sha256")
        path = directory / filename
        if not path.is_file() or _sha256_file(path) != expected:
            raise ValueError(f"Universe raw source 哈希不一致：{path}")
        source_hashes[filename] = expected
    observed_at = _parse_iso(_required_string(payload, "observed_at"))
    expected_observation = _canonical_sha256(
        {
            "observed_at": _iso(observed_at),
            "sources": payload["sources"],
        }
    )
    observation_sha256 = _required_string(payload, "observation_sha256")
    if expected_observation != observation_sha256:
        raise ValueError("Universe raw observation identity 不一致")
    return _RawBundle(
        directory=directory,
        observed_at=observed_at,
        observation_sha256=observation_sha256,
        source_hashes=source_hashes,
        reused=reused,
    )


def _publish_universe_outputs(
    *,
    paths: UsdmDataPaths,
    raw: _RawBundle,
    policy: UniversePolicy,
    observation: pl.DataFrame,
    candidates: pl.DataFrame,
    pilot_plan: dict[str, object],
) -> UniverseObservationResult:
    relative = Path(raw.observed_at.strftime("%Y/%m/%d/%H%M%SZ"))
    destination = paths.processed_universe_observations_root / relative / policy.policy_id
    observation_bytes = _parquet_bytes(observation)
    candidates_bytes = _parquet_bytes(candidates)
    pilot_bytes = _json_bytes(pilot_plan)
    files = {
        "market_snapshot.parquet": observation_bytes,
        "candidate_summary.parquet": candidates_bytes,
        "pilot_plan.json": pilot_bytes,
    }
    if destination.exists():
        for filename, contents in files.items():
            path = destination / filename
            if not path.is_file() or path.read_bytes() != contents:
                raise ValueError(f"Universe processed observation 已存在但内容冲突：{destination}")
    else:
        _atomic_publish_directory(destination, files)

    eligible_rows = candidates.filter(
        pl.col("classification") == CandidateClassification.ELIGIBLE.value
    )
    members = sorted(str(value) for value in eligible_rows.get_column("symbol").to_list())
    benchmark_symbols = sorted(policy.benchmark_symbols)
    identity = {
        "schema_version": UNIVERSE_MANIFEST_VERSION,
        "status": "PROPOSED",
        "role": "exploration",
        "observed_at": _iso(raw.observed_at),
        "raw_observation_sha256": raw.observation_sha256,
        "policy": policy.identity_payload(),
        "members": members,
        "benchmark_symbols": benchmark_symbols,
        "candidate_classifications_sha256": hashlib.sha256(candidates_bytes).hexdigest(),
        "pilot_plan_sha256": hashlib.sha256(pilot_bytes).hexdigest(),
    }
    universe_id = "sha256:" + _canonical_sha256(identity)
    digest = universe_id.removeprefix("sha256:")
    manifest_path = paths.metadata_directory("universes") / digest / "manifest.json"
    artifacts = {
        "observation": _artifact_payload(
            paths.data_root, destination / "market_snapshot.parquet", observation.height
        ),
        "candidates": _artifact_payload(
            paths.data_root, destination / "candidate_summary.parquet", candidates.height
        ),
        "pilot_plan": _artifact_payload(paths.data_root, destination / "pilot_plan.json", 1),
    }
    manifest = {
        "schema_version": UNIVERSE_MANIFEST_VERSION,
        "universe_id": universe_id,
        "created_at": _iso(datetime.now(UTC)),
        "identity": identity,
        "artifacts": artifacts,
        "source_hashes": dict(sorted(raw.source_hashes.items())),
        "classification_counts": _classification_counts(candidates),
    }
    reused = raw.reused
    if manifest_path.exists():
        existing = _read_json(manifest_path)
        if not isinstance(existing, dict) or existing.get("identity") != identity:
            raise ValueError(f"Universe Manifest 已存在但内容冲突：{manifest_path.parent}")
        reused = True
    else:
        _atomic_publish_directory(manifest_path.parent, {"manifest.json": _json_bytes(manifest)})
    verification = verify_universe_manifest(data_root=paths.data_root, universe_id=universe_id)
    counts = _classification_counts(candidates)
    pilot_symbols = pilot_plan.get("symbols")
    if not isinstance(pilot_symbols, list) or not all(
        isinstance(value, str) for value in pilot_symbols
    ):
        raise ValueError("pilot plan symbols 无效")
    return UniverseObservationResult(
        universe_id=verification.universe_id,
        observed_at=raw.observed_at,
        raw_directory=raw.directory,
        observation_path=destination / "market_snapshot.parquet",
        candidates_path=destination / "candidate_summary.parquet",
        pilot_plan_path=destination / "pilot_plan.json",
        manifest_path=verification.manifest_path,
        observation_count=verification.observation_count,
        eligible_count=counts.get(CandidateClassification.ELIGIBLE.value, 0),
        watch_count=counts.get(CandidateClassification.WATCH.value, 0),
        excluded_count=counts.get(CandidateClassification.EXCLUDED.value, 0),
        pilot_symbols=tuple(pilot_symbols),
        reused=reused,
    )


def _active_usdt_perpetual_symbols(payload: object) -> tuple[str, ...]:
    if not isinstance(payload, dict) or not isinstance(payload.get("symbols"), list):
        raise ValueError("exchangeInfo 缺少 symbols 数组")
    symbols = {
        _required_string(item, "symbol")
        for item in payload["symbols"]
        if isinstance(item, dict)
        and item.get("contractType") == "PERPETUAL"
        and item.get("quoteAsset") == "USDT"
        and item.get("marginAsset") == "USDT"
        and item.get("status") == "TRADING"
    }
    if not symbols:
        raise ValueError("exchangeInfo 没有活动 USDⓈ-M 永续合约")
    return tuple(sorted(symbols))


def _indexed_payload(payload: object, name: str) -> dict[str, dict[str, object]]:
    if not isinstance(payload, list):
        raise ValueError(f"{name} 必须是数组")
    result: dict[str, dict[str, object]] = {}
    for item in payload:
        if not isinstance(item, dict):
            raise ValueError(f"{name} 项必须是对象")
        symbol = _required_string(item, "symbol")
        if symbol in result:
            raise ValueError(f"{name} 包含重复标的：{symbol}")
        result[symbol] = item
    return result


def _required_filter(
    filters: Mapping[str, dict[str, object]], name: str, symbol: str
) -> dict[str, object]:
    value = filters.get(name)
    if value is None:
        raise ValueError(f"{symbol} 缺少 {name} filter")
    return value


def _required_string(payload: Mapping[str, object], field: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} 必须是非空字符串")
    return value


def _required_string_list(payload: Mapping[str, object], field: str) -> list[str]:
    value = payload.get(field)
    if not isinstance(value, list) or not value or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{field} 必须是非空字符串数组")
    return list(value)


def _required_int(payload: Mapping[str, object], field: str) -> int:
    value = payload.get(field)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field} 必须是整数")
    return value


def _required_decimal(payload: Mapping[str, object], field: str) -> Decimal:
    return _required_decimal_value(payload.get(field), field)


def _required_decimal_value(value: object, field: str) -> Decimal:
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        raise ValueError(f"{field} 必须是 Decimal 字符串")
    try:
        decimal = Decimal(str(value))
    except InvalidOperation as error:
        raise ValueError(f"{field} 不是有效 Decimal") from error
    if not decimal.is_finite():
        raise ValueError(f"{field} 必须是有限 Decimal")
    return decimal


def _optional_decimal(payload: object, field: str) -> Decimal | None:
    if not isinstance(payload, dict) or field not in payload:
        return None
    value = payload.get(field)
    if value in (None, ""):
        return None
    return _required_decimal_value(value, field)


def _optional_int(payload: object, field: str) -> int | None:
    if not isinstance(payload, dict) or field not in payload:
        return None
    value = payload.get(field)
    if isinstance(value, bool):
        raise ValueError(f"{field} 必须是整数")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    raise ValueError(f"{field} 必须是整数")


def _epoch_milliseconds(value: object, field: str) -> datetime:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field} 必须是毫秒时间戳")
    return datetime.fromtimestamp(value / 1000, tz=UTC)


def _optional_epoch_milliseconds(payload: object, field: str) -> datetime | None:
    if not isinstance(payload, dict):
        return None
    value = payload.get(field)
    if value in (None, 0):
        return None
    return _epoch_milliseconds(value, field)


def _spread_bps(bid: Decimal | None, ask: Decimal | None) -> Decimal | None:
    if bid is None or ask is None or bid <= 0 or ask < bid:
        return None
    midpoint = (bid + ask) / Decimal(2)
    return (ask - bid) / midpoint * Decimal(10000)


def _range_bps(high: Decimal | None, low: Decimal | None) -> Decimal | None:
    if high is None or low is None or low <= 0 or high < low:
        return None
    return (high - low) / low * Decimal(10000)


def _multiply_optional(left: Decimal | None, right: Decimal | None) -> Decimal | None:
    return None if left is None or right is None else left * right


def _decimal_or_none(value: object) -> Decimal | None:
    if value is None:
        return None
    if not isinstance(value, Decimal):
        raise ValueError("候选指标必须是 Decimal 或 null")
    return value


def _previous_complete_months(observed_at: datetime, count: int) -> list[str]:
    year = observed_at.year
    month = observed_at.month - 1
    months: list[str] = []
    for _ in range(count):
        if month == 0:
            year -= 1
            month = 12
        months.append(f"{year:04d}-{month:02d}")
        month -= 1
    return list(reversed(months))


def _classification_counts(candidates: pl.DataFrame) -> dict[str, int]:
    grouped = candidates.group_by("classification").len()
    return {str(item["classification"]): int(item["len"]) for item in grouped.iter_rows(named=True)}


def _artifact_payload(data_root: Path, path: Path, row_count: int) -> dict[str, object]:
    return {
        "path": path.relative_to(data_root.resolve()).as_posix(),
        "sha256": _sha256_file(path),
        "byte_size": path.stat().st_size,
        "row_count": row_count,
    }


def _artifact_path(data_root: Path, artifacts: Mapping[str, object], name: str) -> Path:
    item = artifacts.get(name)
    if not isinstance(item, dict):
        raise ValueError(f"Universe Manifest 缺少 {name} artifact")
    relative = _required_string(item, "path")
    path = data_root / relative
    if not path.is_file() or _sha256_file(path) != _required_string(item, "sha256"):
        raise ValueError(f"Universe artifact 无效：{path}")
    return path


def _pilot_success_counts(payload: Mapping[str, object]) -> dict[str, int]:
    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        raise ValueError("pilot summary 缺少 results")
    counts: dict[str, int] = {}
    for item in raw_results:
        if not isinstance(item, dict):
            raise ValueError("pilot result 必须是对象")
        symbol = _required_string(item, "symbol")
        status = _required_string(item, "status")
        if status == "SUCCESS":
            counts[symbol] = counts.get(symbol, 0) + 1
    return counts


def _validate_universe_alias(alias: str) -> str:
    normalized = alias.lower()
    if _UNIVERSE_ALIAS_PATTERN.fullmatch(normalized) is None:
        raise ValueError("Universe alias 格式无效")
    return normalized


def _parquet_bytes(frame: pl.DataFrame) -> bytes:
    with tempfile.NamedTemporaryFile(suffix=".parquet", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        frame.write_parquet(temporary)
        return temporary.read_bytes()
    finally:
        temporary.unlink(missing_ok=True)


def _atomic_publish_directory(destination: Path, files: Mapping[str, bytes]) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{destination.name}.staging-", dir=destination.parent))
    try:
        for filename, contents in files.items():
            path = staging / filename
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(contents)
        if destination.exists():
            raise ValueError(f"目标目录已存在，拒绝覆盖：{destination}")
        os.replace(staging, destination)
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def _require_success(response: HttpArtifactResponse) -> None:
    if response.status_code != 200:
        raise ValueError(f"Binance REST 返回非 200 状态：{response.status_code}")


def _read_json(path: Path) -> object:
    try:
        return json.loads(path.read_bytes())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"JSON 文件无效：{path}") from error


def _read_json_bytes(contents: bytes, name: str) -> object:
    try:
        return json.loads(contents)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"{name} 响应不是有效 JSON") from error


def _json_bytes(payload: object) -> bytes:
    rendered = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, default=str)
    return (rendered + "\n").encode()


def _canonical_sha256(payload: object) -> str:
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _require_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("observed_at 必须包含 UTC 时区")
    return value.astimezone(UTC)


def _iso(value: datetime) -> str:
    return _require_utc(value).isoformat().replace("+00:00", "Z")


def _parse_iso(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"UTC 时间格式无效：{value}") from error
    return _require_utc(parsed)
