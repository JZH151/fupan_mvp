"""昨涨停今日表现：真实溢价、晋级/断板、高开效应与盈亏分布。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

st.set_page_config(page_title="昨涨停今日表现 · fupan_mvp", page_icon="📈",
                   layout="wide", initial_sidebar_state="auto")

from data_pipeline import db
from data_pipeline.prev_zt import (
    ensure_prev_zt_quotes, load_prev_zt_performance, summarize_performance,
)
from web.app import apply_theme, color_chip, render_sidebar
from web.components.kline_chart import render_kline
from web.components.ui import (
    PLOTLY_CONFIG, download_csv, stock_app_links, stock_link_column, stock_name_links,
    stock_pick_hint,
)

BUCKETS = ["晋级涨停", "强势", "红盘", "小幅回落", "大面"]
BUCKET_COLORS = {
    "晋级涨停": "#ff4d4f", "强势": "#ff8a4c", "红盘": "#ffb020",
    "小幅回落": "#36d1dc", "大面": "#16b979",
}

apply_theme("prevzt")
st.title("昨涨停今日表现")
trade_date = render_sidebar()
if not trade_date:
    st.stop()

df = load_prev_zt_performance(trade_date)
if df.empty:
    st.info("该交易日暂无昨日涨停池数据。")
    st.stop()

s = summarize_performance(df)
avg = s["avg_pct"]
med = s["median_pct"]
promo = s["promotion_rate"]
big_loss = s["big_loss_rate"]

c1, c2, c3, c4 = st.columns(4)
c1.metric("昨涨停家数", s["count"])
c2.metric("平均溢价", f"{avg:+.2f}%" if avg is not None else "—")
c3.metric("晋级率", f"{promo * 100:.1f}%")
c4.metric("大面率(≤-5%)", f"{big_loss * 100:.1f}%" if big_loss is not None else "—")

chips = [
    color_chip(f"复盘日 {trade_date}", "#2f6fed"),
    color_chip(f"中位溢价 {med:+.2f}%" if med is not None else "中位溢价 —", "#ffb020"),
    color_chip(f"红盘率 {s['red_rate'] * 100:.1f}%" if s["red_rate"] is not None else "红盘率 —", "#ff5b5b"),
]
if s["gap_up_rate"] is not None:
    chips.append(color_chip(f"高开率 {s['gap_up_rate'] * 100:.1f}%", "#a855f7"))
    chips.append(color_chip(f"平均高开 {s['avg_gap_pct']:+.2f}%", "#36d1dc"))
if s["gap_win_rate"] is not None:
    chips.append(color_chip(f"高开红盘率 {s['gap_win_rate'] * 100:.1f}%", "#16b979"))
st.markdown("".join(chips), unsafe_allow_html=True)
st.caption("口径：东方财富「昨日涨停池」在复盘日的真实涨跌幅；溢价 = 昨涨停股今日平均涨跌幅，非估算值。")

# 历史溢价走势（本地表计算，无联网）
all_dates = sorted(d for d in db.query("SELECT DISTINCT trade_date FROM prev_zt_pool")["trade_date"]
                   if d <= trade_date)[-20:]
hist_rows = []
for d in all_dates:
    p = db.read_table("prev_zt_pool", d)
    z = db.read_table("zt_pool", d)
    if p.empty:
        continue
    pct = pd.to_numeric(p["pct"], errors="coerce").dropna()
    codes = set(p["code"].astype(str))
    zt_codes = set(z["code"].astype(str)) if not z.empty else set()
    hist_rows.append({
        "trade_date": d,
        "avg_pct": float(pct.mean()) if not pct.empty else np.nan,
        "promotion_rate": len(codes & zt_codes) / len(codes) if codes else np.nan,
        "count": len(p),
    })
hist = pd.DataFrame(hist_rows)
if not hist.empty:
    st.markdown("### 溢价与晋级走势")
    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            x=hist["trade_date"], y=hist["avg_pct"], name="昨涨停平均溢价(%)",
            marker_color=np.where(hist["avg_pct"] >= 0, "#ff5b5b", "#16b979"),
        )
    )
    fig.add_trace(
        go.Scatter(
            x=hist["trade_date"], y=hist["promotion_rate"] * 100, name="晋级率(%)",
            yaxis="y2", mode="lines+markers",
            line=dict(color="#b18cff", width=3), marker=dict(size=7, color="#ffb020"),
        )
    )
    fig.add_hline(y=0, line_color="#5f6d84", line_width=1)
    fig.update_layout(
        template="plotly_dark", height=300, paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="#0e1117", margin=dict(l=20, r=20, t=34, b=40),
        legend=dict(orientation="h", y=1.1, x=0),
        yaxis=dict(title="平均溢价(%)", gridcolor="#232a35"),
        yaxis2=dict(title="晋级率(%)", overlaying="y", side="right", showgrid=False),
    )
    st.plotly_chart(fig, use_container_width=True, config=PLOTLY_CONFIG)

# 分组表现统计
st.markdown("### 表现分布")
bucket_stat = (
    df.groupby("表现")
    .agg(家数=("code", "count"), 平均涨跌幅=("今日涨跌幅(%)", "mean"),
         平均高开=("高开溢价(%)", "mean"))
    .reindex([b for b in BUCKETS if b in set(df["表现"])])
    .reset_index()
)
bucket_stat["占比(%)"] = (bucket_stat["家数"] / len(df) * 100).round(1)
bucket_stat["平均涨跌幅"] = bucket_stat["平均涨跌幅"].round(2)
bucket_stat["平均高开"] = bucket_stat["平均高开"].round(2)
c_left, c_right = st.columns([1, 1.4])
with c_left:
    fig_b = go.Figure(
        go.Bar(
            x=bucket_stat["表现"], y=bucket_stat["家数"],
            marker_color=[BUCKET_COLORS.get(b, "#6c4bd8") for b in bucket_stat["表现"]],
        )
    )
    fig_b.update_layout(
        template="plotly_dark", height=280, paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="#0e1117", margin=dict(l=20, r=20, t=20, b=36),
        yaxis=dict(title="家数", gridcolor="#232a35"),
    )
    st.plotly_chart(fig_b, use_container_width=True, config=PLOTLY_CONFIG)
with c_right:
    st.dataframe(bucket_stat, use_container_width=True, hide_index=True)
    group_rows = []
    for label, mask in (
        ("晋级涨停", df["今日涨停"].astype(bool)),
        ("断板", ~df["今日涨停"].astype(bool)),
        ("高开", pd.to_numeric(df["高开溢价(%)"], errors="coerce") > 0),
        ("低开", pd.to_numeric(df["高开溢价(%)"], errors="coerce") < 0),
    ):
        part = df[mask]
        if part.empty:
            continue
        pct = pd.to_numeric(part["今日涨跌幅(%)"], errors="coerce").dropna()
        group_rows.append({
            "分组": label, "家数": len(part),
            "平均涨跌幅(%)": round(float(pct.mean()), 2) if not pct.empty else np.nan,
            "中位涨跌幅(%)": round(float(pct.median()), 2) if not pct.empty else np.nan,
            "红盘率(%)": round(float((pct > 0).mean() * 100), 1) if not pct.empty else np.nan,
        })
    if group_rows:
        st.dataframe(pd.DataFrame(group_rows), use_container_width=True, hide_index=True)

# 高开溢价 vs 今日收盘（高开低走一眼可见）
gap_pct = pd.to_numeric(df["高开溢价(%)"], errors="coerce")
close_pct = pd.to_numeric(df["今日涨跌幅(%)"], errors="coerce")
if gap_pct.notna().sum() >= 2:
    st.markdown("### 高开溢价 vs 收盘涨跌幅")
    fig_s = go.Figure()
    fig_s.add_trace(
        go.Scatter(
            x=gap_pct, y=close_pct, mode="markers",
            text=df["name"].astype(str),
            marker=dict(
                size=10,
                color=np.where(df["今日涨停"].astype(bool), "#ff4d4f", "#6c4bd8"),
                line=dict(color="#0e1117", width=1),
            ),
            name="昨涨停个股",
        )
    )
    lo = float(min(gap_pct.min(), close_pct.min(), -5)) - 1
    hi = float(max(gap_pct.max(), close_pct.max(), 5)) + 1
    fig_s.add_trace(
        go.Scatter(x=[lo, hi], y=[lo, hi], mode="lines", name="高开=收盘",
                   line=dict(color="#5f6d84", width=1, dash="dash"))
    )
    fig_s.add_hline(y=0, line_color="#3a4661", line_width=1)
    fig_s.add_vline(x=0, line_color="#3a4661", line_width=1)
    fig_s.update_layout(
        template="plotly_dark", height=320, paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="#0e1117", margin=dict(l=20, r=20, t=30, b=40),
        legend=dict(orientation="h", y=1.1, x=0),
        xaxis=dict(title="高开溢价(%)", gridcolor="#232a35"),
        yaxis=dict(title="今日涨跌幅(%)", gridcolor="#232a35"),
    )
    st.plotly_chart(fig_s, use_container_width=True, config=PLOTLY_CONFIG)
else:
    st.caption("当日 OHLC 尚未补齐，暂无高开溢价。")

if gap_pct.notna().sum() < max(2, int(len(df) * 0.9)):
    if st.button("补齐当日 OHLC 与高开溢价", help="按腾讯前复权日线补齐昨涨停股开高低，首次约需 10~20 秒"):
        with st.spinner("正在补齐昨涨停股当日 OHLC…"):
            ensure_prev_zt_quotes(trade_date)
        st.rerun()

# 明细表
st.markdown("### 个股明细")
detail = df.copy()
detail["代码"] = detail["code"].astype(str).str.zfill(6)
detail["名称"] = detail["name"].astype(str)
detail["昨日涨停统计"] = detail["limit_desc"].astype(str)
detail["连板"] = detail["lianban"].apply(
    lambda v: f"{int(v)}连板" if pd.notna(v) and int(v) >= 2 else ("晋级" if pd.notna(v) else "断板")
)
cols = [
    "代码", "名称", "昨日涨停统计", "今日涨跌幅(%)", "高开溢价(%)", "日内最高(%)",
    "表现", "连板", "主力净额(亿)", "龙虎榜净买(亿)", "机构净买(亿)",
]
table = detail[[c for c in cols if c in detail.columns]].copy()
f1, f2 = st.columns([1, 1])
kw = f1.text_input("搜索代码 / 名称", "", placeholder="在昨涨停股中搜索", label_visibility="collapsed")
bucket = f2.selectbox("按表现筛选", ["全部"] + BUCKETS, label_visibility="collapsed")
if kw.strip():
    q = kw.strip()
    table = table[table["代码"].str.contains(q, regex=False)
                  | table["名称"].str.contains(q, regex=False)]
if bucket != "全部":
    table = table[table["表现"] == bucket]
table = table.sort_values("今日涨跌幅(%)", ascending=False).reset_index(drop=True)
st.caption(f"共 {len(table)} 只 · {stock_pick_hint()}")
download_csv(table, f"昨涨停今日表现_{trade_date}.csv", "导出昨涨停表现 CSV")
stock_app_links(table)
picked = st.dataframe(
    stock_name_links(table), use_container_width=True, hide_index=False, height=420,
    on_select="rerun", selection_mode="single-row",
    column_config={"名称": stock_link_column("名称")},
)
if picked.selection.rows:
    stock = table.iloc[picked.selection.rows[0]]
    st.markdown(f"### {stock['名称']} · {stock['代码']} K线")
    render_kline(str(stock["代码"]), str(stock["名称"]), height=420)

with st.expander("指标说明"):
    st.caption(
        "平均溢价 = 昨日涨停股在复盘日的平均涨跌幅，代表打板/接力资金的实际盈亏；"
        "晋级率 = 昨涨停股当日仍涨停的比例；大面率 = 今日跌幅 ≥5% 的占比；"
        "高开溢价 = 今日开盘价相对昨收的涨跌幅（需补齐当日 OHLC）；"
        "高开红盘率 = 高开个股中最终收红的比例，用来识别高开低走。"
    )
