"""题材轮动页面：跨日题材强度矩阵 + 板块涨停股联动 + 热力图。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

st.set_page_config(page_title="题材轮动 · fupan_mvp", page_icon="🔄", layout="wide", initial_sidebar_state="auto")

from data_pipeline import db
from data_pipeline.sector_heat import load_sector_heat, stocks_in_board
from web.app import apply_theme, color_chip, render_sidebar
from web.components.heat_map import render_heat_map
from web.components.kline_chart import render_kline
from web.components.ui import rotation_matrix


def _clean(name: object) -> str:
    """去掉「行业·」前缀，板块名更接近 App 里的题材叫法。"""
    text = str(name or "")
    for prefix in ("行业·", "概念·"):
        if text.startswith(prefix):
            return text[len(prefix):]
    return text


apply_theme("sector")
st.title("题材轮动")
trade_date = render_sidebar()
if not trade_date:
    st.stop()

heat = load_sector_heat(trade_date)
if heat.empty:
    st.info("该交易日暂无题材数据。")
    st.stop()

active = heat[heat["zt_count"] > 0].copy()
c1, c2, c3 = st.columns(3)
c1.metric("涨停家数", int(pd.to_numeric(active["zt_count"], errors="coerce").sum()))
c2.metric("有涨停的板块", len(active))
c3.metric("今日冠军", _clean(active.iloc[0]["board_name"]) if not active.empty else "—")

st.markdown(
    "".join(
        [
            color_chip(f"复盘日 {trade_date}", "#2f6fed"),
            color_chip(
                f"强度冠军 {_clean(active.iloc[0]['board_name'])}" if not active.empty else "无涨停板块",
                "#ff4d4f",
            ),
            color_chip(
                f"最高热度 {float(pd.to_numeric(heat['heat_score'], errors='coerce').max() or 0):.0f}",
                "#a855f7",
            ),
        ]
    ),
    unsafe_allow_html=True,
)

# 取当前交易日及之前两个交易日，按日期升序横向排列，直观看出题材接力
all_dates = [d for d in db.get_available_dates() if d <= trade_date]
window = sorted(all_dates[:3])
grid: dict[str, list[dict]] = {}
for date in window:
    day = load_sector_heat(date)
    if day.empty:
        grid[date] = []
        continue
    day = day[pd.to_numeric(day["zt_count"], errors="coerce").fillna(0) > 0]
    day = day.sort_values(["heat_score", "zt_count"], ascending=False).head(10)
    grid[date] = [
        {
            "name": _clean(row["board_name"]),
            "zt": int(row["zt_count"]),
            "pct": row["median_pct"],
        }
        for _, row in day.iterrows()
    ]

st.markdown("### 跨日题材强度")
st.caption("同一行是各交易日相同排名的板块，横向看题材轮动、纵向看强度衰减")
if len(window) < 2:
    st.caption("可对比的交易日不足 2 天，历史数据补齐后会自动展开。")
st.markdown(rotation_matrix(window, grid, trade_date), unsafe_allow_html=True)

st.markdown("### 板块涨停股联动")
board_options = active.assign(
    _score=pd.to_numeric(active["heat_score"], errors="coerce").fillna(0)
).sort_values("_score", ascending=False)["board_name"].tolist()
labels = {
    b: f"{_clean(b)} · {int(active.loc[active['board_name'] == b, 'zt_count'].iloc[0])} 涨停"
    for b in board_options
}
board = st.selectbox("选择板块", board_options, index=0, format_func=lambda b: labels.get(b, b))
stocks = stocks_in_board(board, trade_date)
if stocks.empty:
    st.caption(f"{_clean(board)} 板块当日无涨停成分股（或成分缓存尚未拉取）。")
else:
    view = stocks.copy()
    view["封单(亿)"] = (pd.to_numeric(view["seal_amount"], errors="coerce").fillna(0) / 1e8).round(2)
    view["成交额(亿)"] = (pd.to_numeric(view["amount"], errors="coerce").fillna(0) / 1e8).round(2)
    view["封单/成交额(%)"] = (pd.to_numeric(view["seal_ratio"], errors="coerce").fillna(0) * 100).round(2)
    view = view.rename(columns={"code": "代码", "name": "名称",
                                "price": "现价", "pct": "涨跌幅(%)", "limit_type": "涨停类型"})
    cols = ["代码", "名称", "涨跌幅(%)", "封单(亿)", "成交额(亿)", "封单/成交额(%)", "涨停类型"]
    ranked = view[[c for c in cols if c in view.columns]].sort_values("封单(亿)", ascending=False)
    st.caption("点选任意一行查看个股 K 线")
    picked = st.dataframe(
        ranked, use_container_width=True, hide_index=False,
        on_select="rerun", selection_mode="single-row",
    )
    if picked.selection.rows:
        stock = ranked.iloc[picked.selection.rows[0]]
        st.markdown(f"### {stock['名称']} · {stock['代码']} K线")
        render_kline(str(stock["代码"]), str(stock["名称"]), height=420)

with st.expander("板块热力图与完整热度榜"):
    st.plotly_chart(render_heat_map(heat, top_n=40), use_container_width=True, config={"displayModeBar": False})
    table = heat.head(40).copy()
    table["板块"] = table["board_name"].map(_clean)
    table["涨幅(%)"] = pd.to_numeric(table["median_pct"], errors="coerce").round(2)
    table["成交额(亿)"] = (pd.to_numeric(table["total_amount"], errors="coerce").fillna(0) / 1e8).round(2)
    table["热度分"] = pd.to_numeric(table["heat_score"], errors="coerce").fillna(0).round(1)
    table = table.rename(columns={"zt_count": "涨停家数", "leader_name": "龙头股",
                                  "leader_pct": "龙头涨幅(%)"})
    st.dataframe(
        table[["板块", "热度分", "涨停家数", "涨幅(%)", "成交额(亿)", "龙头股", "龙头涨幅(%)"]],
        use_container_width=True, hide_index=True, height=380,
    )
