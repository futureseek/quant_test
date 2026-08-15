# CTA 回测与交易运行内核：架构基线

**状态：** 已确认当前 MVP 架构基线 v1.0
**更新时间：** 2026-08-16
**适用范围：** 加密货币 CTA 与中低频策略；第一阶段以 Binance 现货 OHLCV 为数据源。

## 1. 目标与边界

本项目不单独构建一个只能用于历史回测的程序，而是构建一套可复用的**交易运行内核**：同一策略、订单生命周期、风控与账本，可分别运行于历史回测、模拟交易和未来实盘。

```text
                    同一套 CtaStrategy
                           |
      +--------------------+--------------------+
      |                                         |
HistoricalRunner                         Live/PaperRunner（后续）
HistoricalFeed + SimBrokerGateway        WebSocket/REST + BrokerGateway
```

回测与实盘的差异必须局限在：

- **数据源：** 历史数据按时间回放，或实时行情推送；
- **Broker Gateway：** 模拟成交，或提交及接收交易所/券商订单回报；
- **账户权威来源：** 回测中本地账本为准，实盘中外部交易账户为准。

第一阶段不支持高频、盘口撮合、逐笔级回测、期权或复杂保证金模型。`on_tick` 作为未来兼容接口保留，但不以 OHLCV 数据伪造 tick 事件。

## 2. 设计原则

1. **策略与执行解耦。** 策略定义成套的进入与退出规则，并表达交易意图；它不修改现金或持仓，也不自行模拟费用和成交。
2. **回测与实盘同构。** 策略不应假定下单即成交；无论运行模式，都通过订单和成交事件获得结果。
3. **时间语义优先。** 所有内部时间均为 UTC。基于闭合 K 线生成的信号不得在同一根 K 线上成交。
4. **账本可审计。** 订单、成交、持仓、现金、权益和策略意图均需可追溯；结果可复现到数据、配置和代码版本。
5. **小接口、可替换组件。** 先定义稳定领域模型和协议；不为尚未存在的策略类型构建大而全的抽象。
6. **安全默认值。** 未实现的市场规则不得被静默假设。例如永续合约保证金、资金费率和做空规则尚未实现前，不允许把它们当作已支持。

## 3. 总体职责划分

```text
MarketDataFeed
  -> Engine（时间排序、状态更新、事件派发）
  -> Strategy（产生 Intent）
  -> RiskManager（审核/裁剪）
  -> ExecutionPolicy（目标仓位转订单、拆单）
  -> OrderManager（幂等与订单状态机）
  -> BrokerGateway（模拟或真实提交/回报）
  -> Ledger / Portfolio（记账与估值）
  -> Metrics / Reporting（评估与展示）
```

| 模块 | 负责内容 | 不负责内容 |
|---|---|---|
| `data` / `MarketDataFeed` | 规范化行情、UTC 对齐、历史回放或实时推送 | 策略决策、成交、PnL |
| `Engine` | 事件顺序、生命周期、状态同步和回调派发 | 策略逻辑、交易所请求细节 |
| `strategies` | 信号、策略状态、生成并解释交易意图 | 直接修改账户、模拟成交、计算全局绩效 |
| `features` | 通用在线指标与可持久化研究特征 | 下单、账户状态 |
| `RiskManager` | 下单前限制与运行时熔断 | 决定交易观点、实际成交价格 |
| `ExecutionPolicy` | 调仓、订单类型选择、拆单规则 | 与特定交易所通信 |
| `OrderManager` | 客户端订单 ID、状态机、幂等、订单关联 | 费用/滑点假设 |
| `BrokerGateway` | 提交/撤销订单；接收或模拟订单、成交回报 | 策略决策 |
| `Ledger` / `Portfolio` | 现金、持仓、权益、已/未实现 PnL、审计流水 | 交易信号 |
| `reporting` | 读取 K 线、订单和成交记录，计算回撤、收益、换手、交易统计与报告 | 改写账本或策略行为 |

## 4. 策略接口与事件模型

### 4.1 CTA 策略的职责

策略是状态化的业务组件，负责依据当时可见行情、指标和只读账户快照提出意图。首要策略范式是逐 K 线 CTA：单标的或少量标的、5 分钟至 1 小时等中低频数据。

**策略信号必须成套定义进入方式与退出方式。** 仅定义何时开仓不是完整策略；每一种入场信号必须同时说明该笔交易的退出规则。首版统一采用“入场信号 + 固定止损线 + 固定止盈线”的简单范式；反向信号、移动止损和最长持仓时间可在后续以同一接口扩展。

策略负责声明入场条件及退出参数（如 `stop_loss_pct`、`take_profit_pct`），而平台负责在实际入场成交后，按真实 `entry_price` 计算并管理对应的价格线。止损、止盈不能按信号 K 线收盘价预先固定，因为订单可能被拒绝、过期或以不同价格成交。

首版约束为单标的、long-only、禁止加仓、最多一笔活动交易。因此一次入场 Fill 唯一创建一个 `trade_id`；该 `trade_id` 的止损、止盈和退出结果彼此独立，不与账户聚合持仓或另一笔订单混淆。未来允许加仓或部分成交时，仍以每个真实入场批次的 `trade_id` 管理其退出计划。

建议的生命周期：

```python
class CtaStrategy(ABC):
    def on_init(self, ctx: StrategyContext) -> None: ...
    def on_start(self, ctx: StrategyContext) -> None: ...
    def on_bar(self, ctx: StrategyContext, bar: Bar) -> list[Intent]: ...
    def on_tick(self, ctx: StrategyContext, tick: Tick) -> list[Intent]: ...
    def on_order(self, ctx: StrategyContext, update: OrderUpdate) -> None: ...
    def on_trade(self, ctx: StrategyContext, fill: Fill) -> None: ...
    def on_stop(self, ctx: StrategyContext) -> None: ...
```

- `on_bar`：只在 K 线闭合后调用，是第一阶段唯一实际启用的数据回调。
- `on_tick`：未来仅由真实 tick 数据源触发。当前保留签名，不实现 tick 回放或策略验收。
- `on_order`：订单被接受、拒绝、取消、部分成交或完全成交时调用。
- `on_trade`：每次实际成交后调用。策略只能在此类回调后，把成交视为已发生。

同一时点多标的场景，Engine 内部应以 `MarketSlice` 聚合后排序，再逐一派发对应的 `on_bar`。后续可扩展为直接向组合型策略传递 `MarketSlice`，不改变底层事件与账本语义。

### 4.2 StrategyContext

`StrategyContext` 是平台注入的受限只读视图，包含：

- 当前 UTC 时间；
- 当前可见、已经闭合的行情与历史窗口；
- 当前现金、持仓、权益与未完成订单快照；
- 已更新的在线指标；
- 订单意图提交服务和结构化日志。

策略禁止直接读取 Parquet、修改账本或调用交易所 API。历史窗口必须截断至当前时点，防止未来函数。

### 4.3 Intent：策略的唯一交易出口

策略输出意图而非 `Order`。最初支持两类：

- `TargetPositionIntent`：希望某标的最终持有的数量；
- `MarketOrderIntent`：请求按市价买入或卖出指定数量。

`TargetPositionIntent` 更适合 CTA 调仓、风控裁剪和未来组合策略；`MarketOrderIntent` 便于表达明确开平仓动作。两者最终均由执行层转为订单。

每个意图必须带有：`intent_id`、策略名、决策时间、标的、原因/标签和请求量。策略产生的原始意图、风控后的意图、实际订单与成交必须分别保存。

## 5. 订单、成交与账本

### 5.0 交易记录与退出计划

`orderrecord.csv` 记录订单状态变化，用于审计下单、拒绝、过期和成交回报。`traderecord.csv` 则记录一笔完整交易，不再定义为“每次 Fill 一行”：入场 Fill 后创建一行；退出 Fill 后回填同一行；回测结束仍未退出时保留退出字段为空，`status=open`。

`traderecord.csv` 的最低字段契约为：

```text
trade_id, symbol, interval, direction, status,
entry_signal_bartime, entry_time, entry_price, quantity, entry_fee, entry_reason,
stop_loss_price, take_profit_price,
exit_trigger_bartime, exit_time, exit_price, exit_fee, exit_reason, fill_assumption,
return_rate, holding_bars
```

已平仓交易按下列口径计算：

```text
return_rate = ((exit_price - entry_price) * quantity - entry_fee - exit_fee)
              / (entry_price * quantity + entry_fee)
```

平台在记录真实入场 Fill 后创建 `TradePlan`，至少包含 `trade_id`、实际入场时间/价格/数量、止损价、止盈价和入场原因。`TradePlan` 是运行时状态，不要求策略直接修改；它在退出成交后关闭并回填同一条交易记录。

### 5.1 订单状态机

所有运行模式共用状态机：

```text
NEW -> ACCEPTED -> PARTIALLY_FILLED -> FILLED
                 -> REJECTED
                 -> CANCELLED
                 -> EXPIRED
```

当前现货 MVP 只实现市价订单，因此正常路径为 `NEW -> ACCEPTED -> FILLED`，在历史结束仍不能成交的订单标记为 `EXPIRED`。这是现有实现的回归语义；永续目标版本中入场和退出订单延迟到第一个可靠可成交时点的规则，以 [`strategy-trading-platform-roadmap.md`](strategy-trading-platform-roadmap.md) 为准。领域模型必须保留完整状态，避免未来加入限价单和部分成交时破坏兼容性。

订单关联必须可追踪：

```text
intent_id -> client_order_id -> broker_order_id -> fill_id
```

`client_order_id` 在提交 Gateway 前生成并持久化。实盘请求超时后，系统可依此查询订单状态，防止重复下单。

### 5.2 BrokerGateway

`BrokerGateway` 是唯一了解外部交易系统或模拟规则的边界：

- `SimBrokerGateway`：根据下一根 bar 开盘价、滑点、手续费和成交量规则产生回报；
- `BinanceBrokerGateway`：未来使用 REST/WebSocket 管理 Binance 订单与回报；
- `QmtBrokerGateway`：仅在项目实际接入 QMT 时实现。

`ExecutionPolicy` 不直接发送网络请求。它只把通过风控的意图转为订单请求，例如“当前持仓与目标持仓的差额，以市价一次调仓”。

### 5.3 账本与对账

- 回测：`Ledger` 是现金、持仓、权益与成交的唯一权威。
- 实盘：交易所/券商账户是权威；本地 `Ledger` 是审计镜像。

实盘启动、重连和定期运行时必须调用 `reconcile()`：获取外部余额、持仓和未完成订单，比对本地状态，补齐已知事件；无法自动解释的差异必须冻结新开仓并告警，不能静默继续交易。

## 6. 数据、特征与时间语义

### 6.1 Bar 回测的标准事件顺序

第一阶段采用 `signal_on_close / fill_on_next_open`，并在每根 Bar 上优先检查已有交易的退出价格线：

```text
bar t+1 开盘
  -> SimBrokerGateway 按规则处理 t 的待执行市价订单
  -> 生成 OrderUpdate / Fill，Ledger 入账
  -> 入场 Fill 创建 TradePlan，并基于实际 entry_price 计算止损/止盈价

bar t+1 形成期间
  -> Engine 优先检查所有活动 TradePlan 是否被该 Bar 的价格触发
  -> 命中时生成退出 Fill，关闭 TradePlan 并回填同一条 traderecord

bar t+1 闭合
  -> 更新行情快照、在线指标和权益估值
  -> strategy.on_bar(ctx, bar_t+1)，仅在无活动交易时评估新的入场信号
  -> 记录 Intent，执行预交易风控，创建待执行入场订单
  -> strategy.on_order(...) / strategy.on_trade(...)
```

由 `bar t` 收盘信息生成的入场信号不得以 `bar t` 的 close 成交。每笔订单必须记录决策时间、提交时间、可成交时间、基准价格和最终成交价格。

当前数据源只有 OHLCV，不包含买一卖一、订单簿或逐笔成交；因此首版退出遵循确定性的 OHLC 假设：开盘已越过价格线时按开盘价退出；K 线内只触及一条线时按该触发价退出；同一根 K 线同时触及止损与止盈时，采用保守的“止损优先”。退出记录必须用 `fill_assumption` 写明 `open_gap_stop`、`open_gap_take_profit`、`ohlc_stop_loss`、`ohlc_take_profit` 或 `ohlc_stop_first` 等假设。所有退出价格同样需要施加卖出滑点并按交易对 tick 对齐。

### 6.2 特征职责

- **可复用增量指标：** 可放在 `quant.indicators`，实现 `warmup`、`update(event)`、`is_ready` 与只读当前值；例如 SMA、EMA、ATR、滚动波动率。组件只负责计算，不读取数据文件、不持久化结果，也不产生交易观点。
- **策略运行时特征：** 由策略在 `on_bar` 中基于当时可见行情和指标状态计算。策略负责选择指标、参数及组合方式，并将本次实际使用的特征快照交给运行记录器。
- **策略内部短期状态：** 可由策略维护，例如上次信号、入场订单引用；不可与公共行情或账户事实混淆。

项目不建立独立特征 Parquet、特征数据库或每日特征预计算任务。特征只随该次回测、模拟盘或实盘的 K 线运行记录持久化，用于信号审计和跨模式对比；看板不得另行重算一套特征。第一阶段先实现可靠历史窗口、策略预热和同一增量实现的历史/实时一致性测试，不急于建立庞大的指标库。

## 7. 风控与执行

```text
Intent -> PreTradeRisk -> ExecutionPolicy -> OrderManager -> BrokerGateway
```

Phase 2 的预交易风控从 JSON 文件加载，而非硬编码在策略或引擎中。默认文件为 `configs/risk.json`，数值小数使用字符串表示，便于无精度损失地解析为 `Decimal`。现有 `configs/risk.yaml` 不作为 Phase 2 的读取源。

Phase 2 的预交易风控：

- 仅 Binance 现货、long-only；
- 不允许现金为负或负仓位；
- 最大单标的名义金额/权重；
- 最大总敞口；
- 交易对数量精度、最小数量、最小名义金额验证；
- 拒绝无效价格、数量和过期信号。

后续运行时风控：最大杠杆、单日亏损限制、最大回撤暂停、订单频率、连续拒单、断线和对账失败熔断。

交易对规则由 `InstrumentSpec` 提供，包括价格/数量精度、最小下单量、最小名义金额、费率类型和市场类别。规则属于适配器/配置，不属于策略参数。成本、绩效和年化计算口径由 `research/performance-metrics-spec.md` 定义；费率和滑点必须作为每次回测运行的显式配置保存。年化因子属于后续 reporting 配置，而非回测内核配置。

## 8. 第一阶段的明确范围

第一阶段目标是得到可被测试、审计并可承接未来实盘 Gateway 的最小 CTA 回测闭环：

- 单标的 Binance 现货；
- 已归档的 5 分钟或 1 小时 OHLCV；
- `on_bar`、市价入场意图、下一根开盘价模拟成交；
- 每笔入场交易都有基于真实成交价生成的止损线和止盈线；平台在策略评估新入场前优先检查退出；
- 固定 taker 手续费和固定 bps 滑点；
- long-only、现金账户、完整订单/成交/持仓/权益账本；
- 基础绩效：总收益、年化收益、波动率、Sharpe、最大回撤、换手、交易次数与胜率；
- 一个简单均线交叉策略作为端到端验收样例；
- 单元测试覆盖时间语义、手续费、滑点、拒单、订单状态和 PnL。

第一阶段不做：实时连接、真实下单、tick、盘口、部分成交、限价单、杠杆、做空、永续资金费率、多资产组合调仓、参数优化和机器学习训练。

## 9. 分阶段路线图与验收标准

### Phase 0：领域契约与测试夹具

交付：`Bar`、`Tick`、`Intent`、`Order`、`OrderUpdate`、`Fill`、`Position`、`PortfolioSnapshot`、`InstrumentSpec` 等不可变模型；固定小型 OHLCV 测试数据。

验收：时间必须带 UTC；非法数量/价格无法构造或被清晰拒绝；订单状态转换可独立测试。

### Phase 1：最小历史 CTA 引擎

交付：`HistoricalFeed`、Engine 生命周期、`CtaStrategy.on_bar`、`SimBrokerGateway`、现金/持仓账本与下一根开盘成交语义。

验收：给定固定数据、策略和配置，结果完全确定；信号不可能在产生它的同一根 K 线上成交；策略能收到订单和成交回调。

### Phase 2：成本、风控和绩效

交付：固定费率与滑点、`InstrumentSpec` 校验、从 JSON 加载的 long-only 风控，以及 K 线、订单和交易级原始记录。整体绩效不在回测内核计算，而由后续 reporting 流程读取 `traderecord.csv` 后完成。

验收：费用、滑点与单笔 `return_rate` 可由手工样例复算；超额订单会被拒绝且账本保持一致；原始记录链接回运行配置与输入数据。

### Phase 3：策略与数据能力扩展

交付：成套进入/退出策略范式、交易级 `traderecord.csv`、基于 OHLC 的止盈止损退出器、均线交叉验收策略、预热/历史窗口、基础在线指标；多标的 MarketSlice 与目标持仓调仓能力。

验收：每个入场 Fill 都有唯一交易记录和退出计划；止损、止盈、开盘跳空及同 Bar 双触发均可复算；未平仓交易退出字段为空；数据缺口和未预热指标有明确行为与报告。

### Phase 4：模拟交易与实盘准备

交付：实时 `MarketDataFeed`、状态持久化、BrokerGateway 协议、账户查询和 `reconcile()`；先接 paper trading。

验收：重启后能够恢复策略状态、本地账本和未完成订单；对账差异阻断开仓并生成告警；策略代码不因 Runner 变化而改动。

### Phase 5：交易所/券商适配与更真实的成交

交付：经单独授权后实现 Binance 或 QMT Gateway；限价单、部分成交、费率层级、成交量限制，及永续合约所需保证金/资金费率规则。

验收：外部回报可完整映射至内部事件；网络超时、拒单、重复回报、乱序回报和重连均可测试；所有订单可按 `client_order_id` 追踪。

## 10. 推荐目录（实现时可微调）

```text
src/quant/
  core/
    events.py          # Bar、Tick、MarketSlice、OrderUpdate、Fill
    instruments.py     # InstrumentSpec
    strategy.py        # CtaStrategy、StrategyContext、Intent
  trading/
    engine.py          # 事件调度与生命周期
    order_manager.py   # 幂等、状态机和订单关联
    execution.py       # 调仓、订单转换、拆单
    risk.py             # 预交易与运行时风控
    portfolio.py        # 持仓、现金、估值
    ledger.py           # 审计流水
    gateways/
      base.py
      simulated.py
      binance.py        # 后续
      qmt.py            # 仅按需实现
  backtest/
    historical_feed.py
    runner.py
    records.py        # K 线、订单、成交的原始 CSV 记录
  features/
    indicators.py
  strategies/
    moving_average.py  # 端到端验收策略
  reporting/
    metrics.py        # 从原始记录计算绩效与归因
  live/
    runner.py          # 后续
    reconciliation.py  # 后续
    state_store.py     # 后续
```

## 11. 待后续确认的决策

下列问题在进入对应阶段前确认即可，不阻塞 Phase 0：

- 首版手续费和滑点的默认参数，以及是否允许策略配置覆盖；
- 日线/小时线数据下“下一根开盘”缺失时，订单应过期还是延至下一可用 bar；
- 多标的 Phase 3 的资金分配模型：目标数量、目标名义金额或目标权重的优先级；
- 首个实盘/模拟交易接入目标：Binance 还是 QMT；
- 状态存储选型（本地 SQLite、DuckDB 或其他）与告警渠道。

## 12. 参考架构

- [WonderTrader](https://github.com/wondertrader/wondertrader)：CTA、SEL、HFT 等策略范式使用不同引擎；本项目当前采用 CTA 逐 bar 模型，未来再扩展组合型策略。
- [QuantConnect LEAN：事件生命周期](https://www.quantconnect.com/docs/v2/writing-algorithms/key-concepts/event-handlers)：参考数据、风险、执行与订单事件的解耦顺序。
- [QuantConnect LEAN：执行模型](https://www.quantconnect.com/docs/v2/writing-algorithms/algorithm-framework/execution/key-concepts)：参考风险调整目标与执行模型分离。
- [Backtrader：Cerebro](https://www.backtrader.com/docu/cerebro/)：参考数据、策略、Broker、分析器与运行引擎的职责拆分。

本文件是当前架构基线。实现过程中若发现其无法覆盖真实策略或数据约束，应先更新本文件并记录变更原因，再调整公开接口。
