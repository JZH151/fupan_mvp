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
from data_pipeline.fetch_daily import initialize
from web.app import apply_theme, color_chip, render_sidebar, sync_latest_data
from web.components.ui import site_path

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

st.caption("页面顶部的日期条可直接切换最近交易日；侧边栏「更多交易日」可选择任意历史日期。")

st.markdown("### 数据刷新")
r1, r2 = st.columns(2)
if r1.button("刷新最新交易日", use_container_width=True, type="primary"):
    sync_latest_data()
if r2.button("全量重建（最近 5 日）", use_container_width=True):
    with st.spinner("正在全量重建最近 5 个交易日…"):
        initialize(force=True)
    st.cache_data.clear()
    st.query_params["date"] = db.get_available_dates()[0]
    st.rerun()
st.caption("云端首次刷新可能需要 1~3 分钟；完成后会自动重建涨停池、题材与连板梯队。")

st.markdown("### 全部页面")
pages = [
    ("/", "🏠", "总览", "涨停家数、连板高度与市场温度"),
    ("/消息面", "📰", "消息面", "多源快讯榜单与利好个股"),
    ("/消息详情", "📰", "消息详情", "快讯可能影响的概念与五类成份股"),
    ("/题材轮动", "🔄", "题材轮动", "跨日题材强度矩阵与板块联动"),
    ("/大数据", "📊", "大数据", "封单额、成交额与板块资金榜"),
    ("/连板梯队", "🪜", "连板梯队", "跨日连板推进、晋级率与断板反包"),
    ("/昨涨停表现", "📈", "昨涨停表现", "真实溢价、晋级/断板与高开盈亏效应"),
    ("/情绪周期", "🌡️", "情绪周期", "市场温度、周期阶段与成因拆解"),
    ("/涨停池", "📋", "涨停池", "涨停明细、封单结构与涨停类型"),
    ("/历史回测", "🕰️", "历史回测", "策略信号、收益曲线与风险控制"),
    ("/分析框架", "🧭", "分析框架", "复盘清单与信号说明"),
    ("/个股详情", "🔍", "个股详情", "东方财富行情入口与近期涨停记录"),
    ("/自动选股", "🎯", "自动选股", "多因子候选池与选股理由"),
    ("/盘中选股", "⚡", "盘中选股", "交易时段实时快照、六维评分与盘中候选"),
    ("/涨停回调", "📉", "涨停回调", "近期涨停后缩量回踩支撑的二次启动候选"),
    ("/自选股", "⭐", "自选股", "自选池行情、分组与加入以来表现"),
    ("/复盘笔记", "📝", "复盘笔记", "按交易日记录总结、计划与交易反思"),
    ("/多股对比", "⚖️", "多股对比", "日线归一化走势、相关性与分时对比"),
    ("/自定义看板", "🧩", "自定义看板", "自选模块组合，配置持久化"),
]
cards = "".join(
    f'<a class="entry-card" href="{site_path(href)}"><span class="ico">{icon}</span>'
    f'<span class="entry-body"><b>{label}</b><i>{desc}</i></span></a>'
    for href, icon, label, desc in pages
)
st.markdown(f'<div class="entry-grid">{cards}</div>', unsafe_allow_html=True)

st.markdown("### 数据质量")
from data_pipeline.market_data import validate_data

quality, issues = validate_data()
st.dataframe(quality, use_container_width=True, hide_index=True)
if issues:
    for issue in issues:
        st.caption(f"⚠ {issue}")
else:
    st.caption("核心数据表均有数据，未发现明显异常。")

st.markdown("### 关于")
st.caption(
    "复盘盒子 MVP · 数据来源 AkShare 公开接口与腾讯行情，仅用于盘后复盘研究，不构成投资建议。"
)
st.caption(f"数据库位置：{db.DB_PATH}")
