"""策略回测页面：信号 → T+1 成交 → 收益曲线与风险指标；另附历史快照还原。"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

st.set_page_config(page_title="策略回测 · fupan_mvp", page_icon="🧪", layout="wide",
                   initial_sidebar_state="auto")

from data_pipeline import db
from data_pipeline.backtest import STRATEGIES, load_cached_backtest, run_backtest
from data_pipeline.board_tier import load_events, load_promotion
from web.app import apply_theme, color_chip, ensure_metrics, render_sidebar
from web.components.tier_chart import render_tier_chart
from web.components.ui import PLOTLY_CONFIG, download_csv

apply_theme("home")
st.title("策略回测")
global_date = render_sidebar()
if not global_date:
    st.stop()

all_dates = sorted(db.get_available_dates())
c1, c2, c3 = st.columns([2, 1, 1])
strategy = c1.selectbox("选择策略", list(STRATEGIES), index=0)
start_opt = c2.selectbox("起始交易日", ["全部"] + all_dates, index=0)
end_opt = c3.selectbox("结束交易日", ["全部"] + all_dates, index=0)
max_stocks = st.slider("每日最多选取信号数", 5, 30, 10, step=5)
st.caption(STRATEGIES[strategy]["description"])
st.caption("信号只使用 T 日收盘后的数据；按 T 日涨停收盘价买入、T+1 开盘价卖出，已扣除约 0.1% 双边成本。")

start = None if start_opt == "全部" else start_opt
end = None if end_opt == "全部" else end_opt
run = st.button("运行回测", type="primary")
result = {}
if run:
    with st.spinner("正在准备日线数据并撮合交易…"):
        result = run_backtest(strategy, start, end, max_stocks)
else:
    result = load_cached_backtest(strategy, start, end, max_stocks)

if result.get("error"):
    st.warning(result["error"])
elif result:
    m = result["metrics"]
    if result.get("cached"):
        st.caption("显示的是该参数下的缓存结果，点「运行回测」可重新计算。")
    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("累计收益", f"{float(m['total_return']) * 100:+.2f}%")
    k2.metric("胜率", f"{float(m['win_rate']) * 100:.1f}%")
    pf = m["profit_factor"]
    k3.metric("盈亏比", "∞" if pf == float("inf") else f"{float(pf):.2f}")
    k4.metric("最大回撤", f"{float(m['max_drawdown']) * 100:.2f}%")
    k5.metric("交易次数", int(m["trade_count"]))
    st.markdown(
        "".join(
            [
                color_chip(f"策略 {strategy}", "#2f6fed"),
                color_chip(f"平均单笔 {float(m['avg_return']) * 100:+.2f}%", "#ffb020"),
                color_chip("假设涨停价可成交 · 未计滑点", "#a855f7"),
            ]
        ),
        unsafe_allow_html=True,
    )

    curve = result["equity"].copy()
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(x=curve["trade_date"], y=(curve["equity"] - 1) * 100,
                   mode="lines+markers", name=strategy,
                   line=dict(color="#b18cff", width=3), marker=dict(size=7))
    )
    bench = (1 + curve["bench_return"].fillna(0)).cumprod()
    fig.add_trace(
        go.Scatter(x=curve["trade_date"], y=(bench - 1) * 100, name="上证指数",
                   mode="lines", line=dict(color="#4aa3df", width=2, dash="dash"))
    )
    fig.add_hline(y=0, line_color="#4b5565", line_width=1)
    fig.update_layout(
        template="plotly_dark", height=360, paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="#0e1117", margin=dict(l=40, r=20, t=30, b=40),
        legend=dict(orientation="h", y=1.08, x=0),
        yaxis=dict(title="累计收益(%)", gridcolor="#232a35"),
        xaxis=dict(tickformat="%m-%d", gridcolor="#1b2230"),
    )
    st.plotly_chart(fig, use_container_width=True, config=PLOTLY_CONFIG)

    st.markdown("### 交易明细")
    trades = result["trades"].rename(columns={
        "signal_date": "信号日", "sell_date": "卖出日", "code": "代码", "name": "名称",
        "lianban": "连板", "buy_price": "买入价", "sell_price": "卖出价",
        "return": "收益率",
    })
    trades["收益率"] = (trades["收益率"] * 100).round(2).astype(str) + "%"
    download_csv(trades, f"回测明细_{strategy}.csv", "导出交易明细 CSV")
    st.dataframe(
        trades[["信号日", "卖出日", "代码", "名称", "连板", "买入价", "卖出价", "收益率"]],
        use_container_width=True, hide_index=True, height=380,
    )
    st.caption(
        "提示：当前样本区间较短，且未模拟涨停排队、停牌、新股与流动性冲击；"
        "结果用于比较策略逻辑，不代表实盘收益。"
    )
else:
    st.info("点「运行回测」生成结果；首次运行需要按信号补齐个股日线，可能需要 1~2 分钟。")

with st.expander("历史快照还原"):
    picked = st.date_input(
        "选择历史交易日",
        value=date.fromisoformat(global_date),
        min_value=date.fromisoformat(all_dates[0]),
        max_value=date.fromisoformat(all_dates[-1]),
    )
    trade_date = picked.isoformat()
    if trade_date not in all_dates:
        st.caption("该日期不在已初始化范围内。")
    else:
        ensure_metrics(trade_date)
        limit_up = db.read_table("limit_up", trade_date)
        tier = db.read_table("board_tier", trade_date)
        heat = db.read_table("sector_heat", trade_date)
        events = load_events(trade_date)
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("涨停家数", len(limit_up))
        c2.metric("最高连板", int(tier["lianban"].max()) if not tier.empty else 0)
        c3.metric("涨停板块数", int((heat["zt_count"] > 0).sum()) if not heat.empty else 0)
        c4.metric("断板家数", int((events["event"] == "断板").sum()) if not events.empty else 0)
        if not tier.empty:
            st.plotly_chart(render_tier_chart(tier, load_promotion(trade_date)),
                            use_container_width=True, config=PLOTLY_CONFIG)
        top_heat = heat.head(10).rename(columns={
            "board_name": "板块", "zt_count": "涨停家数",
            "median_pct": "涨幅(%)", "heat_score": "热度分", "leader_name": "龙头",
        }) if not heat.empty else pd.DataFrame()
        if not top_heat.empty:
            st.dataframe(
                top_heat[["板块", "热度分", "涨停家数", "涨幅(%)", "龙头"]],
                use_container_width=True, hide_index=True,
            )
        if not events.empty:
            st.dataframe(
                events.rename(columns={"code": "代码", "name": "名称",
                                       "event": "事件", "detail": "说明"})[
                    ["代码", "名称", "事件", "说明"]],
                use_container_width=True, hide_index=True,
            )
