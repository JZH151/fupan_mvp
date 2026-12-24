"""自定义看板：自选模块组合展示，配置持久化到 meta。"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

st.set_page_config(page_title="自定义看板 · fupan_mvp", page_icon="🧩", layout="wide",
                   initial_sidebar_state="auto")

from data_pipeline import db
from data_pipeline.notes import load_notes
from data_pipeline.watchlist import load_watchlist
from web.app import apply_theme, color_chip, render_sidebar
from web.components.ui import PLOTLY_CONFIG, site_path

apply_theme("dashboard")
st.title("自定义看板")
trade_date = render_sidebar()
if not trade_date:
    st.stop()

MODULES: dict[str, tuple[str, str, str]] = {
    "sentiment": ("🌡️", "市场温度", "情绪温度、阶段、昨涨停溢价与 15 日温度曲线"),
    "limitup": ("🚀", "涨停与梯队", "涨停家数、最高连板、晋级率与封单榜"),
    "themes": ("🔄", "题材热度 Top", "按热度分排序的活跃题材"),
    "lhb": ("🐉", "龙虎榜 Top", "龙虎榜净买额与机构净买额排行"),
    "breadth": ("📶", "市场宽度", "涨跌家数、涨跌停与全市场成交额"),
    "watchlist": ("⭐", "自选股快照", "自选股当日涨跌、涨停与加入以来表现"),
    "notes": ("📝", "复盘笔记", "当前复盘日的复盘总结、计划与反思"),
}
DEFAULT_MODULES = ["sentiment", "limitup", "themes", "watchlist", "notes"]


def _load_config() -> list[str]:
    raw = db.get_meta("dashboard_modules", "")
    if not raw:
        return list(DEFAULT_MODULES)
    try:
        picked = [k for k in json.loads(raw) if k in MODULES]
        return picked or list(DEFAULT_MODULES)
    except Exception:  # noqa: BLE001 - 配置损坏时退回默认
        return list(DEFAULT_MODULES)


def _save_config(keys: list[str]) -> None:
    db.set_meta("dashboard_modules", json.dumps(keys, ensure_ascii=False))


current = _load_config()
with st.expander("🧩 看板配置", expanded=False):
    label_to_key = {f"{icon} {label}": key for key, (icon, label, _) in MODULES.items()}
    defaults = [f"{MODULES[k][0]} {MODULES[k][1]}" for k in current if k in MODULES]
    chosen = st.multiselect("选择展示模块", list(label_to_key), default=defaults,
                            key="dash_modules")
    b1, b2 = st.columns(2)
    if b1.button("保存看板配置", type="primary", use_container_width=True, key="dash_save"):
        _save_config([label_to_key[item] for item in chosen])
        st.session_state.pop("dash_modules", None)
        st.rerun()
    if b2.button("恢复默认", use_container_width=True, key="dash_reset"):
        _save_config(list(DEFAULT_MODULES))
        st.session_state.pop("dash_modules", None)
        st.rerun()
    st.caption("可组合任意模块；配置会保存在本地数据库，下次打开自动沿用。")

st.markdown(
    "".join(
        [
            color_chip(f"复盘日 {trade_date}", "#2f6fed"),
            color_chip(f"已选 {len(current)} 个模块", "#a855f7"),
            color_chip("配置已持久化", "#16b979"),
        ]
    ),
    unsafe_allow_html=True,
)


def _module_sentiment() -> None:
    from data_pipeline.sentiment import load_sentiment, sentiment_history
    from web.app import color_chip as chip

    sentiment = load_sentiment(trade_date)
    if not sentiment:
        st.caption("暂无当日情绪指标。")
        return
    phase = str(sentiment.get("phase") or "—")
    premium = sentiment.get("premium_rate")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("情绪温度", f"{float(sentiment.get('sentiment_score') or 0):.0f} / 100")
    c2.metric("周期阶段", phase)
    c3.metric("昨涨停溢价", f"{float(premium) * 100:+.2f}%"
              if premium is not None and pd.notna(premium) else "—")
    c4.metric("炸板率", f"{float(sentiment.get('break_rate') or 0) * 100:.1f}%")
    st.markdown(
        "".join(
            [
                chip(f"连板延续 {(float(sentiment.get('continuity_rate') or 0) * 100):.1f}%", "#36d1dc"),
                chip(f"涨停 {int(sentiment.get('zt_count') or 0)} 家", "#ff4d4f"),
                chip(f"最高 {int(sentiment.get('max_lianban') or 0)} 板", "#ffb020"),
            ]
        ),
        unsafe_allow_html=True,
    )
    try:
        hist = sentiment_history().tail(15)
    except Exception:  # noqa: BLE001
        hist = pd.DataFrame()
    if not hist.empty:
        fig = go.Figure(
            go.Scatter(
                x=hist["trade_date"], y=hist["sentiment_score"], mode="lines+markers",
                name="温度分", line=dict(color="#b18cff", width=3),
                marker=dict(size=7, color="#ffb020"), fill="tozeroy",
                fillcolor="rgba(177,140,255,0.10)",
            )
        )
        fig.update_layout(
            template="plotly_dark", height=200, paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="#0e1117", margin=dict(l=24, r=20, t=12, b=28),
            yaxis=dict(title="温度", range=[0, 100], gridcolor="#232a35"),
            xaxis=dict(tickformat="%m-%d", gridcolor="#1b2230"), showlegend=False,
        )
        st.plotly_chart(fig, use_container_width=True, config=PLOTLY_CONFIG)
    st.markdown(f'<a class="stock-link" href="{site_path(quote("情绪周期"))}">查看情绪周期 →</a>',
                unsafe_allow_html=True)


def _module_limitup() -> None:
    limit_up = db.read_table("limit_up", trade_date)
    tier = db.read_table("board_tier", trade_date)
    promotion = db.read_table("promotion", trade_date)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("涨停家数", len(limit_up))
    c2.metric("最高连板", int(tier["lianban"].max()) if not tier.empty else 0)
    if not promotion.empty and pd.notna(promotion.iloc[0].get("rate")):
        c3.metric("首板晋级率", f"{float(promotion.iloc[0]['rate']) * 100:.1f}%")
    else:
        c3.metric("首板晋级率", "—")
    c4.metric("一字板", int(pd.to_numeric(limit_up.get("is_yizi"), errors="coerce").fillna(0).sum())
              if not limit_up.empty else 0)
    if limit_up.empty:
        st.caption("当日无涨停池数据。")
        return
    lb_map = (dict(zip(tier["code"].astype(str), tier["lianban"])) if not tier.empty else {})
    top = limit_up.sort_values("seal_amount", ascending=False).head(8).copy()
    top["连板"] = top["code"].astype(str).map(lb_map).fillna(1).astype(int)
    top["封单(亿)"] = (pd.to_numeric(top["seal_amount"], errors="coerce") / 1e8).round(2)
    top["成交额(亿)"] = (pd.to_numeric(top["amount"], errors="coerce") / 1e8).round(2)
    view = top.rename(columns={"code": "代码", "name": "名称", "last_seal_time": "最后封板"})
    st.dataframe(
        view[["代码", "名称", "连板", "封单(亿)", "成交额(亿)", "最后封板"]],
        use_container_width=True, hide_index=True, height=260,
    )


def _module_themes() -> None:
    heat = db.read_table("sector_heat", trade_date)
    if heat.empty:
        st.caption("当日无题材热度数据。")
        return
    top = heat.sort_values("heat_score", ascending=False).head(8).copy()
    top["涨幅(%)"] = pd.to_numeric(top["median_pct"], errors="coerce").round(2)
    view = top.rename(columns={
        "board_name": "板块", "zt_count": "涨停家数", "heat_score": "热度分",
        "leader_name": "龙头", "member_count": "成分数",
    })
    st.dataframe(
        view[["板块", "热度分", "涨停家数", "涨幅(%)", "龙头", "成分数"]],
        use_container_width=True, hide_index=True, height=260,
    )
    st.markdown(f'<a class="stock-link" href="{site_path(quote("题材轮动"))}">查看题材轮动 →</a>',
                unsafe_allow_html=True)


def _module_lhb() -> None:
    lhb = db.read_table("lhb_daily", trade_date)
    if lhb.empty:
        st.caption("当日暂无龙虎榜数据（历史日期需联网补齐）。")
        return
    top = lhb.sort_values("net_buy", ascending=False).head(8).copy()
    top["龙虎榜净买(亿)"] = (pd.to_numeric(top["net_buy"], errors="coerce") / 1e8).round(2)
    top["机构净买(亿)"] = (pd.to_numeric(top["inst_net_buy"], errors="coerce") / 1e8).round(2)
    top["涨跌幅(%)"] = pd.to_numeric(top["pct"], errors="coerce").round(2)
    view = top.rename(columns={"code": "代码", "name": "名称", "reason": "上榜原因"})
    st.dataframe(
        view[["代码", "名称", "涨跌幅(%)", "龙虎榜净买(亿)", "机构净买(亿)", "上榜原因"]],
        use_container_width=True, hide_index=True, height=260,
    )


def _module_breadth() -> None:
    breadth = db.read_table("market_breadth", trade_date)
    if breadth.empty:
        st.caption("当日暂无市场宽度数据，可点侧栏「↻ 同步」补齐。")
        return
    b = breadth.iloc[0]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("上涨家数", int(b.get("up_count") or 0))
    c2.metric("下跌家数", int(b.get("down_count") or 0))
    c3.metric("涨跌停", f"{int(b.get('limit_up_count') or 0)} / {int(b.get('limit_down_count') or 0)}")
    amount = pd.to_numeric(b.get("amount_total"), errors="coerce")
    c4.metric("全市场成交额", f"{float(amount) / 1e8:.0f} 亿" if pd.notna(amount) else "—")


def _module_watchlist() -> None:
    watch = load_watchlist(trade_date)
    if watch.empty:
        st.caption("暂无自选股，可在个股详情页或「自选股」页添加。")
    else:
        cols = ["代码", "名称", "最新价", "当日涨跌幅(%)", "加入以来(%)",
                "当日涨停", "连板", "所属题材"]
        st.dataframe(watch[cols], use_container_width=True, hide_index=True, height=240)
    st.markdown(f'<a class="stock-link" href="{site_path(quote("自选股"))}">查看自选股 →</a>',
                unsafe_allow_html=True)


def _module_notes() -> None:
    notes = load_notes(trade_date=trade_date)
    if notes.empty:
        st.caption("当前复盘日暂无笔记，可在「复盘笔记」页记录。")
    else:
        for rec in notes.itertuples(index=False):
            with st.container(border=True):
                st.markdown(f"**{rec.topic}**")
                st.markdown(str(rec.content or ""))
    st.markdown(f'<a class="stock-link" href="{site_path(quote("复盘笔记"))}">查看复盘笔记 →</a>',
                unsafe_allow_html=True)


RENDERERS = {
    "sentiment": _module_sentiment,
    "limitup": _module_limitup,
    "themes": _module_themes,
    "lhb": _module_lhb,
    "breadth": _module_breadth,
    "watchlist": _module_watchlist,
    "notes": _module_notes,
}

for key in current:
    icon, label, desc = MODULES.get(key, ("🧩", key, ""))
    st.markdown(f"### {icon} {label}")
    if desc:
        st.caption(desc)
    try:
        RENDERERS[key]()
    except Exception as exc:  # noqa: BLE001 - 单个模块失败不影响其他模块
        st.warning(f"模块「{label}」渲染失败：{exc}")
