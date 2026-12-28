"""个股详情页：东方财富行情入口、近 20 日成交明细与近期涨停记录。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st
from urllib.parse import quote

st.set_page_config(page_title="个股详情 · fupan_mvp", page_icon="📈", layout="wide",
                   initial_sidebar_state="auto")

from data_pipeline import db
from data_pipeline.stock_kline import load_kline, resolve_name, search_stocks
from data_pipeline.watchlist import (
    add as add_watchlist,
    in_watchlist,
    remove as remove_watchlist,
)
from web.app import apply_theme, color_chip
from web.components.ui import eastmoney_link_html, site_path, stock_link

apply_theme("home")
st.title("个股详情")
st.markdown(f'<a class="stock-link" href="{site_path("涨停池")}">← 返回涨停池</a>', unsafe_allow_html=True)

raw_code = str(st.query_params.get("code", "") or "").strip()
if not raw_code or not raw_code.isdigit():
    keyword = st.text_input("输入股票代码或名称检索", "")
    hits = search_stocks(keyword)
    if keyword and hits.empty:
        st.caption("未找到匹配的股票，试试代码或简称的关键字。")
    elif not hits.empty:
        st.markdown(
            "".join(
                f'<div style="padding:4px 0">{stock_link(row.code, f"{row.name} {row.code}")}</div>'
                for row in hits.itertuples(index=False)
            ),
            unsafe_allow_html=True,
        )
    else:
        st.caption("从涨停池、连板梯队、大数据榜单点击股票，即可打开这里查看东方财富行情入口。")
    st.stop()

code = raw_code.zfill(6)
name = resolve_name(code)
with st.spinner("正在加载个股行情数据…"):
    kline = load_kline(code)

if kline.empty:
    st.error("未获取到该股票的行情数据，可能是代码不存在或行情接口暂时不可用。")
    st.stop()

last = kline.iloc[-1]
st.markdown(
    "".join(
        [
            color_chip(f"{name} {code}", "#2f6fed"),
            color_chip(f"数据区间 {kline['date'].iloc[0]:%Y-%m-%d} ~ {kline['date'].iloc[-1]:%Y-%m-%d}", "#a855f7"),
            color_chip(f"近20日成交额 {float(kline['amount'].tail(20).mean()) / 1e8:.2f} 亿", "#ffb020"),
        ]
    ),
    unsafe_allow_html=True,
)

w1, w2 = st.columns([1, 1.6])
if in_watchlist(code):
    if w1.button("⭐ 已自选 · 点击移除", use_container_width=True):
        remove_watchlist(code)
        st.rerun()
else:
    if w1.button("☆ 加入自选", use_container_width=True):
        add_watchlist(code, name)
        st.rerun()
compare_codes = st.session_state.setdefault("compare_codes", [])
if w2.button("加入多股对比", use_container_width=True, key="add_compare_btn"):
    if code not in compare_codes:
        compare_codes.append(code)
    st.rerun()
if compare_codes:
    shown = compare_codes[:5]
    q_codes = ",".join(shown)
    compare_href = site_path(f"{quote('多股对比')}?codes={q_codes}")
    st.markdown(
        f'<a class="stock-link" href="{compare_href}">'
        f'对比已选 {len(shown)} 只（{q_codes}）→</a>',
        unsafe_allow_html=True,
    )
st.markdown(f'<a class="stock-link" href="{site_path("自选股")}">查看自选股 →</a>',
            unsafe_allow_html=True)

st.markdown(f"### {name} · {code} · 东方财富行情")
st.markdown(eastmoney_link_html(code), unsafe_allow_html=True)
st.caption("K 线统一在东方财富查看（手机端唤起东方财富 App，电脑端打开东财网页行情）；下方保留近 20 日成交明细与近期涨停记录。")

with st.expander("最近 20 个交易日明细"):
    detail = kline.copy()
    detail["涨跌幅(%)"] = (detail["close"].pct_change() * 100).round(2)
    detail["成交额(亿)"] = (detail["amount"] / 1e8).round(2)
    detail["日期"] = detail["date"].dt.strftime("%Y-%m-%d")
    detail = detail.rename(columns={
        "open": "开盘", "high": "最高", "low": "最低", "close": "收盘",
        "volume": "成交量", "turnover": "换手率",
    })
    st.dataframe(
        detail.tail(20)[["日期", "开盘", "最高", "最低", "收盘", "涨跌幅(%)",
                         "成交量", "成交额(亿)", "换手率"]],
        use_container_width=True, hide_index=True,
    )

st.markdown("### 近期涨停记录")
zt = db.query(
    "SELECT trade_date, pct, seal_amount, limit_type FROM limit_up "
    "WHERE code = ? ORDER BY trade_date DESC LIMIT 20",
    (code,),
)
if zt.empty:
    st.caption("本地复盘中暂无该股涨停记录。")
else:
    zt = zt.rename(columns={
        "trade_date": "交易日", "pct": "涨跌幅(%)",
        "seal_amount": "封单(亿)", "limit_type": "涨停类型",
    })
    zt["封单(亿)"] = (pd.to_numeric(zt["封单(亿)"], errors="coerce").fillna(0) / 1e8).round(2)
    zt["涨跌幅(%)"] = pd.to_numeric(zt["涨跌幅(%)"], errors="coerce").round(2)
    st.dataframe(zt, use_container_width=True, hide_index=True, height=300)
