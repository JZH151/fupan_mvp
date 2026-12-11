"""自动选股页面：市场环境 + 多因子候选池 + 选股理由与风险提示。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

st.set_page_config(page_title="自动选股 · fupan_mvp", page_icon="🎯", layout="wide",
                   initial_sidebar_state="auto")

from data_pipeline import db
from data_pipeline.selector import MODES, select_stocks
from web.app import apply_theme, bar_column, color_chip, progress_column, render_sidebar
from web.components.kline_chart import render_kline

apply_theme("home")
st.title("自动选股")
trade_date = render_sidebar()
if not trade_date:
    st.stop()


@st.cache_data(ttl=600, show_spinner=False)
def _picks(trade_date: str, mode: str, theme: str, exclude_yizi: bool, max_picks: int) -> dict:
    result = select_stocks(trade_date, mode=mode,
                           theme=None if theme == "全部" else theme, max_picks=max_picks)
    if exclude_yizi and not result["picks"].empty:
        result["picks"] = result["picks"].query("limit_type != '一字板'").reset_index(drop=True)
    return result


# ---- 筛选控件 ----
c1, c2, c3, c4 = st.columns([1.4, 1.2, 1.2, 1])
mode = c1.selectbox("选股模式", list(MODES), index=0)
heat = db.read_table("sector_heat", trade_date)
theme_options = ["全部"] + list(heat.head(15)["board_name"].astype(str)) if not heat.empty else ["全部"]
theme = c2.selectbox("主线题材", theme_options)
max_picks = c3.slider("最多展示", 5, 30, 15, step=5)
exclude_yizi = c4.checkbox("排除一字板", value=True, help="一字板次日通常无法买入")
st.caption(MODES[mode]["desc"])

with st.spinner("正在按五因子评分…"):
    result = _picks(trade_date, mode, theme, exclude_yizi, max_picks)

env = result.get("env") or {}
picks = result["picks"]
if not picks.empty:
    picks = picks.copy()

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
if env.get("up_count") is not None:
    chips.append(color_chip(f"涨跌家数 {env.get('up_count')}/{env.get('down_count')}", "#36d1dc"))
st.markdown("".join(chips), unsafe_allow_html=True)
if score is not None and float(score) < 30:
    st.warning("市场处于冰点区域，选股结果仅作观察，建议整体降低仓位。")
elif score is not None and float(score) >= 75:
    st.info("市场情绪高涨，注意高位分歧风险，避免追涨缩量板。")

for warning in result.get("errors") or []:
    st.caption(f"数据告警：{warning}")

# ---- 候选池 ----
st.markdown(f"### 入选候选（{len(picks)} / 池内 {result.get('universe', 0)} 只涨停）")
if picks.empty:
    st.info("当前筛选条件下没有入选股票。可切换模式、放开题材或最高板限制。")
    st.stop()

table = picks.rename(columns={
    "code": "代码", "name": "名称", "lianban": "连板", "main_theme": "主线题材",
    "first_seal_time": "首次封板", "limit_type": "涨停类型",
})
table["首次封板"] = table["首次封板"].astype(str).replace("", "—")
for col in ("选股理由", "风险提示"):
    if col not in table.columns:
        table[col] = "—"
table = table.fillna("—")
cols = ["代码", "名称", "连板", "评分", "标签", "主线题材", "封单额(亿)",
        "首次封板", "涨停类型", "选股理由", "风险提示"]
selected = st.dataframe(
    table[cols],
    use_container_width=True,
    hide_index=True,
    height=520,
    on_select="rerun",
    selection_mode="single-row",
    column_config={
        "代码": st.column_config.TextColumn(width="small"),
        "评分": progress_column("评分", "#a855f7", max_value=100),
        "封单额(亿)": bar_column("封单额(亿)", "#ff4d4f"),
        "选股理由": st.column_config.TextColumn(width="large"),
        "风险提示": st.column_config.TextColumn(width="medium"),
    },
)
if selected.selection.rows:
    stock = table.iloc[selected.selection.rows[0]]
    st.markdown(f"### {stock['名称']} · {stock['代码']} K线")
    render_kline(str(stock["代码"]), str(stock["名称"]), height=420)
    with st.expander(f"{stock['名称']} 评分明细与提示", expanded=True):
        st.markdown(f"**选股理由**：{stock['选股理由']}")
        st.markdown(f"**风险提示**：{stock['风险提示']}")

with st.expander("打分模型说明"):
    st.caption(
        "评分满分 100＝连板地位(25)＋封单强度(25)＋题材热度(20)＋封板质量(20)＋市场情绪(10)。\n"
        "· 连板地位：3~4 板最高，2 板次之，首板再次，5 板以上高位衰减；断板反包小幅加成。\n"
        "· 封单强度：当日封单额排名百分位(20)＋封单/流通市值封成比(5，封成比 10% 满分)。\n"
        "· 题材热度：所属题材当日热度排名(15)＋题材龙头(5)。\n"
        "· 封板质量：首次封板时间早晚(10)＋未炸板(5)＋可参与性(一字板计 0，5)。\n"
        "· 市场情绪：按当日温度分加成，冰点自动提示降低仓位。\n"
        "信号只使用 T 日收盘后数据；当前概念板块接口未落地，题材用行业热度近似，"
        "接入真实概念后会替换「行业·」主题。"
    )