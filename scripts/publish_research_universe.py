"""Publish a human-reviewed formal research universe from a completed pilot."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from quant.data.universe import publish_research_universe  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--proposal-universe-id", required=True)
    parser.add_argument("--pilot-summary", type=Path, required=True)
    parser.add_argument("--members", nargs="+", required=True)
    parser.add_argument("--alias", required=True)
    parser.add_argument("--data-root", type=Path, default=PROJECT_ROOT / "data")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    result = publish_research_universe(
        data_root=args.data_root,
        proposal_universe_id=args.proposal_universe_id,
        pilot_summary_path=args.pilot_summary,
        members=tuple(args.members),
        alias=args.alias,
    )
    state = "reused" if result.reused else "published"
    print(f"formal universe: {state} {result.universe_id}")
    print(f"members: {','.join(result.members)}")
    print(f"benchmarks: {','.join(result.benchmark_symbols)}")
    print(f"manifest: {result.manifest_path}")
    print(f"alias: {result.alias_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
