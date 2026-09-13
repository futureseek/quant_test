from pathlib import Path

from streamlit.testing.v1 import AppTest


def test_performance_page_renders_empty_state_without_committed_artifacts() -> None:
    page_path = Path("app/pages/3_绩效分析.py")

    app = AppTest.from_file(str(page_path)).run(timeout=10)

    assert not app.exception
    assert app.title[0].value == "绩效分析"
    assert app.caption[0].value.startswith("独立读取已生成的交易绩效 Parquet")
    if app.selectbox:
        assert app.metric
        assert app.dataframe
    else:
        assert app.info
