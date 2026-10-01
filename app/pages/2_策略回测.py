"""Formal dataset-bound backtest control page."""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import streamlit as st

from quant.application import (
    ArtifactCatalog,
    ArtifactDiscoveryService,
    BacktestApplicationService,
    BacktestControlService,
    BacktestRequest,
    BacktestRunRequest,
    JobService,
    JobStatus,
    JobType,
)
from quant.strategies import required_history_bars, strategy_definitions

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_ROOT = PROJECT_ROOT / "data"
BACKTEST_ROOT = PROJECT_ROOT / "reports" / "backtests"
PERFORMANCE_ROOT = PROJECT_ROOT / "reports" / "performance"
JOB_ROOT = PROJECT_ROOT / "reports" / "jobs"
RISK_CONFIG = PROJECT_ROOT / "configs" / "risk_usdm.json"


def _catalog() -> ArtifactCatalog:
    injected = st.session_state.get("_artifact_catalog")
    if isinstance(injected, ArtifactCatalog):
        return injected
    return ArtifactDiscoveryService(
        data_root=DATA_ROOT,
        backtest_root=BACKTEST_ROOT,
        performance_root=PERFORMANCE_ROOT,
    ).discover()


def _control_service() -> BacktestControlService:
    injected = st.session_state.get("_backtest_control_service")
    if isinstance(injected, BacktestControlService):
        return injected
    return BacktestControlService(
        data_root=DATA_ROOT,
        backtest_root=BACKTEST_ROOT,
        risk_config_path=RISK_CONFIG,
    )


def _application_service() -> BacktestApplicationService:
    injected = st.session_state.get("_backtest_application_service")
    if isinstance(injected, BacktestApplicationService):
        return injected
    return BacktestApplicationService()


def _job_service() -> JobService:
    injected = st.session_state.get("_job_service")
    if isinstance(injected, JobService):
        return injected
    return JobService(JOB_ROOT)


def _minute(value: str, *, warmup: int = 0) -> str:
    timestamp = datetime.fromisoformat(value).astimezone(UTC) + timedelta(minutes=warmup)
    return timestamp.strftime("%Y%m%d%H%M")


def _interval_minutes(interval: str) -> int:
    return {"1m": 1, "5m": 5, "15m": 15, "1h": 60}[interval]


def _job_id() -> str:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    return f"backtest-{timestamp}-{uuid4().hex[:8]}"


st.title("策略回测")
st.caption("Verified Dataset · USDⓈ-M 永续 · 单轮受控回测")

catalog = _catalog()
datasets = catalog.datasets
if not datasets:
    st.info("没有可用于正式回测的 verified dataset。请先在数据中心发布数据集。")
    st.stop()

by_label = {
    f"{item.symbol} · {item.month} · {item.alias} · {item.dataset_id[:18]}…": item
    for item in datasets
}
selected_label = st.selectbox("Verified Dataset", tuple(by_label))
selected = by_label[selected_label]
st.caption(
    f"覆盖：{selected.coverage_start} → {selected.coverage_end}；"
    f"{selected.partition_count} 分区；{selected.row_count} 行；"
    f"warnings={selected.warning_count}"
)

definitions = strategy_definitions()
strategy_by_label = {f"{item.display_name} · {item.name}": item for item in definitions}
selected_strategy_label = st.selectbox("策略", tuple(strategy_by_label))
selected_strategy = strategy_by_label[selected_strategy_label]
interval = st.selectbox(
    "决策周期",
    selected_strategy.supported_intervals,
    index=selected_strategy.supported_intervals.index(selected_strategy.recommended_interval),
)
st.caption(selected_strategy.description)

with st.form("backtest-preview"):
    st.subheader("回测配置")
    identity = st.columns(3)
    identity[0].text_input("市场", value="Binance USDⓈ-M", disabled=True)
    identity[1].text_input("标的 / 周期", value=f"{selected.symbol} / {interval}", disabled=True)
    identity[2].text_input("策略", value=selected_strategy.name, disabled=True)
    run_id = st.text_input(
        "run_id",
        value=(
            f"{selected.symbol.lower()}_{selected.month.replace('-', '')}_"
            f"{selected_strategy.name}_v1"
        ),
    )
    default_warmup = max(
        selected_strategy.default_warmup_bars,
        required_history_bars(
            selected_strategy.name,
            {parameter.name: parameter.default for parameter in selected_strategy.parameters},
        )
        - 1,
    )
    time_columns = st.columns(3)
    start = time_columns[0].text_input(
        "开始时间 (UTC YYYYMMDDHHMM)",
        value=_minute(
            selected.coverage_start,
            warmup=default_warmup * _interval_minutes(interval),
        ),
    )
    end = time_columns[1].text_input(
        "结束时间 (UTC YYYYMMDDHHMM)", value=_minute(selected.coverage_end)
    )
    warmup_bars = int(
        time_columns[2].number_input("warmup_bars", min_value=0, value=default_warmup)
    )
    st.markdown("**策略参数**")
    strategy_parameters: dict[str, object] = {}
    parameter_columns = st.columns(2)
    for index, parameter in enumerate(selected_strategy.parameters):
        container = parameter_columns[index % 2]
        if parameter.kind == "integer":
            strategy_parameters[parameter.name] = int(
                container.number_input(
                    parameter.label,
                    min_value=parameter.minimum or 1,
                    value=int(parameter.default),
                    key=f"strategy_parameter__{selected_strategy.name}__{parameter.name}",
                )
            )
        else:
            strategy_parameters[parameter.name] = container.text_input(
                parameter.label,
                value=str(parameter.default),
                key=f"strategy_parameter__{selected_strategy.name}__{parameter.name}",
            ).strip()
    execution = st.columns(4)
    initial_cash = execution[0].text_input("initial_cash (USDT)", value="10000")
    taker_fee_rate = execution[1].text_input("taker_fee_rate", value="0.0005")
    slippage_bps = execution[2].text_input("slippage_bps", value="5")
    max_holding_hours = execution[3].text_input("max_holding_hours", value="5")
    preview_submitted = st.form_submit_button("生成回测预览")

if preview_submitted:
    try:
        request = BacktestRunRequest(
            dataset_id=selected.dataset_id,
            start=start.strip(),
            end=end.strip(),
            run_id=run_id.strip(),
            strategy_name=selected_strategy.name,
            strategy_parameters=strategy_parameters,
            interval=interval,
            initial_cash=initial_cash.strip(),
            taker_fee_rate=taker_fee_rate.strip(),
            slippage_bps=slippage_bps.strip(),
            max_holding_hours=max_holding_hours.strip(),
            warmup_bars=warmup_bars,
        )
        preview = _control_service().preview(request)
        st.session_state["backtest_request"] = asdict(request)
        st.session_state["backtest_preview"] = asdict(preview)
        st.session_state.pop("backtest_error", None)
    except ValueError as error:
        st.session_state.pop("backtest_preview", None)
        st.session_state["backtest_error"] = str(error)

if error := st.session_state.get("backtest_error"):
    st.error(str(error))

preview_payload = st.session_state.get("backtest_preview")
request_payload = st.session_state.get("backtest_request")
if isinstance(preview_payload, dict) and isinstance(request_payload, dict):
    st.subheader("最终解析配置")
    st.json(preview_payload["resolved_config"])
    confirmed = st.checkbox("我已核对 Dataset、策略、成本、风险和输出目录")
    running = bool(st.session_state.get("backtest_running", False))
    if running:
        st.info("回测运行中，请等待任务返回；当前按钮已禁用。")
    if st.button("确认并运行回测", type="primary", disabled=not confirmed or running):
        st.session_state["backtest_running"] = True
        st.session_state["backtest_pending"] = True
        st.rerun()

    if st.session_state.get("backtest_pending"):
        job_id = _job_id()
        job_service = _job_service()
        config_path = job_service.directory(job_id) / "resolved_config.json"
        request = BacktestRunRequest.from_payload(request_payload)
        try:
            # The preview may be stale by the time the user confirms it.
            current_preview = _control_service().preview(request)
            job = job_service.create(
                job_id,
                JobType.BACKTEST,
                request_payload,
                lambda: _application_service().run(BacktestRequest(config_path)),
                resolved_config=current_preview.resolved_config,
                request_key=f"backtest:{request.run_id}",
            )
        except (OSError, ValueError) as error:
            st.session_state["backtest_error"] = f"任务未创建：{error}"
        else:
            st.session_state["last_backtest_job_id"] = job.job_id
            st.session_state.pop("backtest_error", None)
        finally:
            st.session_state["backtest_running"] = False
            st.session_state["backtest_pending"] = False
        st.rerun()

last_job_id = st.session_state.get("last_backtest_job_id")
if isinstance(last_job_id, str):
    st.subheader("最近回测任务")
    try:
        record = _job_service().load(last_job_id)
    except (FileNotFoundError, ValueError) as error:
        st.error(str(error))
    else:
        st.write(f"任务：`{record.job_id}`")
        if record.status is JobStatus.SUCCESS:
            st.success(f"回测完成，run_id：{record.result_id}")
            if record.result:
                st.json(record.result)
        else:
            code = record.error_code or "BACKTEST_FAILED"
            message = record.error_message or "未知错误"
            st.error(f"{code}：{message}")
        stdout, stderr = _job_service().read_logs(record.job_id)
        with st.expander("任务日志"):
            st.code(stdout or stderr or "暂无日志", language=None)
