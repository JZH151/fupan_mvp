"""消息详情：单条快讯可能影响的概念与成份股，按涨停/人气/中军/高标/细分查看。"""
from __future__ import annotations

import html
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st

st.set_page_config(page_title="消息详情 · fupan_mvp", page_icon="📰", layout="wide",
                   initial_sidebar_state="auto")

from data_pipeline.news import CONCEPT_TABS, load_news_detail, stock_tiles_html
from web.app import apply_theme, color_chip
from web.components.ui import detail_url, news_detail_url, site_path

apply_theme("news")

title = str(st.query_params.get("title", "") or "").strip()
share_url = news_detail_url(title) if title else site_path("消息面")

with st.container(key="detail_topbar"):
    nav_l, nav_r = st.columns([5, 1.4], vertical_alignment="center")
    with nav_l:
        st.markdown(f'<a class="detail-back" href="{site_path("消息面")}">‹ 返回消息面</a>',
                    unsafe_allow_html=True)
    with nav_r:
        with st.popover("分享", use_container_width=True):
            st.caption("复制链接分享给好友")
            st.code(share_url, language=None)


@st.cache_data(ttl=600, show_spinner=False)
def load_detail(news_title: str):
    return load_news_detail(news_title, limit_concepts=4)


if not title:
    st.info("未指定快讯，请从消息面点击任意快讯标题或「查看成份股」进入。")
    st.markdown(f'<a class="news-affect-link" href="{site_path("消息面")}">前往消息面 →</a>',
                unsafe_allow_html=True)
    st.stop()

with st.spinner("正在加载可能影响的概念成份股…"):
    detail = load_detail(title)

if not detail:
    st.warning("未找到该快讯，可能已从最新消息中滚出。请返回消息面查看其他快讯。")
    st.markdown(f'<a class="news-affect-link" href="{site_path("消息面")}">回到消息面 →</a>',
                unsafe_allow_html=True)
    st.stop()

# 标题卡：黑色圆角底 + 左侧红色「热点」竖标 + 标题/来源/题材
tags = detail.get("tags", []) or []
tag_html = "".join(
    f'<span class="news-tag {"hot" if i < 2 else ""}">{html.escape(str(tag))}</span>'
    for i, tag in enumerate(tags[:5])
)
meta_parts = [part for part in (detail.get("pub_text", ""), detail.get("source", "")) if part]
if detail.get("trade_date"):
    meta_parts.append(f"复盘日 {detail['trade_date']}")
summary = html.escape(str(detail.get("summary", "") or "").strip())
summary_html = f'<div class="detail-hero-summary">{summary}</div>' if summary else ""
st.markdown(
    '<div class="detail-hero">'
    '<div class="detail-hero-tag">热点</div>'
    '<div class="detail-hero-body">'
    f'<div class="detail-hero-title">{html.escape(detail["title"])}</div>'
    f'<div class="detail-hero-meta">{html.escape(" · ".join(meta_parts))}</div>'
    f'<div class="detail-hero-tags">{tag_html}</div>'
    "</div></div>"
    f"{summary_html}",
    unsafe_allow_html=True,
)

mentioned = detail.get("mentioned", []) or []
if mentioned:
    chips = []
    for item in mentioned:
        pct = item.get("pct")
        try:
            num = float(pct)
        except (TypeError, ValueError):
            num = float("nan")
        if num == num:
            color = "#ff4d4f" if num >= 0 else "#16b979"
            text = f"{item['name']} {item['code']} {num:+.2f}%"
        else:
            color = "#6c4bd8"
            text = f"{item['name']} {item['code']}"
        chips.append(color_chip(html.escape(text), color))
    st.markdown(
        '<div class="detail-mention-row"><span class="detail-mention-label">标题/摘要提及</span>'
        + "".join(chips) + "</div>",
        unsafe_allow_html=True,
    )

concepts = detail.get("concepts", []) or []

with st.container(key="detail_tabs"):
    tab = st.pills(
        "展示分类",
        list(CONCEPT_TABS),
        default=CONCEPT_TABS[0],
        selection_mode="single",
        label_visibility="collapsed",
        key="detail_tab",
    )
tab = tab or CONCEPT_TABS[0]

cards = []
if not concepts:
    cards.append(
        '<div class="concept-card"><div class="concept-empty">'
        "暂未从该快讯题材匹配到本地概念成份股，可返回消息面查看其他快讯。"
        "</div></div>"
    )
for concept in concepts:
    name = html.escape(str(concept.get("name", "")))
    stocks = (concept.get("categories") or {}).get(tab, [])
    total = int(concept.get("total", 0) or 0)
    grid = (
        stock_tiles_html(stocks, stock_url=detail_url)
        if stocks
        else f'<div class="concept-empty">「{html.escape(tab)}」分类下暂无成份股。</div>'
    )
    cards.append(
        '<div class="concept-card">'
        '<div class="concept-head">'
        f'<span class="concept-name">{name}</span>'
        f'<span class="concept-meta">成份股 {total} 只 · {html.escape(tab)} {len(stocks)} 只</span>'
        "</div>"
        f"{grid}</div>"
    )
st.markdown("".join(cards), unsafe_allow_html=True)
st.markdown('<div class="detail-tab-spacer"></div>', unsafe_allow_html=True)
