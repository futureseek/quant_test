# 本地运行与操作指南

**版本：** 1.0
**更新日期：** 2026-09-27

本文档说明当前项目的本地安装、质量检查、数据更新、回测、绩效更新和 Streamlit 操作。设计原则见 project-blueprint.md，技术规则见三份平台规范。

## 1. 环境准备

项目使用 Python 3.11 或兼容环境，依赖由 pyproject.toml 和 uv.lock 管理。

使用 uv：

```powershell
uv sync
```

使用已有虚拟环境时，确认能够导入 quant、polars、pyarrow、streamlit 和项目声明的其他依赖。

所有命令从项目根目录执行。正式数据、任务和报告位于 Git 忽略目录，不应提交市场数据、回测产物、账户信息或凭证。

## 2. 质量门禁

统一入口：

```powershell
.\.venv\Scripts\python.exe scripts\check_quality.py
```

门禁依次执行：

- pytest；
- Ruff lint；
- Ruff format check；
- strict mypy；
- Git diff 格式检查。

任一检查失败时不应将任务标记为完成。个人临时脚本也会被 Ruff 扫描，应放入合理目录、加入明确忽略规则或保持质量门禁通过。

## 3. 启动 Streamlit

```powershell
.\.venv\Scripts\streamlit.exe run app\Home.py
```

或：

```powershell
uv run streamlit run app/Home.py
```

当前页面包括：

- 首页：数据集、回测、绩效和最近任务摘要；
- 数据中心：受控执行单标的单月 USDⓈ-M 数据更新；
- 策略回测：选择 verified Dataset 并运行单轮回测；
- 绩效分析：只读展示绩效、账户权益、诊断和归因；
- 绩效更新：为成功回测创建新绩效版本；
- 任务中心：查看请求、状态、日志、错误和产物，并对失败任务创建新重试任务。

## 4. 数据更新

当前数据中心支持受控的 Binance USDⓈ-M 单标的单自然月流程：

```text
下载原始来源
  -> 标准化
  -> 阻断式质量检查
  -> Dataset 发布
  -> 独立验证
```

页面在执行前展示最终参数，用户确认后创建 data job。任一阶段失败会停止后续步骤，不发布 verified Dataset。

底层 CLI 继续用于开发、复验和不适合页面的专项任务。具体命令可通过 scripts 目录中对应脚本的 --help 查看，页面和 CLI 应复用相同包内服务。

建立一次山寨币市场观察和候选白名单提案：

```powershell
.\.venv\Scripts\python.exe scripts\build_binance_usdm_universe.py `
  --policy configs\universe.json
```

该命令获取全市场合约、24 小时行情、BookTicker、标记价格、资金费率和逐标的 Open Interest，生成市场快照、候选分类、试采集计划和 `PROPOSED` Universe Manifest。结果需要人工评审，不会自动成为正式白名单。

根据生成的 pilot_plan 执行或恢复小范围历史试采集：

```powershell
.\.venv\Scripts\python.exe scripts\run_universe_pilot.py `
  --universe-id sha256:<universe_hash> `
  --pilot-plan data\processed\binance\usdm\universe_observations\YYYY\MM\DD\HHMMSSZ\exploration_v2\pilot_plan.json
```

可以使用 `--symbols` 和 `--months` 先运行计划的子集。试采集会保存逐标的月份结果，成功项目重跑时跳过，失败项目可以继续重试。

人工评审后发布正式研究白名单：

```powershell
.\.venv\Scripts\python.exe scripts\publish_research_universe.py `
  --proposal-universe-id sha256:<proposal_hash> `
  --pilot-summary reports\universe\<proposal_hash>\pilot_summary.json `
  --members ETHUSDT SOLUSDT XRPUSDT `
  --alias alt-usdm-research-v1
```

发布入口会验证成员资格、试采集成功月份、来源提案和所有引用产物，正式 Universe Manifest 状态为 `VERIFIED`。数据中心页面展示最近提案、正式成员、候选表和逐项试采集结果。

## 5. 运行回测

回测页面只接受通过发现服务验证的 dataset_id，不接受任意数据路径或 legacy source。

CLI 回测通过配置文件的 `strategy.name` 选择受控策略，通过 `strategy.parameters` 传入策略参数。策略名称必须存在于项目策略注册表，未知名称会明确失败。Streamlit 页面使用同一受控注册表提供策略下拉框，并根据所选策略显示对应参数和允许周期。

操作流程：

1. 选择 verified Dataset；
2. 选择周期、策略和运行区间；
3. 输入受约束的策略、成本和风险参数；
4. 查看数据覆盖、预热和最终解析配置；
5. 确认后创建 backtest job；
6. 在页面或任务中心查看日志和产物。

同名 run_id 和已有输出目录会在运行前拒绝，不覆盖旧结果。

CLI 入口：

```powershell
.\.venv\Scripts\python.exe scripts\run_backtest.py --help
```

脚本是薄入口，正式编排位于 quant.backtest.service 和 quant.application。

## 6. 更新绩效

绩效更新只接受 run_manifest 和所有声明产物验证通过的 SUCCESS 回测。

页面流程：

1. 选择成功回测；
2. 查看来源 Manifest、输入哈希和目标 performance_version；
3. 人工确认；
4. 创建 performance job；
5. 成功后跳转绩效分析。

新版结果写入版本目录，已有同版本不会覆盖。绩效页面只读取生成的 Parquet 和 Manifest，不在页面重新计算。

CLI 入口：

```powershell
.\.venv\Scripts\python.exe -m quant.performance --help
```

## 7. 任务和重试

当前 JobService 使用 reports/jobs 下的文件目录保存：

- status.json；
- request.json；
- resolved_config.json；
- stdout.log；
- stderr.log；
- result.json。

当前任务同步执行，但状态和结果持久化到磁盘，页面刷新后仍可读取终态。相同请求运行期间通过请求锁防止重复提交。

失败任务不能原地恢复为 RUNNING。用户确认重试后创建新 job_id，并通过 parent_job_id 关联原任务。已有 Dataset、run_id 和绩效版本不会被重试覆盖。

APP-009 完成后，长任务将由本地单 Worker 后台执行，并增加队列、认领、心跳、取消和孤儿任务恢复。

## 8. 产物位置

```text
data/raw
  Binance 原始文件和响应

data/processed
  标准 Parquet 和聚合数据

data/metadata
  质量报告、Dataset 和 Universe Manifest

reports/backtests
  回测运行事实和 run_manifest

reports/performance
  版本化绩效结果

reports/jobs
  任务状态、请求、日志和结果引用
```

正式产物通过 Manifest 发现和验证，不依赖目录名称猜测成功状态。

## 9. 常见限制

- 当前正式数据基线仍以 BTCUSDT 单月验证为主；
- 当前回测是单标的，多标的共享账户尚未实现；
- 当前页面任务同步运行，长任务会阻塞当前页面调用；
- 当前均线策略是工程验收策略，不是正式研究结论；
- 当前没有实时行情、Paper Runner、Testnet 或实盘下单；
- 当前不允许页面提交任意路径、命令、模块或函数；
- API Secret 不得写入页面状态、日志、任务文件或 Manifest。

## 10. 操作安全

- 不手工修改 verified Dataset、正式回测和绩效产物；
- 不复用已有 run_id 或 performance_version；
- 数据或运行校验失败时先定位原因，不通过删除校验文件绕过；
- 研究、模拟盘和未来实盘使用不同配置及输出目录；
- 在恢复和对账能力完成前，不从 Streamlit 控制真实账户；
- 任何未来实盘必须经过独立授权和模拟验收。
