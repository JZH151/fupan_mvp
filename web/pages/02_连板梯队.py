"""连板梯队页面：概念筛选 + 跨日连板对比 + 晋级率 / 断板 / 反包。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

st.set_page_config(page_title="连板梯队 · fupan_mvp", page_icon="🪜", layout="wide", initial_sidebar_state="auto")

from data_pipeline import db
from data_pipeline.board_tier import load_board_tier, load_events, load_promotion
from web.app import apply_theme, color_chip, progress_column, render_sidebar
from web.components.tier_chart import render_tier_chart
from web.components.ui import PLOTLY_CONFIG, download_csv, ladder_table


def _clean(name: object) -> str:
    text = str(name or "")
    for prefix in ("行业·", "概念·"):
        if text.startswith(prefix):
            return text[len(prefix):]
    return text


def _seal_ratio(promo: pd.DataFrame, minimum_board: int,
                maximum_board: int | None = None) -> tuple[int, int, float | None]:
    """按起始板过滤晋级数据，返回 (封板数, 候选数, 封板率)。"""
    if promo.empty:
        return 0, 0, None
    boards = pd.to_numeric(promo["from_board"], errors="coerce")
    keep = boards >= minimum_board
    if maximum_board is not None:
        keep &= boards <= maximum_board
    part = promo[keep]
    if part.empty:
        return 0, 0, None
    candidate = int(pd.to_numeric(part["count_from"], errors="coerce").fillna(0).sum())
    sealed = int(pd.to_numeric(part["count_to"], errors="coerce").fillna(0).sum())
    return sealed, candidate, (sealed / candidate if candidate else None)


apply_theme("tier")
st.title("连板梯队")
trade_date = render_sidebar()
if not trade_date:
    st.stop()

tier = load_board_tier(trade_date)
if tier.empty:
    st.info("该交易日暂无连板梯队数据。")
    st.stop()

promotion = load_promotion(trade_date)
events = load_events(trade_date)
max_board = int(tier["lianban"].max())
top = tier[tier["lianban"] == max_board]

lb_sealed, lb_total, lb_rate = _seal_ratio(promotion, 2)
first_sealed, first_total, first_rate = _seal_ratio(promotion, 1, 1)
st.markdown(
    "".join(
        [
            color_chip(
                f"连板梯队 {lb_sealed}/{lb_total} 只 封板 {lb_rate * 100:.2f}%"
                if lb_rate is not None else "连板梯队 数据待补齐", "#ff4d4f"
            ),
            color_chip(
                f"首板票 {first_sealed}/{first_total} 只 封板 {first_rate * 100:.2f}%"
                if first_rate is not None else "首板票 数据待补齐", "#ffb020"
            ),
            color_chip(f"最高 {max_board} 板", "#a855f7"),
        ]
    ),
    unsafe_allow_html=True,
)

c1, c2, c3, c4 = st.columns(4)
c1.metric("最高连板", f"{max_board} 板")
c2.metric("最高板个股", "、".join(top["name"].head(2).tolist()) if not top.empty else "—")
c3.metric("2 板及以上", int((tier["lianban"] >= 2).sum()))
c4.metric("涨停家数", len(tier))

# 概念筛选：按当日主线题材家数排序，点选即过滤下方梯队表
theme_counts = (
    tier["main_theme"].fillna("—").astype(str).value_counts().head(9)
)
all_label = "全部梯队"
label_to_theme = {f"{_clean(theme)}({count})": theme for theme, count in theme_counts.items()}
options = [all_label] + list(label_to_theme)
chosen = st.pills("概念筛选", options, default=all_label, selection_mode="single")
if chosen is None:
    chosen = all_label

# 当前交易日在内的最近 3 个交易日，横向对比同一只票的连板推进
window = sorted([d for d in db.get_available_dates() if d <= trade_date][:3])
lianban_maps: dict[str, dict[str, int]] = {}
for date in window:
    day = db.read_table("board_tier", date)
    if day.empty:
        lianban_maps[date] = {}
    else:
        lianban_maps[date] = dict(
            zip(day["code"].astype(str), pd.to_numeric(day["lianban"], errors="coerce").fillna(0).astype(int))
        )

view = tier
if chosen in label_to_theme:
    view = tier[tier["main_theme"].astype(str) == label_to_theme[chosen]]

rows = []
for rec in view.head(80).itertuples(index=False):
    code = str(rec.code)
    theme = _clean(rec.main_theme)
    tags = [
        t for t in str(getattr(rec, "concept_tags", "") or "").replace("行业·", "").split(",")
        if t and t not in (theme, str(rec.main_theme))
    ]
    rows.append(
        {
            "code": code,
            "name": str(rec.name),
            "lianban": {d: lianban_maps[d].get(code, 0) for d in window},
            "reason": theme,
            "tags": ",".join(tags),
        }
    )

st.markdown("### 梯队明细")
st.caption("同一行横向看个股的连板推进；带「—」表示当日未涨停")
download_csv(view, f"连板梯队_{trade_date}.csv", "导出梯队 CSV")
if rows:
    st.markdown(ladder_table(window, rows, trade_date), unsafe_allow_html=True)
    if len(view) > len(rows):
        st.caption(f"仅展示连板数最高的 {len(rows)} 只，共 {len(view)} 只。")
else:
    st.caption("该概念当日无连板个股。")

with st.expander("梯队分布图"):
    st.plotly_chart(render_tier_chart(tier, promotion), use_container_width=True, config=PLOTLY_CONFIG)

with st.expander("晋级率"):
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
            use_container_width=True, hide_index=True, height=300,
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
            use_container_width=True, hide_index=True, height=300,
        )
