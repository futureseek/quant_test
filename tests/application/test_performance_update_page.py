from pathlib import Path

import streamlit as st
from streamlit.testing.v1 import AppTest
from test_performance_updates import _source

from quant.application import (
    ApplicationResult,
    ArtifactCatalog,
    ArtifactStatusSummary,
    BacktestRunSummary,
    JobService,
    PerformanceApplicationService,
)


class FakePerformanceApplication(PerformanceApplicationService):
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail

    def update(self, request):
        if self.fail:
            return ApplicationResult("FAILED", None, {}, "PERFORMANCE_FAILED", "calculation failed")
        return ApplicationResult("SUCCESS", "run-1", {"manifest": request.config_path})


def _app(tmp_path: Path, *, fail: bool = False) -> AppTest:
    control, _ = _source(tmp_path)
    run = BacktestRunSummary(
        "run-1",
        None,
        "BTCUSDT",
        "5m",
        "moving_average",
        "1",
        "2026-01-01",
        "2026-01-02",
        "2026-01-03",
        1,
    )
    app = AppTest.from_file(str(Path("app/pages/4_绩效更新.py")))
    app.session_state["_artifact_catalog"] = ArtifactCatalog(
        (), (run,), (), (), ArtifactStatusSummary(0, 1, 0, 0, 0)
    )
    app.session_state["_performance_control_service"] = control
    app.session_state["_performance_application_service"] = FakePerformanceApplication(fail=fail)
    app.session_state["_job_service"] = JobService(tmp_path / "jobs")
    return app.run(timeout=10)


def _submit(app: AppTest) -> AppTest:
    app.button[0].click().run(timeout=10)
    app.checkbox[0].check().run(timeout=10)
    return app.button[1].click().run(timeout=10)


def test_performance_page_requires_manual_confirm_and_restores_success(
    tmp_path: Path, monkeypatch
) -> None:
    links: list[str] = []
    monkeypatch.setattr(st, "page_link", lambda page, **kwargs: links.append(page))
    app = _app(tmp_path)
    assert not list((tmp_path / "jobs").iterdir())
    app = _submit(app)
    assert not app.exception
    assert "绩效更新完成" in app.success[0].value
    assert app.session_state["performance_target"] == "run-1"
    assert links == ["pages/3_绩效分析.py"]
    assert len([item for item in (tmp_path / "jobs").iterdir() if item.is_dir()]) == 1


def test_performance_page_shows_failed_job(tmp_path: Path) -> None:
    app = _submit(_app(tmp_path, fail=True))
    assert not app.exception
    assert "PERFORMANCE_FAILED" in app.error[0].value
