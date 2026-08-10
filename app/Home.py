"""个人量化投研仪表盘首页。"""

import streamlit as st

st.set_page_config(page_title="量化投研", page_icon="📈", layout="wide")

st.title("个人加密货币量化投研")
st.caption("Binance 现货 · BTCUSDT / ETHUSDT · 研究与模拟交易")

st.info("当前 MVP 已贯通：市场数据 → 回测 → 交易记录 → 绩效 Parquet → 仪表盘展示。")

left, middle, right = st.columns(3)
left.metric("研究市场", "Binance Spot")
middle.metric("首批标的", "BTCUSDT / ETHUSDT")
right.metric("首个方向", "趋势 / 动量")

st.subheader("研究工作流")
st.code("市场数据 → 数据校验 → 策略与回测 → 交易记录 → 绩效更新 → 仪表盘", language=None)
