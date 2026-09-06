# 回测使用指南（当前 MVP）

本指南说明如何使用当前的单标的、现货、cash-only CTA 回测闭环。回测负责重放已闭合 K 线、调用策略、模拟订单与成交，并输出可审计的原始记录；绩效统计与归因由后续 reporting 工作流读取这些记录完成。

## 1. 前置条件

- 已安装项目依赖，推荐使用项目虚拟环境：`.venv\\Scripts\\python.exe`。
- legacy 现货回测使用 `data/raw/{SYMBOL}/{interval}/YYYY/MM[/DD]/klines.parquet`；正式数据回放使用已发布的 `dataset_id`。
- 回测标的、周期、合约规则与数据一致；当前配置使用 `BTCUSDT` 现货、`5m` 周期。

## 2. 配置回测任务

编辑 [configs/backtest.json](../configs/backtest.json)。核心字段如下：

```json
{
  "data": {
    "source": "legacy",
    "root": "data/raw",
    "symbol": "BTCUSDT",
    "interval": "5m",
    "start": "202606010000",
    "end": "202606302355"
  },
  "instrument": {
    "symbol": "BTCUSDT",
    "market_type": "spot",
    "price_tick_size": "0.010000",
    "quantity_step": "0.000001",
    "min_quantity": "0.000001",
    "min_notional": "10.000000"
  },
  "strategy": {
    "name": "moving_average",
    "parameters": {
      "fast_window": 20,
      "slow_window": 60,
      "order_quantity": "0.001000"
    }
  }
}
```

正式 Dataset Feed 不扫描目录，配置为：

```json
{
  "data": {
    "source": "dataset",
    "data_root": "data",
    "dataset_id": "sha256:570cfbc9cb54946eb62a3361ed3eb631a9a3ac98f10aac9a94205920e4f0b1e8",
    "symbol": "BTCUSDT",
    "interval": "5m",
    "start": "202607200000",
    "end": "202607312355",
    "warmup_bars": 60
  }
}
```

启动时会独立验证 Manifest、质量报告、原始分区和 DATA-007 派生分区哈希。预热 Bar 会更新历史窗口和特征，但其交易意图不会进入订单流程。

### 时间格式与边界

`data.start` 与 `data.end` 必须为 UTC 的 `YYYYMMDDHHMM`，精确到分钟。例如 `202606260700` 表示 2026-06-26 07:00 UTC。

数据按 K 线的 `open_time` 做闭区间筛选：`start <= open_time <= end`。因此对 5 分钟数据，若需包含某日最后一根 K 线，应写该 K 线的开盘分钟，例如 2026 年 6 月的最后一根为 `202606302355`。

### 交易与风控参数

- `execution.initial_cash`：初始计价币现金。
- `execution.taker_fee_rate`：成交名义金额的手续费率；当前示例为 `0.001000`（0.1%）。
- `execution.slippage_bps`：单边滑点，单位为基点；当前示例为 `5.000000`。
- `risk_config_path`：风控 JSON 路径。当前只支持现货 cash-only，不允许卖空。
- `output.run_id`：本次运行的唯一目录名。默认 `overwrite=false`，已有同名输出目录会拒绝写入；每次新实验应更改 `run_id`。

`instrument` 中的价格 tick、数量步长和最小名义金额会在成交前校验。模拟市价成交在施加滑点后，买入价向上、卖出价向下对齐到价格 tick，保证成交价不违反交易规则。

## 3. 运行回测

在项目根目录执行：

```powershell
.\\.venv\\Scripts\\python.exe scripts\\run_backtest.py --config configs\\backtest.json
```

脚本按配置加载数据、创建策略并运行回测，完成后打印原始记录和 `run_manifest.json` 的路径。

当前 `moving_average` 是用于端到端验收的 long-only 快慢均线交叉策略：策略只使用已收盘 K 线；金叉且空仓时产生入场信号。Intent 默认选择 `immediate_market` 下单算法，在只有 Bar 数据时于订单创建后的首个有效 K 线开盘以对价市价近似成交。配置中的 `stop_loss_pct` 与 `take_profit_pct` 分别为相对于实际入场成交价的止损和止盈百分比；当前基准值均为 `0.100000`（10%）。

策略统一遵循“进入方式 + 退出方式”的成套范式。每个入场信号必须给出对应退出规则；首版为以实际入场成交价计算的固定止损线与止盈线。每根 K 线按退出检查、特征计算、入场信号判断的顺序处理；退出与入场信号可以同时产生，执行层再决定订单的成交、延迟或拒绝。

## 4. 输出与审计

输出目录为 `reports/backtests/{run_id}/`，包含：

| 文件 | 粒度 | 用途 |
| --- | --- | --- |
| `{symbol}_{interval}_Kline.csv` | 每次 `on_bar` 一行 | 记录 OHLCV、K 线时间、`is_warmup` 和特征快照。特征列以 `feature__` 开头。 |
| `traderecord.csv` | 每笔入场交易一行 | 记录入场信号、实际入场价、数量、止损/止盈价和退出结果。退出后回填同一行；回测结束仍持仓时 `status=open`，退出和收益字段为空。 |
| `orderrecord.csv` | 每次订单状态变化一行 | 记录入场、止损、止盈订单的 accepted、filled、rejected 或 expired 状态；用 `trade_id` 与交易记录关联。 |
| `run_manifest.json` | 每轮运行一份 | 固化数据范围、`dataset_id`、Manifest/质量报告/派生分区哈希、预热范围、策略参数和配置哈希；后续绩效更新不读取可能已修改的配置。 |

建议每次回测至少检查：

1. K 线行数是否与所选原始数据的行数一致，且 `bar_open_time` 连续、无重复。
2. `traderecord.csv` 的 `entry_time` 是否为对应信号 K 线后的下一根 K 线开盘；止损/止盈价是否由真实 `entry_price` 按配置比例计算。
3. 每笔 closed 交易是否在 `orderrecord.csv` 中同时有入场与退出的 accepted、filled 记录；若有 rejected，按 `reason` 排查配置或风控。
4. 复算 closed 交易的 `return_rate`；回测内核不计算整体权益、回撤或 Sharpe，后续绩效流程可按需求筛选 `status=closed` 的交易后计算。本项目统一按四舍五入保留 6 位小数。

当前基准运行 `btc_m5_sma_202606_tick_aligned` 已用 2026 年 6 月 BTCUSDT 5 分钟真实数据完成审计：8640 根 K 线、172 笔成交、172 个 accepted / 172 个 filled 订单、0 笔拒单。

## 5. 更新交易绩效

编辑 [configs/performance.json](../configs/performance.json) 中的 `source.run_id`，使其与待分析回测输出目录一致，然后执行：

```powershell
.\.venv\Scripts\python.exe -m quant.performance --config configs\performance.json
```

脚本会读取对应的 `traderecord.csv` 与 `run_manifest.json`，严格校验并将结果写入 `reports/performance/{run_id}/`：`trade_performance.parquet` 为逐笔明细、`performance_summary.parquet` 为单轮汇总、`manifest.json` 记录输入哈希与更新口径。生成目录位于 `reports/`，默认不提交 Git。

绩效更新当前能识别 `long` 与 `short`；兼容旧 `direction=buy/sell` 记录。回测器目前仍为现货 cash-only，因而真实回测样本仅有 long。单笔收益按实际成交价、数量和两侧费用复算；未平仓交易只计数，不进入收益、胜率和持仓期统计。账户权益、回撤、年化指标和 Sharpe 仍不在此 MVP 范围内。

## 6. 当前边界

- 仅支持单标的、单周期、已闭合 Bar、现货 cash-only 与全额市场单模拟。
- Dataset Feed 已对齐成交价、标记价格、资金费率和合约规则；当前现货执行内核只消费成交价，永续记账与资金费结算由 `TRADE-001` 后续接入。
- 不支持部分成交、盘口冲击、限价单、杠杆、空头、资金费率和真实交易所下单。
- 回测输出是交易执行事实；交易级绩效由独立 performance 模块生成 Parquet。可视化仅读取 Parquet，不重复实现计算。
