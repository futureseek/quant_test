import json
from pathlib import Path
from types import SimpleNamespace

import polars as pl
from streamlit.testing.v1 import AppTest

from quant.application import (
    ArtifactCatalog,
    ArtifactStatusSummary,
    BacktestApplicationService,
    BacktestControlService,
    DatasetSummary,
    JobService,
)

DATASET_ID = "sha256:" + "b" * 64


def _catalog(*, populated: bool) -> ArtifactCatalog:
    datasets = (
        (
            DatasetSummary(
                dataset_id=DATASET_ID,
                alias="btc-usdm-2026-08",
                symbol="BTCUSDT",
                interval="1m",
                month="2026-08",
                coverage_start="2026-08-01T00:00:00+00:00",
                coverage_end="2026-08-31T23:59:00+00:00",
                partition_count=94,
                row_count=89374,
                warning_count=1,
            ),
        )
        if populated
        else ()
    )
    return ArtifactCatalog(
        datasets=datasets,
        backtests=(),
        performance_runs=(),
        invalid=(),
        status=ArtifactStatusSummary(len(datasets), 0, 0, 0, 0),
    )


def _configured_app(tmp_path: Path, monkeypatch, *, fail: bool = False) -> AppTest:
    data_root = tmp_path / "data"
    instrument_path = data_root / "processed/instruments/data.parquet"
    instrument_path.parent.mkdir(parents=True)
    pl.DataFrame(
        {
            "symbol": ["BTCUSDT"],
            "market_type": ["perpetual"],
            "base_asset": ["BTC"],
            "quote_asset": ["USDT"],
            "margin_asset": ["USDT"],
            "contract_type": ["PERPETUAL"],
            "price_tick": ["0.1"],
            "quantity_step": ["0.001"],
            "min_quantity": ["0.001"],
            "min_notional": ["50"],
        }
    ).write_parquet(instrument_path)
    manifest = SimpleNamespace(
        symbol="BTCUSDT",
        coverage={
            "start": "2026-08-01T00:00:00+00:00",
            "end": "2026-08-31T23:59:00+00:00",
        },
        partitions=(
            SimpleNamespace(
                data_type="instruments",
                max_event_time="2026-09-01T00:00:00+00:00",
                path="data/processed/instruments/data.parquet",
            ),
        ),
    )
    monkeypatch.setattr(
        "quant.application.backtest_runs.load_verified_dataset",
        lambda **kwargs: SimpleNamespace(manifest=manifest),
    )
    risk = tmp_path / "risk_usdm.json"
    risk.write_text(Path("configs/risk_usdm.json").read_text(encoding="utf-8"), encoding="utf-8")
    control = BacktestControlService(
        data_root=data_root,
        backtest_root=tmp_path / "backtests",
        risk_config_path=risk,
    )

    def runner(config_path: Path) -> dict[str, Path]:
        if fail:
            raise ValueError("controlled backtest failure")
        payload = json.loads(config_path.read_text(encoding="utf-8"))
        run_id = payload["output"]["run_id"]
        directory = tmp_path / "backtests" / run_id
        directory.mkdir(parents=True)
        manifest_path = directory / "run_manifest.json"
        manifest_path.write_text(json.dumps({"run_id": run_id}), encoding="utf-8")
        return {"run_manifest": manifest_path}

    app = AppTest.from_file(str(Path("app/pages/2_策略回测.py")))
    app.session_state["_artifact_catalog"] = _catalog(populated=True)
    app.session_state["_backtest_control_service"] = control
    app.session_state["_backtest_application_service"] = BacktestApplicationService(runner)
    app.session_state["_job_service"] = JobService(tmp_path / "jobs")
    return app.run(timeout=10)


def test_backtest_page_requires_verified_dataset() -> None:
    app = AppTest.from_file(str(Path("app/pages/2_策略回测.py")))
    app.session_state["_artifact_catalog"] = _catalog(populated=False)
    app.run(timeout=10)

    assert not app.exception
    assert app.info
    assert "verified dataset" in app.info[0].value


def test_backtest_page_rejects_invalid_strategy_windows(tmp_path: Path, monkeypatch) -> None:
    app = _configured_app(tmp_path, monkeypatch)
    app.number_input[1].set_value(60)
    app.number_input[2].set_value(20)
    app.button[0].click().run(timeout=10)

    assert not app.exception
    assert app.error
    assert "fast_window" in app.error[0].value


def test_backtest_page_selects_trend_breakout_and_renders_parameters(
    tmp_path: Path, monkeypatch
) -> None:
    app = _configured_app(tmp_path, monkeypatch)
    app.selectbox[1].set_value("短周期趋势通道突破 · trend_breakout").run(timeout=10)

    assert not app.exception
    assert app.selectbox[2].value == "5m"
    labels = {item.label for item in app.number_input} | {item.label for item in app.text_input}
    assert "channel_window" in labels
    assert "ema_fast_window" in labels
    assert "min_volume_ratio" in labels
    assert "stop_loss_pct" in labels


def _submit(app: AppTest) -> AppTest:
    app.button[0].click().run(timeout=10)
    app.checkbox[0].check().run(timeout=10)
    return app.button[1].click().run(timeout=10)


def test_backtest_page_executes_job_and_restores_result(tmp_path: Path, monkeypatch) -> None:
    app = _submit(_configured_app(tmp_path, monkeypatch))

    assert not app.exception
    assert app.success
    assert "btcusdt_202608_moving_average_v1" in app.success[0].value
    assert not app.button[1].disabled
    job_directories = [
        path for path in (tmp_path / "jobs").iterdir() if not path.name.startswith(".")
    ]
    assert len(job_directories) == 1
    assert (job_directories[0] / "resolved_config.json").is_file()

    app.button[1].click().run(timeout=10)
    assert "run_id 已存在" in app.error[0].value
    assert len([path for path in (tmp_path / "jobs").iterdir() if path.is_dir()]) == 1


def test_backtest_button_is_disabled_while_running(tmp_path: Path, monkeypatch) -> None:
    app = _configured_app(tmp_path, monkeypatch)
    app.button[0].click().run(timeout=10)
    app.checkbox[0].check().run(timeout=10)
    app.session_state["backtest_running"] = True

    app.run(timeout=10)

    assert not app.exception
    assert app.button[1].disabled
    assert "回测运行中" in app.info[-1].value


def test_stale_preview_rejects_existing_run_before_creating_job(
    tmp_path: Path, monkeypatch
) -> None:
    app = _configured_app(tmp_path, monkeypatch)
    app.button[0].click().run(timeout=10)
    app.checkbox[0].check().run(timeout=10)
    (tmp_path / "backtests/btcusdt_202608_moving_average_v1").mkdir(parents=True)

    app.button[1].click().run(timeout=10)

    assert not app.exception
    assert "run_id 已存在" in app.error[0].value
    assert not list((tmp_path / "jobs").iterdir())


def test_backtest_page_displays_failed_job(tmp_path: Path, monkeypatch) -> None:
    app = _submit(_configured_app(tmp_path, monkeypatch, fail=True))

    assert not app.exception
    assert app.error
    assert "BACKTEST_FAILED" in app.error[0].value
    assert "controlled backtest failure" in app.error[0].value
