"""下载 Binance 现货单日 K 线并保存为分区 Parquet。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from quant.data.binance import download_day  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", required=True, help="交易对，例如 BTCUSDT")
    parser.add_argument("--interval", required=True, help="K 线周期，例如 5m 或 1h")
    parser.add_argument("--date", required=True, help="完整交易日，YYYY-MM-DD")
    parser.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "data" / "raw")
    parser.add_argument("--timeout", type=float, default=30.0, help="单个请求超时秒数")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    result = download_day(
        symbol=args.symbol,
        interval=args.interval,
        trading_day=args.date,
        output_dir=args.output_dir,
        timeout_seconds=args.timeout,
    )
    print(f"已保存 {result.quality.row_count} 行：{result.parquet_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
