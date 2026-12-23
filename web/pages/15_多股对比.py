"""多股对比页：日线归一化走势、区间统计、日收益相关性与当日分时对比。"""
from __future__ import annotations

import sys
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

st.set_page_config(page_title="多股对比 · fupan_mvp", page_icon="⚖️", layout="wide",
                   initial_sidebar_state="auto")

from data_pipeline.intraday import (
    PALETTE,
    compare_daily,
    load_intraday_compare,
    normalize_code,
)
from data_pipeline.stock_kline import search_stocks
from web.app import apply_theme, color_chip, render_sidebar
from web.components.ui import PLOTLY_CONFIG, download_csv, stock_link

apply_theme("compare")
st.title("多股对比")
trade_date = render_sidebar()
if not trade_date:
    st.stop()


def _resolve_tokens(text: str) -> list[str]:
    tokens = [t for t in str(text or "").replace("，", ",").replace(" ", ",").split(",") if t.strip()]
    codes: list[str] = []
    for token in tokens:
        token = token.strip()
        if token.isdigit() and len(token) in (5, 6):
            code = normalize_code(token)
        else:
            hit = search_stocks(token, limit=1)
            if hit.empty:
                continue
            code = normalize_code(hit.iloc[0]["code"])
        if len(code) == 6 and code not in codes:
            codes.append(code)
        if len(codes) >= 5:
            break
    return codes


param_codes = str(st.query_params.get("codes", "") or "").strip()
default_text = param_codes or "600519,000573"
input_col, btn_col = st.columns([3.4, 1], vertical_alignment="bottom")
codes_text = input_col.text_input(
    "对比股票（代码或名称，逗号/空格分隔，最多 5 只）", value=default_text,
    key="compare_codes_input",
)
if btn_col.button("更新对比", use_container_width=True, key="compare_apply_btn"):
    st.query_params["codes"] = str(codes_text or "")
    st.rerun()

codes = _resolve_tokens(str(st.query_params.get("codes", "") or codes_text))
if not codes:
    st.info("请输入 2~5 只股票代码或名称，例如：600519, 000573, 平安银行。")
    st.stop()

st.markdown(
    "".join(
        [
            color_chip(f"对比 {len(codes)} 只", "#2f6fed"),
            color_chip(f"复盘日 {trade_date}", "#a855f7"),
            color_chip("日线：腾讯前复权 · 分时：新浪 1 分钟", "#16b979"),
        ]
    ),
    unsafe_allow_html=True,
)
st.markdown(" ".join(stock_link(code, code) for code in codes), unsafe_allow_html=True)

st.markdown("### 日线归一化走势与区间统计")
d1, d2 = st.columns([1, 3], vertical_alignment="bottom")
window = d1.selectbox("观察区间", [60, 120, 250], index=1,
                      format_func=lambda d: f"近 {d} 天", key="compare_days")
norm_df, stats_df, corr = compare_daily(codes, days=int(window))
if norm_df.empty:
    st.warning("未获取到这些股票的日线行情，请检查代码是否正确。")
else:
    fig = go.Figure()
    for i, col in enumerate(norm_df.columns):
        fig.add_trace(
            go.Scatter(
                x=norm_df.index, y=norm_df[col], mode="lines", name=col,
                line=dict(color=PALETTE[i % len(PALETTE)], width=2),
            )
        )
    fig.add_hline(y=0, line_color="#4b5565", line_width=1)
    fig.update_layout(
        template="plotly_dark", height=380, paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="#0e1117", margin=dict(l=40, r=20, t=30, b=40),
        legend=dict(orientation="h", y=1.08, x=0),
        yaxis=dict(title="相对起始日涨跌(%)", gridcolor="#232a35"),
        xaxis=dict(tickformat="%m-%d", gridcolor="#1b2230"),
    )
    st.plotly_chart(fig, use_container_width=True, config=PLOTLY_CONFIG)
    st.caption(f"统一以 {norm_df.index[0]} 收盘价为基准归一化，便于比较区间相对强弱。")

    c1, c2 = st.columns([1.2, 1])
    with c1:
        st.markdown("#### 区间统计")
        st.dataframe(stats_df, use_container_width=True, hide_index=True)
        download_csv(stats_df, f"多股对比_{trade_date}.csv", "导出对比统计 CSV")
    with c2:
        st.markdown("#### 日收益相关性")
        if not corr.empty:
            heat = go.Figure(
                go.Heatmap(
                    z=corr.values, x=corr.columns, y=corr.index,
                    colorscale=[[0, "#16b979"], [0.5, "#1b2230"], [1, "#ff4d4f"]],
                    zmin=-1, zmax=1, text=corr.values, texttemplate="%{text:.2f}",
                )
            )
            heat.update_layout(
                template="plotly_dark", height=300, paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="#0e1117", margin=dict(l=60, r=10, t=10, b=50),
                xaxis=dict(tickangle=-20), yaxis=dict(autorange="reversed"),
            )
            st.plotly_chart(heat, use_container_width=True, config=PLOTLY_CONFIG)

st.markdown("### 当日分时对比")
intraday_wide, actual_date, missing = load_intraday_compare(codes, trade_date)
if missing:
    st.caption(f"以下代码暂无分时数据：{', '.join(missing)}")
if intraday_wide.empty:
    st.info("分时数据暂不可用（新浪分钟线仅保留近 9 个交易日），可稍后重试或改用日线对比。")
else:
    if actual_date and actual_date != trade_date:
        st.caption(f"新浪分时仅保留近 9 个交易日，复盘日 {trade_date} 不在窗口内，当前展示 {actual_date} 分时。")
    ifig = go.Figure()
    for i, col in enumerate(intraday_wide.columns):
        ifig.add_trace(
            go.Scatter(
                x=intraday_wide.index, y=intraday_wide[col], mode="lines", name=col,
                line=dict(color=PALETTE[i % len(PALETTE)], width=1.8),
            )
        )
    ifig.add_hline(y=0, line_color="#4b5565", line_width=1)
    ifig.update_layout(
        template="plotly_dark", height=340, paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="#0e1117", margin=dict(l=40, r=20, t=30, b=40),
        legend=dict(orientation="h", y=1.1, x=0),
        yaxis=dict(title="相对昨收涨跌(%)", gridcolor="#232a35"),
        xaxis=dict(title="时间", nticks=8, gridcolor="#1b2230"),
    )
    st.plotly_chart(ifig, use_container_width=True, config=PLOTLY_CONFIG)
    download_csv(
        intraday_wide.reset_index(),
        f"分时对比_{actual_date or trade_date}.csv",
        "导出分时对比 CSV",
    )

st.caption(
    "对比结果仅用于盘后复盘研究；分时数据为新浪 1 分钟不复权行情，日线为腾讯前复权行情。"
)
