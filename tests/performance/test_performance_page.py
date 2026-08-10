from pathlib import Path

from streamlit.testing.v1 import AppTest


def test_performance_page_renders_existing_real_parquet() -> None:
    page_path = Path("app/pages/3_绩效分析.py")

    app = AppTest.from_file(str(page_path)).run(timeout=10)

    assert not app.exception
    assert app.title[0].value == "绩效分析"
    assert app.caption[0].value.startswith("独立读取已生成的交易绩效 Parquet")
    assert app.selectbox[0].value == "btc_m5_sma_20260720_31_tradeplan_2pct_no_equity"
    assert app.metric[0].label == "已平仓净收益"
    assert app.metric[0].value == "1.123598 USDT"
    assert app.dataframe[0].value.shape[0] == 1
