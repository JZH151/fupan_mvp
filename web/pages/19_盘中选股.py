"""盘中选股页面：交易时段实时行情快照 + 六维评分候选池。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

st.set_page_config(page_title="盘中选股 · fupan_mvp", page_icon="⚡", layout="wide",
                   initial_sidebar_state="auto")

from data_pipeline import intraday_pick as ip
from web.app import apply_theme, color_chip, progress_column, render_sidebar
from web.components.ui import (
    download_csv, eastmoney_batch_watchlist, eastmoney_kline_block, site_path,
    stock_app_links, stock_pick_hint, stock_table,
)

apply_theme("picker")
st.title("盘中选股")
st.markdown(
    f'<a class="stock-link" href="{site_path("自动选股")}">盘后视角：自动选股 →</a>　'
    f'<a class="stock-link" href="{site_path("涨停回调")}">低吸视角：涨停回调选股 →</a>',
    unsafe_allow_html=True,
)
trade_date = render_sidebar()


@st.cache_data(ttl=12, show_spinner=False)
def _live_bundle() -> dict:
    """交易时段实时快照 + 当日涨停/炸板池；12 秒缓存配合 15 秒自动刷新。"""
    return ip.fetch_intraday_bundle()


@st.cache_data(ttl=600, show_spinner=False)
def _eod_bundle() -> dict:
    """非交易时段快照缓存 10 分钟，避免定时空拉。"""
    return ip.fetch_intraday_bundle()


def _model_notes() -> None:
    st.caption(
        "评分满分 100 ＝ 资金(30) ＋ 封板(25) ＋ 动量(20) ＋ 盘口(15) ＋ 题材(5) ＋ 情绪(5)。\n"
        "· 资金：量比(12) ＋ 成交额全市场排名(8) ＋ 主力净流入占成交额比(5) ＋ 换手率适中度(5)。\n"
        "· 封板：涨停/触板/距涨停状态(10) ＋ 封单额占流通市值或成交额(10) ＋ 首封时间与连板地位(5) － 炸板次数惩罚(每次 3 分)。\n"
        "· 动量：涨幅相对涨停幅度的位置(10，创业板/科创板按 20cm 折算) ＋ 涨速(6) ＋ 5 分钟涨跌(4)。\n"
        "· 盘口：现价相对分时均价 VWAP(6) ＋ 日内区间位置(5) ＋ 开盘强度(4)；腾讯快照无最高/最低/今开时，"
        "日内位置与开盘强度按中性分处理。\n"
        "· 题材：所属同花顺概念匹配最近交易日题材热度排名(2.5) ＋ 主线前三(1.5) ＋ 近期龙头(1.0)，"
        "无概念映射记中性 1.0。\n"
        "· 情绪：实时情绪温度折算(5)；温度由涨跌家数比、涨停家数、涨幅中位数、昨涨停今日溢价与炸板率加权估算，"
        "档位阈值与盘后情绪温度一致，并复用 sentiment_gate 给出仓位系数（冰点档情绪门控清空候选）。\n"
        "· 高质量精选：默认排除炸板回落、换手>12% 与封单/成交额<15% 的弱板，宁缺毋滥；取消勾选可查看全池。\n"
        "口径：实时快照取腾讯行情排行（16 线程并发分页 + 连接复用，全市场约 5500 只、约 3~4 秒，"
        "含量比/涨速/换手/成交额/流通市值/主力净流入），东财 push2 快照作备用源；周一至周五并行拉取东财当日"
        "涨停池/炸板池（同日 20 秒缓存），补充封板资金、首次封板时间、炸板次数与连板数；交易时段按北京时间判断。"
        "非交易时段展示最近快照，仅供盘后复核；盘中行情变化快，以上仅作研究参考，不构成投资建议。"
    )


def _render_body(mode: str, max_picks: int, min_lb: float, min_amount: float,
                 gate_on: bool, exclude_broken: bool, quality: bool, trade_date: str) -> None:
    live = ip.session_state()["is_live"]
    with st.spinner("正在拉取实时行情快照并计算盘中评分（首次约 3~6 秒）…"):
        bundle = _live_bundle() if live else _eod_bundle()
    result = ip.pick_intraday(
        bundle=bundle, mode=mode, max_picks=max_picks, min_lb=min_lb,
        min_amount_yi=min_amount, gate=gate_on, exclude_broken=exclude_broken,
        quality=quality,
    )

    env = result.get("env") or {}
    session = env.get("session") or bundle.get("session") or {}
    picks = result.get("picks")
    picks = picks if isinstance(picks, pd.DataFrame) else pd.DataFrame()
    meta = result.get("meta") or {}
    score = env.get("score")
    phase = env.get("phase") or "—"
    as_of = str(env.get("as_of") or "")
    source = str(env.get("source") or "—")

    # ---- 实时市场环境 ----
    e1, e2, e3, e4 = st.columns(4)
    e1.metric("实时情绪温度", "—" if score is None else f"{float(score):.0f} / 100")
    e2.metric("阶段（实时估算）", phase)
    e3.metric("涨停 / 炸板", f"{int(env.get('zt_count') or 0)} / {int(env.get('broken_count') or 0)}")
    e4.metric("涨跌家数", f"{int(env.get('up_count') or 0)} / {int(env.get('down_count') or 0)}")

    chips = [color_chip(f"模式 {mode}", "#ff7a45")]
    if as_of:
        chips.append(color_chip(f"快照 {as_of[11:19] or as_of}", "#2f6fed"))
    chips.append(color_chip(f"数据源 {source}", "#36d1dc"))
    chips.append(color_chip(
        str(session.get("label") or "—"),
        "#16b979" if session.get("is_live") else "#6f7f96",
    ))
    if session.get("is_live"):
        chips.append(color_chip("自动刷新 15s", "#16b979"))
    chips.append(color_chip(f"可交易池 {result.get('universe', 0)} 只", "#a855f7"))
    chips.append(color_chip(f"模式符合 {result.get('matched', 0)} 只", "#ffb020"))
    if env.get("premium") is not None:
        prem = float(env["premium"])
        chips.append(color_chip(f"昨涨停溢价 {prem:+.2f}%", "#ff4d4f" if prem >= 0 else "#16b979"))
    if not picks.empty:
        chips.append(color_chip(f"入选均量比 {float(picks['量比'].mean()):.2f}", "#36d1dc"))
        chips.append(color_chip(f"入选均涨跌 {float(picks['涨跌幅(%)'].mean()):+.2f}%", "#ff7a45"))
    st.markdown("".join(chips), unsafe_allow_html=True)

    if not session.get("is_live"):
        note = (
            f"当前非交易时段（北京时间 {session.get('now', '—')}，{session.get('label', '—')}）："
            "下方为最近一次行情快照（可能为上一交易日收盘数据）。A 股交易时段为 9:30–11:30、13:00–15:00，"
            "盘中自动每 15 秒刷新，也可点「刷新行情」立即更新。"
        )
        if not session.get("weekday"):
            note += "周末休市不拉取当日盘中涨停池，封板维度按涨停价推断，封单数据可能缺失。"
        st.info(note)
    else:
        st.caption(f"交易时段（{session.get('label')}）· 快照 {as_of or '—'} · 每 15 秒自动刷新，可点「刷新行情」立即更新。")

    if score is not None and float(score) < 30:
        st.warning("实时情绪处于冰点区域，盘中选股结果仅作观察，建议整体降低仓位或空仓等待。")
    elif score is not None and float(score) >= 75:
        st.info("实时情绪高涨，注意高位分歧与炸板风险，避免追涨缩量板。")

    if gate_on and env.get("gate_level"):
        factor = float(env.get("gate_factor") or 0)
        message = f"情绪门控：{env['gate_level']}（仓位系数 {factor:.1f}）— {env.get('gate_note') or ''}"
        if factor <= 0:
            st.error(message + "；该档位不入选，仅作观察池，下方候选为空属正常。")
        elif factor < 1:
            st.warning(message)
        else:
            st.success(message)

    for warning in result.get("errors") or []:
        st.caption(f"数据告警：{warning}")

    # ---- 盘中候选池 ----
    st.markdown(
        f"### 盘中候选（{len(picks)} / 模式符合 {result.get('matched', 0)} 只 · 可交易池 {result.get('universe', 0)} 只）"
    )
    if picks.empty:
        if score is None:
            st.error("实时行情获取失败：腾讯与东财快照接口均不可用，请稍后点「刷新行情」重试。")
        elif gate_on and float(env.get("gate_factor") or 0) <= 0:
            st.info("实时情绪处于冰点，情绪门控已清空候选；可关闭「情绪门控」查看观察池。")
        else:
            st.info("当前模式下没有符合条件的股票。可切换模式、降低量比/成交额门槛或取消「排除炸板回落」。")
        with st.expander("打分模型说明", expanded=True):
            _model_notes()
        st.stop()

    table = picks.rename(columns={"code": "代码", "name": "名称"}).copy()
    for col in ("状态", "标签", "首次封板", "连板", "题材", "选股理由", "风险提示"):
        if col in table.columns:
            table[col] = (
                table[col].fillna("—").astype(str)
                .replace({"": "—", "nan": "—", "None": "—", "NaT": "—"})
            )
    cols = ["代码", "名称", "评分", "状态", "标签", "现价", "涨跌幅(%)", "涨速(%)", "量比",
            "换手率(%)", "成交额(亿)", "距涨停(%)", "封单额(亿)", "首次封板", "连板",
            "主力净流入(亿)", "分时均价", "题材", "选股理由", "风险提示"]
    table = table[[c for c in cols if c in table.columns]].copy()
    # 全空的可选数值列（如备用源无主力净流入、当日无涨停股无封单）直接隐藏
    for opt in ("封单额(亿)", "主力净流入(亿)", "涨速(%)"):
        if opt in table.columns and pd.to_numeric(table[opt], errors="coerce").isna().all():
            table = table.drop(columns=[opt])

    stamp = as_of[:10] or str(trade_date or "盘中")
    download_csv(table, f"盘中选股_{mode}_{stamp}.csv", "导出候选池 CSV")
    eastmoney_batch_watchlist(table, filename=f"盘中选股_{mode}_{stamp}.txt")
    st.caption(stock_pick_hint(show_full_hint=False))
    stock_app_links(table)

    cfg = {
        "代码": st.column_config.TextColumn(width="small"),
        "评分": progress_column("评分", "#ff7a45", max_value=100),
        "现价": st.column_config.NumberColumn(format="%.2f"),
        "涨跌幅(%)": st.column_config.NumberColumn(format="%+.2f%%"),
        "涨速(%)": st.column_config.NumberColumn(format="%+.2f"),
        "量比": st.column_config.NumberColumn(format="%.2f"),
        "换手率(%)": st.column_config.NumberColumn(format="%.1f%%"),
        "成交额(亿)": st.column_config.NumberColumn(format="%.2f"),
        "距涨停(%)": st.column_config.NumberColumn(format="%.2f%%"),
        "封单额(亿)": st.column_config.NumberColumn(format="%.2f"),
        "主力净流入(亿)": st.column_config.NumberColumn(format="%+.2f"),
        "分时均价": st.column_config.NumberColumn(format="%.2f"),
        "选股理由": st.column_config.TextColumn(width="large"),
        "风险提示": st.column_config.TextColumn(width="medium"),
    }
    cfg = {key: value for key, value in cfg.items() if key in table.columns}
    selected = stock_table(table, height=520, column_config=cfg, full_table=False)
    if selected and selected.selection.rows:
        stock = picks.iloc[int(selected.selection.rows[0])]
        st.markdown(
            f"### {stock['name']} · {stock['code']} · 评分与标签"
        )
        detail_chips = [
            color_chip(str(stock["状态"]), "#ff7a45"),
            color_chip(f"评分 {float(stock['评分']):.1f}", "#a855f7"),
            color_chip(f"{float(stock['涨跌幅(%)']):+.2f}%", "#ff4d4f" if float(stock["涨跌幅(%)"]) >= 0 else "#16b979"),
            color_chip(f"量比 {float(stock['量比']):.2f}", "#36d1dc"),
            color_chip(f"成交 {float(stock['成交额(亿)']):.2f} 亿", "#ffb020"),
        ]
        st.markdown("".join(detail_chips), unsafe_allow_html=True)
        st.markdown(eastmoney_kline_block(stock["code"], stock["name"]), unsafe_allow_html=True)
        with st.expander(f"{stock['name']} 评分明细与提示", expanded=True):
            st.caption(
                f"评分 {float(stock['评分']):.1f} / 100 ＝ "
                f"动量 {float(stock['动量分']):.1f}/{ip.WEIGHTS['动量']} · "
                f"资金 {float(stock['资金分']):.1f}/{ip.WEIGHTS['资金']} · "
                f"盘口 {float(stock['盘口分']):.1f}/{ip.WEIGHTS['盘口']} · "
                f"封板 {float(stock['封板分']):.1f}/{ip.WEIGHTS['封板']} · "
                f"题材 {float(stock['题材分']):.1f}/{ip.WEIGHTS['题材']} · "
                f"情绪 {float(stock['情绪分']):.1f}/{ip.WEIGHTS['情绪']}"
            )
            st.markdown(f"**选股理由**：{stock['选股理由']}")
            st.markdown(f"**风险提示**：{stock['风险提示']}")

    with st.expander("打分模型说明"):
        _model_notes()
        if meta.get("elapsed") is not None:
            st.caption(
                f"本次快照抓取耗时 {float(meta['elapsed']):.1f} 秒 · 全市场 {meta.get('snapshot_count', 0)} 只 · "
                f"盘中涨停池日期 {meta.get('pool_date') or '—（非工作日未拉取）'}"
            )


# ---- 筛选控件（放在 fragment 外，自动刷新不打断操作） ----
c1, c2, c3, c4, c5 = st.columns([1.35, 1.0, 1.15, 1.15, 0.9])
mode = c1.selectbox("选股模式", list(ip.MODES), index=0)
max_picks = c2.slider("最多精选", 3, 20, 8, step=1)
min_lb = c3.slider("最低量比", 0.0, 5.0, 0.0, step=0.1,
                   help="0 表示沿用模式默认门槛；与模式门槛取较高值，盘中放量通常量比 1.2 以上")
min_amount = c4.slider("最低成交额(亿)", 0.0, 20.0, 0.0, step=0.5,
                       help="0 表示沿用模式默认门槛；与模式门槛取较高值")
gate_on = c5.checkbox("情绪门控", value=True,
                      help="按实时情绪温度分档给仓位建议；冰点档（<30）清空候选，仅作观察池")
d1, d2, d3, d4 = st.columns([1.0, 1.1, 1.2, 2.2], vertical_alignment="center")
refresh = d1.button("↻ 刷新行情", use_container_width=True,
                    help="忽略缓存，立即重新拉取实时快照与盘中涨停池")
quality = d2.checkbox("高质量精选", value=True,
                      help="默认窄口径：排除炸板回落、换手>12% 与封单/成交额<15% 的弱板；取消可看全池")
exclude_broken = d3.checkbox("排除炸板回落", value=False, help="滤掉触板后打开（炸板）的个股")
d4.caption("交易时段每 15 秒自动刷新（缓存 12 秒），点「刷新行情」立即重拉；非交易时段不自动刷新，仅作盘中研究，不构成投资建议。")
st.caption(ip.MODES[mode]["desc"])

if refresh:
    _live_bundle.clear()
    _eod_bundle.clear()
    st.rerun()


@st.fragment(run_every="15s")
def _render_live() -> None:
    _render_body(mode, max_picks, min_lb, min_amount, gate_on, exclude_broken, quality, trade_date)


@st.fragment
def _render_static() -> None:
    _render_body(mode, max_picks, min_lb, min_amount, gate_on, exclude_broken, quality, trade_date)


if ip.session_state()["is_live"]:
    _render_live()
else:
    _render_static()
