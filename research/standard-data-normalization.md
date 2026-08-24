# Binance USDⓈ-M 标准数据转换

**状态：** 已实现基线 v1.0

**更新时间：** 2026-08-24

**对应任务：** `DATA-003`

**上位契约：** [`data-contracts.md`](data-contracts.md)

## 1. 实现入口

- `src/quant/data/standardization.py`：五类事实转换、精度/时间边界、日分区和安全写入；
- `src/quant/data/usdm_sources.py`：资金费率 REST 原始响应及月度归档交叉来源；
- `scripts/standardize_binance_usdm.py`：受控单月标准化 CLI；
- `tests/data/test_usdm_standardization.py`：五类 Schema、边界精度和分区幂等测试。

标准化只读取 `data/raw/binance/usdm/`，只写入
`data/processed/binance/usdm/`，不会迁移、修改或覆盖 raw 和 legacy 现货数据。

## 2. 精度与时间

- 原始市场数值必须是字符串，并直接解析为 Python `Decimal`；
- 写入 Parquet 前拒绝超过 `Decimal(38,18)` 的值，不截断、不四舍五入；
- 支持 Binance 毫秒和微秒 Unix 时间戳，统一写为 `Datetime(us, UTC)`；
- K 线将原始末尾 `59.999` 或 `59.999999` 规范为左闭右开结束时间；
- 每个标准 Frame 在写入前和复用时都必须通过 `DATA-001` 的严格契约校验。

资金费率月度归档不包含结算标记价格。标准化使用官方
[`GET /fapi/v1/fundingRate`](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Get-Funding-Rate-History)
响应的 `markPrice`，并要求 REST 与月度归档的事件时间、费率和行数完全一致；不使用同分钟 K 线近似。

Open Interest 已实现官方历史响应字符串到标准 Schema 的转换和测试，但当前不补造
2026-07 历史数据，也不属于受控单月任务的必需输入。

## 3. 分区与来源摘要

标准文件按标准数据类型、标的和 UTC 日期分区；周期包含在 DATA-001 固化的类型目录中：

```text
data/processed/binance/usdm/klines_1m/BTCUSDT/YYYY/MM/DD/data.parquet
data/processed/binance/usdm/mark_price_klines_1m/BTCUSDT/YYYY/MM/DD/data.parquet
data/processed/binance/usdm/funding_rates/BTCUSDT/YYYY/MM/DD/data.parquet
data/processed/binance/usdm/instruments/BTCUSDT/YYYY/MM/DD/data.parquet
```

每个目录同时包含 `normalization.json`，记录：

- 标准 Schema 版本和数据类型；
- 行数、事件时间字段及最小/最大时间；
- 原始相对路径、SHA-256 和 UTC 下载时间。

该文件是分区来源摘要，不是 Dataset Manifest，也不产生 `dataset_id`。标准分区由
[`data-quality-validation.md`](data-quality-validation.md) 执行 DATA-004 质量判定；内容哈希
Dataset Manifest 和 verified 原子发布仍由 `DATA-005` 完成。

## 4. 写入语义

```text
读取并复核 raw SHA-256
  -> 字符串精确转换
  -> DATA-001 Schema 校验
  -> 按 UTC 日期拆分
  -> staging 写入 Parquet 与来源摘要
  -> 将完整目录发布到 processed
```

- 目标不存在时才创建；
- 相同标准事实和来源摘要重跑时直接复用；
- 目标缺文件、Schema 错误或内容不同会明确失败；
- 不会删除、覆盖或合并用户已有分区。

## 5. 使用方式

先确保 DATA-002 原始来源完整，再执行：

```powershell
.\.venv\Scripts\python.exe scripts\download_binance_usdm_raw.py `
  --symbol BTCUSDT --interval 1m --month 2026-07

.\.venv\Scripts\python.exe scripts\standardize_binance_usdm.py `
  --symbol BTCUSDT --interval 1m --month 2026-07
```

## 6. BTCUSDT 2026-07 验收

| 标准事实 | 行数 | 日分区数 |
|---|---:|---:|
| 成交价 1m K 线 | 44,640 | 31 |
| 标记价格 1m K 线 | 44,640 | 31 |
| 资金费率 | 93 | 31 |
| 合约规则快照 | 1 | 1 |

总计 94 个日分区。相同命令第二次执行全部复用；资金费率归档和 REST 的 93 个事件逐条一致。

完整质量门禁：

```powershell
.\.venv\Scripts\python.exe scripts\check_quality.py
```
