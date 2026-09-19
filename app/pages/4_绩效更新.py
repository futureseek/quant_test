"""Explicit performance update for one verified backtest run."""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import streamlit as st

from quant.application import (
    ArtifactCatalog,
    ArtifactDiscoveryService,
    JobService,
    JobStatus,
    JobType,
    PerformanceApplicationService,
    PerformanceControlService,
    PerformanceRequest,
    PerformanceUpdateRequest,
)

ROOT = Path(__file__).resolve().parents[2]
BACKTEST_ROOT = ROOT / "reports/backtests"
PERFORMANCE_ROOT = ROOT / "reports/performance"
JOB_ROOT = ROOT / "reports/jobs"


def _catalog() -> ArtifactCatalog:
    injected = st.session_state.get("_artifact_catalog")
    if isinstance(injected, ArtifactCatalog):
        return injected
    return ArtifactDiscoveryService(
        data_root=ROOT / "data",
        backtest_root=BACKTEST_ROOT,
        performance_root=PERFORMANCE_ROOT,
    ).discover()


def _control() -> PerformanceControlService:
    injected = st.session_state.get("_performance_control_service")
    return (
        injected
        if isinstance(injected, PerformanceControlService)
        else PerformanceControlService(
            backtest_root=BACKTEST_ROOT, performance_root=PERFORMANCE_ROOT
        )
    )


def _application() -> PerformanceApplicationService:
    injected = st.session_state.get("_performance_application_service")
    return (
        injected
        if isinstance(injected, PerformanceApplicationService)
        else PerformanceApplicationService()
    )


def _jobs() -> JobService:
    injected = st.session_state.get("_job_service")
    return injected if isinstance(injected, JobService) else JobService(JOB_ROOT)


st.title("绩效更新")
st.caption("只对已验证的成功回测手动生成绩效；回测成功不会自动触发更新。")
catalog = _catalog()
eligible = [
    item
    for item in catalog.backtests
    if not any(
        result.run_id == item.run_id and result.performance_version == "1.0"
        for result in catalog.performance_runs
    )
]
if not eligible:
    st.info("当前没有待更新 v1.0 绩效的成功回测。")
else:
    selected = st.selectbox("选择成功回测", [item.run_id for item in eligible])
    st.write("绩效规范版本：1.0")
    if st.button("预览绩效更新"):
        try:
            preview = _control().preview(PerformanceUpdateRequest(selected))
            st.session_state["performance_preview"] = asdict(preview)
            st.session_state.pop("performance_error", None)
        except (OSError, ValueError) as error:
            st.session_state.pop("performance_preview", None)
            st.session_state["performance_error"] = str(error)

if error := st.session_state.get("performance_error"):
    st.error(str(error))

preview_payload = st.session_state.get("performance_preview")
if isinstance(preview_payload, dict):
    st.subheader("输入与输出预览")
    st.json(preview_payload)
    confirmed = st.checkbox("我已核对回测输入哈希、绩效版本和输出目录")
    running = bool(st.session_state.get("performance_running", False))
    if running:
        st.info("绩效更新运行中，请等待任务返回。")
    if st.button("确认并更新绩效", disabled=not confirmed or running, type="primary"):
        st.session_state["performance_running"] = True
        st.session_state["performance_pending"] = True
        st.rerun()
    if st.session_state.get("performance_pending"):
        request = PerformanceUpdateRequest(
            preview_payload["run_id"], preview_payload["performance_version"]
        )
        job_id = f"performance-{datetime.now(UTC):%Y%m%dT%H%M%S}-{uuid4().hex[:8]}"
        jobs = _jobs()
        config_path = jobs.directory(job_id) / "resolved_config.json"
        try:
            fresh = _control().preview(request)
            job = jobs.create(
                job_id,
                JobType.PERFORMANCE,
                asdict(request),
                lambda: _application().update(PerformanceRequest(config_path)),
                resolved_config=fresh.resolved_config,
                request_key=f"performance:{request.run_id}:{request.performance_version}",
            )
        except (OSError, ValueError) as error:
            st.session_state["performance_error"] = f"任务未创建：{error}"
        else:
            st.session_state["last_performance_job_id"] = job.job_id
            st.session_state.pop("performance_error", None)
        finally:
            st.session_state["performance_pending"] = False
            st.session_state["performance_running"] = False
        st.rerun()

last_job_id = st.session_state.get("last_performance_job_id")
if isinstance(last_job_id, str):
    record = _jobs().load(last_job_id)
    st.subheader("最近绩效任务")
    st.write(f"任务：`{record.job_id}` · 状态：{record.status.value}")
    if record.status is JobStatus.SUCCESS:
        st.success(f"绩效更新完成：{record.result_id}")
        st.json(record.result or {})
        st.session_state["performance_target"] = record.result_id
        st.session_state["performance_target_version"] = record.request["performance_version"]
        st.page_link("pages/3_绩效分析.py", label="查看绩效分析")
    else:
        st.error(f"{record.error_code}：{record.error_message}")
    stdout, stderr = _jobs().read_logs(last_job_id)
    with st.expander("任务日志"):
        st.code(stdout + stderr, language=None)
