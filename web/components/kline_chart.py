"""个股 K 线图表组件：前复权蜡烛图 + 均线 + 成交量。"""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from data_pipeline.stock_kline import load_kline, resolve_name
from web.components.ui import PLOTLY_CONFIG, eastmoney_link_html


def render_kline(code: str, name: str = "", height: int = 460, show_metrics: bool = True) -> bool:
    """在页面当前位置渲染 K 线；无数据时返回 False。"""
    code = str(code).zfill(6)
    kline = load_kline(code)
    if kline.empty:
        st.warning(f"未获取到 {code} 的 K 线数据，稍后再试。")
        return False
    name = name or resolve_name(code)
    last, prev = kline.iloc[-1], kline.iloc[-2]
    pct = (float(last["close"]) / float(prev["close"]) - 1) * 100 if float(prev["close"]) else 0.0

    if show_metrics:
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("最新价", f"{float(last['close']):.2f}")
        c2.metric("涨跌幅", f"{pct:+.2f}%")
        c3.metric("近20日", f"{(float(last['close']) / float(kline.iloc[-min(21, len(kline))]['close']) - 1) * 100:+.1f}%")
        c4.metric("区间最高", f"{float(kline['high'].max()):.2f}")
        st.caption(f"{name} · {code} · 数据区间 {kline['date'].iloc[0]:%Y-%m-%d} ~ {kline['date'].iloc[-1]:%Y-%m-%d} · 腾讯前复权日线")
    st.markdown(eastmoney_link_html(code), unsafe_allow_html=True)

    chart = kline.copy()
    for window in (5, 10, 20):
        chart[f"MA{window}"] = chart["close"].rolling(window, min_periods=1).mean()
    chart["上涨"] = chart["close"] >= chart["open"]

    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.03,
        row_heights=[0.76, 0.24],
    )
    fig.add_trace(
        go.Candlestick(
            x=chart["date"], open=chart["open"], high=chart["high"],
            low=chart["low"], close=chart["close"], name="K线",
            increasing=dict(line=dict(color="#ff4d4f"), fillcolor="#ff4d4f"),
            decreasing=dict(line=dict(color="#16b979"), fillcolor="#16b979"),
        ),
        row=1, col=1,
    )
    for window, color in ((5, "#ffb020"), (10, "#36d1dc"), (20, "#a855f7")):
        fig.add_trace(
            go.Scatter(x=chart["date"], y=chart[f"MA{window}"], name=f"MA{window}",
                       mode="lines", line=dict(color=color, width=1.3)),
            row=1, col=1,
        )
    colors = ["#ff4d4f" if up else "#16b979" for up in chart["上涨"]]
    fig.add_trace(
        go.Bar(x=chart["date"], y=chart["volume"], name="成交量",
               marker_color=colors, hovertemplate="%{x|%Y-%m-%d}<br>成交量：%{y:,.0f}<extra></extra>"),
        row=2, col=1,
    )
    fig.update_layout(
        template="plotly_dark", height=height, paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="#0e1117", margin=dict(l=12, r=12, t=32, b=16),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
        xaxis_rangeslider_visible=False, font=dict(size=11),
    )
    fig.update_xaxes(tickformat="%m-%d", gridcolor="#1b2230")
    fig.update_yaxes(gridcolor="#1b2230", title_text="价格", row=1, col=1)
    fig.update_yaxes(title_text="成交量", row=2, col=1)
    st.plotly_chart(fig, use_container_width=True, config=PLOTLY_CONFIG)
    return True
