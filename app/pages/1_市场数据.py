"""展示最新完整交易日的市场数据基准。"""

import json
from pathlib import Path

import plotly.graph_objects as go
import polars as pl
import streamlit as st

DATA_ROOT = Path(__file__).resolve().parents[2] / "data" / "raw"
BASELINE_SYMBOL = "BTCUSDT"
BASELINE_INTERVAL = "m5"


def latest_daily_dataset() -> tuple[Path, dict[str, object]] | None:
    """找出最新已下载的单日 K 线分区。"""
    candidates: list[tuple[str, Path, dict[str, object]]] = []
    pattern = f"{BASELINE_SYMBOL}/{BASELINE_INTERVAL}/*/*/*/metadata.json"
    for metadata_path in DATA_ROOT.glob(pattern):
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        trading_day = metadata.get("trading_day")
        if isinstance(trading_day, str):
            candidates.append((trading_day, metadata_path.parent / "klines.parquet", metadata))
    if not candidates:
        return None
    _, parquet_path, metadata = max(candidates, key=lambda item: item[0])
    return parquet_path, metadata


st.title("市场数据")
st.subheader("基准：最新交易日 K 线")

dataset = latest_daily_dataset()
if dataset is None:
    st.info("尚未下载单日数据。请先运行单日 K 线下载脚本。")
else:
    parquet_path, metadata = dataset
    frame = pl.read_parquet(parquet_path).sort("open_time")
    st.caption(
        f"{metadata['symbol']} · {metadata['interval']} · {metadata['trading_day']} · "
        f"{metadata['row_count']} 根 K 线"
    )
    figure = go.Figure(
        go.Candlestick(
            x=frame.get_column("open_time").to_list(),
            open=frame.get_column("open").to_list(),
            high=frame.get_column("high").to_list(),
            low=frame.get_column("low").to_list(),
            close=frame.get_column("close").to_list(),
            name="K 线",
        )
    )
    figure.update_layout(height=560, xaxis_rangeslider_visible=False, margin=dict(l=20, r=20))
    st.plotly_chart(figure, width="stretch")
    st.json(metadata["quality"])
