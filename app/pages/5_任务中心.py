"""Read-only task audit with explicit retry of failed requests."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import streamlit as st

from quant.application import (
    JobCatalog,
    JobCatalogService,
    JobRetryService,
    JobService,
    JobStatus,
    default_retry_service,
    duration_seconds,
)

ROOT = Path(__file__).resolve().parents[2]
JOB_ROOT = ROOT / "reports/jobs"


def _catalog() -> JobCatalog:
    injected = st.session_state.get("_job_catalog")
    return injected if isinstance(injected, JobCatalog) else JobCatalogService(JOB_ROOT).discover()


def _jobs() -> JobService:
    injected = st.session_state.get("_job_service")
    return injected if isinstance(injected, JobService) else JobService(JOB_ROOT)


def _retry() -> JobRetryService:
    injected = st.session_state.get("_job_retry_service")
    return (
        injected if isinstance(injected, JobRetryService) else default_retry_service(ROOT, _jobs())
    )


st.title("任务中心")
st.caption("只读查看任务事实；失败任务可按原请求创建新任务，不覆盖历史记录。")
catalog = _catalog()
if catalog.invalid:
    st.warning(f"{len(catalog.invalid)} 个任务目录不可读取或损坏。")
    st.dataframe(
        [{"job_id": item.job_id, "原因": item.reason} for item in catalog.invalid],
        hide_index=True,
        width="stretch",
    )

types = ("全部", "data", "backtest", "performance")
statuses = ("全部", "CREATED", "VALIDATING", "RUNNING", "SUCCESS", "FAILED")
left, right = st.columns(2)
job_type = left.selectbox("任务类型", types)
status = right.selectbox("任务状态", statuses)
filtered = tuple(
    job
    for job in catalog.jobs
    if (job_type == "全部" or job.job_type.value == job_type)
    and (status == "全部" or job.status.value == status)
)
if not filtered:
    st.info("当前筛选条件下没有任务。")
else:
    st.dataframe(
        [
            {
                "job_id": job.job_id,
                "类型": job.job_type.value,
                "状态": job.status.value,
                "创建时间 UTC": job.created_at,
                "耗时秒": duration_seconds(job),
                "parent_job_id": job.parent_job_id,
                "结果 ID": job.result_id,
            }
            for job in filtered
        ],
        hide_index=True,
        width="stretch",
    )
    selected_id = st.selectbox("查看任务", [job.job_id for job in filtered])
    selected = next(job for job in filtered if job.job_id == selected_id)
    st.subheader("任务详情")
    st.write(f"状态：{selected.status.value} · 耗时：{duration_seconds(selected)} 秒")
    if selected.error_code:
        st.error(f"{selected.error_code}：{selected.error_message}")
    st.write("原请求")
    st.json(selected.request)
    config = _jobs().directory(selected.job_id) / "resolved_config.json"
    if config.is_file():
        try:
            st.code(config.read_text(encoding="utf-8"), language="json")
        except OSError as error:
            st.warning(f"无法读取配置快照：{error}")
    if selected.result:
        st.write("结果产物")
        st.json(selected.result)
    try:
        stdout, stderr = _jobs().read_logs(selected.job_id)
    except OSError as error:
        st.warning(f"无法读取任务日志：{error}")
    else:
        with st.expander("stdout / stderr 日志"):
            st.code(stdout or "（空）", language=None)
            st.code(stderr or "（空）", language=None)

    if selected.status is JobStatus.FAILED:
        confirmed = st.checkbox("确认使用原请求创建一个新的重试任务")
        if st.button("重试失败任务", disabled=not confirmed):
            new_id = f"retry-{datetime.now(UTC):%Y%m%dT%H%M%S}-{uuid4().hex[:8]}"
            try:
                record = _retry().retry(selected.job_id, new_id)
            except (OSError, ValueError, TypeError) as error:
                st.error(f"无法重试：{error}")
            else:
                st.session_state["last_retry_job_id"] = record.job_id
                st.rerun()

last_retry = st.session_state.get("last_retry_job_id")
if isinstance(last_retry, str):
    st.success(f"已创建新任务：{last_retry}")
