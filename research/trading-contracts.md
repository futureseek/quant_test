# TRADE-001 永续交易核心契约

**状态：** `DONE`

**契约版本：** `1`

## 1. 单一领域模型

系统内部只保留版本化的新交易模型，不同时维护 legacy 领域对象：

- `InstrumentSpec` 对永续合约强制声明 `contract_type=PERPETUAL` 和与报价币一致的 `margin_asset`；
- `PositionSide` 只描述净持仓方向：`long` 或 `short`；
- `PositionEffect` 只描述订单作用：`open` 或 `close`；
- `OrderSide` 只描述交易所指令：`buy` 或 `sell`；
- Intent、Order、OrderUpdate、Fill、Trade、Position 和 AccountSnapshot 使用同一个交易契约版本。

订单方向映射固定为：

| position_side | position_effect | order_side |
| --- | --- | --- |
| long | open | buy |
| long | close | sell |
| short | open | sell |
| short | close | buy |

任何不匹配组合在对象构造时拒绝，不能根据单独的 `buy/sell` 推测持仓方向。

## 2. 身份与状态

Intent 必须显式提供稳定 `intent_id`、策略版本、决策时间和来源事件时间。订单、成交和交易沿以下字段关联：

```text
intent_id
  -> client_order_id
  -> broker_order_id
  -> fill_id
  -> trade_id
```

正式订单状态机为：

```text
CREATED -> SUBMITTED -> ACCEPTED -> PARTIALLY_FILLED -> FILLED
                              |-> REJECTED
                              |-> EXPIRED
                              |-> CANCEL_PENDING -> CANCELED
```

终态不可恢复为活动状态，累计成交量不得倒退或超过订单数量。

## 3. 运行产物

新版 `traderecord.csv` 和 `orderrecord.csv` 写出 `schema_version=1`。交易记录使用显式 `position_side`、开平仓订单方向和完整 entry/exit 身份链，不再写出模糊的 `direction` 字段。`run_manifest.json` 保存交易契约版本以及 InstrumentSpec 版本和永续身份。

## 4. Legacy 迁移边界

legacy 只存在于 `quant.performance.loader` 的 CSV 输入边界：

- 无 `schema_version` 的旧记录必须提供 `direction`；
- loader 将旧方向立即转换为核心 `PositionSide`；
- 带 `schema_version` 的新记录必须提供显式方向与身份链，并拒绝混入 `direction`；
- 转换完成后，计算器、领域模型和新运行产物中不存在 legacy 交易形式。

## 5. 当前执行边界

现货 cash-only 回归引擎已经改用新契约，但只执行 `long`。收到 `short` 会明确失败；short 成交、保证金和永续 PnL 由后续任务实现。`TargetPositionIntent` 继续作为契约保留，本任务不实现组合调仓。
