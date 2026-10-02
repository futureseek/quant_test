"""独立展示回测交易级绩效；不参与回测或绩效计算。"""

from __future__ import annotations

import json
import sys
from decimal import Decimal
from pathlib import Path

import polars as pl
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from quant.performance.dashboard import (  # noqa: E402
    PerformanceRun,
    discover_runs,
    equity_figure,
    filter_options,
    read_attribution,
    read_daily_equity,
    read_diagnostics,
    read_summary,
    read_trades,
)

PERFORMANCE_ROOT = PROJECT_ROOT / "reports" / "performance"


def _format_decimal(value: object, *, suffix: str = "") -> str:
    if value is None:
        return "—"
    if isinstance(value, Decimal):
        return f"{value:f}{suffix}"
    return f"{value}{suffix}"


def _format_rate(value: object) -> str:
    if value is None:
        return "—"
    if isinstance(value, Decimal):
        return f"{value * Decimal('100'):.4f}%"
    return str(value)


def _render_run_summary(summary: dict[str, object]) -> None:
    st.caption(
        f"{summary['symbol']} · {summary['interval']} · {summary['strategy_name']} · "
        f"{summary['data_start']} 至 {summary['data_end']}"
    )
    parameters = json.loads(str(summary["strategy_parameters_json"]))
    with st.expander("运行与策略参数", expanded=False):
        st.json(
            {
                "run_id": summary["run_id"],
                "strategy_name": summary["strategy_name"],
                "strategy_parameters": parameters,
                "quote_currency": summary["quote_currency"],
            }
        )
    first, second, third, fourth = st.columns(4)
    first.metric(
        "已平仓净收益",
        _format_decimal(summary["closed_net_pnl"], suffix=f" {summary['quote_currency']}"),
    )
    second.metric("胜率", _format_rate(summary["win_rate"]))
    third.metric("Profit Factor", _format_decimal(summary["profit_factor"]))
    fourth.metric("平均单笔收益率", _format_rate(summary["mean_return_rate"]))
    first, second, third, fourth = st.columns(4)
    first.metric("交易数", str(summary["trade_count"]))
    second.metric("已平 / 未平", f"{summary['closed_trade_count']} / {summary['open_trade_count']}")
    third.metric("平均持仓 K 线", _format_decimal(summary["mean_holding_bars"]))
    fourth.metric("止盈 / 止损", f"{summary['take_profit_count']} / {summary['stop_loss_count']}")
    first, second, third, fourth = st.columns(4)
    first.metric("平均盈利收益率", _format_rate(summary.get("average_win_return_rate")))
    second.metric("平均亏损收益率", _format_rate(summary.get("average_loss_return_rate")))
    third.metric("盈亏收益比", _format_decimal(summary.get("win_loss_payoff_ratio")))
    fourth.metric("每笔期望净收益", _format_decimal(summary.get("expectancy_net_pnl")))
    first, second, third, fourth = st.columns(4)
    first.metric(
        "Long / Short 交易",
        f"{summary.get('long_trade_count', '—')} / {summary.get('short_trade_count', '—')}",
    )
    second.metric("Long 净收益", _format_decimal(summary.get("long_closed_net_pnl")))
    third.metric("Short 净收益", _format_decimal(summary.get("short_closed_net_pnl")))
    fourth.metric(
        "最大连续胜 / 负",
        f"{summary.get('max_consecutive_wins', '—')} / "
        f"{summary.get('max_consecutive_losses', '—')}",
    )


def _render_trade_table(frame: pl.DataFrame) -> None:
    columns = [
        "trade_id",
        "symbol",
        "position_side",
        "status",
        "entry_time",
        "entry_price",
        "exit_time",
        "exit_price",
        "quantity",
        "total_fee",
        "net_pnl",
        "calculated_return_rate",
        "result",
        "holding_bars",
        "holding_seconds",
        "exit_reason",
        "fill_assumption",
    ]
    display = frame.select(columns).to_pandas()
    st.dataframe(
        display,
        width="stretch",
        hide_index=True,
        column_config={
            "calculated_return_rate": st.column_config.NumberColumn("单笔收益率", format="%.6f"),
            "net_pnl": st.column_config.NumberColumn("净收益", format="%.6f"),
            "total_fee": st.column_config.NumberColumn("总费用", format="%.6f"),
            "holding_bars": st.column_config.NumberColumn("持仓 K 线", format="%d"),
            "holding_seconds": st.column_config.NumberColumn("持仓秒数", format="%d"),
        },
    )


def _select_run(runs: tuple[PerformanceRun, ...]) -> PerformanceRun:
    target = st.session_state.get("performance_target")
    target_version = st.session_state.get("performance_target_version")
    labels = [run.label for run in runs]
    default = next(
        (
            index
            for index, run in enumerate(runs)
            if run.run_id == target and run.performance_version == target_version
        ),
        0,
    )
    label = st.selectbox("选择绩效运行", options=labels, index=default)
    return next(run for run in runs if run.label == label)


st.title("绩效分析")
st.caption("独立读取已生成的交易绩效 Parquet；本页不执行回测，也不重新计算指标。")

runs = discover_runs(PERFORMANCE_ROOT)
if not runs:
    st.info(
        "尚无可展示的绩效结果。请先运行回测，再执行："
        "`.\\.venv\\Scripts\\python.exe -m quant.performance --config configs\\performance.json`"
    )
    st.stop()

run = _select_run(runs)
try:
    summary = read_summary(run)
    all_trades = read_trades(run)
except (OSError, ValueError, pl.exceptions.PolarsError) as error:
    st.error(f"无法读取绩效结果：{error}")
    st.stop()

_render_run_summary(summary)
daily_equity = read_daily_equity(run)
if not daily_equity.is_empty():
    st.subheader("日度账户权益")
    st.plotly_chart(
        equity_figure(daily_equity, quote_currency=str(summary["quote_currency"])),
        width="stretch",
    )
if run.performance_version or (run.summary_path.parent / "diagnostics.parquet").is_file():
    st.subheader("信号与执行诊断")
    try:
        diagnostics = read_diagnostics(run)
        attribution = read_attribution(run)
    except (OSError, ValueError, pl.exceptions.PolarsError) as error:
        st.warning(f"诊断或归因产物不可用：{error}")
    else:
        facts = diagnostics.row(0, named=True)
        funnel = st.columns(4)
        for column, key, label in zip(
            funnel,
            ("signal_count", "rejected_signal_count", "filled_order_count", "delayed_order_count"),
            ("信号", "风控拒绝", "成交订单", "延迟订单"),
            strict=True,
        ):
            column.metric(label, facts[key])
        costs = st.columns(2)
        costs[0].metric("滑点成本", _format_decimal(facts["slippage_cost"]))
        costs[1].metric("资金费现金流", _format_decimal(facts["funding_cash_flow"]))
        st.caption("手续费按下方归因表的 fees 列展示；数值直接来自绩效 Parquet。")
        st.json(facts["rejection_reasons_json"])
        st.dataframe(diagnostics.to_pandas(), hide_index=True, width="stretch")
        st.subheader("持仓方向、标的与退出原因归因")
        st.dataframe(attribution.to_pandas(), hide_index=True, width="stretch")
st.divider()
st.subheader("逐笔交易")
first, second, third = st.columns(3)
statuses = first.multiselect("状态", options=filter_options(all_trades, "status"))
sides = second.multiselect("持仓方向", options=filter_options(all_trades, "position_side"))
exit_reasons = third.multiselect("退出原因", options=filter_options(all_trades, "exit_reason"))
trades = read_trades(
    run,
    statuses=tuple(statuses),
    sides=tuple(sides),
    exit_reasons=tuple(exit_reasons),
)
st.caption(f"筛选后 {trades.height} 笔交易")
if trades.is_empty():
    st.info("当前筛选条件下没有交易记录。")
else:
    _render_trade_table(trades)
