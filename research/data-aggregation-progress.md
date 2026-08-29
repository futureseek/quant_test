# DATA-007 确定性聚合进度归档

**状态：** `IN_PROGRESS`

**归档日期：** 2026-08-29

## 已完成

- 实现成交价与标记价格 K 线的 UTC 自然边界聚合：`1m -> 5m/15m/1h`；
- OHLC 使用首、高、低、末规则，成交量、成交额、成交笔数和 taker 字段求和；
- 实现批量与逐根共用的 `IncrementalKlineAggregator`；
- 严格要求桶内时间为从自然边界开始的连续 1m 序列，缺少任意分钟时不发布该高周期 Bar；
- 实现派生分区原子发布和幂等复用，每个分区写入 `aggregation.json`；
- 来源摘要记录 DATA-006 `dataset_id`、1m 路径及 SHA-256、输出 SHA-256、行数和完整 Bar 声明；
- 实现 Binance 原生 5m 归档下载器、官方 CHECKSUM 校验和逐字段差异报告；
- 差异报告能区分缺行和字段差异，并以非零退出码阻断验收；
- 自动化测试覆盖 UTC OHLCV、缺失分钟、批量/逐根一致、差异定位、原子幂等发布和原生归档幂等下载。

## 真实派生产物

输入 Dataset：

```text
sha256:570cfbc9cb54946eb62a3361ed3eb631a9a3ac98f10aac9a94205920e4f0b1e8
```

BTCUSDT 2026-07 已从该固定 1m Dataset 原子重建：

| 数据类型 | 5m | 15m | 1h |
|---|---:|---:|---:|
| 成交价 K 线 | 8,928 | 2,976 | 744 |
| 标记价格 K 线 | 8,928 | 2,976 | 744 |

每个周期包含 31 个日分区；每个分区同时包含 `data.parquet` 和 `aggregation.json`。

## 尚未完成的验收

BTCUSDT 2026-07 的 Binance 原生 5m 归档尚未成功取得，因此还没有完成本地 5m 与官方原生 5m 的真实逐字段零差异证明。

2026-08-29 已依次尝试官方归档主域、公共数据 S3 后端和 Futures REST 备用域，三条链路均在 TLS/接收阶段由远端重置。受控下载器未发布半成品，也未生成虚假的通过报告。

## 恢复入口

网络恢复后执行：

```powershell
.\.venv\Scripts\python.exe scripts\download_binance_usdm_native_5m.py `
  --data-root data --symbol BTCUSDT --month 2026-07

.\.venv\Scripts\python.exe scripts\compare_binance_usdm_5m.py `
  data\processed\binance\usdm\klines_5m\BTCUSDT\2026\07 `
  data\raw\binance\usdm\klines\BTCUSDT\5m\2026\07\BTCUSDT-5m-2026-07.zip `
  --symbol BTCUSDT `
  --report data\metadata\quality\binance\usdm\BTCUSDT\2026\07\native-5m-differences.csv
```

只有差异数为 0、全量质量门禁通过并完成人工审阅后，才能将 DATA-007 改为 `DONE`。
