# 回测绩效指标口径

**状态：** 讨论稿 v0.2
**更新时间：** 2026-08-09
**适用范围：** 本项目的历史回测、模拟交易与研究报告。

本文件只定义绩效指标的输入、计算方式和年化尺度。策略报告、仪表盘和参数优化应复用这些定义；若新增或改变指标，必须先更新本文件并在运行结果中记录版本。

当前回测内核不保存或输出权益曲线，也不计算整体绩效。它只输出交易级 `traderecord.csv`：已平仓交易含 `return_rate`，未平仓交易为 `status=open` 且收益字段为空。后续 reporting 流程先筛选 `status=closed`，再按本文件生成统计结果；如需要权益曲线、回撤、年化收益或 Sharpe，应在 reporting 层由交易记录派生，不得重新写入回测内核。

## 1. 通用约定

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
