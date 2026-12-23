"""情绪周期页面：市场温度分、周期阶段、成因拆解与历史走势。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

st.set_page_config(page_title="情绪周期 · fupan_mvp", page_icon="🌡️", layout="wide",
                   initial_sidebar_state="auto")

from data_pipeline.sentiment import (
    PHASE_COLORS, compute_sentiment, load_sentiment, sentiment_history,
)
from web.app import apply_theme, color_chip, render_sidebar
from web.components.ui import PLOTLY_CONFIG, download_csv

apply_theme("home")
st.title("情绪周期")
trade_date = render_sidebar()
if not trade_date:
    st.stop()

try:
    s = load_sentiment(trade_date)
except Exception as exc:  # noqa: BLE001 - 云端数据目录不可写时给出可操作的提示
    st.error(f"情绪指标读取失败：{exc}")
    st.stop()
if not s:
    st.warning("该交易日暂无情绪指标。可点下方按钮重新计算；若云端提示只读，请先在「我的」页同步数据。")
    if st.button("重新计算当前交易日情绪"):
        try:
            compute_sentiment(trade_date)
            st.cache_data.clear()
            st.rerun()
        except Exception as exc:  # noqa: BLE001
            st.error(f"计算失败：{exc}")
    st.stop()

score = float(s.get("sentiment_score") or 0)
phase = str(s.get("phase") or "—")
premium = s.get("premium_rate")
premium_text = f"{float(premium) * 100:+.2f}%" if premium is not None and pd.notna(premium) else "—"
c1, c2, c3, c4 = st.columns(4)
c1.metric("市场温度", f"{score:.0f} / 100")
c2.metric("周期阶段", phase)
c3.metric("昨涨停溢价", premium_text)
c4.metric("最高连板", int(s.get("max_lianban") or 0))
st.progress(min(100, max(0, int(score))) / 100)
st.markdown(
    "".join(
        [
            color_chip(f"复盘日 {trade_date}", "#2f6fed"),
            color_chip(f"阶段 {phase}", PHASE_COLORS.get(phase, "#a855f7")),
            color_chip(f"晋级率 {(float(s.get('promotion_rate') or 0) * 100):.1f}%", "#ffb020"),
            color_chip(f"炸板率 {(float(s.get('break_rate') or 0) * 100):.1f}%", "#ff4d4f"),
        ]
    ),
    unsafe_allow_html=True,
)
if s.get("note"):
    st.caption(str(s["note"]))

st.markdown("### 温度成因拆解")
rows = [
    ("涨停家数", f"{int(s.get('zt_count') or 0)} 家", "≥100 家满分，权重 25"),
    ("连板高度", f"{int(s.get('max_lianban') or 0)} 板", "≥7 板满分，权重 20"),
    ("晋级率", f"{(float(s.get('promotion_rate') or 0) * 100):.1f}%", "首板→2板，≥40% 满分，权重 20"),
    ("赚钱效应", premium_text, "昨涨停今日平均溢价，-5%~+5% 线性映射，权重 20"),
    ("连板延续", f"{(float(s.get('continuity_rate') or 0) * 100):.1f}%", "昨涨停今仍涨停比例（观察指标，不计分）"),
    ("炸板率", f"{(float(s.get('break_rate') or 0) * 100):.1f}%", "越低越好，权重 15"),
]
st.dataframe(
    [{"指标": n, "当日值": v, "口径": rule} for n, v, rule in rows],
    use_container_width=True, hide_index=True,
)

history = sentiment_history()
if not history.empty:
    st.markdown("### 情绪温度走势")
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=history["trade_date"], y=history["sentiment_score"], mode="lines+markers",
            name="温度分", line=dict(color="#b18cff", width=3),
            marker=dict(size=8, color="#ffb020"),
        )
    )
    fig.add_trace(
        go.Bar(x=history["trade_date"], y=history["zt_count"], name="涨停家数",
               yaxis="y2", marker_color="rgba(47,111,237,0.45)"),
    )
    fig.update_layout(
        template="plotly_dark", height=340, paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="#0e1117", margin=dict(l=20, r=20, t=30, b=40),
        legend=dict(orientation="h", y=1.08, x=0),
        yaxis=dict(title="温度分", range=[0, 100], gridcolor="#232a35"),
        yaxis2=dict(title="涨停家数", overlaying="y", side="right", showgrid=False),
    )
    st.plotly_chart(fig, use_container_width=True, config=PLOTLY_CONFIG)

    st.markdown("### 历史阶段")
    tail = history.tail(20)[["trade_date", "sentiment_score", "phase", "zt_count",
                             "max_lianban", "promotion_rate", "premium_rate", "break_rate"]].copy()
    tail = tail.rename(columns={
        "trade_date": "交易日", "sentiment_score": "温度分", "phase": "阶段",
        "zt_count": "涨停", "max_lianban": "最高板",
        "promotion_rate": "晋级率(%)", "premium_rate": "昨涨停溢价(%)", "break_rate": "炸板率(%)",
    })
    for col in ("晋级率(%)", "昨涨停溢价(%)", "炸板率(%)"):
        if col in tail:
            tail[col] = (pd.to_numeric(tail[col], errors="coerce") * 100).round(2)
    st.dataframe(tail.sort_values("交易日", ascending=False), use_container_width=True, hide_index=True)
    download_csv(history, f"情绪温度历史_{trade_date}.csv", "导出情绪历史 CSV")

with st.expander("计算方法说明"):
    st.caption(
        "温度分 = 涨停家数(25%) + 连板高度(20%) + 首板晋级率(20%) + "
        "昨涨停今日平均溢价(20%) + 炸板率反向(15%)，缺失项自动归一化，避免误判。"
        "真实溢价取东方财富「昨日涨停池」成分股当日平均涨跌幅，-5% 记 0 分、+5% 记满分；"
        "「连板延续」即昨涨停今仍涨停比例作为辅助观察指标，不再计入温度分。"
        "阶段按分数与较上一交易日的升降划分：≥75 高潮，60~75 发酵/退潮，"
        "45~60 启动/退潮，30~45 退潮，<30 冰点。"
    )
