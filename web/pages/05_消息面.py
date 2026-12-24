"""消息面：多源财经快讯聚合 + 题材标签 + 榜单式展示。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st

st.set_page_config(page_title="消息面 · fupan_mvp", page_icon="📰", layout="wide", initial_sidebar_state="auto")

from data_pipeline.news import (
    extract_bullish_stocks, fetch_latest_prices, fetch_news, news_concept_map,
    rank_card_html, rank_news, with_tags,
)
from web.app import apply_theme, bar_column, color_chip
from web.components.kline_chart import render_kline
from web.components.ui import (
    download_csv, news_detail_url, stock_app_links, stock_link_column, stock_name_links,
    stock_pick_hint,
)

apply_theme("news")
st.title("消息面")
st.caption("财联社 · 东方财富 · 同花顺 · 新浪财经｜公开快讯聚合，仅作复盘参考")

if st.query_params.get("refresh") == "1":
    st.cache_data.clear()
    del st.query_params["refresh"]
    st.rerun()


@st.cache_data(ttl=600, show_spinner=False)
def load_board():
    """消息、利好个股与影响概念一次加载完成，避免二次等待。"""
    tagged = with_tags(fetch_news())
    bullish = extract_bullish_stocks(tagged, top=80)
    if not bullish.empty:
        prices = fetch_latest_prices(bullish["代码"].tolist())
        bullish["最新价"] = bullish["代码"].map(lambda c: prices.get(c, {}).get("price", float("nan")))
        bullish["涨跌幅(%)"] = bullish["代码"].map(lambda c: prices.get(c, {}).get("pct", float("nan")))
    concepts = news_concept_map(tagged, limit=4)
    return tagged, bullish, concepts


with st.spinner("正在加载消息与影响概念…"):
    news, bullish, concept_map = load_board()

if news.empty:
    st.info("暂未获取到快讯，请稍后刷新重试。")
else:
    topics = sorted({t for tags in news["tags"] for t in tags})
    col1, col2 = st.columns([2, 1])
    keyword = col1.text_input("搜索题材、概念、个股、消息", "")
    topic = col2.selectbox("题材筛选", ["全部"] + topics)
    ranked = rank_news(news, top=30, keyword=keyword, topic=topic)

    st.markdown(
        "".join(
            [
                color_chip(f"快讯 {len(news)} 条", "#2f6fed"),
                color_chip(f"题材 {len(topics)} 个", "#a855f7"),
                color_chip(f"命中 {len(ranked)} 条", "#ff4d4f"),
            ]
        ),
        unsafe_allow_html=True,
    )

    if ranked.empty:
        st.caption("没有匹配的消息，换个关键词试试。")
    else:
        st.caption("点击快讯标题或「查看成份股」进入消息详情：按涨停 / 人气 / 中军 / 高标 / 细分查看可能影响的概念成份股。")
        st.markdown(
            "".join(
                rank_card_html(
                    row,
                    i,
                    concepts=concept_map.get(str(row.get("title", ""))),
                    news_url=news_detail_url(row.get("title", "")),
                )
                for i, (_, row) in enumerate(ranked.iterrows())
            ),
            unsafe_allow_html=True,
        )

st.markdown("---")
st.markdown("### 利好个股（消息驱动）")
st.caption("从快讯标题识别股票名称 / 代码与回购、增持、中标、签约、预增等利好信号，仅作消息面梳理")
if bullish.empty:
    st.caption("当前快讯中未识别到明确的利好个股。")
else:
    b1, b2, b3 = st.columns(3)
    b1.metric("利好个股", len(bullish))
    b2.metric("最高消息分", f"{bullish['消息分'].max():.1f}")
    b3.metric("强信号", int((bullish["消息分"] >= 10).sum()))
    st.caption("行情来源：腾讯行情批量报价（按需拉取，与消息面同步缓存 10 分钟）")

    def chip_text(row) -> str:
        price = row["最新价"]
        pct = row["涨跌幅(%)"]
        try:
            tail = f" ¥{float(price):.2f} ({float(pct):+.2f}%)" if price == price else ""
        except (TypeError, ValueError):
            tail = ""
        return f"{row['名称']} {row['代码']}{tail}"

    st.markdown(
        "".join(
            color_chip(
                chip_text(row),
                ("#ff4d4f" if row["涨跌幅(%)"] >= 0 else "#16b979")
                if row["涨跌幅(%)"] == row["涨跌幅(%)"]
                else ("#ff4d4f" if row["消息分"] >= 10 else "#2f6fed"),
            )
            for _, row in bullish.head(12).iterrows()
        ),
        unsafe_allow_html=True,
    )
    show = bullish[["代码", "名称", "最新价", "涨跌幅(%)", "消息分",
                    "利好关键词", "题材", "利好标题", "时间", "来源"]]
    st.caption(stock_pick_hint())
    download_csv(show, "消息面利好个股.csv", "导出利好个股 CSV")
    stock_app_links(show)
    picked = st.dataframe(
        stock_name_links(show),
        use_container_width=True,
        hide_index=False,
        height=460,
        on_select="rerun",
        selection_mode="single-row",
        column_config={
            "代码": st.column_config.TextColumn(width="small"),
            "名称": stock_link_column("名称"),
            "最新价": st.column_config.NumberColumn("最新价", format="%.2f"),
            "涨跌幅(%)": st.column_config.NumberColumn("涨跌幅(%)", format="%.2f"),
            "消息分": bar_column("消息分", "#ff4d4f", y_max=20),
        },
    )
    if picked.selection.rows:
        stock = show.iloc[picked.selection.rows[0]]
        st.markdown(f"### {stock['名称']} · {stock['代码']} K线")
        render_kline(str(stock["代码"]), str(stock["名称"]), height=420)

st.markdown('<div class="fab"><a href="/消息面?refresh=1" title="刷新消息">↻</a></div>', unsafe_allow_html=True)
