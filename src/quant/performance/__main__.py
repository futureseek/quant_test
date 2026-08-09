"""绩效更新模块的命令行入口。"""

from __future__ import annotations

import argparse
from pathlib import Path

from quant.performance.config import PerformanceJobConfig
from quant.performance.updater import update_performance


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="根据 traderecord.csv 更新绩效 Parquet。")
    parser.add_argument("--config", type=Path, required=True, help="绩效任务 JSON 配置路径")
    return parser.parse_args()


def main() -> int:
    result = update_performance(PerformanceJobConfig.from_json(parse_args().config))
    for name, path in result.paths.items():
        print(f"{name}: {path}")
    print(
        "trades: "
        f"total={result.trade_count}, closed={result.closed_trade_count}, "
        f"open={result.open_trade_count}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
