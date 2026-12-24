"""涨停回调选股页面：近期涨停后缩量回踩支撑的二次启动候选。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

st.set_page_config(page_title="涨停回调 · fupan_mvp", page_icon="📉", layout="wide",
                   initial_sidebar_state="auto")

from data_pipeline.pullback import WEIGHTS, screen_pullback
from data_pipeline.selector import sentiment_gate
from web.app import apply_theme, color_chip, progress_column, render_sidebar
from web.components.kline_chart import render_kline
from web.components.ui import (
    download_csv, eastmoney_batch_watchlist, stock_app_links, stock_link_column,
    stock_name_links, stock_pick_hint,
)

apply_theme("picker")
st.title("涨停回调选股")
st.markdown('<a class="stock-link" href="/自动选股">← 自动选股（打板视角）</a>',
            unsafe_allow_html=True)
trade_date = render_sidebar()
if not trade_date:
    st.stop()


@st.cache_data(ttl=900, show_spinner=False)
def _screen(trade_date: str, window: int, min_gap: int, dd_lo: int, dd_hi: int,
            max_picks: int, exclude_yizi: bool, only_first: bool) -> dict:
    return screen_pullback(
        trade_date, window=window, min_gap=min_gap, drawdown_range=(dd_lo, dd_hi),
        max_picks=max_picks, exclude_yizi=exclude_yizi, only_first=only_first,
    )


# ---- 筛选控件 ----
c1, c2, c3, c4, c5 = st.columns([1.2, 1.1, 1.5, 1.1, 1.1])
window = c1.slider("回调天数上限", 4, 15, 10, step=1,
                   help="最近一次涨停距复盘日的交易日数不超过该值（窗口越大，回调更久也更可能走弱）")
min_gap = c2.slider("最少回调天数", 1, 5, 2, step=1,
                    help="涨停后至少经过多少个交易日，避免把次日刚断板的票当成回调")
dd_lo, dd_hi = c3.slider("回撤幅度区间（%）", 3, 40, (4, 25), step=1,
                         help="自涨停后最高价到复盘日收盘价的回撤幅度范围；5%~12% 为模型最偏好区间")
max_picks = c4.slider("最多展示", 5, 30, 15, step=5)
exclude_yizi = c5.checkbox("排除一字板", value=True,
                           help="一字板无换手，回调后的支撑参考性弱")
only_first = st.checkbox("仅首板（排除连板股回调）", value=False,
                         help="只保留最近一次涨停为首板的个股，规避高位连板分歧")
st.caption(
    "口径：以本地涨停记录识别近 N 个交易日内曾涨停（取最近一次涨停日为参照 T0，已排除当日涨停、"
    "ST/退市与北交所）、复盘日未涨停的个股，用腾讯前复权日线计算 T0 后的回调形态并评分；"
    "信号只使用复盘日收盘及之前的数据。"
)

with st.spinner("正在拉取近 130 日 K 线并计算涨停回调形态（首次约 10 秒，同交易日会缓存）…"):
    result = _screen(trade_date, window, min_gap, dd_lo, dd_hi, max_picks,
                     exclude_yizi, only_first)

env = result.get("env") or {}
picks = result["picks"]
universe = int(result.get("universe") or 0)
fetched = int(result.get("fetched") or 0)
matched = int(result.get("matched") or 0)

# ---- 市场环境 ----
score = env.get("score")
phase = env.get("phase") or "—"
e1, e2, e3, e4 = st.columns(4)
e1.metric("市场温度", "—" if score is None else f"{float(score):.0f} / 100")
e2.metric("周期阶段", phase)
e3.metric("涨停家数", int(env.get("zt_count") or 0))
e4.metric("最高连板", int(env.get("max_lianban") or 0))
chips = [color_chip(f"复盘日 {trade_date}", "#2f6fed")]
if score is not None:
    chips.append(color_chip(f"阶段 {phase}", "#16b979" if float(score) >= 60 else "#ffb020"))
promotion = env.get("promotion_rate")
if promotion is not None:
    chips.append(color_chip(f"首板晋级率 {float(promotion) * 100:.1f}%", "#a855f7"))
chips.append(color_chip(f"回调候选池 {universe} 只", "#a855f7"))
chips.append(color_chip(f"形态符合 {matched} 只", "#36d1dc"))
if not picks.empty:
    chips.append(color_chip(f"入选均回撤 {picks['最高回撤(%)'].mean():.1f}%", "#ff7a45"))
    chips.append(color_chip(f"入选均缩量比 {picks['回调缩量比'].mean():.2f}x", "#16b979"))
st.markdown("".join(chips), unsafe_allow_html=True)
if score is not None and float(score) < 30:
    st.warning("市场处于冰点区域，涨停回调后的二次启动成功率下降，选股结果仅作观察，建议轻仓。")
elif score is not None and float(score) >= 75:
    st.info("市场情绪高涨，注意高位分歧风险；回调标的优先选低位首板/二板。")
gate = sentiment_gate(score)
if gate.get("level") == "空仓观察":
    st.error(f"情绪门控：{gate['level']}（仓位系数 {float(gate['factor']):.1f}）— {gate.get('note') or ''}")
for warning in result.get("errors") or []:
    st.caption(f"数据告警：{warning}")

# ---- 候选池 ----
st.markdown(
    f"### 入选候选（{len(picks)} / 形态符合 {matched} 只 · 候选池 {universe} 只 · K线成功 {fetched} 只）"
)
if picks.empty:
    st.info("当前筛选条件下没有符合涨停回调形态的股票。可放宽回调天数上限、回撤区间或最少回调天数。")
    st.stop()

table = picks.rename(columns={"code": "代码", "name": "名称"}).copy()
for col in ("标签", "主线题材", "涨停日", "涨停类型", "选股理由", "风险提示"):
    if col in table.columns:
        table[col] = table[col].fillna("—").astype(str).replace("", "—")
cols = ["代码", "名称", "评分", "标签", "主线题材", "涨停日", "板数", "涨停类型",
        "回调天数", "最高回撤(%)", "回调缩量比", "今日涨跌(%)", "距MA10(%)", "距MA20(%)",
        "涨停日收盘", "现价", "选股理由", "风险提示"]
table = table[cols]

download_csv(table, f"涨停回调_{trade_date}.csv", "导出候选池 CSV")
eastmoney_batch_watchlist(table, filename=f"涨停回调_{trade_date}.txt")
st.caption(stock_pick_hint())
stock_app_links(table)
selected = st.dataframe(
    stock_name_links(table),
    use_container_width=True,
    hide_index=True,
    height=520,
    on_select="rerun",
    selection_mode="single-row",
    column_config={
        "代码": st.column_config.TextColumn(width="small"),
        "名称": stock_link_column("名称"),
        "评分": progress_column("评分", "#ff7a45", max_value=100),
        "最高回撤(%)": st.column_config.NumberColumn(format="%.1f%%"),
        "回调缩量比": st.column_config.NumberColumn(format="%.2fx"),
        "今日涨跌(%)": st.column_config.NumberColumn(format="%+.2f%%"),
        "距MA10(%)": st.column_config.NumberColumn(format="%+.1f%%"),
        "距MA20(%)": st.column_config.NumberColumn(format="%+.1f%%"),
        "涨停日收盘": st.column_config.NumberColumn(format="%.2f"),
        "现价": st.column_config.NumberColumn(format="%.2f"),
        "选股理由": st.column_config.TextColumn(width="large"),
        "风险提示": st.column_config.TextColumn(width="medium"),
    },
)
if selected.selection.rows:
    row_idx = int(selected.selection.rows[0])
    stock = picks.iloc[row_idx]
    st.markdown(f"### {stock['name']} · {stock['code']} K线")
    st.markdown(
        "".join(
            [
                color_chip(f"涨停日 {stock['涨停日']}", "#a855f7"),
                color_chip(f"{int(stock['板数'])}板 · {stock['涨停类型']}", "#ff7a45"),
                color_chip(f"回调 {int(stock['回调天数'])} 日 · 回撤 {float(stock['最高回撤(%)']):.1f}%", "#36d1dc"),
                color_chip(f"缩量比 {float(stock['回调缩量比']):.2f}x", "#16b979"),
            ]
        ),
        unsafe_allow_html=True,
    )
    render_kline(str(stock["code"]), str(stock["name"]), height=420)
    with st.expander(f"{stock['name']} 评分明细与提示", expanded=True):
        st.caption(
            f"评分 {float(stock['评分']):.1f} / 100 ＝ "
            f"涨停质量 {float(stock['涨停质量分']):.1f}/{WEIGHTS['涨停质量']} · "
            f"回调形态 {float(stock['回调形态分']):.1f}/{WEIGHTS['回调形态']} · "
            f"量能 {float(stock['量能分']):.1f}/{WEIGHTS['量能']} · "
            f"支撑均线 {float(stock['支撑均线分']):.1f}/{WEIGHTS['支撑均线']} · "
            f"止跌信号 {float(stock['止跌分']):.1f}/{WEIGHTS['止跌信号']}"
        )
        st.markdown(f"**选股理由**：{stock['选股理由']}")
        st.markdown(f"**风险提示**：{stock['风险提示']}")
        st.markdown(
            f"**关键价位**：涨停日收盘 {float(stock['涨停日收盘']):.2f} 元 · "
            f"涨停后高点 {float(stock['涨停后高点']):.2f} 元 · "
            f"MA5 {float(stock['MA5']):.2f} · MA10 {float(stock['MA10']):.2f} · "
            f"MA20 {float(stock['MA20']):.2f} 元"
        )

with st.expander("打分模型说明"):
    st.caption(
        "评分满分 100 ＝ 涨停质量(25) ＋ 回调形态(25) ＋ 量能(20) ＋ 支撑均线(20) ＋ 止跌信号(10)。\n"
        "· 涨停质量：连板地位(10，2 板最高、首板次之、高位衰减) ＋ 涨停日封单占成交比(10) ＋ "
        "首次封板时间与炸板次数(5)。\n"
        "· 回调形态：回撤幅度(15，5%~12% 最佳，过浅/过深衰减) ＋ 回调交易日数(10，3~6 日最佳)。\n"
        "· 量能：回调期均量 / 涨停日量(12，越缩量越好) ＋ 今日量能 / 前 5 日均量(8，缩量企稳最佳)。\n"
        "· 支撑均线：现价相对涨停日收盘价(8，回踩不破最佳) ＋ 相对 MA10 位置(7，回踩 MA10 附近最佳) ＋ "
        "均线排列(5)。\n"
        "· 止跌信号：今日涨跌幅与阳线(4+2) ＋ 下影线(2) ＋ 站回 MA5(1.5) ＋ 温和放量上涨(0.5)。\n"
        "口径：涨停基因来自本地涨停池近 N 个交易日内的最近一次涨停；K 线为腾讯前复权日线，"
        "只使用复盘日及之前的数据；同一交易日首次计算约 10 秒（逐只并发拉取近 130 日 K 线），"
        "之后缓存 15 分钟。以上仅作盘后复盘研究，不构成投资建议。"
    )
