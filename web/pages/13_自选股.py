"""自选股页面：添加自选、分组筛选、行情快照、备注管理与 CSV 导出。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

st.set_page_config(page_title="自选股 · fupan_mvp", page_icon="⭐", layout="wide",
                   initial_sidebar_state="auto")

from data_pipeline.stock_kline import resolve_name, search_stocks
from data_pipeline.watchlist import (
    DEFAULT_GROUP,
    add,
    load_watchlist,
    remove,
    update_item,
)
from web.app import apply_theme, color_chip, render_sidebar
from web.components.ui import (
    download_csv, eastmoney_batch_watchlist, stock_app_links, stock_link,
)

apply_theme("watch")
st.title("自选股")
trade_date = render_sidebar()
if not trade_date:
    st.stop()

st.markdown("### 添加自选")
a1, a2, a3 = st.columns([2.2, 1.2, 1.0], vertical_alignment="bottom")
keyword = a1.text_input("搜索股票（代码或名称）", "", placeholder="例如 600519 或 贵州茅台")
group_input = a2.text_input("分组", DEFAULT_GROUP, key="watch_add_group")
hits = search_stocks(keyword, limit=8) if keyword else pd.DataFrame()
target_code, target_name = "", ""
if not hits.empty:
    options = [f"{r.name} {r.code}" for r in hits.itertuples(index=False)]
    picked = a3.selectbox("匹配结果", options, label_visibility="collapsed")
    parts = picked.rsplit(" ", 1)
    target_name, target_code = parts[0], parts[1]
elif keyword.strip().isdigit() and len(keyword.strip()) in (5, 6):
    target_code = keyword.strip().zfill(6)
    target_name = resolve_name(target_code)
if a3.button("加入自选", type="primary", use_container_width=True):
    if not target_code:
        st.warning("请先输入代码或名称，并从匹配结果中选择。")
    elif add(target_code, target_name, group_input):
        st.success(f"已加入自选：{target_name} {target_code}")
        st.rerun()
    else:
        st.info(f"{target_name} {target_code} 已在自选中。")

watch = load_watchlist(trade_date)
if watch.empty:
    st.info("暂无自选股。可在上方输入代码/名称加入，也可在个股详情页点「加入自选」。")
    st.stop()

pct = pd.to_numeric(watch["当日涨跌幅(%)"], errors="coerce")
since = pd.to_numeric(watch["加入以来(%)"], errors="coerce")
zt_count = int((watch["当日涨停"] == "涨停").sum())
c1, c2, c3, c4 = st.columns(4)
c1.metric("自选股", len(watch))
c2.metric("当日涨停", zt_count)
c3.metric("当日平均涨跌", f"{pct.mean():+.2f}%" if pct.notna().any() else "—")
c4.metric("加入以来平均", f"{since.mean():+.2f}%" if since.notna().any() else "—")
st.markdown(
    "".join(
        [
            color_chip(f"复盘日 {trade_date}", "#2f6fed"),
            color_chip(f"涨停 {zt_count} 只", "#ff4d4f"),
            color_chip(f"共 {len(watch)} 只自选", "#a855f7"),
        ]
    ),
    unsafe_allow_html=True,
)
st.caption("最新价/涨跌幅取腾讯前复权日线；当日连板、题材、龙虎榜与主力净额取本地复盘数据，「加入以来」以加入日收盘价为基准。")

groups = sorted(watch["分组"].dropna().astype(str).unique().tolist())
scope = st.pills("分组", ["全部"] + groups, default="全部", selection_mode="single",
                 label_visibility="collapsed")
view = watch if scope in ("全部", None) else watch[watch["分组"] == scope]
if view.empty:
    st.caption("该分组下暂无自选股。")
else:
    show_cols = ["代码", "名称", "分组", "最新价", "当日涨跌幅(%)", "加入以来(%)",
                 "当日涨停", "连板", "所属题材", "龙虎榜净买(亿)", "主力净额(亿)", "备注"]
    download_csv(view[show_cols], f"自选股_{trade_date}.csv", "导出自选股 CSV")
    eastmoney_batch_watchlist(
        view[show_cols], filename=f"自选股_{trade_date}.txt",
        title="把站内自选批量添加到东方财富 APP 自选",
    )
    stock_app_links(view[show_cols])
    st.dataframe(
        view[show_cols],
        use_container_width=True,
        hide_index=True,
        height=340,
        column_config={
            "最新价": st.column_config.NumberColumn(format="%.2f"),
            "当日涨跌幅(%)": st.column_config.NumberColumn(format="%+.2f%%"),
            "加入以来(%)": st.column_config.NumberColumn(format="%+.2f%%"),
            "龙虎榜净买(亿)": st.column_config.NumberColumn(format="%.2f"),
            "主力净额(亿)": st.column_config.NumberColumn(format="%.2f"),
        },
    )
    pick_options = [f"{r.名称} {r.代码}" for r in view.itertuples(index=False)]
    picked = st.selectbox("打开个股详情", pick_options, key="watch_detail_pick")
    picked_code = picked.rsplit(" ", 1)[-1]
    st.markdown(stock_link(picked_code, f"打开 {picked} 详情 →"), unsafe_allow_html=True)

with st.expander("管理自选（移除 / 分组 / 备注）"):
    all_options = [f"{r.名称} {r.代码}" for r in watch.itertuples(index=False)]
    remove_pick = st.multiselect("选择要移除的自选股", all_options, key="watch_remove_pick")
    if st.button("移除所选", disabled=not remove_pick, key="watch_remove_btn"):
        codes = [item.rsplit(" ", 1)[-1] for item in remove_pick]
        removed = remove(codes)
        st.success(f"已移除 {removed} 只自选股。")
        st.rerun()
    edit_pick = st.selectbox("选择要编辑的自选股", all_options, key="watch_edit_pick")
    edit_code = edit_pick.rsplit(" ", 1)[-1]
    edit_row = watch[watch["代码"] == edit_code].iloc[0]
    new_group = st.text_input("修改分组", str(edit_row["分组"]), key=f"watch_group_{edit_code}")
    new_note = st.text_input("修改备注", str(edit_row["备注"]), key=f"watch_note_{edit_code}")
    if st.button("保存分组/备注", key="watch_save_btn"):
        update_item(edit_code, group_name=new_group, note=new_note)
        st.success("已保存。")
        st.rerun()
