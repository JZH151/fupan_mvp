"""我的页面：数据概况、刷新入口与全部页面导航（移动端第五个 Tab）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st

st.set_page_config(page_title="我的 · fupan_mvp", page_icon="👤", layout="wide", initial_sidebar_state="auto")

from data_pipeline import db
from data_pipeline.fetch_daily import initialize, refresh_latest
from web.app import apply_theme, color_chip, render_sidebar

apply_theme("me")
st.title("我的")
trade_date = render_sidebar()
dates = db.get_available_dates()
if not trade_date or not dates:
    st.stop()

limit_up = db.read_table("limit_up", trade_date)
db_size = db.DB_PATH.stat().st_size / 1024 / 1024 if db.DB_PATH.exists() else 0

c1, c2, c3, c4 = st.columns(4)
c1.metric("交易日", len(dates))
c2.metric("最新交易日", dates[0])
c3.metric("当日涨停", len(limit_up))
c4.metric("数据库", f"{db_size:.1f} MB")

st.markdown(
    "".join(
        [
            color_chip(f"复盘日 {trade_date}", "#2f6fed"),
            color_chip(f"最后刷新 {db.get_meta('last_refreshed_at') or '—'}", "#a855f7"),
            color_chip("数据源 AkShare · 公开接口", "#16b979"),
        ]
    ),
    unsafe_allow_html=True,
)

st.markdown("### 交易日期")
picked = st.selectbox(
    "切换复盘日期", dates, index=dates.index(trade_date), key="me_trade_date",
    help="切换后各页面同步使用该交易日",
)
if picked != trade_date:
    st.query_params["date"] = picked
    st.rerun()

st.markdown("### 数据刷新")
r1, r2 = st.columns(2)
if r1.button("刷新最新交易日", use_container_width=True, type="primary"):
    with st.spinner("正在刷新最新交易日…"):
        refresh_latest(days=1, force=True)
    st.cache_data.clear()
    st.rerun()
if r2.button("全量重建（最近 5 日）", use_container_width=True):
    with st.spinner("正在全量重建最近 5 个交易日…"):
        initialize(force=True)
    st.cache_data.clear()
    st.rerun()
st.caption("云端首次刷新可能需要 1~3 分钟；完成后会自动重建涨停池、题材与连板梯队。")

st.markdown("### 全部页面")
pages = [
    ("/", "🏠", "总览", "涨停家数、连板高度与市场温度"),
    ("/消息面", "📰", "消息面", "多源快讯榜单与利好个股"),
    ("/题材轮动", "🔄", "题材轮动", "跨日题材强度矩阵与板块联动"),
    ("/大数据", "📊", "大数据", "封单额、成交额与板块资金榜"),
    ("/连板梯队", "🪜", "连板梯队", "跨日连板推进、晋级率与断板反包"),
    ("/涨停池", "📋", "涨停池", "涨停明细、封单结构与涨停类型"),
    ("/历史回测", "🕰️", "历史回测", "回看任意历史交易日的复盘结论"),
    ("/分析框架", "🧭", "分析框架", "复盘清单与信号说明"),
]
cards = "".join(
    f'<a class="entry-card" href="{href}"><span class="ico">{icon}</span>'
    f'<span class="entry-body"><b>{label}</b><i>{desc}</i></span></a>'
    for href, icon, label, desc in pages
)
st.markdown(f'<div class="entry-grid">{cards}</div>', unsafe_allow_html=True)

st.markdown("### 关于")
st.caption(
    "复盘盒子 MVP · 数据来源 AkShare 公开接口与腾讯行情，仅用于盘后复盘研究，不构成投资建议。"
)
st.caption(f"数据库位置：{db.DB_PATH}")
