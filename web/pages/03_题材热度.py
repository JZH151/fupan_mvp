"""题材热度页面：概念板块热力图 + 板块涨停股联动列表。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

st.set_page_config(page_title="题材热度 · fupan_mvp", page_icon="🔥", layout="wide")

from data_pipeline import db
from data_pipeline.sector_heat import load_sector_heat, stocks_in_board
from web.app import apply_theme, bar_column, color_chip, progress_column, render_sidebar
from web.components.heat_map import render_heat_map

apply_theme("sector")
st.title("题材热度")
trade_date = render_sidebar()
if not trade_date:
    st.stop()

heat = load_sector_heat(trade_date)
if heat.empty:
    st.info("该交易日暂无题材热度数据。")
    st.stop()

active = heat[heat["zt_count"] > 0].copy()
c1, c2, c3 = st.columns(3)
c1.metric("有涨停的板块", len(active))
c2.metric("最高热度分", f"{pd.to_numeric(heat['heat_score'], errors='coerce').max():.1f}")
c3.metric("涨停板块冠军", active.iloc[0]["board_name"] if not active.empty else "—")

top_boards = active.sort_values("heat_score", ascending=False).head(3)
chip_colors = ["#ff4d4f", "#ffb020", "#a855f7"]
st.markdown(
    "".join(
        color_chip(f"{i + 1}. {row['board_name']} · {int(row['zt_count'])} 板", chip_colors[i])
        for i, (_, row) in enumerate(top_boards.iterrows())
    ),
    unsafe_allow_html=True,
)

st.markdown("### 概念板块热力图")
st.plotly_chart(render_heat_map(heat, top_n=40), use_container_width=True)

st.markdown("### 板块热度榜")
table = heat.head(40).copy()
table["涨幅(%)"] = pd.to_numeric(table["median_pct"], errors="coerce").round(2)
table["成交额(亿)"] = (pd.to_numeric(table["total_amount"], errors="coerce").fillna(0) / 1e8).round(2)
table["热度分"] = pd.to_numeric(table["heat_score"], errors="coerce").fillna(0).round(1)
table = table.rename(columns={"board_name": "板块", "zt_count": "涨停家数",
                              "leader_name": "龙头股", "leader_pct": "龙头涨幅(%)"})
st.dataframe(
    table[["板块", "热度分", "涨停家数", "涨幅(%)", "成交额(亿)", "龙头股", "龙头涨幅(%)"]],
    use_container_width=True, hide_index=True, height=420,
    column_config={
        "热度分": progress_column("热度分", "#ff4d4f", max_value=100),
        "涨停家数": bar_column("涨停家数", "#ffb020", y_max=15),
    },
)

st.markdown("### 板块涨停股联动")
board_options = heat.assign(
    _score=pd.to_numeric(heat["heat_score"], errors="coerce").fillna(0)
).sort_values("_score", ascending=False)["board_name"].tolist()
board = st.selectbox("选择板块", board_options, index=0)
stocks = stocks_in_board(board, trade_date)
if stocks.empty:
    st.caption(f"{board} 板块当日无涨停成分股（或成分缓存尚未拉取）。")
else:
    view = stocks.copy()
    view["封单(亿)"] = (pd.to_numeric(view["seal_amount"], errors="coerce").fillna(0) / 1e8).round(2)
    view["成交额(亿)"] = (pd.to_numeric(view["amount"], errors="coerce").fillna(0) / 1e8).round(2)
    view["封单/成交额(%)"] = (pd.to_numeric(view["seal_ratio"], errors="coerce").fillna(0) * 100).round(2)
    view = view.rename(columns={"code": "代码", "name": "名称", "lianban": "连板数",
                                "price": "现价", "pct": "涨跌幅(%)", "limit_type": "涨停类型"})
    cols = ["代码", "名称", "涨跌幅(%)", "封单(亿)", "成交额(亿)", "封单/成交额(%)", "涨停类型"]
    st.dataframe(
        view[[c for c in cols if c in view.columns]].sort_values("封单(亿)", ascending=False),
        use_container_width=True, hide_index=True,
        column_config={
            "封单(亿)": bar_column("封单(亿)", "#ff4d4f"),
            "封单/成交额(%)": progress_column("封单/成交额", "#ffb020", max_value=100),
        },
    )
