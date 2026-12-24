"""大数据页面：涨停资金强度（封单额 / 成交额 / 板块资金）数字榜。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd
import streamlit as st

st.set_page_config(page_title="大数据 · fupan_mvp", page_icon="📊", layout="wide", initial_sidebar_state="auto")

from data_pipeline import db
from data_pipeline.board_tier import load_board_tier
from data_pipeline.fund_flow import load_fund_flow
from data_pipeline.lhb import load_lhb
from data_pipeline.limit_up import load_limit_up
from web.app import apply_theme, color_chip, render_sidebar
from web.components.kline_chart import render_kline
from web.components.ui import (
    download_csv, num_list, stock_app_links, stock_link_column, stock_name_links,
    stock_pick_hint,
)


def _clean(name: object) -> str:
    text = str(name or "")
    for prefix in ("行业·", "概念·"):
        if text.startswith(prefix):
            return text[len(prefix):]
    return text


def _yi(value: object) -> float:
    try:
        num = float(value) / 1e8
        return num if np.isfinite(num) else np.nan
    except (TypeError, ValueError):
        return np.nan


def _fmt_yi(value: object, digits: int = 2) -> str:
    num = _yi(value)
    return "—" if np.isnan(num) else f"{num:+.{digits}f} 亿"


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

try:
    lhb = load_lhb(trade_date, ensure=True)
except Exception:  # noqa: BLE001 - 龙虎榜接口失败时仍展示封单数据
    lhb = pd.DataFrame()
try:
    stock_flow, concept_flow = load_fund_flow(trade_date, ensure=True)
except Exception:  # noqa: BLE001
    stock_flow, concept_flow = pd.DataFrame(), pd.DataFrame()

limit_up = limit_up.copy()
limit_up["code"] = limit_up["code"].astype(str).str.zfill(6)
limit_up["封单(亿)"] = pd.to_numeric(limit_up["seal_amount"], errors="coerce").fillna(0) / 1e8
limit_up["成交额(亿)"] = pd.to_numeric(limit_up["amount"], errors="coerce").fillna(0) / 1e8
limit_up["连板"] = limit_up["code"].astype(str).map(lambda c: lianban_map.get(c, 1))

if not stock_flow.empty:
    flow_map = dict(zip(stock_flow["code"].astype(str).str.zfill(6),
                        pd.to_numeric(stock_flow["net_amount"], errors="coerce") / 1e8))
    limit_up["主力净额(亿)"] = limit_up["code"].map(flow_map).round(2)
else:
    limit_up["主力净额(亿)"] = np.nan
if not lhb.empty:
    lhb_map = dict(zip(lhb["code"].astype(str).str.zfill(6),
                       pd.to_numeric(lhb["net_buy"], errors="coerce") / 1e8))
    inst_map = dict(zip(lhb["code"].astype(str).str.zfill(6),
                        pd.to_numeric(lhb["inst_net_buy"], errors="coerce") / 1e8))
    limit_up["龙虎榜净买(亿)"] = limit_up["code"].map(lhb_map).round(2)
    limit_up["机构净买(亿)"] = limit_up["code"].map(inst_map).round(2)
else:
    limit_up["龙虎榜净买(亿)"] = np.nan
    limit_up["机构净买(亿)"] = np.nan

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
st.caption("资金强度 = 涨停封单额 + 同花顺主力净额 + 龙虎榜/机构净买额（单位：亿元；资金流为即时口径，仅最新交易日有数据）")

if not lhb.empty or not stock_flow.empty:
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("龙虎榜净买", _fmt_yi(lhb["net_buy"].sum()) if not lhb.empty else "—")
    m2.metric("机构净买", _fmt_yi(lhb["inst_net_buy"].sum(skipna=True)) if not lhb.empty else "—")
    m3.metric("涨停股主力净额", _fmt_yi(limit_up["主力净额(亿)"].sum(skipna=True) * 1e8)
              if not stock_flow.empty else "—")
    m4.metric("概念净流入榜首",
              f"{str(concept_flow.iloc[0]['board_name'])} {_fmt_yi(concept_flow.iloc[0]['net_amount'], 1)}"
              if not concept_flow.empty else "—")

st.markdown("### 个股封单额 TOP 10")
top_seal = limit_up.sort_values("封单(亿)", ascending=False).head(10)
st.markdown(
    num_list(
        [
            {
                "label": str(row["name"]),
                "code": str(row["code"]),
                "sub": str(row["code"]),
                "value": f"{row['封单(亿)']:.2f} 亿",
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
    num_list(
        [
            {
                "label": str(row["name"]),
                "code": str(row["code"]),
                "sub": str(row["code"]),
                "value": f"{row['成交额(亿)']:.2f} 亿",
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
        num_list(
            [
                {
                    "label": str(row["主线"]),
                    "sub": f"{int(row['家数'])} 只",
                    "value": f"{row['封单']:.2f} 亿",
                }
                for _, row in grouped.iterrows()
            ]
        ),
        unsafe_allow_html=True,
    )
    st.caption("板块封单额 = 该主线题材下涨停个股封单额合计")

if not lhb.empty:
    st.markdown("### 龙虎榜净买 TOP 10")
    top_lhb = lhb.sort_values("net_buy", ascending=False).head(10)
    st.markdown(
        num_list(
            [
                {
                    "label": str(row["name"]),
                    "code": str(row["code"]),
                    "sub": str(row["code"]),
                    "value": _fmt_yi(row["net_buy"]),
                    "badge": f"机构 {_fmt_yi(row['inst_net_buy'], 2)}"
                    if pd.notna(row.get("inst_net_buy")) else "",
                    "badge_color": "#ffb020",
                }
                for _, row in top_lhb.iterrows()
            ]
        ),
        unsafe_allow_html=True,
    )
    lhb_table = top_lhb[["code", "name", "pct", "net_buy", "inst_net_buy", "reason"]].copy()
    lhb_table["net_buy"] = (pd.to_numeric(lhb_table["net_buy"], errors="coerce") / 1e8).round(2)
    lhb_table["inst_net_buy"] = (pd.to_numeric(lhb_table["inst_net_buy"], errors="coerce") / 1e8).round(2)
    lhb_table = lhb_table.rename(columns={
        "code": "代码", "name": "名称", "pct": "涨跌幅(%)",
        "net_buy": "龙虎榜净买(亿)", "inst_net_buy": "机构净买(亿)", "reason": "上榜原因",
    })
    download_csv(lhb_table, f"龙虎榜_{trade_date}.csv", "导出龙虎榜 CSV")

if not stock_flow.empty:
    st.markdown("### 主力资金净流入 TOP 10")
    top_flow = stock_flow.sort_values("net_amount", ascending=False).head(10)
    st.markdown(
        num_list(
            [
                {
                    "label": str(row["name"]),
                    "code": str(row["code"]),
                    "sub": str(row["code"]),
                    "value": _fmt_yi(row["net_amount"]),
                    "badge": f"{float(row['pct']):+.2f}%"
                    if pd.notna(row.get("pct")) else "",
                    "badge_color": "#ff5b5b" if pd.notna(row.get("pct")) and float(row["pct"]) >= 0 else "#16b979",
                }
                for _, row in top_flow.iterrows()
            ]
        ),
        unsafe_allow_html=True,
    )

if not concept_flow.empty:
    st.markdown("### 概念板块资金净流入 TOP 10")
    top_cf = concept_flow.sort_values("net_amount", ascending=False).head(10)
    st.markdown(
        num_list(
            [
                {
                    "label": str(row["board_name"]),
                    "sub": f"领涨 {row['leader']}" if pd.notna(row.get("leader")) else "",
                    "value": _fmt_yi(row["net_amount"]),
                    "badge": f"{float(row['pct']):+.2f}%" if pd.notna(row.get("pct")) else "",
                    "badge_color": "#ff5b5b" if pd.notna(row.get("pct")) and float(row["pct"]) >= 0 else "#16b979",
                }
                for _, row in top_cf.iterrows()
            ]
        ),
        unsafe_allow_html=True,
    )
    st.caption("概念资金流为同花顺即时口径，仅最新交易日可用")

st.markdown("### 明细")
detail_cols = ["code", "name", "连板", "封单(亿)", "成交额(亿)", "主力净额(亿)",
               "龙虎榜净买(亿)", "机构净买(亿)", "pct", "limit_type"]
detail = limit_up.sort_values("封单(亿)", ascending=False)[
    [c for c in detail_cols if c in limit_up.columns]
].rename(columns={"code": "代码", "name": "名称", "pct": "涨跌幅(%)", "limit_type": "涨停类型"})
st.caption(stock_pick_hint())
download_csv(detail, f"涨停资金明细_{trade_date}.csv", "导出资金明细 CSV")
stock_app_links(detail)
picked = st.dataframe(
    stock_name_links(detail), use_container_width=True, hide_index=False, height=380,
    on_select="rerun", selection_mode="single-row",
    column_config={
        "名称": stock_link_column("名称"),
        "封单(亿)": st.column_config.NumberColumn(format="%.2f"),
        "成交额(亿)": st.column_config.NumberColumn(format="%.2f"),
        "主力净额(亿)": st.column_config.NumberColumn(format="%.2f"),
        "龙虎榜净买(亿)": st.column_config.NumberColumn(format="%.2f"),
        "机构净买(亿)": st.column_config.NumberColumn(format="%.2f"),
    },
)
if picked.selection.rows:
    stock = detail.iloc[picked.selection.rows[0]]
    st.markdown(f"### {stock['名称']} · {stock['代码']} K线")
    render_kline(str(stock["代码"]), str(stock["名称"]), height=420)
