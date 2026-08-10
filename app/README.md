# 数据看板使用说明

本目录是同一个 Streamlit 数据看板应用的入口与页面集合。页面只读取本地已有数据和绩效产物，不会自动下载数据、运行回测或更新绩效。

## 启动

在项目根目录执行：

```powershell
.\.venv\Scripts\streamlit.exe run app\Home.py
```

浏览器打开命令行提示的本地地址，默认是 <http://localhost:8501>。启动一次即可在侧边栏切换全部页面：

- **市场数据**：读取 `data/raw/` 中已有的 K 线 Parquet，展示最新完整交易日的 K 线。
- **策略回测**：当前保留为后续策略运行入口。
- **绩效分析**：读取 `reports/performance/{run_id}/` 下已经生成的绩效 Parquet，展示汇总指标与逐笔交易，并支持按状态、持仓方向和退出原因筛选。

## 只查看当前绩效

若此前已经完成回测并生成了 `reports/performance/{run_id}/performance_summary.parquet` 和 `trade_performance.parquet`，直接执行上面的 Streamlit 启动命令即可；**不需要重新跑回测**。

## 更新已有回测的绩效

若 `reports/backtests/{run_id}/` 中已有 `traderecord.csv` 和 `run_manifest.json`，但尚未生成或想重算绩效产物：

1. 编辑 `configs/performance.json` 中的 `source.run_id`，使其指向对应回测运行目录。
2. 在项目根目录执行：

   ```powershell
   .\.venv\Scripts\python.exe -m quant.performance --config configs\performance.json
   ```

3. 回到已启动的看板页面。Streamlit 会自动刷新；若未刷新，按页面右上角的重新运行按钮。

该命令只读取已有交易记录并更新 `reports/performance/` 中的 Parquet，**不执行回测**。

## 结果不存在时

仅当 `reports/backtests/{run_id}/` 也不存在时，才需要先运行回测，再执行上述绩效更新命令。`reports/` 内的运行结果属于本地生成物，默认不提交 Git。
