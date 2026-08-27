# 内容寻址 Dataset Manifest 与原子发布

**状态：** 已实现基线 v1.0

**更新时间：** 2026-08-27

**对应任务：** `DATA-005`

**上游质量报告：** [`data-quality-validation.md`](data-quality-validation.md)

## 1. 职责边界

DATA-005 将一组通过 DATA-004 的标准分区绑定成不可变内容身份。它不重新下载或转换
行情，也不执行 DATA-006 的 BTCUSDT 真实首发。

实现入口：

- `src/quant/data/dataset_manifest.py`：身份计算、发布、alias 和独立复核；
- `scripts/publish_binance_usdm_dataset.py`：受控发布 CLI；
- `scripts/verify_dataset.py`：按 `dataset_id` 或 alias 独立复核；
- `tests/data/test_dataset_manifest.py`：确定性、篡改和故障注入测试。

## 2. 内容身份

Manifest 中的 `dataset_id` 使用：

```text
sha256:<64 位小写十六进制>
```

参与身份计算的内容：

- Manifest Schema 版本、交易所、市场、标的、周期和月份；
- `universe_id` 与 `verified` 状态；
- K 线覆盖范围；
- 规范排序的分区路径、Parquet SHA-256、行数、事件字段和时间范围；
- 每个 `normalization.json` 的路径与 SHA-256；
- DATA-004 报告路径、SHA-256、状态、阻断数和警告数。

不参与身份计算的内容：

- `dataset_id` 自身；
- 人类可读 alias；
- `created_at`；
- `observation_cutoff`、下载时间和本地绝对路径。

身份内容使用 UTF-8、排序键和无多余空白的规范 JSON 计算。相同内容在不同时间重复发布
得到相同 ID；数据、分区、质量报告或 `universe_id` 改变会得到不同 ID。

## 3. 磁盘布局

Windows 路径不使用 `sha256:` 中的冒号，数据集目录只使用 64 位哈希：

```text
data/metadata/datasets/<64位哈希>/manifest.json
data/metadata/datasets/aliases/<alias>.json
```

alias 只用于选择和展示。alias 映射保存解析后的 `dataset_id`、Manifest 路径和文件哈希；
默认禁止把已有 alias 静默改指向其他数据集。正式运行必须保存解析后的 `dataset_id`。

DATA-005 不复制大体积 Parquet。不可变性由 DATA-003 正常流程拒绝覆盖、Manifest 固定哈希
以及读取前独立复核共同保证；如果文件被外部手工篡改，旧数据集会明确验证失败。

## 4. 发布流程

```text
重新执行当前 DATA-004 校验
  -> 要求 PASSED 且 blocking=0
  -> 重读全部 Parquet 与 normalization.json
  -> 校验 Schema、行数和覆盖并计算 SHA-256
  -> 生成规范身份并计算 dataset_id
  -> staging 写入 Manifest 并重读复核
  -> 原子重命名为 datasets/<hash>/
  -> 独立 verify_dataset 全量复核
  -> 最后原子写 alias
```

发布失败时 staging 被清理；不会出现半成品 verified 目录，也不会提前更新 alias。已存在的
同 ID 目录必须身份一致才可复用。

## 5. Manifest 内容

Manifest v1 记录：

- `dataset_id`、初次发布 alias、创建时间和观察截止时间；
- 市场身份、`universe_id`、状态和覆盖范围；
- 每个标准分区及来源摘要的路径、哈希、行数和时间范围；
- 质量报告的路径、哈希、状态和问题计数。

Manifest 文件自身另计算 SHA-256，供后续回测 `run_manifest.json` 保存。

## 6. 使用方式

发布：

```powershell
.\.venv\Scripts\python.exe scripts\publish_binance_usdm_dataset.py `
  --symbol BTCUSDT --interval 1m --month 2026-07 `
  --universe-id btcusdt_single_v1 --alias btcusdt_2026_07_v1
```

独立复核：

```powershell
.\.venv\Scripts\python.exe scripts\verify_dataset.py --dataset-id sha256:<hash>
.\.venv\Scripts\python.exe scripts\verify_dataset.py --alias btcusdt_2026_07_v1
```

## 7. DATA-005 自动化验收

- 相同内容、不同创建时间重复发布得到相同 ID 并复用；
- alias 改变不改变 ID，`universe_id` 改变会改变 ID；
- 修改合法 Parquet 数值后产生新 ID，旧 Manifest 复核检测哈希变化；
- DATA-004 失败时不创建 verified 数据集；
- 篡改 Manifest 或分区时独立复核明确失败；
- 模拟最终重命名中断时不出现新目录，旧数据集和 alias 保持有效；
- 已有 alias 不会静默切换到不同内容。

BTCUSDT 2026-07 的首次真实 verified 发布、独立命令复核和人工抽样属于 `DATA-006`。
