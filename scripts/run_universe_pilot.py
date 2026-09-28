"""Run or resume the bounded historical pilot for one proposed universe."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from quant.data.universe_pilot import run_universe_pilot  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--universe-id", required=True)
    parser.add_argument("--pilot-plan", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, default=PROJECT_ROOT / "data")
    parser.add_argument("--output-root", type=Path, default=PROJECT_ROOT / "reports/universe")
    parser.add_argument("--symbols", nargs="*")
    parser.add_argument("--months", nargs="*")
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--max-attempts", type=int, default=6)
    parser.add_argument("--inter-item-delay", type=float, default=1.0)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    result = run_universe_pilot(
        data_root=args.data_root,
        universe_id=args.universe_id,
        pilot_plan_path=args.pilot_plan,
        output_root=args.output_root,
        symbols=tuple(args.symbols) if args.symbols else None,
        months=tuple(args.months) if args.months else None,
        download_timeout_seconds=args.timeout,
        download_max_attempts=args.max_attempts,
        inter_item_delay_seconds=args.inter_item_delay,
    )
    print(
        f"pilot {result.status}: success={result.success_count} "
        f"failed={result.failure_count} standard_rows={result.total_standard_rows} "
        f"aggregate_rows={result.total_aggregate_rows}"
    )
    for item in result.results:
        detail = item.error_message or f"standard_rows={item.standard_row_count}"
        print(f"- {item.symbol} {item.month}: {item.status} {detail}")
    print(f"summary: {result.result_path}")
    return 0 if result.failure_count == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
