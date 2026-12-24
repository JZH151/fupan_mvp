"""题材轮动页面：概念题材榜（涨停/细分/成分/涨跌家数/中位涨幅/成交额）+ 成分股明细 + 跨日矩阵。"""
from __future__ import annotations

import sys
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

st.set_page_config(page_title="题材轮动 · fupan_mvp", page_icon="🔄", layout="wide", initial_sidebar_state="auto")

from data_pipeline import db
from data_pipeline.board_tier import load_board_tier
from data_pipeline.limit_up import load_limit_up
from data_pipeline.sector_heat import load_sector_heat
from data_pipeline.theme_role import ROLE_COLORS, stock_roles, theme_lifecycle
from web.app import apply_theme, color_chip, render_sidebar
from web.components.heat_map import render_heat_map
from web.components.kline_chart import render_kline
from web.components.ui import (
    PLOTLY_CONFIG, download_csv, rotation_matrix, stock_app_links, stock_link_column,
    stock_name_links, stock_pick_hint,
)

PAGE_CSS = """
<style>
  #concept-detail { scroll-margin-top: 64px; }
  .concept-list { display: flex; flex-direction: column; gap: 8px; margin: 6px 0 14px; }
  .concept-card { display: flex; gap: 12px; align-items: flex-start; padding: 10px 14px;
                  background: #0e1420; border: 1px solid #1b2230; border-radius: 10px;
                  text-decoration: none !important; }
  .concept-card:hover { border-color: #35415a; }
  .concept-card.active { border-color: #a855f7; background: #15132a; }
  .concept-rank { min-width: 26px; text-align: center; font-size: 18px; font-weight: 800;
                  color: #6f7f96; line-height: 1.5; }
  .concept-card.top1 .concept-rank { color: #ffcc4d; }
  .concept-card.top2 .concept-rank { color: #7fc4ff; }
  .concept-card.top3 .concept-rank { color: #c9a0ff; }
  .concept-main { flex: 1; min-width: 0; }
  .concept-title { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .concept-title b { color: #f2f5f9; font-size: 15px; }
  .concept-zt { padding: 1px 8px; border-radius: 6px; font-size: 11.5px; font-weight: 700;
                color: #ff8a8a; background: rgba(255,77,79,0.16); }
  .concept-zt.warm { color: #ffd28a; background: rgba(255,176,32,0.14); }
  .concept-stats { display: flex; gap: 14px; flex-wrap: wrap; margin-top: 5px;
                   color: #8b9ab3; font-size: 11.5px; }
  .concept-stats b { color: #e3e9f3; font-weight: 700; }
  .concept-stats b.up { color: #ff5b5b; } .concept-stats b.down { color: #4bd18a; }
  .concept-stats .muted { color: #5f6d84; }
  .concept-phase { padding: 1px 7px; border-radius: 6px; font-size: 10.5px; font-weight: 700;
                   color: var(--phase, #6c4bd8); background: color-mix(in srgb, var(--phase) 16%, transparent);
                   border: 1px solid color-mix(in srgb, var(--phase) 40%, transparent); }
  @media (max-width: 768px) {
    .concept-card { padding: 8px 10px; gap: 8px; }
    .concept-title b { font-size: 13.5px; }
    .concept-stats { gap: 9px; font-size: 10.5px; }
  }
</style>
"""


def _clean(name: object) -> str:
    """去掉「行业·」前缀，板块名更接近 App 里的题材叫法。"""
    text = str(name or "")
    for prefix in ("行业·", "概念·"):
        if text.startswith(prefix):
            return text[len(prefix):]
    return text


def _fmt_amount(value: object) -> str:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return "—"
    if not np.isfinite(num) or num <= 0:
        return "—"
    yi = num / 1e8
    if yi >= 1000:
        return f"{yi:,.0f}亿"
    if yi >= 100:
        return f"{yi:.1f}亿"
    return f"{yi:.2f}亿"


def _pct_html(value: object) -> str:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return '<b class="muted">—</b>'
    if not np.isfinite(num):
        return '<b class="muted">—</b>'
    cls = "up" if num > 0 else ("down" if num < 0 else "")
    return f'<b class="{cls}">{num:+.2f}%</b>'


def _count_html(value: object, cls: str = "") -> str:
    try:
        num = int(value)
    except (TypeError, ValueError):
        return '<b class="muted">—</b>'
    if num <= 0:
        return '<b class="muted">—</b>'
    return f'<b class="{cls}">{num}</b>'


def _concept_href(trade_date: str, board_name: str) -> str:
    return f"?date={quote(str(trade_date))}&concept={quote(str(board_name))}"


def _stock_detail_map(trade_date: str) -> pd.DataFrame:
    """涨停股 + 连板/梯队信息，用于概念成分股明细。"""
    lu = load_limit_up(trade_date, ensure=False)
    if lu.empty:
        return pd.DataFrame()
    tier = load_board_tier(trade_date, ensure=False)
    cols = ["code", "lianban", "main_theme", "is_fanbao"]
    if not tier.empty:
        merged = lu.merge(tier[[c for c in cols if c in tier.columns]], on="code", how="left")
    else:
        merged = lu.copy()
        merged["lianban"] = 1
    merged["lianban"] = pd.to_numeric(merged["lianban"], errors="coerce").fillna(1).astype(int)
    return merged


@st.cache_data(ttl=86400, show_spinner=False)
def _concept_catalog() -> dict[str, str]:
    from data_pipeline.ths_concept import fetch_concept_catalog

    return fetch_concept_catalog()


def _load_full_members(trade_date: str, board_name: str) -> pd.DataFrame:
    """加载概念全量成分股快照；本地无缓存时按多数据源抓取并落库。"""
    from data_pipeline.ths_concept import load_concept_members

    with st.spinner(f"正在加载 {_clean(board_name)} 全部成分股…"):
        try:
            return load_concept_members(trade_date, board_name, catalog=_concept_catalog())
        except Exception:  # noqa: BLE001 - 抓取失败时退回当日涨停名单
            return pd.DataFrame()


apply_theme("sector")
st.title("题材轮动")
st.markdown(PAGE_CSS, unsafe_allow_html=True)
trade_date = render_sidebar()
if not trade_date:
    st.stop()

heat = load_sector_heat(trade_date)
if heat.empty:
    st.info("该交易日暂无题材数据。")
    st.stop()

for col in ("member_count", "sub_themes", "up_count", "down_count", "zt_count"):
    if col not in heat.columns:
        heat[col] = 0
heat["zt_count"] = pd.to_numeric(heat["zt_count"], errors="coerce").fillna(0).astype(int)
heat["display_name"] = heat["board_name"].map(_clean)
cycle = theme_lifecycle(trade_date)

active = heat[heat["zt_count"] > 0].copy()
active = active.sort_values(["zt_count", "heat_score"], ascending=False)
limit_up_today = load_limit_up(trade_date, ensure=False)
c1, c2, c3, c4 = st.columns(4)
c1.metric("涨停家数", len(limit_up_today) if not limit_up_today.empty else int(active["zt_count"].sum()))
c2.metric("活跃题材", len(active))
c3.metric("今日冠军", active.iloc[0]["display_name"] if not active.empty else "—")
c4.metric("概念板块数", len(heat))

chips = [
    color_chip(f"复盘日 {trade_date}", "#2f6fed"),
    color_chip(
        f"强度冠军 {active.iloc[0]['display_name']}" if not active.empty else "无涨停题材",
        "#ff4d4f",
    ),
    color_chip(
        f"最高热度 {float(pd.to_numeric(heat['heat_score'], errors='coerce').max() or 0):.0f}",
        "#a855f7",
    ),
]
has_concept = bool((~heat["board_name"].astype(str).str.startswith("行业·")).any())
if not has_concept:
    chips.append(color_chip("概念数据未拉取，当前按行业兜底", "#ffb020"))
st.markdown("".join(chips), unsafe_allow_html=True)

stocks = _stock_detail_map(trade_date)
members = db.read_table("concept_member")
member_map: dict[str, list[str]] = {}
if not members.empty:
    codes = set(stocks["code"].astype(str)) if not stocks.empty else set()
    part = members[members["code"].astype(str).isin(codes)]
    member_map = {
        str(name): sorted({str(c).zfill(6) for c in group["code"]})
        for name, group in part.groupby("board_name", sort=False)
    }


def _board_stocks(board_name: str) -> pd.DataFrame:
    """概念板块当日涨停成分股（含连板数）；无成分数据时退回标签匹配。"""
    if stocks.empty:
        return pd.DataFrame()
    codes = member_map.get(board_name)
    if codes:
        return stocks[stocks["code"].astype(str).isin(codes)].copy()
    raw = str(board_name)
    if raw.startswith("行业·"):
        return stocks[stocks["industry"].astype(str) == raw[3:]].copy()
    tags = stocks["concept_tags"].fillna("").astype(str)
    return stocks[tags.apply(lambda s: raw in s.split(","))].copy()


# 每个概念内涨停股的连板高度与最大成交额（用于中军/高标排序）
board_ext: dict[str, dict] = {}
for board_name in heat["board_name"].astype(str):
    day = _board_stocks(board_name)
    if day.empty:
        board_ext[board_name] = {"max_lianban": 0, "max_amount": 0.0, "stocks": day}
        continue
    board_ext[board_name] = {
        "max_lianban": int(day["lianban"].max()),
        "max_amount": float(pd.to_numeric(day["amount"], errors="coerce").fillna(0).max()),
        "stocks": day,
    }

# 顶部控件：搜索 + 标签页 + 筛选
ctrl1, ctrl2, ctrl3 = st.columns([1.6, 1, 1])
keyword = ctrl1.text_input("搜索概念题材", "", placeholder="输入概念名称，如 机器人 / 信创")
board_kind = ctrl2.selectbox("板块范围", ["全部板块", "概念题材", "行业板块"])
tab = st.pills(
    "题材视角", ["涨停", "全部", "人气", "中军", "高标", "生命周期"],
    default="涨停", selection_mode="single", label_visibility="collapsed",
)
if not tab:
    tab = "涨停"

view = heat.copy()
if board_kind == "概念题材":
    view = view[~view["board_name"].astype(str).str.startswith("行业·")]
elif board_kind == "行业板块":
    view = view[view["board_name"].astype(str).str.startswith("行业·")]
if keyword.strip():
    kw = keyword.strip()
    view = view[view["display_name"].str.contains(kw, regex=False)]
view["max_lianban"] = view["board_name"].map(lambda b: board_ext.get(str(b), {}).get("max_lianban", 0))
view["max_amount"] = view["board_name"].map(lambda b: board_ext.get(str(b), {}).get("max_amount", 0.0))

if tab == "涨停":
    view = view[view["zt_count"] > 0].sort_values(["zt_count", "heat_score"], ascending=False)
    tab_caption = "按涨停家数排序"
elif tab == "全部":
    view = view.assign(_pct=pd.to_numeric(view["median_pct"], errors="coerce").fillna(-99))
    view = view.sort_values(["_pct", "zt_count"], ascending=False)
    tab_caption = "按板块涨幅排序"
elif tab == "人气":
    view = view.sort_values(["total_amount", "up_count"], ascending=False)
    tab_caption = "按板块成交额排序"
elif tab == "中军":
    view = view[view["zt_count"] > 0].sort_values(["max_amount", "total_amount"], ascending=False)
    tab_caption = "按概念内涨停股最大成交额排序（中军股）"
elif tab == "高标":
    view = view[view["zt_count"] > 0].sort_values(["max_lianban", "zt_count"], ascending=False)
    tab_caption = "按概念内最高连板数排序（高标）"
else:  # 生命周期
    phase_order = {"启动": 0, "发酵": 1, "高潮": 2, "退潮": 3, "沉寂": 4}
    view = view.copy()
    view["_phase"] = view["board_name"].map(lambda b: cycle.get(str(b), {}).get("阶段", "沉寂"))
    view["_order"] = view["_phase"].map(lambda p: phase_order.get(p, 9))
    view = view.sort_values(["_order", "zt_count", "heat_score"], ascending=[True, False, False])
    tab_caption = "按生命周期阶段（启动→发酵→高潮→退潮）与涨停家数排序"

if view.empty:
    st.info("当前筛选条件下暂无概念题材。")
    st.stop()

view = view.reset_index(drop=True)
selected_param = str(st.query_params.get("concept", ""))
selected_board = selected_param if selected_param in set(view["board_name"]) else str(view.iloc[0]["board_name"])

# 选中概念的成分股明细（放在卡片列表上方，切换题材后直接可见）
st.markdown('<span id="concept-detail"></span>', unsafe_allow_html=True)
st.markdown(f"### {_clean(selected_board)} · 成分股明细")
if selected_param and selected_param == selected_board and st.session_state.get("concept_scrolled") != selected_board:
    st.session_state["concept_scrolled"] = selected_board
    components.html(
        """<script>
        (function () {
          var tries = 0;
          function jump() {
            var doc = window.parent.document;
            var el = doc.getElementById("concept-detail");
            if (el) { el.scrollIntoView({block: "start"}); return; }
            if (tries++ < 40) setTimeout(jump, 50);
          }
          jump();
        })();
        </script>""",
        height=0,
    )
selected_row = view[view["board_name"] == selected_board].iloc[0]
day = board_ext.get(selected_board, {}).get("stocks")
if day is None or day.empty:
    day = _board_stocks(selected_board)
zt_cnt = int(selected_row["zt_count"])
sel_cycle = cycle.get(selected_board, {})
chips = [
    color_chip(f"涨停 {zt_cnt} 家", "#ff4d4f"),
    color_chip(f"细分题材 {int(selected_row['sub_themes'] or 0)} 个", "#a855f7"),
    color_chip(f"成分股 {int(selected_row['member_count'] or 0)} 只", "#2f6fed"),
    color_chip(
        f"涨 {int(selected_row['up_count'] or 0)} / 跌 {int(selected_row['down_count'] or 0)}",
        "#16b979",
    ),
    color_chip(f"板块涨幅 {float(selected_row['median_pct']):+.2f}%"
               if pd.notna(selected_row["median_pct"]) else "板块涨幅 —", "#ffb020"),
]
if sel_cycle:
    chips.extend([
        color_chip(f"生命周期 · {sel_cycle['阶段']}", sel_cycle["阶段色"]),
        color_chip(f"持续 {sel_cycle['持续天数']} 天 · 涨停 {sel_cycle['涨停变化']:+d}", "#36d1dc"),
        color_chip(f"题材最高 {sel_cycle['最高连板']} 板", "#ff7a45"),
    ])
    if np.isfinite(sel_cycle["资金净额(亿)"]):
        chips.append(color_chip(f"概念资金 {sel_cycle['资金净额(亿)']:+.1f} 亿", "#16b979"))
st.markdown("".join(chips), unsafe_allow_html=True)

member_total = int(selected_row["member_count"] or 0)
full = _load_full_members(trade_date, selected_board)
if full.empty:
    detail_all = day.copy() if not day.empty else pd.DataFrame()
    if not detail_all.empty:
        detail_all["code"] = detail_all["code"].astype(str).str.zfill(6)
        detail_all["是否涨停"] = True
        detail_all["lianban"] = pd.to_numeric(detail_all["lianban"], errors="coerce").fillna(1).astype(int)
        detail_all["rank"] = range(1, len(detail_all) + 1)
    scope_options = ["当日涨停"]
    snapshot_note = ""
else:
    full = full.copy()
    full["code"] = full["code"].astype(str).str.zfill(6)
    # 历史日期一律不展示快照实时行情，只用当日落库的本地日终行情
    if trade_date != (db.get_latest_date() or trade_date):
        for col in ("pct", "amount", "turnover"):
            full[col] = np.nan
        local_quote = db.read_table("daily_quote", trade_date)
        if not local_quote.empty:
            local_quote = local_quote[["code", "pct", "amount", "turnover"]].drop_duplicates("code")
            full = full.merge(local_quote, on="code", how="left", suffixes=("", "_local"))
            for col in ("pct", "amount", "turnover"):
                full[col] = full[f"{col}_local"]
    zt_cols = ["code", "lianban", "limit_type", "seal_amount", "amount", "pct", "turnover"]
    zt_info = day[[c for c in zt_cols if c in day.columns]].copy()
    if not zt_info.empty:
        zt_info["code"] = zt_info["code"].astype(str).str.zfill(6)
        zt_info = zt_info.drop_duplicates("code")
    detail_all = full.merge(zt_info, on="code", how="left", suffixes=("", "_zt"))
    detail_all["是否涨停"] = detail_all["code"].isin(set(zt_info["code"]) if not zt_info.empty else set())
    for col in ("pct", "amount", "turnover"):
        if f"{col}_zt" in detail_all.columns:
            detail_all[col] = detail_all[f"{col}_zt"].combine_first(detail_all[col])
    detail_all["lianban"] = pd.to_numeric(detail_all["lianban"], errors="coerce").fillna(0).astype(int)
    scope_options = ["全部成分", "当日涨停"]
    snap = str(full["updated_at"].iloc[0])[:16].replace("T", " ")
    snapshot_note = f"成分快照抓取于 {snap}"
    if trade_date != (db.get_latest_date() or trade_date):
        snapshot_note += "，历史交易日不展示快照实时涨跌幅"

if member_total > 0 or not full.empty:
    caption = f"概念共 {member_total} 只成分股，当日涨停 {zt_cnt} 只；"
    if not full.empty:
        caption += f"已加载 {len(full)} 只成分股（{snapshot_note}）"
    else:
        caption += "全量成分暂不可用，当前仅列出当日涨停股"
    st.caption(caption)

if not detail_all.empty:
    detail_all["code"] = detail_all["code"].astype(str).str.zfill(6)
    role_map = stock_roles(
        trade_date, selected_board, day,
        member_codes=set(detail_all["code"]), cycle=sel_cycle,
    )
    detail_all["角色"] = detail_all["code"].map(role_map).fillna("")
    name_map = dict(zip(detail_all["code"], detail_all["name"].astype(str)))
    key_roles = [
        color_chip(f"{role} · {name_map.get(code, code)}", ROLE_COLORS.get(role, "#6c4bd8"))
        for code, role in role_map.items()
        if role in ("龙头", "中军", "补涨")
    ]
    if key_roles:
        st.markdown("".join(key_roles), unsafe_allow_html=True)

if detail_all.empty:
    st.caption("该概念当日无成分股数据（或成分缓存尚未拉取）。")
else:
    scope = st.pills("成分范围", scope_options, default=scope_options[0], label_visibility="collapsed")
    detail = detail_all[detail_all["是否涨停"]].copy() if scope == "当日涨停" else detail_all.copy()
    ctrl_d1, ctrl_d2 = st.columns([1.4, 1])
    kw_stock = ctrl_d1.text_input("成分代码 / 名称", "", placeholder="在成分股中搜索", label_visibility="collapsed")
    lianban_filter = ctrl_d2.selectbox("按连板数", ["全部", "首板", "2连板", "3板及以上"],
                                       index=0, label_visibility="collapsed") if scope == "当日涨停" else None
    if kw_stock.strip():
        kw = kw_stock.strip()
        detail = detail[detail["code"].str.contains(kw, regex=False)
                        | detail["name"].astype(str).str.contains(kw, regex=False)]
    if lianban_filter == "首板":
        detail = detail[detail["lianban"] <= 1]
    elif lianban_filter == "2连板":
        detail = detail[detail["lianban"] == 2]
    elif lianban_filter == "3板及以上":
        detail = detail[detail["lianban"] >= 3]

    if detail.empty:
        st.caption("当前筛选条件下无个股。")
    else:
        detail["成交额(亿)"] = (pd.to_numeric(detail["amount"], errors="coerce") / 1e8).round(2)
        detail["封单(亿)"] = (pd.to_numeric(detail["seal_amount"], errors="coerce") / 1e8).round(2)
        detail["涨跌幅(%)"] = pd.to_numeric(detail["pct"], errors="coerce").round(2)
        detail["换手率(%)"] = pd.to_numeric(detail["turnover"], errors="coerce").round(2)
        detail["连板"] = detail.apply(
            lambda r: (f"{int(r['lianban'])}连板" if r["是否涨停"] and int(r["lianban"]) >= 2
                       else ("涨停" if r["是否涨停"] else "—")),
            axis=1,
        )
        detail = detail.rename(columns={"code": "代码", "name": "名称", "limit_type": "涨停类型"})
        if scope == "当日涨停":
            detail = detail.sort_values(["lianban", "成交额(亿)"], ascending=[False, False])
        else:
            detail = detail.sort_values(["是否涨停", "涨跌幅(%)", "rank"],
                                        ascending=[False, False, True])
        cols = ["代码", "名称", "角色", "涨跌幅(%)", "连板", "成交额(亿)", "封单(亿)",
                "换手率(%)", "涨停类型"]
        ranked = detail[[c for c in cols if c in detail.columns]].reset_index(drop=True)
        st.caption(f"共 {len(ranked)} 只 · {stock_pick_hint()}")
        download_csv(ranked, f"成分股_{_clean(selected_board)}_{trade_date}.csv", "导出成分股 CSV")
        stock_app_links(ranked)
        picked = st.dataframe(
            stock_name_links(ranked), use_container_width=True, hide_index=False,
            on_select="rerun", selection_mode="single-row",
            column_config={"名称": stock_link_column("名称")},
        )
        if picked.selection.rows:
            stock = ranked.iloc[picked.selection.rows[0]]
            st.markdown(f"### {stock['名称']} · {stock['代码']} K线")
            render_kline(str(stock["代码"]), str(stock["名称"]), height=420)

st.markdown("---")
st.caption(f"共 {len(view)} 个板块 · {tab_caption} · 点击卡片切换上方成分股明细")
limit = 60
cards: list[str] = []
for rank, rec in enumerate(view.head(limit).itertuples(index=False), start=1):
    name = str(rec.display_name)
    raw = str(rec.board_name)
    zt = int(rec.zt_count)
    zt_cls = "concept-zt" if zt >= 5 else "concept-zt warm"
    top_cls = f" top{rank}" if rank <= 3 else ""
    active_cls = " active" if raw == selected_board else ""
    phase = cycle.get(raw, {}).get("阶段", "")
    phase_html = (
        f'<span class="concept-phase" style="--phase:{cycle[raw]["阶段色"]}">{phase}</span>'
        if phase and phase != "沉寂" else ""
    )
    stats = (
        f'<span>细分题材 {_count_html(rec.sub_themes)}</span>'
        f'<span>成分股 {_count_html(rec.member_count)}</span>'
        f'<span>涨跌 {_count_html(rec.up_count, "up")}/{_count_html(rec.down_count, "down")}</span>'
        f'<span>板块涨幅 {_pct_html(rec.median_pct)}</span>'
        f'<span>成交额 <b>{_fmt_amount(rec.total_amount)}</b></span>'
    )
    cards.append(
        f'<a class="concept-card{top_cls}{active_cls}" href="{_concept_href(trade_date, raw)}" target="_self">'
        f'<div class="concept-rank">{rank}</div>'
        '<div class="concept-main">'
        f'<div class="concept-title"><b>{name}</b>'
        f'<span class="{zt_cls}">{zt} 涨停</span>{phase_html}</div>'
        f'<div class="concept-stats">{stats}</div>'
        "</div></a>"
    )
st.markdown(f'<div class="concept-list">{"".join(cards)}</div>', unsafe_allow_html=True)
if len(view) > limit:
    st.caption(f"仅展示前 {limit} 个板块，可用上方搜索缩小范围。")

# 跨日题材强度矩阵（保留原轮动视角）
all_dates = [d for d in db.get_available_dates() if d <= trade_date]
window = sorted(all_dates[:3])
grid: dict[str, list[dict]] = {}
for date in window:
    day_heat = load_sector_heat(date)
    if day_heat.empty:
        grid[date] = []
        continue
    day_heat = day_heat[pd.to_numeric(day_heat["zt_count"], errors="coerce").fillna(0) > 0]
    day_heat = day_heat.sort_values(["heat_score", "zt_count"], ascending=False).head(10)
    grid[date] = [
        {
            "name": _clean(row["board_name"]),
            "zt": int(row["zt_count"]),
            "pct": row["median_pct"],
        }
        for _, row in day_heat.iterrows()
    ]

with st.expander("跨日题材强度"):
    st.caption("同一行是各交易日相同排名的板块，横向看题材轮动、纵向看强度衰减")
    if len(window) < 2:
        st.caption("可对比的交易日不足 2 天，历史数据补齐后会自动展开。")
    st.markdown(rotation_matrix(window, grid, trade_date), unsafe_allow_html=True)

with st.expander("板块热力图与完整热度榜"):
    st.plotly_chart(render_heat_map(heat, top_n=40), use_container_width=True, config=PLOTLY_CONFIG)
    table = heat.copy()
    table["板块"] = table["display_name"]
    table["涨幅(%)"] = pd.to_numeric(table["median_pct"], errors="coerce").round(2)
    table["成交额(亿)"] = (pd.to_numeric(table["total_amount"], errors="coerce").fillna(0) / 1e8).round(2)
    table["热度分"] = pd.to_numeric(table["heat_score"], errors="coerce").fillna(0).round(1)
    table = table.rename(columns={"zt_count": "涨停家数", "leader_name": "龙头股",
                                  "leader_pct": "龙头涨幅(%)"})
    heat_table = table[["板块", "热度分", "涨停家数", "涨幅(%)", "成交额(亿)", "龙头股", "龙头涨幅(%)"]].head(80)
    download_csv(heat_table, f"题材热度榜_{trade_date}.csv", "导出热度榜 CSV")
    st.dataframe(heat_table, use_container_width=True, hide_index=True, height=380)
