# 通用绩效指标口径

**状态：** 已确认通用规范 v1.0
**更新时间：** 2026-08-16
**适用范围：** 本项目的历史回测、模拟交易、未来实盘复盘、研究报告和所有展示页面。

本文件是数据、策略交易、绩效研究和可视化模块共同使用的唯一指标口径，只定义绩效指标的输入、计算方式和年化尺度。策略报告、仪表盘和未来参数研究必须复用这些定义；若新增或改变指标，必须先更新本文件并在运行结果中记录版本。

当前回测内核不保存或输出权益曲线，也不计算整体绩效。它只输出交易级 `traderecord.csv`：已平仓交易含 `return_rate`，未平仓交易为 `status=open` 且收益字段为空。`quant.performance` 独立读取交易记录和同目录的 `run_manifest.json`，将结果写入 `reports/performance/{run_id}/` 的 Parquet；看板只读取该 Parquet，不重新计算。

## 0. 已落地 MVP

运行命令：

```powershell
.\.venv\Scripts\python.exe -m quant.performance --config configs\performance.json
```

输入为 `reports/backtests/{run_id}/traderecord.csv` 与同目录不可变的 `run_manifest.json`。更新器校验输入哈希、`trade_id` 唯一性、状态字段、时间顺序、数值合法性和交易记录与运行快照的标的/周期一致性；它会复算每笔已平仓交易的收益率，若与原始 `return_rate` 不一致则失败，不静默修正。

输出目录为 `reports/performance/{run_id}/`：

| 文件 | 粒度 | 内容 |
|---|---|---|
| `trade_performance.parquet` | 一笔交易一行 | 原始交易事实、持仓方向、开/平仓订单方向、名义金额、毛/净收益、费用、单笔收益率、胜负分类与持仓秒数。未平仓交易保留，但 PnL/收益字段为 `null`。 |
| `performance_summary.parquet` | 一轮运行一行 | 交易数量、已平仓收益汇总、胜率、Profit Factor、单笔收益率和持仓 Bar 的分布、止盈/止损数量及元数据。 |
| `manifest.json` | 一次更新一份 | 输入路径与 SHA-256、运行快照 SHA-256、口径版本、生成时间、配置和计算范围。 |

所有金额和收益率均为 Decimal、`ROUND_HALF_UP` 保留 6 位小数；时间均为 UTC。`performance_summary.parquet` 当前没有账户级总收益率、权益曲线、最大回撤、年化收益、波动率或 Sharpe。

### 0.1 持仓方向与订单方向

绩效以 `position_side` 表示完整交易方向，不能和单笔订单方向混淆：

| `position_side` | `entry_order_side` | `exit_order_side` |
|---|---|---|
| `long` | `buy` | `sell` |
| `short` | `sell` | `buy` |

兼容当前回测的旧 `direction` 字段：`direction=buy` 映射为 `long`，`direction=sell` 映射为 `short`。未来新的交易记录应直接写入三项明确字段。当前回测引擎本身仍是现货 cash-only，实际只会产生 `long`；绩效模块已可计算 long 与 short。

### 0.2 单笔损益与统计范围

对于已平仓交易，设 `Q=quantity`、`P_e=entry_price`、`P_x=exit_price`：

```text
entry_notional = P_e × Q
exit_notional  = P_x × Q

long  gross_pnl = exit_notional - entry_notional
short gross_pnl = entry_notional - exit_notional

total_fee = entry_fee + exit_fee
net_pnl = gross_pnl - total_fee
return_rate = net_pnl / (entry_notional + entry_fee)
```

滑点已包含在回测输出的实际成交价中，因而自然反映在 `gross_pnl`；手续费单独计入 `total_fee`。`net_pnl` 单位为 `quote_currency`。`return_rate` 是开仓名义本金口径的交易收益率，不是杠杆账户收益率。

汇总时仅 `status=closed` 交易参与 PnL、胜率、收益率与持仓期统计；`status=open` 仅参与总数和未平仓数。`net_pnl > 0` 为 win，`< 0` 为 loss，等于 0 为 breakeven 且计入胜率分母。没有已平仓交易时，无法计算的比例/统计量写 `null`，绝不以 `0` 代替。`profit_factor = sum(win net_pnl) / abs(sum(loss net_pnl))`；没有亏损交易时写 `null`，避免无穷大被误读。

## 1. 后续账户级指标的预定义口径

- 所有收益、波动率、回撤和胜率均以小数表达；展示层再转换为百分比。
- 所有指标最终结果统一按 `ROUND_HALF_UP` 保留小数点后 6 位；中间计算保留完整 `Decimal` 精度，避免逐步截断累计误差。
- 每根已闭合 K 线记录一次权益 `E_t`：

  ```text
  E_t = cash_t + Σ(position_quantity_i,t × close_price_i,t)
  ```

- 周期收益率使用相邻权益点计算：

  ```text
  r_t = E_t / E_(t-1) - 1
  ```

- 第一根 K 线后的权益没有前一期，故不产生周期收益率。
- 设 `E_0` 为权益曲线第一个点、`E_T` 为最后一个点、`N` 为周期收益率数量、`P` 为配置中显式传入的 `periods_per_year`。
- 指标函数遇到数学上不可计算的情况返回 `None`，绝不以 `0` 代替。

## 2. 指标定义与计算

| 指标 | 计算方式 | 不可计算条件 |
|---|---|---|
| 总收益率 | `E_T / E_0 - 1` | `E_0 <= 0` |
| 年化收益率 | `(E_T / E_0)^(P / N) - 1` | `E_0 <= 0`、`E_T <= 0` 或 `N = 0` |
| 年化波动率 | `sample_std(r_t) × sqrt(P)` | `N < 2` |
| Sharpe Ratio | `mean(r_t) / sample_std(r_t) × sqrt(P)` | `N < 2` 或 `sample_std(r_t) = 0` |
| 最大回撤 | `min_t(E_t / max(E_0 ... E_t) - 1)` | 权益曲线为空，或任一历史峰值不大于 0 |
| 换手率 | `Σ filled_notional / mean(E_t)` | 权益曲线为空或平均权益不大于 0 |
| 交易次数 | `len(fills)` | 始终可计算；无成交为 `0` |
| 已平仓胜率 | `winning_closed_trades / closed_trades` | `closed_trades = 0` |

### 2.1 年化收益率

年化收益率使用几何复利，而不是简单地将总收益线性放大：

```text
annualized_return = (E_T / E_0)^(P / N) - 1
```

其中 `N` 是实际已产生的周期收益率数量。例如权益曲线有 100 个点，则 `N = 99`。

### 2.2 年化波动率与 Sharpe Ratio

`sample_std(r_t)` 使用样本标准差（分母为 `N - 1`）。Phase 2 的 Sharpe Ratio 无风险利率固定为 `0`：

```text
annualized_volatility = sample_std(r_t) × sqrt(P)
sharpe_ratio = mean(r_t) / sample_std(r_t) × sqrt(P)
```

后续若引入无风险利率，必须先将每期无风险收益转换到与 `r_t` 相同的频率，并在运行元数据中记录来源与数值。

### 2.3 最大回撤

从权益曲线左至右维护历史最高权益 `peak_t`：

```text
peak_t = max(E_0 ... E_t)
drawdown_t = E_t / peak_t - 1
maximum_drawdown = min(drawdown_t)
```

最大回撤为非正数；例如 `-0.15` 表示从某一历史高点到后续低点的最大跌幅为 15%。

### 2.4 换手率

第一版使用按成交名义金额定义的全区间总换手倍数：

```text
filled_notional = fill_quantity × execution_price
turnover = Σ(filled_notional) / mean(E_t)
```

该值不年化；买入和卖出均各自计入一次成交名义金额。未来多资产组合可在保持此总口径的前提下，另行增加按标的、策略或年度分解。

### 2.5 已平仓胜率

胜率按已闭合交易统计，而不是按单笔成交统计。使用 FIFO 将开仓成交与后续反向平仓成交配对：

```text
closed_trade_pnl = sell_proceeds - matched_buy_cost - matched_fees
win_rate = count(closed_trade_pnl > 0) / count(closed_trades)
```

未平仓头寸和盈亏恰好为零的已平仓交易均不计为胜单；零盈亏交易仍计入 `closed_trades` 的分母。

## 3. 年化因子

加密货币市场按 7×24 小时连续交易。`periods_per_year` 必须由调用方显式传入；程序不得从 bar 周期隐式推断。推荐值如下：

| Bar 周期 | 计算 | `periods_per_year` |
|---|---:|---:|
| 5 分钟 | `365 × 24 × 12` | `105120` |
| 15 分钟 | `365 × 24 × 4` | `35040` |
| 1 小时 | `365 × 24` | `8760` |
| 4 小时 | `365 × 6` | `2190` |
| 1 天 | `365` | `365` |

数据存在缺口时，仍传入策略研究所采用的目标频率；同时在数据质量报告中披露缺口，不通过改变 `P` 掩盖缺失数据。

## 4. 运行结果最低记录项

每次 reporting 结果至少记录：

- 指标规范版本；
- 输入 `traderecord.csv` 的路径、筛选规则和已平仓交易数量；
- 如计算权益曲线与周期收益率，记录其派生方法；
- `periods_per_year`；
- 指标计算结果及不可计算项目的原因；
- 订单与成交流水，供换手率与胜率复算。
