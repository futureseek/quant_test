# 数据与运行时特征：平台规划

**状态：** 已确认基线 v1.0
**更新时间：** 2026-08-16
**适用范围：** Binance USDⓈ-M 永续历史数据、每日更新、周期聚合、白名单、实时行情，以及策略运行时特征的职责边界
**上位规划：** `research/project-roadmap.md`

## 1. 目标

数据平台为短周期永续合约研究提供可信、可复现、可增量更新的市场事实，并向历史回测、实时模拟盘和未来实盘提供相同语义的行情事件。

第一阶段以个人本地开发所需的简单度为约束，继续使用文件系统、Parquet 和 DuckDB/Polars，不引入 Kafka、独立时序数据库、分布式计算或特征服务。

平台主链路为：

```text
Binance 原始来源
    ↓ 下载 / 接收 / 校验
原始事实与来源元数据
    ↓ 标准化 / 质量检查
1m 标准市场事实
    ↓ 确定性周期聚合
5m / 15m / 1h 标准行情
    ↓ 历史回放或实时推送
策略 on_bar
    ↓ 运行时计算特征并产生意图
本次运行的 K 线 + 特征审计记录
```

数据平台的成功标准不是“下载到文件”，而是任一正式回测均能明确回答：使用了哪个交易所、市场、白名单、数据版本、分区版本、质量报告和时间范围。

## 2. 已确认决策

| 项目 | 决策 |
|---|---|
| 交易所与市场 | Binance USDⓈ-M 永续合约 |
| 主事实周期 | 1 分钟 |
| 策略首个周期 | 本地从 1m 聚合的 5m；同时支持确定性生成 15m、1h |
| 核心历史数据 | 成交价 1m K 线、标记价格 1m K 线、资金费率事件、合约规则快照 |
| 前向积累数据 | 5m Open Interest，从系统上线时开始保存，不阻塞首个两年趋势策略 |
| 原生 5m | 只作为本地 1m→5m 聚合的对照校验源，不作为正式主事实 |
| 原始文件 | 保存 Binance ZIP、CHECKSUM 或等价原始响应及哈希 |
| 数值单位 | 合约市场事实保留交易所精度；USDT 是账户及价值口径 |
| 标准事实精度 | 原始层保留字符串/原始文件；标准 Parquet 使用 Decimal(38,18) |
| 数据集身份 | 内容哈希形成不可变 `dataset_id`，同时保留人类可读别名 |
| 特征持久化 | 不建立独立特征数据集或特征平台 |
| 特征生成 | 策略在 `on_bar` 中按当时可见数据增量计算，随本次运行 K 线记录持久化 |
| 历史白名单 | 固定、有版本；探索白名单与模拟盘前向跟踪白名单分离 |
| 初始验收 | `BTCUSDT`、2026-07 单标的单月闭环 |
| 初始研究区间 | 下载 2024-07-01 至 2026-07-31；正式研究从 2024-08-01 开始 |
| 更新方式 | 本地每日人工启动，成功后原子发布新数据集版本 |

## 3. 职责与非职责

### 3.1 数据平台负责

- 获取 Binance 历史归档、REST 与 WebSocket 市场数据；
- 原始来源、下载时间、源地址和 SHA-256 的可追溯留存；
- 统一字段、UTC 时间、数值精度、市场类型和合约标识；
- 校验重复、乱序、时间断档、OHLC 关系、非完整周期和跨来源冲突；
- 将标准 1m 事实确定性聚合为 5m、15m 和 1h；
- 保存资金费率、Open Interest 和合约规则快照；
- 发布不可变的 Dataset Manifest 和质量报告；
- 管理回测、模拟盘和实盘候选白名单版本；
- 向历史和实时运行器提供同语义的标准市场事件；
- 实时断线后的缺口检测、REST 补洞和行情状态恢复。

### 3.2 策略与运行平台负责

- 选择指标、窗口和特征组合；
- 在 `on_bar` 中只基于当前及过去数据计算特征；
- 管理特征预热和策略私有状态；
- 将本次运行实际使用的特征交给运行记录器；
- 根据特征产生完整的进入和退出意图；
- 在回测、模拟盘和实盘中复用同一特征计算实现。

### 3.3 数据平台不负责

- 产生 long/short 观点；
- 决定下单数量、杠杆或止盈止损；
- 管理订单、持仓、账户或损益；
- 建立公共特征 Parquet、特征数据库或特征发布任务；
- 在每日数据更新中自动运行回测或绩效计算；
- 判断某个策略是否达到实盘门槛。

## 4. 当前能力与主要差距

当前项目已经具备 Binance 现货月度/日度 K 线下载、CHECKSUM 校验、基础 OHLCV 检查、Parquet 保存和单标的历史回放。该能力属于现货 MVP，仍有以下差距：

- 数据源路径和模型固定为现货，尚未支持 USDⓈ-M；
- 只采集成交价 K 线，没有标记价格、资金费率、OI 和合约规则版本；
- 市场数值先转换为 `Float64`，不适合作为低价山寨币的正式精确事实；
- 质量检查没有校验时间断档、周期完整性和跨来源内容冲突；
- 月度和日度重叠时静默保留最后一行，无法复现源文件修订前的数据版本；
- 回测通过目录扫描选择数据，没有绑定不可变 `dataset_id`；
- 历史 Feed 只支持单标的、单周期；
- 没有实时行情、接收时间、数据新鲜度、断线补洞和恢复机制；
- 没有有版本的永续研究白名单。

旧现货数据继续作为 legacy 回归数据保留，不删除、不覆盖，也不在本阶段强制迁移。

## 5. 数据范围与优先级

### 5.1 首阶段必需数据

#### 成交价 K 线

Binance USDⓈ-M `/fapi/v1/klines` 对应的 1m K 线是策略信号、成交模拟和成交量特征的主事实。标准字段至少包括：

```text
exchange, market_type, symbol, interval,
open_time, close_time,
open, high, low, close,
volume, quote_volume, trade_count,
taker_buy_base_volume, taker_buy_quote_volume
```

唯一键为：

```text
(exchange, market_type, symbol, interval, open_time)
```

#### 标记价格 K 线

1m 标记价格 K 线用于永续风险语义和保护性触发研究：

```text
exchange, market_type, symbol, interval,
open_time, close_time,
open, high, low, close
```

标记价格 K 线没有真实成交量，不用 `volume=0` 伪造成交价 K 线。

目标交易口径为：策略信号和模拟成交基于合约成交价格；保护性止损默认由标记价格触发；最终成交仍使用可交易市场价格并计入滑点。精确事件顺序由交易平台规划最终定义。

#### 资金费率事件

```text
exchange, market_type, symbol,
funding_time, funding_rate, mark_price, rate_type
```

资金费只在持仓跨越真实 `funding_time` 时发生，不平均分摊到每根 K 线，也不假设所有合约永远使用 8 小时间隔。资金费率间隔及上限可能按合约调整，应保存可获得的 `fundingIntervalHours`、cap 和 floor 快照。

#### 合约规则快照

```text
observed_at, exchange, market_type, symbol,
status, contract_type, onboard_date,
base_asset, quote_asset, margin_asset,
price_tick, quantity_step, min_quantity, min_notional,
supported_order_types, raw_snapshot_sha256
```

`observed_at` 仅表示我们观察到该规则的时间，不伪装为交易所规则的真实生效时间。对历史快照开始前的回测，如只能使用当前规则近似，必须在运行清单中明确标记。

### 5.2 从现在开始积累的数据

5m Open Interest 标准字段为：

```text
exchange, market_type, symbol, period, timestamp,
open_interest_quantity, open_interest_value
```

Binance 官方 OI 历史接口只提供最近约一个月，因此从数据平台上线起每日增量保存。第一套两年趋势/突破策略不依赖 OI，不为两年前的缺失值造数；未来使用 OI 的策略必须接受较短的可靠研究区间。

模拟盘阶段还需接入实时标记价格和最优买一卖一 `BookTicker`，但首个历史事实阶段不需要全量历史盘口。

### 5.3 暂缓数据

- 全量 Trades 或 AggTrades 历史；
- 完整订单簿和深度回放；
- 强平订单；
- Top Trader 多空比例；
- 多交易所行情；
- 新闻、社交和链上数据。

这些数据待明确策略假设或成交建模需要后再增加，不能阻塞第一条可靠 5m 永续研究链路。

## 6. 存储分层与目录

采用原始事实、标准事实和元数据三层，不建立 `data/features/`：

```text
data/
├── raw/
│   └── binance/usdm/
│       ├── klines/
│       ├── mark_price_klines/
│       ├── funding_rates/
│       ├── open_interest/
│       └── exchange_info/
├── processed/
│   └── binance/usdm/
│       ├── klines_1m/
│       ├── klines_5m/
│       ├── klines_15m/
│       ├── klines_1h/
│       ├── mark_price_klines_1m/
│       ├── mark_price_klines_5m/
│       ├── funding_rates/
│       ├── open_interest_5m/
│       └── instruments/
└── metadata/
    ├── datasets/
    ├── quality/
    └── universes/
```

`processed` 中的 5m/15m/1h 是可复用的标准市场数据，不包含任何策略特征。它们可以为读取性能物化，但必须由 1m 主事实确定性重建。

策略运行产物仍保存到运行目录，例如：

```text
reports/backtests/{run_id}/{symbol}_M5_Kline.csv
```

该 CSV 包含本次实际推送的 K 线及策略当时计算的特征，不属于数据平台标准事实，也不能被下一次回测当作行情输入。

大体积 ZIP、Parquet 和运行结果默认由 Git 忽略，不提交仓库；仓库只提交代码、配置模板、Schema、文档和小型测试夹具。

## 7. 精度与时间语义

### 7.1 数值精度

- 原始层保留 Binance 原始字符串或原始文件；
- 标准事实的价格、数量、成交额、费率使用可精确往返的 Parquet Decimal，初始目标为 `Decimal(38,18)`；
- 合约订单和账本按照对应 `price_tick`、`quantity_step` 对齐；
- 统计型指标内部允许使用 `Float64`，但必须通过历史/实时一致性测试；
- 项目已有的“保留小数点后 6 位”适用于交易记录、收益率、绩效输出及特征审计展示，不适用于原始市场价格和数量。

低价山寨币可能需要超过 6 位小数。市场事实不得为了展示方便而提前截断。

### 7.2 标准周期

标准层使用左闭右开区间：

```text
[open_time, close_time)
```

例如 08:00 的 1m K 线标准化为：

```text
open_time  = 08:00:00 UTC
close_time = 08:01:00 UTC
```

Binance 原始 `08:00:59.999` 或等价微秒时间仍保存在原始层。策略只能在标准 `close_time` 到达且 K 线确认闭合后看到该 Bar。

## 8. 1m 到高周期的聚合口径

1m 是唯一主事实；5m、15m 和 1h 均由平台统一聚合。以 5m 为例：

```text
open                  = 第 1 根 1m 的 open
high                  = 5 根 1m 的 high 最大值
low                   = 5 根 1m 的 low 最小值
close                 = 第 5 根 1m 的 close
volume                = 5 根 1m volume 之和
quote_volume          = 5 根 1m quote_volume 之和
trade_count           = 5 根 1m trade_count 之和
taker_buy_base_volume = 5 根对应字段之和
taker_buy_quote_volume= 5 根对应字段之和
```

标记价格高周期只聚合 OHLC。

周期边界统一以 UTC 对齐。任一窗口缺少所需 1m 时：

- 不填造零成交 K 线；
- 不生成可正常交易的高周期 Bar；
- 在质量报告中记录窗口和缺失分钟；
- 历史正式数据集默认阻止发布；
- 实时运行先暂停受影响标的新开仓，完成补洞和状态重建后再恢复。

抽取指定区间的 Binance 原生 5m 与本地聚合结果逐字段比较。原生 5m 是校验源，不是正式回测输入；不一致时生成差异报告，不能静默选择其中一方。

## 9. 原始归档、分区版本与 Dataset Manifest

### 9.1 原始归档

历史归档保存 ZIP、CHECKSUM、源 URL、下载时间和实际 SHA-256。REST 原始响应保存请求范围、响应哈希和采集时间。原始事实只追加，不在原路径覆盖。

当相同逻辑分区出现新的源 SHA-256 时，视为新的分区版本。旧分区继续保留，确保已完成实验仍可复现。

### 9.2 日度与月度重叠

- 已完整发布的历史月份优先使用校验通过的月度归档；
- 当前未完成月份使用日度归档；
- 月度归档发布后，与已有日度标准数据逐行比较；
- 完全一致才允许新的 Dataset Manifest 切换到月度分区；
- 不一致时生成差异报告，不能用“最后加载的文件”静默覆盖；
- 已发布的旧数据集继续引用其原分区，不随新下载自动变化。

### 9.3 不可变数据集清单

正式回测通过 `dataset_id` 绑定一份不可变清单，而不是扫描目录读取“当前最新文件”。Manifest 至少包含：

```json
{
  "schema_version": 1,
  "dataset_id": "sha256:ab12cd...",
  "alias": "usdm_research_2024_2026_v1",
  "created_at": "2026-08-12T00:00:00Z",
  "observation_cutoff": "2026-08-11T23:59:59Z",
  "universe_id": "usdm_research_v1",
  "status": "verified",
  "coverage": {
    "start": "2024-07-01T00:00:00Z",
    "end": "2026-07-31T23:59:59Z"
  },
  "partitions": [
    {
      "path": "data/processed/.../part.parquet",
      "sha256": "...",
      "row_count": 44640
    }
  ],
  "quality_report": "data/metadata/quality/...json"
}
```

`dataset_id` 由规范化 Manifest 内容及其引用分区的内容哈希确定；人类可读 `alias` 只用于选择和展示，不能作为内容身份。Manifest 文件本身也计算哈希并写入回测 `run_manifest.json`。相同输入重复发布应得到相同的数据内容身份；生成时间、下载时间等非确定字段不参与身份计算。

### 9.4 Provisional 与 Verified

- **provisional：** 来自 REST 或实时流，用于最新模拟行情衔接和断线补洞；
- **verified：** 来自 Binance 公共归档且通过官方 CHECKSUM，并完成跨来源核对。

正式历史研究默认只接受 `verified` 数据。确需使用 provisional 时必须在配置中显式允许，并在运行清单和结果页面醒目标记。

## 10. 数据质量与发布规则

### 10.1 阻止发布

- CHECKSUM 或 SHA-256 校验失败；
- 时间戳重复且内容冲突；
- 1m 时间断档或周期边界错误；
- 时间乱序、空值或非法 OHLC；
- 非正价格或负成交量；
- 分区声明范围与实际内容不一致；
- 月度、日度或 REST 重叠事实不一致；
- 未闭合 K 线混入正式历史层；
- 目标研究所需的成交价、标记价格、资金费率或合约规则不可用；
- Manifest 中任一分区不存在、哈希或行数不一致。

失败数据保留在 staging 或原始层供排查，不产生新的正式 `dataset_id`；旧数据集继续有效。

### 10.2 警告但允许发布

- 零成交量 K 线；
- 单根收益或成交量异常突变；
- 标记价格与成交价格偏离异常；
- 新上市合约覆盖期短于其他标的；
- OI 缺失，但目标数据集和策略明确不依赖 OI。

警告进入质量报告。回测运行清单必须引用报告，不能只在控制台打印后丢失。

### 10.3 多标的原子发布

完整白名单数据集只有在所有必需标的和必需数据源通过后才发布。单标的失败不能产生一个名称看似完整、实际缺失成员的新版本；但已成功下载的分区可以保留，修复后复用。

## 11. 白名单治理

### 11.1 初始研究白名单

首版计划保存 10 个合约：

- 参考市场：`BTCUSDT`、`ETHUSDT`；
- 可交易候选：`SOLUSDT`、`BNBUSDT`、`XRPUSDT`、`DOGEUSDT`、`ADAUSDT`、`LINKUSDT`、`AVAXUSDT`、`LTCUSDT`。

BTC/ETH 用于市场状态、对照和数据健康参考，默认不属于山寨币组合的下单标的，但允许单独运行相同策略作为基准。

该列表是待数据验证的候选，不是收益推荐。批量下载前必须从实际运行环境取得 Binance 官方 `exchangeInfo` 和历史成交额，生成候选验证报告；不满足规则的候选应在白名单正式发布前替换。

### 11.2 准入条件

- USDⓈ-M、`PERPETUAL`、`TRADING`；
- quote asset 和 margin asset 为 USDT；
- 上市至少一年；
- 能覆盖目标研究期，或明确标记较短覆盖；
- 1m 成交价和标记价格通过质量检查；
- 资金费率和合约规则可用；
- 近 30～90 日历史成交额满足流动性规则。

流动性从 1m `quote_volume` 汇总，不依赖某一天的 24 小时排名。初始待验证阈值为：

```text
近 30 日 daily_quote_volume 中位数 >= 50,000,000 USDT
近 30 日 daily_quote_volume 第 10 分位 >= 20,000,000 USDT
```

开发时先输出候选分布，再决定是否固化这两个阈值。阈值变化必须形成新白名单规则版本，不能为了保留某个偏好标的临时放宽。

### 11.3 研究偏差标识

`usdm_research_v1` 使用 2026 年观察到的活跃合约回看过去两年，存在幸存者和当前成分选择偏差。它用于基础设施开发、策略探索和横向比较，不能被描述为无偏的历史动态标的池。

`usdm_tracking_v1` 在明确观察截止日后生成，用于模拟盘前向跟踪。生成后不回头修改规则或成员历史；它的前向结果才是进入小资金实盘的重要依据。

### 11.4 模拟盘换版

- 每周健康检查停牌、下架、数据完整性、流动性急降、资金费率异常和规则变化；
- 除紧急下架等事件外，每周检查不自动换币；
- 每月正式评估并发布新版本；
- 新候选连续两个月满足准入，且流动性相对当前最低成员高出至少 20%，才考虑替换；
- 旧标的连续两个月低于阈值、进入下架流程或长期异常时退出；
- 不因近期波动或回测收益高而直接加入。

## 12. 历史覆盖与预热

第一套正式研究数据范围：

```text
下载覆盖：2024-07-01 00:00 UTC ～ 2026-07-31 23:59 UTC
正式研究：2024-08-01 00:00 UTC ～ 2026-07-31 23:59 UTC
```

2024 年 7 月作为预热区间。策略通过 `warmup_bars` 声明所需历史长度：

- 预热 Bar 参与指标和策略状态初始化；
- 预热期不得产生订单；
- 预热期不进入正式绩效区间；
- 预热不足时策略必须保持未就绪，不能以零值替代特征。

上市不足以覆盖整个区间的合约，从可验证的稳定交易起点开始，并在白名单和质量报告中记录实际覆盖。正式跨标的比较应使用共同可用区间或明确处理非平衡样本。

## 13. 运行时特征契约

### 13.1 不建立特征持久化平台

特征是一次策略运行根据当时可见市场事实产生的派生状态，不属于可独立发布的标准行情。项目不建立：

- 公共特征 Parquet；
- 特征数据库或在线 Feature Store；
- 每日特征预计算任务；
- 与市场数据并列的特征 Dataset Manifest。

### 13.2 指标代码与策略职责

可复用的 SMA、EMA、ATR、滚动高低点和波动率可以抽取为无持久化的增量指标组件，例如 `quant.indicators`。组件提供确定的 `update`、`is_ready` 和当前只读值；策略选择指标、参数和组合方式。

策略专属特征可以直接保留在策略内部。只有多个策略确实复用且计算定义完全一致时，才抽取为公共指标组件，不提前建设庞大指标库。

### 13.3 `on_bar` 顺序

```text
闭合 Bar 到达
  → 策略更新历史窗口和增量指标
  → 形成该时点的特征快照
  → 记录 Bar + 特征快照
  → 策略基于同一快照产生交易意图
```

特征只能满足：

```text
feature_t = f(bar_0, ..., bar_t)
```

不得读取未来 Bar。滚动突破等指标必须明确是否包含当前 Bar，例如“过去 N 根最高价”通常应先取 `t-1` 以前窗口，再与当前 `close_t` 比较。

### 13.4 运行审计输出

每次回测、模拟盘或实盘运行保存该次实际使用的特征：

```csv
open_time,close_time,open,high,low,close,volume,fast_ma,slow_ma,atr,...
```

- 预热未完成的特征写空值，不写 0；
- 输出的特征值与策略作出决策时读取的值必须是同一个快照；
- 特征审计输出可按项目规则保留 6 位，但内部计算不得逐步截断；
- `run_manifest.json` 保存策略名、参数、指标参数、代码版本、`dataset_id` 和 `universe_id`；
- 看板读取运行记录，不重新计算另一套特征。

回测和实时不能各自实现一套公式。相同标准 Bar 序列逐根输入时，指标就绪时点和每个特征值必须一致。

## 14. 每日人工更新

最终提供独立入口：

```powershell
python -m quant.data.update --config configs/data.json
```

单次更新流程：

```text
读取目标 universe_id
  → 计算上一完整 UTC 日
  → 更新合约规则快照
  → 下载成交价 1m
  → 下载标记价格 1m
  → 更新资金费率
  → 保存当前可得 5m OI
  → 校验并标准化
  → 生成 5m / 15m / 1h
  → 生成质量报告
  → 所有必需输入通过后原子发布 dataset_id
```

中国时区每日 08:00 之后才结束上一 UTC 日，但脚本不依赖固定启动时间，而是自动计算 `latest_complete_utc_day`。归档尚未发布时可保存 provisional 数据供模拟行情衔接；正式历史回测默认等待 verified 版本。

每日摘要至少包含：

```text
更新日期、universe_id、新/旧 dataset_id、
标的成功数/总数、各数据类型行数、
资金费率事件数、OI 覆盖率、
缺失/重复/冲突数量、合约规则变化、
provisional/verified 状态、未发布原因
```

结果状态：

- `SUCCESS`：全部通过并发布；
- `WARNING`：允许范围内的质量警告，已发布且报告完整；
- `FAILED`：不发布，旧数据集继续有效。

该命令只更新数据。未来系统总入口再依次调用数据更新、回测、绩效更新；数据步骤失败时不得继续启动依赖新数据的任务。

## 15. 实时模拟盘数据源

实时阶段至少接入：

- 1m 成交价 K 线流，只发布已闭合 K 线；
- 实时标记价格；
- 最优买一卖一 BookTicker；
- Binance `event_time` 与本机 `received_at`；
- 数据新鲜度、连接状态和缺口状态事件。

断线恢复顺序：

```text
暂停受影响策略新开仓
  → 确定最后一个已确认闭合分钟
  → REST 拉取并校验缺失 1m
  → 补齐标准事实
  → 重建高周期聚合状态
  → 向策略补足 warmup 所需 Bar 并恢复指标状态
  → 与新实时流按事件 ID/时间去重衔接
  → 数据重新健康后允许恢复新开仓
```

单一非持仓标的数据异常只隔离该标的；BTC/ETH 等被策略依赖的参考数据异常，或多个标的同时断流时，全局禁止新开仓。是否对已有持仓紧急平仓由交易平台根据保护单状态、故障范围和持续时间决定，不由数据平台擅自处理。

## 16. 分阶段开发与验收

### Data Phase 0：契约与目录基线

交付：

- 三层目录；
- 五类标准数据契约；
- Decimal、UTC 和唯一键规范；
- Dataset Manifest、质量报告和 Universe Schema；
- 现货 legacy 与永续路径隔离。

验收：

- 数据模型字段、时间、精度和唯一键有自动化测试；
- Decimal 往返 Parquet 完全一致；
- Manifest 能校验路径、哈希、行数和覆盖范围；
- 永续代码不会误读现货数据；
- 现有现货 MVP 回归测试继续通过。

本阶段不下载两年全量数据。

### Data Phase 1：BTC 单月历史闭环

范围为 `BTCUSDT`、2026-07。

交付：

- 成交价 1m、标记价格 1m、资金费率和合约规则；
- 原始归档及 CHECKSUM；
- 标准 Parquet、质量报告和首个不可变 `dataset_id`；
- 幂等重跑、失败重试和半成品隔离。

验收：

- 官方 CHECKSUM 通过；
- 1m 无重复、乱序、断档或非法 OHLC；
- 成交价和标记价格覆盖一致；
- 资金费率和合约规则可被交易层读取；
- 相同输入重复执行不产生新事实或重复行；
- 下载或解析失败时不发布数据集。

### Data Phase 2：周期聚合与回测接入

交付：

- 1m→5m/15m/1h 聚合；
- Binance 原生 5m 对照工具；
- 回测按 `dataset_id` 读取；
- `warmup_bars`；
- `on_bar` 运行时特征及 K 线审计输出。

验收：

- 人工夹具和真实数据的 OHLCV 聚合正确；
- 本地 5m 与原生 5m 在指定真实区间逐字段一致；
- 缺失任意 1m 时不发布完整高周期 Bar；
- 同一数据集回放结果确定一致；
- 预热期不交易，未就绪特征输出空值；
- 运行 CSV 特征与策略决策时值一致；
- 仓库中不存在独立特征数据发布链路。

### Data Phase 3：白名单与两年数据

交付：

- 候选验证报告；
- `usdm_research_v1`；
- 2024-07 至 2026-07 的 10 个候选合约数据；
- 批量下载、断点续传、限速、失败重试和磁盘占用预估；
- 完整研究 Dataset Manifest。

验收：

- 入选合约满足正式准入规则；
- 每个必需分区通过质量检查；
- 白名单保存观察截止时间、规则和入选指标；
- 任一必需成员失败时不原子发布；
- 能按标的和日期裁剪读取，无需加载两年全部数据；
- 回测清单保存 `dataset_id`、`universe_id` 和质量报告引用；
- 数据文件不提交 Git。

正式批量下载前，脚本必须输出预计文件数量、下载量和本地磁盘需求，由人工确认后再执行。

### Data Phase 4：每日更新

交付：

- 单命令数据更新；
- 自动完整 UTC 日判断；
- 增量数据、OI、规则快照和高周期更新；
- 日/月归档切换核对；
- 原子发布和每日摘要；
- 指定日期补数能力。

验收：

- 同日重跑幂等；
- 已完成步骤安全跳过；
- 单标的失败不破坏旧数据集；
- 月/日差异生成报告；
- `FAILED` 保持旧版本；
- `SUCCESS` 覆盖白名单全部必需数据。

### Data Phase 5：实时模拟盘行情

交付：

- WebSocket K 线、标记价格和 BookTicker；
- 事件时间、接收时间和数据健康状态；
- 心跳、断线重连、REST 补洞和状态恢复；
- 可复用的历史/实时标准事件契约。

确定性验收：

- 录制事件可以重放乱序、重复和断线；
- 不发布未闭合或重复 K 线；
- 缺口补齐并重建状态后才恢复策略；
- 历史批量与实时逐根处理生成相同高周期 Bar；
- 同一策略的指标就绪时点和特征值一致。

真实行情验收：

- 连续运行数小时并跨越足够数量的 5m Bar；
- 人工演练一次断线恢复；
- 事后与 Binance REST K 线核对；
- 延迟、重连和补洞进入运行摘要。

更长时间的连续稳定性属于总体模拟盘准入，不要求在数据模块开发验收时立即完成 8 周。

## 17. 配置边界

规划中的 `configs/data.json` 至少覆盖：

```text
exchange / market_type
universe_id
required_data_types
base_interval / derived_intervals
history_start / history_end
raw_root / processed_root / metadata_root
allow_provisional
timeout / retry / rate_limit
quality_policy
publish_policy
```

配置中不包含策略指标窗口、止盈止损、风险限额或绩效口径。策略参数属于策略/交易运行配置，避免每日数据更新与某一策略耦合。

## 18. 当前非目标

- 独立特征持久化平台或 Feature Store；
- 高频 Tick/订单簿回测；
- 完整复刻 Binance 历史强平与保证金引擎；
- 自动根据回测收益选择或更换标的；
- 数据异常时直接操作交易账户；
- 多交易所统一数据适配；
- 云端对象存储、数据仓库或分布式任务编排；
- 长期保存所有实时盘口更新。

## 19. 与其他文档的关系

- `research/project-roadmap.md` 定义系统总体目标和阶段准入；本文件细化数据事实、白名单和运行时特征边界。
- `research/backtest-architecture.md` 定义策略、事件、订单和回测时序；特征相关内容以“运行时计算、随运行记录保存”为统一口径。
- `research/backtest-user-guide.md` 仍说明现货 MVP 的当前用法，在永续数据接入后再单独升级。
- `research/performance-metrics-spec.md` 不负责生成特征，也不从标准行情中事后重算策略特征。
- `research/strategy-trading-platform-roadmap.md` 读取本模块发布的标准行情、标记价格、资金费率、合约规则、数据集和白名单。
- `research/performance-research-platform-roadmap.md` 通过运行清单引用数据集和质量状态，不直接修改标准市场事实。
- `research/visualization-platform-roadmap.md` 负责发起数据任务和展示 Manifest/质量结果，不在页面中实现下载和校验逻辑。

外部数据字段和接口行为以 Binance 官方资料为准：

- [Binance Public Data](https://github.com/binance/binance-public-data/blob/master/README.md?plain=1)
- [USDⓈ-M Futures Market Data API](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data)
- [USDⓈ-M Futures WebSocket Market Streams](https://developers.binance.com/docs/derivatives/usds-margined-futures/websocket-market-streams)
