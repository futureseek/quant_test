# Streamlit 投研看板使用说明

`app/` 是当前本地 Streamlit 看板，也是未来投研控制台的页面入口。

当前版本仍是只读 MVP：页面读取本地市场数据和绩效产物，不会自动下载数据、运行回测或更新绩效。数据更新、回测和绩效更新迁移到页面的建设方案见 [Streamlit 投研控制台规划](../research/visualization-platform-roadmap.md)。

## 启动

在项目根目录执行：

```powershell
.\.venv\Scripts\streamlit.exe run app\Home.py
```

默认在本地浏览器打开 `http://localhost:8501`。

当前页面：

- **首页**：展示当前 MVP 和研究工作流；
- **市场数据**：读取 `data/raw/` 中已有 K 线 Parquet，展示最新完整交易日；
- **策略回测**：当前为占位页，Visualization Phase 1 将提供配置、确认、执行、日志和结果闭环；
- **绩效分析**：读取 `reports/performance/{run_id}/` 中已经生成的绩效 Parquet，展示交易级汇总和逐笔交易。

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

第一版控制台将支持：

- 数据下载、更新和质量检查；
- 单轮回测配置与执行；
- 用户手动发起绩效更新；
- 统一任务状态、日志、失败原因和产物跳转。

页面只调用应用服务，不在 Streamlit 中实现下载、回测、交易或绩效算法。页面不提供任意命令执行、覆盖已有运行或真实下单能力。实时模拟盘由独立 Runner 运行，Streamlit 后续只负责受控启停和状态监控。
