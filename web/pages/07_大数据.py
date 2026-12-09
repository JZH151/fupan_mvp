"""大数据页面：涨停资金强度（封单额 / 成交额 / 板块资金）条形榜。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

st.set_page_config(page_title="大数据 · fupan_mvp", page_icon="📊", layout="wide", initial_sidebar_state="auto")

from data_pipeline import db
from data_pipeline.board_tier import load_board_tier
from data_pipeline.limit_up import load_limit_up
from web.app import apply_theme, color_chip, render_sidebar
from web.components.kline_chart import render_kline
from web.components.ui import bar_list


def _clean(name: object) -> str:
    text = str(name or "")
    for prefix in ("行业·", "概念·"):
        if text.startswith(prefix):
            return text[len(prefix):]
    return text


def _yi(value: object) -> float:
    try:
        return float(value) / 1e8
    except (TypeError, ValueError):
        return 0.0


apply_theme("bigdata")
st.title("大数据")
trade_date = render_sidebar()
if not trade_date:
    st.stop()

limit_up = load_limit_up(trade_date)
if limit_up.empty:
    st.info("该交易日暂无涨停数据。")
    st.stop()

tier = load_board_tier(trade_date)
lianban_map: dict[str, int] = {}
if not tier.empty:
    lianban_map = dict(
        zip(tier["code"].astype(str),
            pd.to_numeric(tier["lianban"], errors="coerce").fillna(1).astype(int))
    )

limit_up = limit_up.copy()
limit_up["封单(亿)"] = pd.to_numeric(limit_up["seal_amount"], errors="coerce").fillna(0) / 1e8
limit_up["成交额(亿)"] = pd.to_numeric(limit_up["amount"], errors="coerce").fillna(0) / 1e8
limit_up["连板"] = limit_up["code"].astype(str).map(lambda c: lianban_map.get(c, 1))

seal_total = limit_up["封单(亿)"].sum()
amount_total = limit_up["成交额(亿)"].sum()
ratio = seal_total / amount_total if amount_total else 0

c1, c2, c3, c4 = st.columns(4)
c1.metric("涨停封单", f"{seal_total:.1f} 亿")
c2.metric("涨停成交额", f"{amount_total:.1f} 亿")
c3.metric("封单/成交", f"{ratio * 100:.1f}%")
c4.metric("最大单只封单", f"{limit_up['封单(亿)'].max():.2f} 亿")

st.markdown(
    "".join(
        [
            color_chip(f"复盘日 {trade_date}", "#2f6fed"),
            color_chip(f"涨停 {len(limit_up)} 只", "#ff4d4f"),
            color_chip(f"平均封单 {seal_total / max(len(limit_up), 1):.2f} 亿/只", "#a855f7"),
        ]
    ),
    unsafe_allow_html=True,
)
st.caption("当前数据源未提供 DDE 大单净额，这里用涨停封单额与成交额衡量资金强度（单位：亿元）")

st.markdown("### 个股封单额 TOP 10")
top_seal = limit_up.sort_values("封单(亿)", ascending=False).head(10)
st.markdown(
    bar_list(
        [
            {
                "label": str(row["name"]),
                "code": str(row["code"]),
                "sub": str(row["code"]),
                "value": f"{row['封单(亿)']:.2f} 亿",
                "ratio": row["封单(亿)"],
                "badge": f"{int(row['连板'])} 连板" if int(row["连板"]) > 1 else "首板",
                "badge_color": "#d9534f" if int(row["连板"]) > 1 else "#6c4bd8",
            }
            for _, row in top_seal.iterrows()
        ]
    ),
    unsafe_allow_html=True,
)

st.markdown("### 个股成交额 TOP 10")
top_amount = limit_up.sort_values("成交额(亿)", ascending=False).head(10)
st.markdown(
    bar_list(
        [
            {
                "label": str(row["name"]),
                "code": str(row["code"]),
                "sub": str(row["code"]),
                "value": f"{row['成交额(亿)']:.2f} 亿",
                "ratio": row["成交额(亿)"],
                "color": "#4aa3df",
                "badge": f"{float(row['pct']):+.2f}%",
                "badge_color": "#c0392b" if float(row["pct"]) >= 0 else "#1e9e6a",
            }
            for _, row in top_amount.iterrows()
        ]
    ),
    unsafe_allow_html=True,
)

st.markdown("### 板块资金榜 TOP 10")
if tier.empty:
    st.caption("暂无板块归属数据。")
else:
    theme_map = dict(zip(tier["code"].astype(str), tier["main_theme"].astype(str)))
    limit_up["主线"] = limit_up["code"].astype(str).map(lambda c: _clean(theme_map.get(c, "未归类")))
    grouped = (
        limit_up.groupby("主线")
        .agg(封单=("封单(亿)", "sum"), 成交额=("成交额(亿)", "sum"), 家数=("code", "count"))
        .sort_values("封单", ascending=False)
        .head(10)
        .reset_index()
    )
    st.markdown(
        bar_list(
            [
                {
                    "label": str(row["主线"]),
                    "sub": f"{int(row['家数'])} 只",
                    "value": f"{row['封单']:.2f} 亿",
                    "ratio": row["封单"],
                    "color": "#e8833a",
                }
                for _, row in grouped.iterrows()
            ]
        ),
        unsafe_allow_html=True,
    )
    st.caption("板块封单额 = 该主线题材下涨停个股封单额合计")

st.markdown("### 明细")
detail = limit_up.sort_values("封单(亿)", ascending=False)[
    ["code", "name", "连板", "封单(亿)", "成交额(亿)", "pct", "limit_type"]
].rename(columns={"code": "代码", "name": "名称", "pct": "涨跌幅(%)", "limit_type": "涨停类型"})
st.caption("点选任意一行查看个股 K 线")
picked = st.dataframe(
    detail, use_container_width=True, hide_index=False, height=380,
    on_select="rerun", selection_mode="single-row",
    column_config={
        "封单(亿)": st.column_config.NumberColumn(format="%.2f"),
        "成交额(亿)": st.column_config.NumberColumn(format="%.2f"),
    },
)
if picked.selection.rows:
    stock = detail.iloc[picked.selection.rows[0]]
    st.markdown(f"### {stock['名称']} · {stock['代码']} K线")
    render_kline(str(stock["代码"]), str(stock["名称"]), height=420)
