"""下载 Binance 现货月度 K 线并保存为分区 Parquet。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from quant.data.binance import download_month, validate_month  # noqa: E402


def month_range(start: str, end: str) -> list[str]:
    """返回包含端点的 YYYY-MM 月份序列。"""
    validate_month(start)
    validate_month(end)
    start_year, start_month = map(int, start.split("-"))
    end_year, end_month = map(int, end.split("-"))
    if (start_year, start_month) > (end_year, end_month):
        raise ValueError("start-month 不得晚于 end-month")

    months: list[str] = []
    year, month = start_year, start_month
    while (year, month) <= (end_year, end_month):
        months.append(f"{year:04d}-{month:02d}")
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return months


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", required=True, help="交易对，例如 BTCUSDT")
    parser.add_argument("--interval", required=True, help="K 线周期，例如 5m 或 1h")
    parser.add_argument("--start-month", required=True, help="起始月份，YYYY-MM")
    parser.add_argument("--end-month", help="结束月份，默认等于起始月份")
    parser.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "data" / "raw")
    parser.add_argument("--timeout", type=float, default=30.0, help="单个请求超时秒数")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    months = month_range(args.start_month, args.end_month or args.start_month)
    for month in months:
        result = download_month(
            symbol=args.symbol,
            interval=args.interval,
            month=month,
            output_dir=args.output_dir,
            timeout_seconds=args.timeout,
        )
        print(f"已保存 {result.quality.row_count} 行：{result.parquet_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
