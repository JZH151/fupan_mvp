"""历史回测页面：还原任意历史交易日的涨停池、连板梯队与题材热度。"""
from __future__ import annotations

import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

st.set_page_config(page_title="历史回测 · fupan_mvp", page_icon="🕰️", layout="wide", initial_sidebar_state="auto")

from data_pipeline import db
from data_pipeline.board_tier import load_events, load_promotion
from web.app import apply_theme, color_chip, ensure_metrics, render_sidebar
from web.components.tier_chart import render_tier_chart

apply_theme("home")
st.title("历史回测")
global_date = render_sidebar()
if not global_date:
    st.stop()

dates = db.get_available_dates()
all_dates = sorted(dates)
min_d, max_d = date.fromisoformat(all_dates[0]), date.fromisoformat(all_dates[-1])
picked = st.date_input(
    "选择历史交易日（库内已初始化日期）",
    value=date.fromisoformat(global_date),
    min_value=min_d,
    max_value=max_d,
)
trade_date = picked.isoformat()
if trade_date not in dates:
    st.warning(f"{trade_date} 不在已初始化范围内，请从侧边栏重新初始化更多交易日。")
    st.stop()
ensure_metrics(trade_date)

limit_up = db.read_table("limit_up", trade_date)
tier = db.read_table("board_tier", trade_date)
heat = db.read_table("sector_heat", trade_date)
promotion = load_promotion(trade_date)
events = load_events(trade_date)

c1, c2, c3, c4 = st.columns(4)
c1.metric("涨停家数", len(limit_up))
c2.metric("最高连板", int(tier["lianban"].max()) if not tier.empty else 0)
c3.metric("涨停板块数", int((heat["zt_count"] > 0).sum()) if not heat.empty else 0)
c4.metric("断板家数", int((events["event"] == "断板").sum()) if not events.empty else 0)
st.markdown(
    "".join(
        [
            color_chip(f"复盘日 {trade_date}", "#2f6fed"),
            color_chip(f"断板 {int((events['event'] == '断板').sum()) if not events.empty else 0}", "#ff4d4f"),
            color_chip(f"反包 {int((events['event'] == '反包').sum()) if not events.empty else 0}", "#16b979"),
        ]
    ),
    unsafe_allow_html=True,
)

st.markdown("### 当日连板梯队还原")
if tier.empty:
    st.info("当日无梯队数据。")
else:
    st.plotly_chart(render_tier_chart(tier, promotion), use_container_width=True, config={"displayModeBar": False})
    st.dataframe(
        tier.rename(columns={
            "code": "代码", "name": "名称", "lianban": "连板数", "limit_type": "涨停类型",
            "main_theme": "主线题材", "pct": "涨跌幅(%)",
        })[["代码", "名称", "连板数", "涨停类型", "主线题材", "涨跌幅(%)"]],
        use_container_width=True, hide_index=True, height=420,
    )

left, right = st.columns([1, 1])
with left:
    st.markdown("### 当日板块热度 Top 10")
    if heat.empty:
        st.caption("无数据")
    else:
        top_heat = heat.head(10).rename(
            columns={"board_name": "板块", "zt_count": "涨停家数",
                     "median_pct": "涨幅(%)", "heat_score": "热度分", "leader_name": "龙头"}
        )
        st.dataframe(
            top_heat[["板块", "热度分", "涨停家数", "涨幅(%)", "龙头"]],
            use_container_width=True, hide_index=True, height=380,
        )
with right:
    st.markdown("### 晋级率走势（已初始化日期）")
    rows = []
    for d in all_dates:
        p = load_promotion(d)
        if not p.empty and len(p) > 0:
            first = p.sort_values("from_board").iloc[0]
            rows.append({"date": d, "rate": first["rate"], "board": int(first["from_board"])})
    if not rows:
        st.caption("暂无晋级率数据")
    else:
        trend = pd.DataFrame(rows).dropna()
        fig = go.Figure(
            go.Scatter(
                x=trend["date"], y=trend["rate"] * 100, mode="lines+markers",
                line=dict(color="#36d1dc", width=3),
                marker=dict(size=8, color="#ffb020", line=dict(color="#0e1117", width=1)),
                fill="tozeroy", fillcolor="rgba(54,209,220,0.16)",
            )
        )
        fig.add_hline(y=50, line_dash="dash", line_color="#4b5565")
        fig.update_layout(
            template="plotly_dark", height=380, paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="#0e1117", margin=dict(l=40, r=20, t=10, b=40),
            yaxis=dict(title="晋级率(%)", range=[0, 100], gridcolor="#232a35"),
        )
        st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})

st.markdown("### 当日事件（断板 / 反包）")
if events.empty:
    st.caption("无事件记录")
else:
    st.dataframe(
        events.rename(columns={"code": "代码", "name": "名称", "event": "事件", "detail": "说明"})[
            ["代码", "名称", "事件", "说明"]
        ],
        use_container_width=True, hide_index=True, height=320,
    )
