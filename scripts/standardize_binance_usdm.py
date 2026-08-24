"""Standardize one controlled Binance USD-M raw month into daily Parquet."""

from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from quant.data import standardize_usdm_month


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path("data"))
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--interval", default="1m")
    parser.add_argument("--month", default="2026-07")
    parser.add_argument(
        "--instrument-observation-date",
        type=date.fromisoformat,
        help="指定 YYYY-MM-DD exchangeInfo 快照；默认使用最新快照",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    result = standardize_usdm_month(
        data_root=args.data_root,
        symbol=args.symbol,
        interval=args.interval,
        month=args.month,
        instrument_observation_date=args.instrument_observation_date,
    )
    reused = sum(partition.reused for partition in result.partitions)
    print(
        f"标准化完成：{len(result.partitions)} 个日分区，"
        f"新建 {len(result.partitions) - reused}，复用 {reused}"
    )
    for data_type, count in sorted(result.row_counts.items(), key=lambda item: item[0].value):
        matching = [item for item in result.partitions if item.data_type is data_type]
        minimum = min(item.min_event_time for item in matching)
        maximum = max(item.max_event_time for item in matching)
        print(f"- {data_type.value}: {count} 行，{minimum.isoformat()} -> {maximum.isoformat()}")


if __name__ == "__main__":
    main()
