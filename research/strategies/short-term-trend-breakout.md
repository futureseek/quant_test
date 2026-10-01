# 短周期趋势通道突破策略设计

**版本：** 1.0
**更新日期：** 2026-10-02
**状态：** 已实现基线

本文档定义第一套正式研究策略的市场假设、特征、入场、退出和回测接入方式。本文只规定策略思想和功能边界，不包含具体实现代码。通用策略生命周期、订单、撮合、账本和风控语义以 [策略与交易运行技术规范](../trading-runtime-spec.md) 为准。

## 1. 策略定位

策略名称暂定为 `trend_breakout`，运行在 Binance USDⓈ-M 永续合约的 5 分钟闭合 K 线上，支持 long 和 short。

策略用于研究山寨币在短周期内脱离近期价格区间后的方向性延续。第一版只研究入场逻辑是否具有价值，退出保持简单、固定和可比较：

- 入场时声明止损比例；
- 入场时声明止盈比例；
- 平台按实际成交价生成保护价格；
- 平台保留默认 5 小时最大持仓保护；
- 第一版不实现移动止损和复杂主动退出。

策略不负责仓位计算、订单状态、滑点、手续费、撮合、账本和资金费率。

## 2. 市场假设

策略基于以下假设：

1. 山寨币在短时间盘整后，价格有效离开近期区间时可能出现方向延续；
2. 只有影线穿越区间、收盘回到区间内的行情更容易是假突破；
3. 与中期趋势一致的突破比逆势突破更稳定；
4. 强势收盘和成交活跃度提升可以过滤一部分低流动性价格偏移；
5. 波动过低时突破缺少空间，波动过高时下一开盘追入风险过大；
6. 趋势突破策略不要求高胜率，需要用受控止损和相对更大的止盈覆盖失败信号。

第一版不假设这些条件必然盈利。策略开发后的历史研究需要分别验证每个条件对信号数量、胜率、收益和成本的影响。

## 3. 策略在框架中的位置

正式策略必须继承统一策略基类 `CtaStrategy`，复用基类固定生命周期：

```text
check_exit
  -> calculate_features
  -> check_entry
```

第一版的职责分配为：

- `calculate_features`：只根据当前及过去的闭合 K 线计算市场特征；
- `check_entry`：结合特征、当前仓位和待处理订单判断是否产生 long 或 short 入场 Intent；
- `check_exit`：第一版不产生主动退出 Intent，保护退出交给平台；
- 平台：处理风险预算、订单、下一可靠开盘成交、止盈止损、账本和运行记录。

策略不得直接修改账户，不得假定订单已经成交，也不得调用交易所接口。

## 4. 决策周期和数据范围

第一版只使用 5 分钟成交价 K 线中的 OHLCV。

当前闭合 K 线在调用策略前已经加入历史窗口，因此所有通道和基准计算都必须明确区分：

```text
previous_bars = 当前 K 线之前的历史
current_bar   = 当前刚闭合的 K 线
```

价格通道、成交量基准和上一时点特征不能包含当前 K 线。当前 K 线只用于判断本次是否触发信号。

第一版不要求 15 分钟或 1 小时数据同时进入 StrategyContext。中期趋势先用 5 分钟慢速 EMA 表达，避免在验证策略思想前扩展多周期 Feed。

## 5. 策略参数

所有参数通过回测配置传入，不在策略代码中写死。第一版建议使用以下基准：

| 参数 | 初始值 | 作用 |
|---|---:|---|
| `channel_window` | 24 | 使用前 24 根 5m K 线形成两小时价格区间 |
| `ema_fast_window` | 20 | 快速趋势，约 100 分钟 |
| `ema_slow_window` | 60 | 慢速趋势，约 5 小时 |
| `atr_window` | 14 | 近期真实波动水平 |
| `volume_window` | 20 | 近期正常成交量基准 |
| `min_volume_ratio` | 1.2 | 当前成交量相对历史中位数的最低倍数 |
| `min_body_ratio` | 0.5 | 当前实体占 K 线范围的最低比例 |
| `long_close_location` | 0.7 | long 信号要求收盘位于 K 线上方区域 |
| `short_close_location` | 0.3 | short 信号要求收盘位于 K 线下方区域 |
| `min_breakout_atr` | 0.05 | 排除仅轻微越过通道的信号 |
| `max_breakout_atr` | 1.0 | 排除已经过度延伸的追价信号 |
| `min_atr_pct` | 待真实分布确认 | 排除波动过低状态 |
| `max_atr_pct` | 待真实分布确认 | 排除极端波动状态 |
| `stop_loss_pct` | 0.015 | 1.5% 保护止损 |
| `take_profit_pct` | 0.03 | 3% 保护止盈 |
| `warmup_bars` | 300 | EMA、ATR 和成交量特征预热 |

这些值是首轮研究基准，不代表最优参数。正式研究应先固定大多数参数，每轮只改变一个主要维度。

## 6. 特征计算

### 6.1 价格通道

使用当前 K 线之前的 `channel_window` 根 K 线：

```text
channel_high = previous_bars 中 high 的最大值
channel_low  = previous_bars 中 low 的最小值
```

当前收盘高于 `channel_high` 表示向上突破，低于 `channel_low` 表示向下突破。当前 K 线自身不能参与通道计算。

### 6.2 EMA 趋势

计算快速 EMA、慢速 EMA 和慢速 EMA 的变化：

```text
ema_fast
ema_slow
ema_slow_slope = 当前 ema_slow - 上一根 ema_slow
```

多头趋势状态：

```text
ema_fast > ema_slow
ema_slow_slope > 0
```

空头趋势状态：

```text
ema_fast < ema_slow
ema_slow_slope < 0
```

EMA 只作为方向过滤器，不直接作为交叉入场信号。

### 6.3 ATR 和相对波动率

根据前一收盘价和当前 OHLC 计算 True Range，再计算 `atr_window` 周期 ATR：

```text
atr_pct = atr / current_close
```

只有 `atr_pct` 处于可交易范围内才允许入场。该过滤避免在几乎没有波动时交易，也避免在异常跳动后追价。

### 6.4 突破强度

将突破距离按 ATR 标准化：

```text
long_breakout_strength  = (current_close - channel_high) / atr
short_breakout_strength = (channel_low - current_close) / atr
```

突破强度低于下限时确认不足，高于上限时可能已经过度延伸。

### 6.5 收盘位置

计算当前收盘在整根 K 线中的位置：

```text
close_location = (close - low) / (high - low)
```

long 信号要求收盘靠近最高价，short 信号要求收盘靠近最低价，用于排除留下明显反向影线的突破。

当 `high == low` 时当前 K 线没有有效方向信息，相关信号必须为 false。

### 6.6 实体强度

```text
body_ratio = abs(close - open) / (high - low)
```

long 要求阳线且实体比例达到阈值，short 要求阴线且实体比例达到阈值。该特征用于排除主要由上下影线组成的弱方向 K 线。

### 6.7 相对成交量

成交量基准使用当前 K 线之前 `volume_window` 根 K 线成交量的中位数：

```text
volume_ratio = current_volume / historical_volume_median
```

使用中位数可以降低少量异常成交量对基准的影响。当前成交量不得进入历史基准。

## 7. Long 入场条件

只有以下条件全部满足时产生 long 入场 Intent：

1. 所有特征窗口已经完成预热；
2. 当前没有该标的活动仓位；
3. 当前没有待处理入场或退出订单；
4. 当前收盘价高于前期通道上轨；
5. `ema_fast > ema_slow`；
6. `ema_slow_slope > 0`；
7. long 突破强度位于配置区间；
8. 当前 K 线收阳；
9. 收盘位置不低于 long 阈值；
10. 实体比例不低于最低阈值；
11. 相对成交量不低于最低倍数；
12. ATR 百分比处于可交易范围。

Intent 使用：

```text
position_side   = long
position_effect = open
order_side      = buy
reason          = channel_breakout_long
```

## 8. Short 入场条件

short 规则与 long 对称：

1. 所有特征窗口已经完成预热；
2. 当前没有该标的活动仓位；
3. 当前没有待处理订单；
4. 当前收盘价低于前期通道下轨；
5. `ema_fast < ema_slow`；
6. `ema_slow_slope < 0`；
7. short 突破强度位于配置区间；
8. 当前 K 线收阴；
9. 收盘位置不高于 short 阈值；
10. 实体比例不低于最低阈值；
11. 相对成交量不低于最低倍数；
12. ATR 百分比处于可交易范围。

Intent 使用：

```text
position_side   = short
position_effect = open
order_side      = sell
reason          = channel_breakout_short
```

## 9. 退出方式

第一版 `check_exit` 不实现策略主动退出。开仓 Intent 同时声明 `stop_loss_pct` 和 `take_profit_pct`。

订单在下一根可靠 K 线开盘实际成交后，平台基于实际成交价生成保护价格：

- long：止损低于入场价，止盈高于入场价；
- short：止损高于入场价，止盈低于入场价；
- 开盘跳过保护线时按开盘参考价处理；
- 同一根 K 线同时触发止盈止损时止损优先；
- 最终退出价格继续计算滑点和费用；
- 未触发保护退出时，平台最大持仓时间继续生效。

固定止盈止损的目的是先评估入场信号，不在第一轮同时优化复杂退出。后续只有在入场逻辑得到基本验证后，才考虑通道失效、移动止损或趋势反转退出。

## 10. 仓位与执行边界

策略需要产生合法的 MarketOrderIntent，但不负责计算最终风险仓位。

永续回测中，平台根据账户权益、风险比例、止损距离、费用、滑点和合约精度重新计算 approved quantity。策略配置中的请求数量只用于满足当前 Intent 契约和审计，不应被当作最终仓位算法。

当前 K 线收盘产生 Intent，订单在下一根可靠 K 线开盘执行。策略不得按信号 K 线收盘价假定已经成交。

## 11. 特征审计

策略的 `feature_columns` 至少包括：

- `channel_high`；
- `channel_low`；
- `ema_fast`；
- `ema_slow`；
- `ema_slow_slope`；
- `atr`；
- `atr_pct`；
- `long_breakout_strength`；
- `short_breakout_strength`；
- `close_location`；
- `body_ratio`；
- `volume_median`；
- `volume_ratio`；
- `trend_long_ok`；
- `trend_short_ok`；
- `volatility_ok`；
- `volume_ok`；
- `candle_strength_ok`；
- `long_signal`；
- `short_signal`。

这些特征随每根 K 线进入运行记录，用于解释为什么入场、为什么没有入场以及哪个过滤条件最严格。

## 12. 回测时选择策略

策略选择应继续由回测配置文件控制，而不是修改 Runner 或在代码中切换。

回测配置中的 `strategy` 部分包含：

```json
{
  "strategy": {
    "name": "trend_breakout",
    "parameters": {
      "channel_window": 24,
      "ema_fast_window": 20,
      "ema_slow_window": 60,
      "atr_window": 14,
      "volume_window": 20,
      "stop_loss_pct": "0.015",
      "take_profit_pct": "0.03"
    }
  }
}
```

其中：

- `strategy.name` 选择受控策略注册表中的策略；
- `strategy.parameters` 传递该策略自己的参数；
- Runner 只读取统一 BacktestConfig，不知道具体策略实现；
- 策略注册表负责从名称创建对应的 `CtaStrategy` 子类；
- 未注册名称必须明确失败，不允许通过配置导入任意 Python 类。

当前 CLI 回测入口已经按该方式工作。现有配置使用 `moving_average`，将名称改为注册后的 `trend_breakout` 并提供对应参数即可选择新策略。

Streamlit 回测页面和 BacktestControlService 已改为受控策略选择：

1. 下拉框只显示注册表中的允许策略；
2. 选择策略后展示该策略声明的参数表单；
3. 页面生成任务专属 resolved_config；
4. CLI 和页面继续调用同一个策略注册表和回测服务；
5. 页面不得接受任意模块名或类名。

当前注册表包含工程验收用的 `moving_average` 和正式研究用的 `trend_breakout`。CLI 与页面均通过同一个注册表创建策略。

## 13. 初始研究顺序

第一轮研究不同时优化所有参数，建议按以下顺序：

1. 固定其他条件，比较 `channel_window` 为 12、24、48；
2. 固定通道，比较 EMA 组合 10/40、20/60、30/90；
3. 检查成交量过滤 1.0、1.2、1.5；
4. 检查过滤条件是否导致信号过少；
5. 止盈止损保持基准值，先判断入场是否具有方向性；
6. 分别在每个正式白名单币种上运行，不把单一币种结果当作总体结论。

## 14. 第一版非目标

- 自动参数搜索；
- 机器学习预测；
- 15m 或 1h 多周期 Feed；
- 复杂主动退出；
- 移动止损；
- 加仓、减仓和反手；
- 多币种同时持仓；
- 根据单次回测收益自动选择参数或进入模拟盘。

## 15. 开发验收重点

后续实现至少需要验证：

- 策略类继承 `CtaStrategy`；
- 当前 K 线不参与前期通道和成交量基准；
- long、short、无信号和预热不足均有固定夹具；
- 相同历史批量和逐根计算得到相同特征及 Intent；
- 无未来数据；
- 参数非法时明确失败；
- 有持仓或待处理订单时不重复进入；
- 每个 Intent 具有稳定 ID、明确方向和原因；
- 止盈止损参数进入平台保护退出链路；
- 所有声明特征写入 K 线审计记录；
- 配置文件、CLI 和页面选择同一个注册策略。
