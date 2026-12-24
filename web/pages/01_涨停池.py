"""涨停池页面：可排序表格 + 封单金额柱状图。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

st.set_page_config(page_title="涨停池 · fupan_mvp", page_icon="📈", layout="wide", initial_sidebar_state="auto")

from data_pipeline import db
from web.app import apply_theme, bar_column, color_chip, progress_column, render_sidebar
from web.components.kline_chart import render_kline
from web.components.ui import (
    PLOTLY_CONFIG, download_csv, eastmoney_batch_watchlist, stock_app_links,
    stock_link_column, stock_name_links, stock_pick_hint,
)

apply_theme("home")
st.title("涨停池")
trade_date = render_sidebar()
if not trade_date:
    st.stop()

df = db.read_table("limit_up", trade_date)
if df.empty:
    st.info("该交易日暂无涨停池数据。")
    st.stop()

all_tags = sorted({t for tags in df["concept_tags"].fillna("") for t in str(tags).split(",") if t})
col1, col2, col3 = st.columns([1.2, 1, 1.4])
tag = col1.selectbox("概念标签筛选", ["全部"] + all_tags)
limit_type = col2.selectbox("涨停类型", ["全部", "一字板", "T字板", "换手板"])
keyword = col3.text_input("代码 / 名称搜索", "")

view = df.copy()
if tag != "全部":
    view = view[view["concept_tags"].fillna("").str.contains(tag, regex=False)]
if limit_type != "全部":
    view = view[view["limit_type"] == limit_type]
if keyword.strip():
    kw = keyword.strip()
    view = view[view["code"].str.contains(kw, regex=False) | view["name"].str.contains(kw, regex=False)]

c1, c2, c3, c4 = st.columns(4)
c1.metric("筛选结果", len(view))
c2.metric("一字板", int(view["is_yizi"].sum()))
c3.metric("平均封单（亿）", f"{view['seal_amount'].mean() / 1e8:.2f}")
c4.metric("炸板过会回封", int((view["break_count"] > 0).sum()))
st.markdown(
    "".join(
        [
            color_chip(f"一字板 {int(view['is_yizi'].sum())}", "#ff4d4f"),
            color_chip(f"T字板 {int((view['limit_type'] == 'T字板').sum())}", "#ffb020"),
            color_chip(f"换手板 {int((view['limit_type'] == '换手板').sum())}", "#36d1dc"),
        ]
    ),
    unsafe_allow_html=True,
)

table = view.copy()
table["封单金额(亿)"] = (pd.to_numeric(table["seal_amount"], errors="coerce").fillna(0) / 1e8).round(2)
table["成交额(亿)"] = (pd.to_numeric(table["amount"], errors="coerce").fillna(0) / 1e8).round(2)
table["封单/成交额"] = (pd.to_numeric(table["seal_ratio"], errors="coerce").fillna(0) * 100).round(2)
table = table.rename(
    columns={
        "code": "代码", "name": "名称", "price": "现价", "pct": "涨跌幅(%)",
        "turnover": "换手率(%)", "first_seal_time": "封板时间",
        "last_seal_time": "最后封板时间", "break_count": "炸板次数",
        "limit_type": "涨停类型", "concept_tags": "概念标签", "industry": "所属行业",
    }
)
cols = ["代码", "名称", "现价", "涨跌幅(%)", "封单金额(亿)", "成交额(亿)",
        "封单/成交额", "换手率(%)", "封板时间", "最后封板时间", "炸板次数",
        "涨停类型", "概念标签", "所属行业"]
sorted_view = table[[c for c in cols if c in table.columns]].sort_values("封单金额(亿)", ascending=False)
st.caption(stock_pick_hint())
download_csv(sorted_view, f"涨停池_{trade_date}.csv", "导出涨停池 CSV")
eastmoney_batch_watchlist(sorted_view, filename=f"涨停池_{trade_date}.txt")
stock_app_links(sorted_view)
selected = st.dataframe(
    stock_name_links(sorted_view),
    use_container_width=True,
    hide_index=False,
    height=520,
    on_select="rerun",
    selection_mode="single-row",
    column_config={
        "代码": st.column_config.TextColumn(width="small"),
        "名称": stock_link_column("名称"),
        "封单金额(亿)": bar_column("封单金额(亿)", "#ff4d4f"),
        "封单/成交额": progress_column("封单/成交额", "#ffb020", max_value=100),
    },
)
if selected.selection.rows:
    stock = sorted_view.iloc[selected.selection.rows[0]]
    st.markdown(f"### {stock['名称']} · {stock['代码']} K线")
    render_kline(str(stock["代码"]), str(stock["名称"]), height=420)

st.markdown("### 封单金额 Top 20")
top = view.sort_values("seal_amount", ascending=False).head(20).sort_values("seal_amount")
if top.empty:
    st.caption("无数据")
else:
    labels = [f"{r.name} {r.code}" for r in top.itertuples(index=False)]
    values = [float(v / 1e8) for v in top["seal_amount"].fillna(0)]
    fig = go.Figure(
        go.Bar(
            x=values, y=labels, orientation="h",
            marker=dict(
                color=values,
                colorscale=[[0, "#2f6fed"], [0.5, "#a855f7"], [1, "#ff4d4f"]],
                colorbar=dict(title="亿元", thickness=10, len=0.7),
                line=dict(color="#ffffff", width=0.4),
            ),
            text=[f"{v:.2f}" for v in values], textposition="outside",
            hovertemplate="%{y}<br>封单金额：%{x:.2f} 亿<extra></extra>",
        )
    )
    fig.update_layout(
        template="plotly_dark", height=max(360, len(labels) * 26),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="#0e1117",
        margin=dict(l=10, r=70, t=10, b=30),
        xaxis=dict(title="封单金额（亿元）", gridcolor="#232a35"),
    )
    st.plotly_chart(fig, use_container_width=True, config=PLOTLY_CONFIG)
