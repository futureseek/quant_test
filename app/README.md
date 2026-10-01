# Streamlit 投研看板使用说明

`app/` 是当前本地 Streamlit 看板，也是未来投研控制台的页面入口。

当前版本提供受控的 Binance USDⓈ-M 单月数据更新、verified dataset 单轮回测、用户手动发起的绩效更新以及任务中心。完整操作说明见 [本地运行与操作指南](../research/operations-guide.md)，页面边界和长期设计见 [项目蓝图](../research/project-blueprint.md)。

## 启动

在项目根目录执行（使用现有 `.venv`）：

```powershell
.\.venv\Scripts\streamlit.exe run app\Home.py
```

默认在本地浏览器打开 `http://localhost:8501`。

若已安装 `uv`，也可以使用 `uv run streamlit run app/Home.py`。保持终端运行；按 `Ctrl+C` 停止。

当前页面：

- **首页**：展示最近数据集、回测、绩效、失败任务与任务摘要；
- **数据中心**：预览并确认 BTCUSDT 1m 单月串行更新，展示任务状态、日志和 verified dataset；
- **山寨币观察与白名单**：展示 Universe 状态、候选分类、正式成员和逐标的月份试采集结果；
- **策略回测**：选择 verified dataset 和受控注册策略，填写对应参数，预览成本、永续风控和输出配置，确认后创建可恢复的回测任务；
- **绩效更新**：选择成功回测，确认输入哈希后手动生成 `reports/performance/{run_id}/versions/1.0/`，重复版本不覆盖；
- **绩效分析**：只读已有绩效 Parquet，展示交易、日度权益、信号诊断和退出归因。
- **任务中心**：按类型、状态、时间查看任务请求、配置、日志和产物；仅 FAILED 任务可确认后按原请求创建带 `parent_job_id` 的新重试任务。

## 当前运行流程

如果回测尚未运行：

```powershell
.\.venv\Scripts\python.exe scripts\run_backtest.py --config configs\backtest.json
```

如果回测已经生成 `traderecord.csv` 和 `run_manifest.json`，编辑 `configs/performance.json` 中的 `source.run_id`，再执行：

```powershell
.\.venv\Scripts\python.exe -m quant.performance --config configs\performance.json
```

绩效产物生成后，Streamlit 页面会从 `reports/performance/` 发现并展示结果。

## 未来控制台边界

控制台当前及后续将支持：

- 数据下载、标准化、质量检查和 Dataset 发布（已完成）；
- 单轮回测配置与执行；
- 用户手动发起绩效更新；
- 统一任务状态、日志、失败原因和产物跳转。

页面只调用应用服务，不在 Streamlit 中实现下载、回测、交易或绩效算法。页面不提供任意命令执行、覆盖已有运行或真实下单能力。实时模拟盘由独立 Runner 运行，Streamlit 后续只负责受控启停和状态监控。
