"""Build one immutable Binance USD-M market observation and universe proposal."""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from quant.data.universe import (  # noqa: E402
    UniversePolicy,
    build_usdm_universe_observation,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=PROJECT_ROOT / "data")
    parser.add_argument("--policy", type=Path, default=PROJECT_ROOT / "configs/universe.json")
    parser.add_argument(
        "--observed-at",
        help="Optional UTC observation time, for example 2026-09-28T00:00:00Z",
    )
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--max-attempts", type=int, default=3)
    parser.add_argument("--open-interest-workers", type=int, default=12)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    observed_at = _parse_observed_at(args.observed_at)
    policy = UniversePolicy.from_json(args.policy)
    result = build_usdm_universe_observation(
        data_root=args.data_root,
        policy=policy,
        observed_at=observed_at,
        timeout_seconds=args.timeout,
        max_attempts=args.max_attempts,
        open_interest_workers=args.open_interest_workers,
    )
    state = "reused" if result.reused else "published"
    print(f"universe: {state} {result.universe_id}")
    print(f"observed_at: {result.observed_at.isoformat()}")
    print(
        "counts: "
        f"observed={result.observation_count} "
        f"eligible={result.eligible_count} "
        f"watch={result.watch_count} "
        f"excluded={result.excluded_count}"
    )
    print(f"pilot_symbols: {','.join(result.pilot_symbols)}")
    print(f"manifest: {result.manifest_path}")
    print(f"observation: {result.observation_path}")
    print(f"candidates: {result.candidates_path}")
    print(f"pilot_plan: {result.pilot_plan_path}")
    return 0


def _parse_observed_at(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("observed-at 必须是 ISO UTC 时间") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("observed-at 必须包含 UTC 时区")
    return parsed.astimezone(UTC)


if __name__ == "__main__":
    raise SystemExit(main())
