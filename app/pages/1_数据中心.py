"""Binance USD-M data update control center."""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import streamlit as st

from quant.application import (
    ArtifactDiscoveryService,
    DataApplicationService,
    DataUpdateRequest,
    JobService,
    JobStatus,
    JobType,
    UniverseCatalog,
    UniverseCatalogService,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_ROOT = PROJECT_ROOT / "data"
BACKTEST_ROOT = PROJECT_ROOT / "reports" / "backtests"
PERFORMANCE_ROOT = PROJECT_ROOT / "reports" / "performance"
JOB_ROOT = PROJECT_ROOT / "reports" / "jobs"
UNIVERSE_PILOT_ROOT = PROJECT_ROOT / "reports" / "universe"


def _data_service() -> DataApplicationService:
    injected = st.session_state.get("_data_application_service")
    if isinstance(injected, DataApplicationService):
        return injected
    return DataApplicationService(DATA_ROOT)


def _job_service() -> JobService:
    injected = st.session_state.get("_job_service")
    if isinstance(injected, JobService):
        return injected
    return JobService(JOB_ROOT)


def _universe_catalog() -> tuple[UniverseCatalog, UniverseCatalogService]:
    service = UniverseCatalogService(data_root=DATA_ROOT, pilot_root=UNIVERSE_PILOT_ROOT)
    injected = st.session_state.get("_universe_catalog")
    return (injected if isinstance(injected, UniverseCatalog) else service.discover(), service)


def _request(month: str) -> DataUpdateRequest:
    value = month.strip()
    return DataUpdateRequest(
        symbol="BTCUSDT",
        month=value,
        alias=f"btc-usdm-{value}",
    )


def _job_id() -> str:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    return f"data-{timestamp}-{uuid4().hex[:8]}"


st.title("数据中心")
st.caption("Binance USDⓈ-M 永续 · BTCUSDT · 受控单月更新")

catalog = ArtifactDiscoveryService(
    data_root=DATA_ROOT,
    backtest_root=BACKTEST_ROOT,
    performance_root=PERFORMANCE_ROOT,
).discover()

summary_columns = st.columns(3)
summary_columns[0].metric("Verified 数据集", catalog.status.verified_dataset_count)
summary_columns[1].metric("不可用候选", catalog.status.invalid_candidate_count)
summary_columns[2].metric("更新模式", "单月串行")

if catalog.datasets:
    st.subheader("已发布数据集")
    st.dataframe(
        [
            {
                "alias": item.alias,
                "symbol": item.symbol,
                "month": item.month,
                "coverage_start": item.coverage_start,
                "coverage_end": item.coverage_end,
                "partitions": item.partition_count,
                "rows": item.row_count,
                "warnings": item.warning_count,
                "dataset_id": item.dataset_id,
            }
            for item in catalog.datasets
        ],
        width="stretch",
        hide_index=True,
    )
else:
    st.info("当前没有可独立验证的 USDⓈ-M 数据集。")

st.subheader("山寨币观察与研究白名单")
universe_catalog, universe_service = _universe_catalog()
proposal = universe_catalog.latest_proposal
formal = universe_catalog.latest_formal
if proposal is None and formal is None:
    st.info("当前还没有 Universe 观察结果。")
else:
    selected = formal or proposal
    assert selected is not None
    universe_columns = st.columns(4)
    universe_columns[0].metric("Universe 状态", selected.status)
    universe_columns[1].metric("候选成员", selected.eligible_count)
    universe_columns[2].metric("继续观察", selected.watch_count)
    universe_columns[3].metric("正式成员", selected.member_count if formal else 0)
    st.caption(
        f"观察时间 UTC：{selected.observed_at} · 策略：{selected.policy_id} · "
        f"universe_id：{selected.universe_id}"
    )
    st.dataframe(
        universe_service.candidate_rows(selected, limit=100),
        width="stretch",
        hide_index=True,
    )
    pilot = universe_catalog.pilot_for(proposal.universe_id) if proposal else None
    if pilot is not None:
        pilot_columns = st.columns(3)
        pilot_columns[0].metric("试采集成功", pilot.success_count)
        pilot_columns[1].metric("试采集失败", pilot.failure_count)
        pilot_columns[2].metric("试采集状态", pilot.status)
        if pilot.results:
            st.dataframe(pilot.results, width="stretch", hide_index=True)
if universe_catalog.invalid:
    st.warning(f"有 {len(universe_catalog.invalid)} 个 Universe 或试采集产物无法验证。")

with st.form("data-update-preview"):
    st.subheader("更新配置")
    fixed = st.columns(3)
    fixed[0].text_input("交易所", value="Binance", disabled=True)
    fixed[1].text_input("市场", value="USDⓈ-M 永续", disabled=True)
    fixed[2].text_input("标的 / 周期", value="BTCUSDT / 1m", disabled=True)
    month = st.text_input("月份 (YYYY-MM)", value="2026-07")
    preview_submitted = st.form_submit_button("生成预览")

if preview_submitted:
    try:
        request = _request(month)
        st.session_state["data_update_request"] = asdict(request)
        st.session_state["data_update_preview"] = asdict(_data_service().preview(request))
        st.session_state["data_update_submitted"] = False
        st.session_state.pop("data_update_error", None)
    except ValueError as error:
        st.session_state.pop("data_update_preview", None)
        st.session_state["data_update_error"] = str(error)

if error := st.session_state.get("data_update_error"):
    st.error(str(error))

preview = st.session_state.get("data_update_preview")
request_payload = st.session_state.get("data_update_request")
if isinstance(preview, dict) and isinstance(request_payload, dict):
    st.subheader("执行预览")
    st.json(preview)
    confirmed = st.checkbox("我已核对月份、数据类型和目标目录")
    already_submitted = bool(st.session_state.get("data_update_submitted", False))
    if already_submitted:
        st.info("当前预览已经提交；如需再次执行，请重新生成预览。")
    if st.button(
        "确认并执行更新",
        type="primary",
        disabled=not confirmed or already_submitted,
    ):
        request = DataUpdateRequest(**request_payload)
        job_id = _job_id()
        try:
            job = _job_service().create(
                job_id,
                JobType.DATA,
                request_payload,
                lambda: _data_service().run(request),
                resolved_config={
                    "schema_version": 1,
                    "exchange": "binance",
                    "market_type": "usdm_perpetual",
                    "interval": "1m",
                    **request_payload,
                },
                request_key=(
                    f"data_update:{request.symbol}:{request.month}:"
                    f"{request.alias}:{request.universe_id}"
                ),
            )
        except ValueError as error:
            st.error(f"任务未创建：{error}")
        else:
            st.session_state["last_data_job_id"] = job.job_id
            st.session_state["data_update_submitted"] = True
            st.rerun()

last_job_id = st.session_state.get("last_data_job_id")
if isinstance(last_job_id, str):
    st.subheader("最近任务")
    try:
        record = _job_service().load(last_job_id)
    except (FileNotFoundError, ValueError) as error:
        st.error(str(error))
    else:
        st.write(f"任务：`{record.job_id}`")
        if record.status is JobStatus.SUCCESS:
            st.success(f"更新完成，dataset_id：{record.result_id}")
            if record.result:
                st.json(record.result)
        else:
            code = record.error_code or "DATA_FAILED"
            message = record.error_message or "未知错误"
            st.error(f"{code}：{message}")
        stdout, stderr = _job_service().read_logs(record.job_id)
        with st.expander("任务日志"):
            st.code(stdout or stderr or "暂无日志", language=None)
