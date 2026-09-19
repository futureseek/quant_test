from pathlib import Path

from streamlit.testing.v1 import AppTest

from quant.application import DataApplicationService, DataUpdateResult, JobService


def test_data_center_renders_controlled_usdm_form() -> None:
    app = AppTest.from_file(str(Path("app/pages/1_数据中心.py"))).run(timeout=10)

    assert not app.exception
    assert app.title[0].value == "数据中心"
    assert app.caption[0].value.startswith("Binance USDⓈ-M 永续")
    assert len(app.text_input) == 4
    assert app.text_input[0].disabled
    assert app.text_input[1].disabled
    assert app.text_input[2].disabled


def test_data_center_rejects_invalid_month_before_job_creation() -> None:
    app = AppTest.from_file(str(Path("app/pages/1_数据中心.py"))).run(timeout=10)
    app.text_input[3].set_value("2026-13")
    app.button[0].click().run(timeout=10)

    assert not app.exception
    assert app.error
    assert "YYYY-MM" in app.error[0].value


def _configured_app(tmp_path: Path, *, fail: bool = False) -> AppTest:
    def update(request):
        if fail:
            raise ValueError("controlled failure")
        return DataUpdateResult(
            dataset_id="sha256:" + "a" * 64,
            manifest_path=tmp_path / "manifest.json",
            quality_report_path=tmp_path / "quality.json",
            alias_path=tmp_path / "alias.json",
            partition_count=64,
            row_count=1000,
            warning_count=0,
            reused=False,
        )

    app = AppTest.from_file(str(Path("app/pages/1_数据中心.py")))
    app.session_state["_data_application_service"] = DataApplicationService(updater=update)
    app.session_state["_job_service"] = JobService(tmp_path / "jobs")
    return app.run(timeout=10)


def _submit_preview_and_confirm(app: AppTest) -> AppTest:
    app.button[0].click().run(timeout=10)
    app.checkbox[0].check().run(timeout=10)
    return app.button[1].click().run(timeout=10)


def test_data_center_executes_confirmed_job_and_blocks_duplicate(tmp_path: Path) -> None:
    app = _submit_preview_and_confirm(_configured_app(tmp_path))

    assert not app.exception
    assert app.success
    assert "sha256:" in app.success[0].value
    assert app.button[1].disabled
    assert len(list((tmp_path / "jobs").iterdir())) == 1


def test_data_center_displays_structured_job_failure(tmp_path: Path) -> None:
    app = _submit_preview_and_confirm(_configured_app(tmp_path, fail=True))

    assert not app.exception
    assert app.error
    assert "DATA_FAILED" in app.error[0].value
    assert "controlled failure" in app.error[0].value
