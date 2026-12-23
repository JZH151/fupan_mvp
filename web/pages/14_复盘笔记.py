"""复盘笔记页面：按交易日与主题记录 Markdown 笔记、检索历史与导出。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

st.set_page_config(page_title="复盘笔记 · fupan_mvp", page_icon="📝", layout="wide",
                   initial_sidebar_state="auto")

from data_pipeline.notes import (
    TOPICS,
    delete_note,
    load_note,
    load_notes,
    save_note,
)
from web.app import apply_theme, color_chip, render_sidebar
from web.components.ui import download_csv

apply_theme("notes")
st.title("复盘笔记")
trade_date = render_sidebar()
if not trade_date:
    st.stop()

st.markdown(
    "".join(
        [
            color_chip(f"复盘日 {trade_date}", "#2f6fed"),
            color_chip("本地持久化 · 支持 Markdown", "#a855f7"),
            color_chip("可检索历史笔记", "#16b979"),
        ]
    ),
    unsafe_allow_html=True,
)

st.markdown("### 撰写笔记")
topic = st.pills("笔记主题", TOPICS, default=TOPICS[0], selection_mode="single")
if not topic:
    topic = TOPICS[0]
existing = load_note(trade_date, topic)
tags = st.text_input(
    "标签（逗号分隔）", value=existing.get("tags", ""),
    key=f"note_tags_{trade_date}_{topic}", placeholder="例如 高标退潮,医药轮动",
)
content = st.text_area(
    "笔记内容（支持 Markdown）", value=existing.get("content", ""), height=260,
    key=f"note_content_{trade_date}_{topic}",
    placeholder="记录今日盘面、情绪变化、操作得失与明日计划…",
)
b1, b2 = st.columns([1, 1])
if b1.button("保存笔记", type="primary", use_container_width=True):
    if save_note(trade_date, topic, content, tags):
        st.success(f"已保存 {trade_date} · {topic}")
    else:
        st.info("内容为空，已清空该主题笔记。")
if b2.button("删除该笔记", use_container_width=True, disabled=not existing,
             key="note_delete_btn"):
    delete_note(trade_date, topic)
    st.rerun()
if existing:
    st.caption(f"最近保存：{existing.get('updated_at', '—')}")

st.markdown("### 历史笔记")
h1, h2, h3 = st.columns([2, 1, 1], vertical_alignment="bottom")
search_kw = h1.text_input("检索内容 / 标签 / 主题", "", key="note_search")
only_today = h2.checkbox("仅当前复盘日", value=False, key="note_only_today")
topic_filter = h3.selectbox("主题筛选", ["全部"] + TOPICS, key="note_topic_filter")
notes = load_notes(
    trade_date if only_today else None,
    None if topic_filter == "全部" else topic_filter,
    search_kw,
)
if notes.empty:
    st.caption("暂无匹配的笔记。可在上方选择主题并保存今日复盘。")
    st.stop()

c1, c2, c3 = st.columns(3)
c1.metric("笔记篇数", len(notes))
c2.metric("覆盖交易日", notes["trade_date"].nunique())
c3.metric("最近更新", str(notes["trade_date"].iloc[0]))

preview = notes.copy()
preview["内容摘要"] = preview["content"].fillna("").astype(str).str.replace("\n", " ", regex=False).str[:60]
export_view = preview[["trade_date", "topic", "tags", "content", "内容摘要", "updated_at"]].rename(
    columns={"trade_date": "交易日", "topic": "主题", "tags": "标签",
             "content": "内容", "updated_at": "更新时间"}
)
download_csv(export_view, f"复盘笔记_{trade_date}.csv", "导出笔记 CSV")
st.dataframe(
    export_view.drop(columns=["内容"])[["交易日", "主题", "标签", "内容摘要", "更新时间"]],
    use_container_width=True, hide_index=True, height=260,
)

st.markdown("#### 预览")
options = [f"{r.trade_date} · {r.topic}" for r in notes.itertuples(index=False)]
picked = st.selectbox("选择要预览的笔记", options, key="note_preview_pick",
                      label_visibility="collapsed")
picked_date, picked_topic = picked.split(" · ", 1)
hit = notes[(notes["trade_date"] == picked_date) & (notes["topic"] == picked_topic)]
if not hit.empty:
    rec = hit.iloc[0]
    if str(rec.get("tags") or "").strip():
        st.markdown(
            "".join(
                color_chip(t.strip(), "#36d1dc")
                for t in str(rec["tags"]).split(",") if t.strip()
            ),
            unsafe_allow_html=True,
        )
    st.container(border=True).markdown(str(rec["content"] or ""))
    st.caption(f"更新时间：{rec.get('updated_at', '—')}")
