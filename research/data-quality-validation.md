# Binance USDⓈ-M 标准数据质量校验

**状态：** 已实现精简基线 v1.0

**更新时间：** 2026-08-24

**对应任务：** `DATA-004`

**上游数据：** [`standard-data-normalization.md`](standard-data-normalization.md)

## 1. 首版边界

DATA-004 判断 DATA-003 的标准分区是否可以进入后续发布流程，但不生成 `dataset_id`，
也不发布 verified 数据集。首版保留会影响回测正确性的阻断规则，暂缓统计型异常检测、
多标的汇总、UI、自动修复和可配置策略体系。

实现入口：

- `src/quant/data/usdm_quality.py`：规则、结构化报告与内容哈希持久化；
- `scripts/validate_binance_usdm.py`：受控月度校验 CLI；
- `tests/data/test_usdm_quality.py`：正常数据和破坏性失败夹具。

## 2. 规则

| 规则 | 级别 | 首版检查内容 |
|---|---|---|
| `schema_and_nulls` | blocking | DATA-001 Schema、Parquet/摘要可读、无空值 |
| `unique_keys_and_order` | blocking | 分区内唯一键、事件升序、UTC 日期与路径一致 |
| `kline_continuity` | blocking | 整月 1m 无断档、越界或非完整周期 |
| `ohlc_and_quantities` | blocking | OHLC 合法、数量非负、资金费率标记价格为正 |
| `trade_mark_coverage` | blocking | 成交价和标记价格 `open_time` 集合完全一致 |
| `funding_coverage` | blocking | 无重复/乱序，行数与 raw 月度声明、分区摘要一致 |
| `instrument_rules` | blocking | 最新快照是可交易的 USDT 永续规则，步长/限额为正 |
| `instrument_historical_approximation` | warning | 快照晚于研究月份时明确记录后验近似 |

任一 blocking 问题都会把报告状态设为 `FAILED`。warning 会保存在报告中，但不会把
总体状态从 `PASSED` 改为 `FAILED`。

## 3. 报告契约

报告包含：

- `schema_version`、交易所、市场、标的、周期和月份；
- 总体 `PASSED/FAILED`；
- 分区数、各类型行数和时间覆盖；
- blocking/warning 数量；
- 每条规则的结果、消息、数据类型、分区引用和最多 20 个问题时间样本。

报告内容使用 SHA-256 标识并保存为：

```text
data/metadata/quality/binance/usdm/BTCUSDT/YYYY/MM/
  quality-report-{content_hash_prefix}.json
```

相同输入产生相同内容和路径并直接复用；不同结果生成新文件，不覆盖历史质量报告。
生成时间不写入报告，避免非确定字段改变内容身份。

## 4. 使用方式

```powershell
.\.venv\Scripts\python.exe scripts\validate_binance_usdm.py `
  --symbol BTCUSDT --interval 1m --month 2026-07
```

退出码：

- `0`：总体 `PASSED`，允许 DATA-005 继续评估发布；
- `1`：总体 `FAILED`，后续不得生成 verified 数据集。

## 5. 自动化验收

- 删除一个 1m Bar：连续性和成交价/标记价格覆盖失败；
- 复制并打乱 Bar：唯一键与顺序失败；
- 篡改 OHLC 并写入负数量：数值规则失败；
- 删除资金费率：raw 月度行数或 `normalization.json` 摘要失败；
- 写入空值或无效合约状态：Schema/空值和规则可用性失败；
- 合法输入重复运行：同一报告路径首次创建、第二次复用。

## 6. 暂缓项

- 单根收益、成交量和标记价格偏离的统计异常；
- 资金费率 cap、floor 和动态间隔变化分析；
- 多标的质量汇总及可配置 quality policy；
- 页面展示、自动修复和 verified 发布。

其中 verified 发布和不可变 `dataset_id` 已由
[`dataset-manifest-publication.md`](dataset-manifest-publication.md) 的 `DATA-005` 通用机制完成；
首次真实 BTCUSDT 数据集发布由 `DATA-006` 执行。
