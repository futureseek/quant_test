# Binance USDⓈ-M 标准数据契约

**状态：** 已实现基线 v1.0

**更新时间：** 2026-08-22

**对应任务：** `DATA-001`

**上位规划：** [`data-platform-roadmap.md`](data-platform-roadmap.md)

## 1. 实现入口

- `src/quant/data/contracts.py`：五类标准 Schema、唯一键、版本与校验；
- `src/quant/data/paths.py`：永续三层目录和受控文件发现；
- `src/quant/data/quality.py`：带 `schema_version` 的现有质量报告；
- `tests/data/`：合法、非法、精度和目录隔离测试。

下游代码应通过 `quant.data` 的公开导出使用契约，不复制字段列表或自行扫描数据根目录。

## 2. 固定语义

| 项目 | v1.0 口径 |
|---|---|
| 交易所 | `binance` |
| 市场类型 | `perpetual`，复用 `quant.core.MarketType` |
| 标的 | Binance 大写标的，例如 `BTCUSDT` |
| 时间 | `Datetime(us, UTC)`，拒绝 naive datetime |
| 标准周期 | `1m`、`5m`、`15m`、`1h` |
| 市场数值 | Parquet `Decimal(38,18)` |
| Schema 版本 | `1` |
| 质量报告版本 | `1` |
| Dataset Manifest 版本 | `1` |
| Universe Manifest 版本 | `1` |

现有交易记录和绩效输出使用的 6 位小数口径不适用于这里的标准市场事实。

## 3. 五类事实

| 数据类型 | 代码标识 | 唯一键 |
|---|---|---|
| 成交价 K 线 | `trade_klines` | exchange、market_type、symbol、interval、open_time |
| 标记价格 K 线 | `mark_price_klines` | exchange、market_type、symbol、interval、open_time |
| 资金费率 | `funding_rates` | exchange、market_type、symbol、funding_time |
| 合约规则快照 | `instruments` | observed_at、exchange、market_type、symbol |
| Open Interest | `open_interest` | exchange、market_type、symbol、period、timestamp |

标记价格 K 线不包含虚构的成交量字段。资金费率允许为负；价格和交易规则步长必须为正；成交量与 OI 不得为负。

## 4. 目录隔离

正式永续路径只位于：

```text
data/raw/binance/usdm/
data/processed/binance/usdm/
data/metadata/
```

`UsdmDataPaths` 只从受控的 `binance/usdm` 子目录发现原始文件。现有 `data/raw/BTCUSDT/...` 是 legacy 现货回归数据，不属于永续发现范围，不迁移、不覆盖。

## 5. 使用方式

```python
from quant.data import STANDARD_CONTRACTS, StandardDataType, dataframe_from_rows

contract = STANDARD_CONTRACTS[StandardDataType.FUNDING_RATES]
frame = dataframe_from_rows(rows, contract)
```

`dataframe_from_rows` 使用显式 Schema 构造 DataFrame，并检查：

- 字段和 Polars 类型完全一致；
- 无空值；
- 唯一键无重复；
- 交易所、市场、标的和周期合法；
- Decimal 范围符合对应事实语义；
- K 线结束时间晚于开始时间。

## 6. 当前边界

本基线定义标准契约和目录；[`raw-data-sources.md`](raw-data-sources.md) 已实现 `DATA-002` 的真实 Binance 原始来源适配，[`standard-data-normalization.md`](standard-data-normalization.md) 已实现 `DATA-003` 的原始字符串标准化与 Decimal Parquet，[`data-quality-validation.md`](data-quality-validation.md) 已实现 `DATA-004` 的阻断质量报告，[`dataset-manifest-publication.md`](dataset-manifest-publication.md) 已实现 `DATA-005` 的内容哈希身份和原子发布。真实首发、周期聚合与 HistoricalFeed 接入由 `DATA-006`～`DATA-008` 完成。

完整检测：

```powershell
.\.venv\Scripts\python.exe scripts\check_quality.py
```
