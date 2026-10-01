# 短周期永续合约量化研究系统

这是一个在 Windows 本地人工启动和检查的个人量化研究项目。系统以 Binance USDⓈ-M 永续合约为第一市场，研究重点逐步从 BTC 单标的验证转向流动性充足、波动较快的山寨币，并继续向实时本地模拟盘和后续限定时段小资金实盘演进。

项目首先服务于短周期趋势、动量和突破研究，支持 long/short，以小时级完成交易为主要目标。正确性、可复现性、成本和风险约束优先于快速上线或扩大资金。

## 当前状态

当前已经贯通：

```text
Binance USDⓈ-M 原始数据
  -> UTC 和 Decimal 标准化
  -> 质量检查、聚合和不可变 Dataset
  -> 单标的 long/short 逐仓回测
  -> 风险预算、手续费、滑点和资金费率
  -> Intent、订单、成交、交易和账户运行事实
  -> 日度账户绩效、诊断和成本归因
  -> Streamlit 数据、回测、绩效和任务控制台
```

当前系统适合单标的永续研究和工程验证。山寨币全市场观察、候选分类、可恢复试采集和第一版正式研究白名单已经完成；两年多标的数据、多标的共享账户、正式策略研究、实时模拟盘和真实交易尚未完成。

目标演进顺序为：

```text
山寨币观察池和固定研究白名单
  -> 两年多标的数据和交易底座
  -> 首个正式趋势/突破策略研究
  -> 实时行情本地模拟盘
  -> 限定时段、小资金实盘
```

## 三个长期模块

### 数据与运行时特征

负责 Binance 历史和实时市场事实、UTC/Decimal 规范、数据质量、周期聚合、Dataset Manifest、白名单和实时缺口恢复。策略特征在运行时计算并随运行记录，不建立独立特征发布平台。

### 策略与交易

负责策略契约、事件顺序、意图、订单、成交、账本、风控、执行、保护性退出、运行状态、恢复和对账。回测、模拟盘和未来实盘复用同一交易生命周期。

### 绩效与研究

负责读取不可变运行事实，生成交易级和账户级绩效、实验登记、运行比较、归因、研究报告和模拟/实盘复盘。绩效指标使用跨模块统一规范。

Streamlit 是三个模块共同的本地展示与控制入口，负责参数表单、任务编排、状态、日志和结果展示，不实现核心数据、交易或绩效逻辑。

## 项目文档

| 文档 | 用途 |
|---|---|
| [项目蓝图](research/project-blueprint.md) | 项目目标、研究思想、模块边界和阶段路线 |
| [开发任务表](research/development-tasks.md) | 任务顺序、依赖、功能内容、验收和状态 |
| [数据平台规范](research/data-platform-spec.md) | 数据来源、标准化、质量、Dataset、聚合和白名单 |
| [交易运行规范](research/trading-runtime-spec.md) | 策略、Intent、执行、订单、账本、风控和运行产物 |
| [短周期趋势突破策略](research/strategies/short-term-trend-breakout.md) | 第一套正式策略的思想、特征、入场、退出和回测选择方式 |
| [绩效研究规范](research/performance-research-spec.md) | 指标、诊断、实验、比较和研究报告 |
| [本地操作指南](research/operations-guide.md) | 环境、质量门禁、数据、回测、绩效和任务操作 |

旧规划和专项实现文档已由以上六份当前文档取代。`update.log` 继续保留开发过程记录。

## 已确认的首版目标基线

- Binance USDⓈ-M 永续；
- USDT 计价；
- 单向持仓、逐仓和单资产模式；
- long/short；
- 主事实周期为 1 分钟，本地聚合 5m/15m/1h；
- 第一套正式策略使用 5 分钟决策周期；
- 第一版以市价订单意图为主，预留目标持仓接口；
- 策略通过 `check_exit()` 决定止盈、止损和策略退出；
- 平台提供可配置的最大持仓保护，首个默认值为 5 小时；
- 第一套保守风险默认值：单笔 0.25%、最多 2 个并发持仓、总名义敞口 1.0 倍权益、杠杆上限 3 倍；
- Streamlit 第一版控制数据更新、回测和绩效更新，不提供真实下单。

## 当前开发顺序

1. `ENG-001` 质量门禁已完成；
2. `DATA-001` 永续标准数据契约和目录隔离已完成；
3. `DATA-002` Binance USDⓈ-M 原始来源适配已完成；
4. `DATA-003` 原始字符串到 Decimal 标准事实已完成；
5. `DATA-004` 核心数据质量检查与发布阻断已完成；
6. `DATA-005` 内容哈希 Dataset Manifest 与原子发布机制已完成；
7. 已完成 `DATA-006`～`DATA-008`：BTCUSDT 2026-07 verified 数据集、确定性多周期聚合、原生 5m 零差异对照，以及按 `dataset_id` 绑定的历史 Feed 和预热；
8. `TRADE-001`～`TRADE-008` 已完成核心契约、逐仓账本、确定性成交、资金费率、风险与退出闭环，以及 Intent/风险/订单/成交/交易/账户运行产物和可验证 Manifest；
9. `PERF-001`～`PERF-003` 已完成输入校验、日度账户绩效、信号诊断和成本归因；
10. `APP-001`～`APP-007` 已完成数据、回测、绩效控制及任务中心与首页总览；
11. `DATA-009` 已完成：正式研究白名单包含 ETH、HYPE、NEAR、QNT、SOL、SUI、XRP 和 ZEC，BTC 作为系统基准；
12. `STRAT-001` 已完成第一套正式单标的 long/short 趋势通道突破策略及配置化策略选择；
13. 下一步执行 `APP-009` 本地单 Worker 后台队列，再建设正式白名单币种的两年历史数据。

每个阶段以验收条件为准，不因代码完成或日期到达自动升级。

## 当前项目结构

```text
app/                 Streamlit 本地看板
configs/             回测、风险、绩效和市场配置模板
data/                本地市场数据和后续 Dataset Manifest
reports/             回测、绩效和任务运行产物
research/            正式规划、架构、指标规范和使用指南
scripts/             当前数据下载和回测 CLI
src/quant/            数据、核心契约、回测、策略和绩效代码
tests/                单元测试与集成测试
```

## 使用当前 MVP

运行完整工程质量门禁：

```powershell
.\.venv\Scripts\python.exe scripts\check_quality.py
```

该入口会依次执行 pytest、Ruff lint、Ruff 格式检查、strict mypy 和 Git 差异格式检查，任一检查失败即停止。

运行回测：

```powershell
.\.venv\Scripts\python.exe scripts\run_backtest.py --config configs\backtest.json
```

更新指定回测的交易级绩效：

```powershell
.\.venv\Scripts\python.exe -m quant.performance --config configs\performance.json
```

启动当前 Streamlit 看板：

```powershell
.\.venv\Scripts\streamlit.exe run app\Home.py
```

已安装 `uv` 时也可运行 `uv run streamlit run app/Home.py`。完整参数和产物说明见 [本地操作指南](research/operations-guide.md) 和 [Streamlit 使用说明](app/README.md)。

## 工程要求

- 内部时间统一为 UTC；
- 正式市场事实保留交易所精度，账户与交易计算使用 Decimal；
- 配置、数据、策略、白名单、成本和风控均带版本或哈希；
- 原始市场事实、交易事实和派生绩效分层保存；
- 同一输入应产生确定一致的订单、成交、交易和绩效；
- 状态不确定时禁止新开仓；
- API Secret 不进入代码、配置模板、日志、报告或页面；
- 未经过模拟验证和独立评审，不接入真实交易。

## 风险声明

加密货币永续合约具有杠杆、资金费率、强平、流动性和交易所风险。项目当前只用于研究和工程验证；任何未来实盘必须经过数据、回测、模拟运行、风险和人工运维的独立验收。
