# Binance USDⓈ-M 原始来源适配

**状态：** 已实现基线 v1.0

**更新时间：** 2026-08-22

**对应任务：** `DATA-002`

**上位契约：** [`data-contracts.md`](data-contracts.md)

## 1. 职责边界

本实现只获取、校验和留存 Binance 原始事实，不进行 Decimal 标准化，也不写入 `data/processed/`。原始字符串到五类标准 Schema 的转换由 `DATA-003` 完成。

代码入口：

- `src/quant/data/raw_artifacts.py`：HTTP 重试、来源元数据、哈希、原子发布和幂等复用；
- `src/quant/data/usdm_sources.py`：USDⓈ-M URL、ZIP/CSV 结构和 exchangeInfo 适配；
- `scripts/download_binance_usdm_raw.py`：受控单月 CLI；
- `tests/data/test_raw_artifacts.py`、`test_usdm_sources.py`：本地无网络测试。

## 2. 首版来源

| 数据 | 来源 | 原始形式 |
|---|---|---|
| 成交价 1m K 线 | Binance Public Data `futures/um/monthly/klines` | ZIP + CHECKSUM |
| 标记价格 1m K 线 | Binance Public Data `futures/um/monthly/markPriceKlines` | ZIP + CHECKSUM |
| 资金费率 | Binance Public Data `futures/um/monthly/fundingRate` | ZIP + CHECKSUM |
| 合约规则 | `https://fapi.binance.com/fapi/v1/exchangeInfo` | 原始 JSON 快照 |

Open Interest 已有标准契约，但不属于 `DATA-002` 的首个历史来源闭环。

## 3. 本地运行

```powershell
.\.venv\Scripts\python.exe scripts\download_binance_usdm_raw.py `
  --symbol BTCUSDT `
  --interval 1m `
  --month 2026-07
```

下载内容保存到 `data/raw/binance/usdm/` 并被 Git 忽略。仓库只跟踪目录 `.gitkeep`。

每个成功分区包含：

- 原始 ZIP 或 JSON；
- 官方 `.CHECKSUM`（归档来源）；
- `metadata.json`。

元数据记录来源 URL、下载时间、观察截止时间、响应头摘要、请求/重试次数、SHA-256、CSV 文件名、字段和行数。

## 4. 成功与失败语义

发布顺序：

```text
获取精确响应字节
  -> 官方 CHECKSUM / SHA-256
  -> ZIP、文件名、CSV 字段和行宽检查
  -> staging 写入
  -> 原子发布到正式 raw 分区
```

- 任一步失败都不会产生正式分区；
- 已有分区缺文件、哈希不符或来源不同会明确失败，绝不覆盖；
- 已有分区通过哈希、CHECKSUM 和结构复核后直接复用，不重新联网；
- exchangeInfo 是观察日快照，`observed_at` 不代表规则的历史真实生效时间。

## 5. BTCUSDT 2026-07 验收结果

| 原始事实 | 行数 | SHA-256 |
|---|---:|---|
| 成交价 1m K 线 | 44,640 | `f18440bb58f0c7e1ff63cbb906132002877c4914540c8aebab920da6937cff73` |
| 标记价格 1m K 线 | 44,640 | `5bb16a0707eef96d648480ab45943f25b27425154b2ccb881c200cfd51e594ed` |
| 资金费率 | 93 | `e36fcc66f493d7d9ec348c852fc22e9f318c79cf7adae17398a3994ae0adc41e` |
| 2026-08-22 exchangeInfo 快照 | 全量响应 | `ee58f1b2ed57327ce54d3db5bca71bffc922024a2a893cb37434d17e74685369` |

三个归档均通过官方 CHECKSUM。相同命令第二次执行四项均为 `reused`，没有遗留 staging 目录。

## 6. 检测

```powershell
.\.venv\Scripts\python.exe scripts\check_quality.py
```

真实来源验收需要网络；常规自动化测试全部使用本地小型 ZIP/JSON 夹具，不依赖 Binance 可用性。
