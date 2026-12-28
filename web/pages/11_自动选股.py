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
from data_pipeline.selector import MODES, QUALITY_LIMITS, STRICT_LIMITS, select_stocks
from data_pipeline.signal_eval import evaluate as evaluate_signals
from web.app import apply_theme, color_chip, progress_column, render_sidebar
from web.components.ui import (
    download_csv, eastmoney_batch_watchlist, eastmoney_kline_block, site_path,
    stock_app_links, stock_pick_hint, stock_table,
)

apply_theme("home")
st.title("自动选股")
st.markdown(
    f'<a class="stock-link" href="{site_path("盘中选股")}">盘中视角：盘中选股（实时盘口） →</a>　'
    f'<a class="stock-link" href="{site_path("涨停回调")}">低吸视角：涨停回调选股 →</a>',
    unsafe_allow_html=True,
)
trade_date = render_sidebar()
if not trade_date:
    st.stop()


@st.cache_data(ttl=600, show_spinner=False)
def _picks(trade_date: str, mode: str, theme: str, exclude_yizi: bool, max_picks: int,
           strict: bool, quality: bool, composite: bool) -> dict:
    result = select_stocks(trade_date, mode=mode,
                           theme=None if theme == "全部" else theme, max_picks=max_picks,
                           strict=strict, tradable=False, composite=composite,
                           quality=quality)
    if exclude_yizi and not result["picks"].empty:
        result["picks"] = result["picks"].query("limit_type != '一字板'").reset_index(drop=True)
    return result


# ---- 筛选控件 ----
c1, c2, c3, c4, c5 = st.columns([1.4, 1.2, 1.0, 1.0, 1.2])
mode = c1.selectbox("选股模式", list(MODES), index=0)
heat = db.read_table("sector_heat", trade_date)
theme_options = ["全部"] + list(heat.head(15)["board_name"].astype(str)) if not heat.empty else ["全部"]
theme = c2.selectbox("主线题材", theme_options)
max_picks = c3.slider("最多精选", 3, 20, 8, step=1)
exclude_yizi = c4.checkbox("排除一字板", value=True, help="一字板次日通常无法买入")
quality = c5.checkbox("高质量精选", value=True,
                      help="默认窄口径：封单/成交额≥25%、零炸板、换手≤10%、10:00 前首封"
                           "（断板反包放宽）、非一字；宁缺毋滥，取消可看全池")
strict = st.checkbox("叠加严格过滤（换手≤8%·成交额≤5亿·无炸板）", value=False,
                     help="进一步提纯，代价是信号天数更少；小样本验证，可能随数据调整")
composite = st.checkbox("四维复合排序（资金45×情绪15×题材15×消息25）", value=True,
                        help="资金强度优先、降低题材与情绪权重；情绪冰点档不入选")
st.caption(MODES[mode]["desc"])

with st.spinner("正在按四维复合评分…" if composite else "正在按五因子评分…"):
    result = _picks(trade_date, mode, theme, exclude_yizi, max_picks, strict, quality,
                    composite)

# ---- 历史信号表现（与当前筛选此刻数对齐的回测） ----
@st.cache_data(ttl=1800, show_spinner=False)
def _eval_cached(mode: str, max_picks: int, strict: bool, exclude_yizi: bool,
                 quality: bool, composite: bool) -> dict:
    """历史信号评估约需 12 秒且仅随筛选参数变化；缓存 30 分钟避免每次交互重跑。"""
    return evaluate_signals(mode=mode, max_picks=max_picks, strict=strict,
                            exclude_yizi=exclude_yizi, tradable=False,
                            quality=quality, composite=composite)


with st.spinner("正在评估历史信号表现…"):
    eval_result = _eval_cached(mode, max_picks, strict, exclude_yizi, quality, composite)
metrics = eval_result.get("metrics") or {}
if metrics:
    h1, h2, h3, h4 = st.columns(4)
    label = "高质量精选胜率" if quality else "历史信号胜率"
    h1.metric(label, f"{metrics['win_rate'] * 100:.1f}%")
    h2.metric("平均单笔", f"{metrics['avg_return'] * 100:+.2f}%")
    h3.metric("盈亏比", "∞" if metrics["profit_factor"] == float("inf") else f"{metrics['profit_factor']:.2f}")
    h4.metric("信号天数/成交", f"{metrics['signal_days']} 天 / {metrics['trade_count']} 笔")
    st.caption(
        f"按当前模式/精选口径/数量统计历史信号（T 日涨停收盘价买入、T+1 开盘价卖出、扣 0.1% 成本，"
        f"不含题材筛选）；高质量精选门槛：封单/成交额≥{QUALITY_LIMITS['min_seal_amount_ratio']:.2f}、"
        f"零炸板、换手≤{QUALITY_LIMITS['max_turnover']:.0f}%、10:00 前首封或反包、非一字。"
        "样本仅 18 个交易日，仅作思路参考，不代表未来收益。"
    )
else:
    st.caption("该模式在当前过滤下暂无历史信号样本。")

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

if composite and env.get("gate_level"):
    factor = float(env.get("gate_factor") or 0)
    if factor <= 0:
        st.error(
            f"情绪门控：{env['gate_level']}（仓位系数 {factor:.1f}）— {env.get('gate_note') or ''}"
            "；该档位不入选，仅作观察池，下方候选为空属正常。"
        )
    elif factor < 1:
        st.warning(
            f"情绪门控：{env['gate_level']}（仓位系数 {factor:.1f}）— {env.get('gate_note') or ''}"
        )
    else:
        st.success(
            f"情绪门控：{env['gate_level']}（仓位系数 {factor:.1f}）— {env.get('gate_note') or ''}"
        )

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
if "主线题材" not in table.columns:
    table["主线题材"] = "—"
table["首次封板"] = table["首次封板"].astype(str).replace("", "—")
for col in ("选股理由", "风险提示", "四维综合分", "情绪维度", "题材维度", "资金维度", "消息维度"):
    if col not in table.columns:
        table[col] = "—"
table = table.fillna("—")
cols = ["代码", "名称", "连板", "评分", "标签", "主线题材", "封单额(亿)",
        "首次封板", "涨停类型", "可参与度", "选股理由", "风险提示"]
if composite:
    cols = ["代码", "名称", "连板", "四维综合分", "情绪维度", "题材维度", "资金维度",
            "消息维度", "评分", "标签", "主线题材", "封单额(亿)", "首次封板",
            "涨停类型", "可参与度", "选股理由", "风险提示"]
table = table[cols]
download_csv(table, f"自动选股_{trade_date}.csv", "导出候选池 CSV")
eastmoney_batch_watchlist(table, filename=f"自动选股_{trade_date}.txt")
st.caption(stock_pick_hint(show_full_hint=False))
stock_app_links(table)
selected = stock_table(
    table,
    height=520,
    full_table=False,
    column_config={
        "代码": st.column_config.TextColumn(width="small"),
        "评分": progress_column("评分", "#a855f7", max_value=100),
        "四维综合分": progress_column("四维综合分", "#2f6fed", max_value=100),
        "封单额(亿)": st.column_config.NumberColumn(format="%.2f"),
        "选股理由": st.column_config.TextColumn(width="large"),
        "风险提示": st.column_config.TextColumn(width="medium"),
    },
)
if selected and selected.selection.rows:
    stock = table.iloc[selected.selection.rows[0]]
    st.markdown(eastmoney_kline_block(stock["代码"], stock["名称"]), unsafe_allow_html=True)
    with st.expander(f"{stock['名称']} 评分明细与提示", expanded=True):
        st.markdown(f"**选股理由**：{stock['选股理由']}")
        st.markdown(f"**风险提示**：{stock['风险提示']}")

with st.expander("打分模型说明"):
    if composite:
        st.caption(
            "四维综合分满分 100＝资金(45)＋情绪(15)＋题材(15)＋消息(25)，按此排序；"
            "下方五因子「评分」仍保留供对照。\n"
            "· 情绪：当日市场温度直接折算(15)，同时按温度分档做仓位门控——"
            "≥75 重仓、60~75 标准仓、30~60 减半仓、<30 空仓观察(不入选)。\n"
            "· 题材：所属题材热度排名(9)＋主线地位(4)＋板块涨停家数(2)，"
            "概念接口未落地时用行业热度近似。\n"
            "· 资金：封单/成交额排名(18)＋封成比排名(12)＋封单额排名(5)＋低换手(10)－炸板惩罚。\n"
            "· 消息：当日新闻题材标签与个股概念标签匹配(25)；新闻拉取失败时降级为"
            "行业/名称在新闻标题中的直匹配，仍无数据则记 0 分（只影响排序，不设门槛）。\n"
            "信号只使用 T 日收盘后数据，不代表次日必然可买入。"
        )
    st.caption(
        "五因子评分满分 100＝连板地位(25)＋封单强度(30)＋题材热度(10)＋封板质量(25)＋市场情绪(10)。\n"
        "· 连板地位：3~4 板最高(25)，2 板(20)、首板(14)，5 板以上高位衰减(10)；断板反包加成 3。\n"
        "· 封单强度：封单/成交额排名(15)＋封单/流通市值封成比排名(8)＋封单额排名(7)。\n"
        "· 题材热度：所属题材当日热度排名(7)＋主线前三(2)＋题材龙头(1)。\n"
        "· 封板质量：首次封板时段(10)＋未炸板(6)＋低换手(5)＋可参与性(一字板计 0，4)。\n"
        "· 市场情绪：按当日温度分加成，冰点自动提示降低仓位。\n"
        "默认高质量精选：封单/成交额≥25%、零炸板、换手≤10%、10:00 前首封（反包放宽）、非一字；"
        "本地 18 个信号日验证，窄口径次日胜率 61.5%（全池 52.4%）、均值 +2.53%（全池 +0.77%）。"
        "信号只使用 T 日收盘后数据，不代表次日必然可买入。"
    )