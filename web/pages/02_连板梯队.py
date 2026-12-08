"""连板梯队页面：阶梯图、晋级率、断板与反包事件。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

st.set_page_config(page_title="连板梯队 · fupan_mvp", page_icon="🪜", layout="wide")

from data_pipeline import db
from data_pipeline.board_tier import load_events, load_promotion
from web.app import apply_theme, color_chip, progress_column, render_sidebar
from web.components.tier_chart import render_tier_chart

apply_theme("tier")
st.title("连板梯队")
trade_date = render_sidebar()
if not trade_date:
    st.stop()

tier = db.read_table("board_tier", trade_date)
if tier.empty:
    st.info("该交易日暂无连板梯队数据。")
    st.stop()

promotion = load_promotion(trade_date)
events = load_events(trade_date)
max_board = int(tier["lianban"].max())
top = tier[tier["lianban"] == max_board]

c1, c2, c3, c4 = st.columns(4)
c1.metric("最高连板", f"{max_board} 板")
c2.metric("最高板个股", "、".join(top["name"].head(3).tolist()) if not top.empty else "—")
c3.metric("2 板及以上", int((tier["lianban"] >= 2).sum()))
c4.metric("反包家数", int(tier["is_fanbao"].sum()))
st.markdown(
    "".join(
        [
            color_chip(f"最高板 {max_board} 板", "#ff4d4f"),
            color_chip(f"中位连板 {int(tier['lianban'].median())} 板", "#ffb020"),
            color_chip(f"断板 {int((events['event'] == '断板').sum()) if not events.empty else 0} 只", "#2f6fed"),
            color_chip(f"反包 {int(tier['is_fanbao'].sum())} 只", "#16b979"),
        ]
    ),
    unsafe_allow_html=True,
)

st.plotly_chart(render_tier_chart(tier, promotion), use_container_width=True)

st.markdown("### 晋级率")
if promotion.empty:
    st.caption("暂无晋级率数据（需要前一交易日涨停池）。")
else:
    promo = promotion.copy()
    promo["晋级率"] = (pd.to_numeric(promo["rate"], errors="coerce").fillna(0) * 100).round(1)
    promo = promo.rename(columns={"from_board": "起始板", "to_board": "目标板",
                                  "count_from": "昨日家数", "count_to": "今日家数"})
    st.dataframe(
        promo[["起始板", "目标板", "昨日家数", "今日家数", "晋级率"]],
        use_container_width=True, hide_index=True,
        column_config={"晋级率": progress_column("晋级率", "#16b979", max_value=100)},
    )

st.markdown("### 梯队明细")
detail = tier.copy()
detail["封单/成交额(%)"] = (pd.to_numeric(detail["seal_amount_ratio"], errors="coerce").fillna(0) * 100).round(2)
detail = detail.rename(
    columns={
        "code": "代码", "name": "名称", "lianban": "连板数", "limit_type": "涨停类型",
        "main_theme": "主线题材", "concept_tags": "概念标签", "pct": "涨跌幅(%)", "is_fanbao": "反包",
    }
)
st.dataframe(
    detail[["代码", "名称", "连板数", "涨停类型", "主线题材", "封单/成交额(%)", "涨跌幅(%)", "反包", "概念标签"]],
    use_container_width=True, hide_index=True, height=460,
    column_config={
        "连板数": st.column_config.NumberColumn(format="%d 板"),
        "封单/成交额(%)": progress_column("封单/成交额", "#ffb020", max_value=100),
    },
)

left, right = st.columns(2)
with left:
    st.markdown("### 断板")
    broken = events[events["event"] == "断板"] if not events.empty else events
    if broken.empty:
        st.caption("无断板记录")
    else:
        st.dataframe(
            broken[["code", "name", "detail"]].rename(
                columns={"code": "代码", "name": "名称", "detail": "说明"}
            ),
            use_container_width=True, hide_index=True, height=320,
        )
with right:
    st.markdown("### 反包")
    fanbao = events[events["event"] == "反包"] if not events.empty else events
    if fanbao.empty:
        st.caption("无反包记录")
    else:
        st.dataframe(
            fanbao[["code", "name", "detail"]].rename(
                columns={"code": "代码", "name": "名称", "detail": "说明"}
            ),
            use_container_width=True, hide_index=True, height=320,
        )
