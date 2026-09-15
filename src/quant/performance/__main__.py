"""绩效更新模块的命令行入口。"""

from __future__ import annotations

import argparse
from pathlib import Path

from quant.application import PerformanceApplicationService, PerformanceRequest


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="根据 traderecord.csv 更新绩效 Parquet。")
    parser.add_argument("--config", type=Path, required=True, help="绩效任务 JSON 配置路径")
    return parser.parse_args()


def main() -> int:
    result = PerformanceApplicationService().update(PerformanceRequest(parse_args().config))
    if not result.success:
        print(f"{result.error_code}: {result.error_message}")
        return 1
    for name, path in result.artifacts.items():
        print(f"{name}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
