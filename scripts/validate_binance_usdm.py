"""Validate one standardized Binance USD-M month and write a quality report."""

from __future__ import annotations

import argparse
from pathlib import Path

from quant.data import validate_usdm_month


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path("data"))
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--interval", default="1m", choices=["1m"])
    parser.add_argument("--month", default="2026-07")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    result = validate_usdm_month(
        data_root=args.data_root,
        symbol=args.symbol,
        interval=args.interval,
        month=args.month,
    )
    report = result.report
    state = "reused" if result.reused else "created"
    print(
        f"质量校验 {report.status}: blocking={report.blocking_issue_count} "
        f"warnings={report.warning_count} report={state} {result.path}"
    )
    for rule in report.rules:
        state = "PASS"
        if not rule.passed:
            state = "WARN" if rule.severity == "warning" else "FAIL"
        print(f"- {rule.rule_id}: {state} severity={rule.severity} issues={len(rule.issues)}")
    return 0 if report.status == "PASSED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
