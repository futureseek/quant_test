"""Local research console overview, derived only from published artifacts and jobs."""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from quant.application import (
    ArtifactCatalog,
    ArtifactDiscoveryService,
    JobCatalog,
    JobCatalogService,
    JobStatus,
)

ROOT = Path(__file__).resolve().parents[1]


def _artifacts() -> ArtifactCatalog:
    injected = st.session_state.get("_artifact_catalog")
    if isinstance(injected, ArtifactCatalog):
        return injected
    return ArtifactDiscoveryService(
        data_root=ROOT / "data",
        backtest_root=ROOT / "reports/backtests",
        performance_root=ROOT / "reports/performance",
    ).discover()


def _jobs() -> JobCatalog:
    injected = st.session_state.get("_job_catalog")
    return (
        injected
        if isinstance(injected, JobCatalog)
        else JobCatalogService(ROOT / "reports/jobs").discover()
    )


st.set_page_config(page_title="量化投研", page_icon="📈", layout="wide")
st.title("个人加密货币量化投研")
st.caption("Binance USDⓈ-M 永续 · 本地研究控制台")

artifacts = _artifacts()
jobs = _jobs()
columns = st.columns(4)
columns[0].metric("Verified 数据集", artifacts.status.verified_dataset_count)
columns[1].metric("成功回测", artifacts.status.successful_backtest_count)
columns[2].metric("已验证绩效", artifacts.status.verified_performance_count)
columns[3].metric("失败任务", sum(job.status is JobStatus.FAILED for job in jobs.jobs))

if artifacts.datasets:
    item = artifacts.datasets[0]
    st.write(f"最近数据集：`{item.alias}` · {item.symbol} · {item.month} · `{item.dataset_id}`")
if artifacts.backtests:
    item = artifacts.backtests[0]
    st.write(f"最近成功回测：`{item.run_id}` · {item.strategy_name} · {item.created_at}")
if artifacts.performance_runs:
    item = artifacts.performance_runs[0]
    st.write(f"最近绩效：`{item.run_id}` · v{item.performance_version or 'legacy'}")
if not any((artifacts.datasets, artifacts.backtests, artifacts.performance_runs)):
    st.info("还没有可展示的正式数据集、回测或绩效产物。")

st.subheader("最近任务")
if jobs.jobs:
    st.dataframe(
        [
            {
                "job_id": job.job_id,
                "类型": job.job_type.value,
                "状态": job.status.value,
                "创建时间 UTC": job.created_at,
                "结果 ID": job.result_id,
                "错误": job.error_message,
            }
            for job in jobs.jobs[:8]
        ],
        hide_index=True,
        width="stretch",
    )
else:
    st.info("尚无任务记录。")
latest_failed = next((job for job in jobs.jobs if job.status is JobStatus.FAILED), None)
if latest_failed is not None:
    st.error(
        f"最近失败：`{latest_failed.job_id}` · {latest_failed.created_at} · "
        f"{latest_failed.error_code or 'JOB_FAILED'}：{latest_failed.error_message or '未知错误'}"
    )
if jobs.invalid:
    st.warning(f"有 {len(jobs.invalid)} 个损坏的任务目录，请在任务中心查看。")
