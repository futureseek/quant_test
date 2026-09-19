from dataclasses import asdict
from pathlib import Path

from streamlit.testing.v1 import AppTest
from test_retry import _retry_service

from quant.application import (
    ApplicationResult,
    ArtifactCatalog,
    ArtifactStatusSummary,
    DataUpdateRequest,
    InvalidJob,
    JobCatalog,
    JobCatalogService,
    JobService,
    JobType,
)


def test_task_center_and_home_render_empty_state(tmp_path: Path) -> None:
    root = tmp_path / "jobs"
    app = AppTest.from_file(str(Path("app/pages/5_任务中心.py")))
    app.session_state["_job_catalog"] = JobCatalog((), ())
    app.run(timeout=10)
    assert not app.exception
    assert app.info
    assert not root.exists()

    home = AppTest.from_file(str(Path("app/Home.py")))
    home.session_state["_artifact_catalog"] = ArtifactCatalog(
        (), (), (), (), ArtifactStatusSummary(0, 0, 0, 0, 0)
    )
    home.session_state["_job_catalog"] = JobCatalog((), ())
    home.run(timeout=10)
    assert not home.exception
    assert home.metric[0].value == "0"


def test_task_center_shows_corrupt_job_without_crashing() -> None:
    app = AppTest.from_file(str(Path("app/pages/5_任务中心.py")))
    app.session_state["_job_catalog"] = JobCatalog((), (InvalidJob("broken", "invalid JSON"),))
    app.run(timeout=10)
    assert not app.exception
    assert app.warning
    assert app.dataframe


def test_task_center_retries_failed_request_into_new_job(tmp_path: Path) -> None:
    jobs = JobService(tmp_path / "jobs")
    request = DataUpdateRequest("BTCUSDT", "2026-08", "btc-usdm-2026-08")
    jobs.create(
        "parent",
        JobType.DATA,
        asdict(request),
        lambda: ApplicationResult("FAILED", None, {}, "DATA_FAILED", "temporary"),
    )
    app = AppTest.from_file(str(Path("app/pages/5_任务中心.py")))
    app.session_state["_job_service"] = jobs
    app.session_state["_job_catalog"] = JobCatalogService(tmp_path / "jobs").discover()
    app.session_state["_job_retry_service"] = _retry_service(tmp_path, jobs)
    app.run(timeout=10)
    assert not app.exception
    app.checkbox[0].check().run(timeout=10)
    app.button[0].click().run(timeout=10)
    assert not app.exception
    assert jobs.load("parent").error_message == "temporary"
    children = [
        path.name for path in (tmp_path / "jobs").iterdir() if path.name.startswith("retry-")
    ]
    assert len(children) == 1
    assert jobs.load(children[0]).parent_job_id == "parent"
