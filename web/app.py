"""Streamlit 主入口：暗色金融主题、公共侧边栏与首次初始化调度。

运行：streamlit run web/app.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 云部署 / 源码运行默认使用低限流配置；桌面 APP 会自行设置同名环境变量。
os.environ.setdefault("FUPAN_HIST_SOURCE", "tx")
os.environ.setdefault("FUPAN_FETCH_HIST_OHLC", "0")
os.environ.setdefault("FUPAN_MAX_CONCEPTS", "80")

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from data_pipeline import db
from web.components.ui import PLOTLY_CONFIG, site_path

THEME_CSS = """
<style>
  .stApp {{ background: #0b0f19; }}
  [data-testid="stSidebar"] {{ background: #0d1220; border-right: 1px solid #232b3a; }}
  [data-testid="stSidebar"] h2, [data-testid="stSidebar"] h3 {{ color: #b18cff; }}
  [data-testid="stHeader"] {{ background: #0d1220; }}
  .app-header {{
    position: sticky; top: 0; z-index: 900; display: flex; align-items: center; gap: 18px;
    background: #0d1220; border-bottom: 1px solid #232b3a; padding: 10px 22px; margin-bottom: 18px;
  }}
  .app-logo {{ font-size: 22px; font-weight: 800; font-style: italic; color: #f4f6fb; letter-spacing: 1px; }}
  .app-logo::after {{ content: '·复盘'; color: #b18cff; font-size: 15px; font-style: normal; }}
  .app-search-form {{
    flex: 1; max-width: 620px; display: flex; align-items: center; gap: 8px;
  }}
  .app-search {{
    flex: 1; min-width: 0; background: #151c2b; color: #d7dfec; border-radius: 22px;
    padding: 8px 16px; font-size: 14px; border: 1px solid #232b3a; outline: none;
  }}
  .app-search::placeholder {{ color: #6f7f96; }}
  .app-search:focus {{ border-color: #6c4bd8; }}
  .app-search-btn {{
    background: #6c4bd8; color: #fff; border: none; border-radius: 18px;
    padding: 8px 14px; font-size: 12px; font-weight: 600; cursor: pointer;
  }}
  .block-container {{ padding-top: 1.2rem; padding-bottom: 90px; max-width: 1500px; }}
  h1 {{ color: #f4f6fb; font-weight: 800; letter-spacing: 1px; }}
  h2, h3 {{ color: #e8ecf3; font-weight: 600; }}
  h3 {{ border-left: 4px solid #b18cff; padding-left: 10px; }}
  .stMetric {{
    background: #121927; border: 1px solid #232b3a; border-left: 4px solid var(--accent, #2f6fed);
    border-radius: 10px; padding: 12px 14px;
  }}
  /* 指标卡配色按列序号轮换（nth-of-type 在列容器下不生效，这里用列选择器） */
  [data-testid="stColumn"]:nth-child(5n+1) .stMetric {{ --accent: #ff4d4f; }}
  [data-testid="stColumn"]:nth-child(5n+2) .stMetric {{ --accent: #ffb020; }}
  [data-testid="stColumn"]:nth-child(5n+3) .stMetric {{ --accent: #36d1dc; }}
  [data-testid="stColumn"]:nth-child(5n+4) .stMetric {{ --accent: #a855f7; }}
  [data-testid="stColumn"]:nth-child(5n+5) .stMetric {{ --accent: #16b979; }}
  .stMetric label {{ color: #93a3bb !important; font-size: 0.82rem !important; }}
  .stMetric [data-testid="stMetricValue"] {{ color: var(--accent, #f2f5f9) !important; font-weight: 700; }}
  .chip {{ display:inline-block; padding:2px 10px; margin:2px 4px 2px 0; border-radius:999px;
           font-size:0.8rem; font-weight:600; color:#fff; background:var(--chip,#2f6fed); }}
  .rank-card {{
    display: flex; gap: 14px; align-items: flex-start; padding: 14px 16px; margin-bottom: 8px;
    background: #0e1420; border: 1px solid #1b2230; border-radius: 10px;
  }}
  .rank-card.top1 {{ background: linear-gradient(90deg, #3a3026 0%, #1a1b23 100%); border-left: 3px solid #ffb020; }}
  .rank-card.top2 {{ background: linear-gradient(90deg, #1b2a3a 0%, #141a24 100%); border-left: 3px solid #4aa3df; }}
  .rank-card.top3 {{ background: linear-gradient(90deg, #2b2135 0%, #171a24 100%); border-left: 3px solid #a855f7; }}
  .rank-num {{ min-width: 28px; text-align: center; font-size: 22px; font-weight: 800; color: #6f7f96; }}
  .top1 .rank-num {{ color: #ffcc4d; }} .top2 .rank-num {{ color: #7fc4ff; }} .top3 .rank-num {{ color: #c9a0ff; }}
  .rank-title {{ color: #f2f5f9; font-size: 15px; font-weight: 700; line-height: 1.45; }}
  .news-tag {{ display:inline-block; border:1px solid #5c6472; color:#98a3b5; border-radius:999px;
               padding:2px 9px; font-size:12px; margin:7px 6px 0 0; }}
  .news-tag.hot {{ border-color:#ff5b5b; color:#ff7676; }}
  .rank-meta {{ color:#6f7f96; font-size:11px; margin-top:7px; }}
  .rank-summary {{ color:#a9b6c9; font-size:12px; line-height:1.6; margin-top:6px; }}
  .rank-detail {{ margin-top:6px; }}
  .rank-detail summary {{ color:#8fa1ba; font-size:11.5px; cursor:pointer; list-style:none; }}
  .rank-detail summary::-webkit-details-marker {{ display:none; }}
  .rank-detail summary::after {{ content:'⌄'; margin-left:4px; }}
  .rank-detail[open] summary::after {{ content:'⌃'; }}
  .rank-detail p {{ color:#a9b6c9; font-size:12px; line-height:1.6; margin:5px 0 0; }}
  /* 消息面 → 消息详情 链接行 */
  .news-title-link {{ color: inherit !important; text-decoration: none !important; }}
  .news-title-link:hover {{ color: #8fd0ff !important; }}
  .news-affect-line {{ display:flex; flex-wrap:wrap; align-items:center; gap:8px; margin-top:7px;
                       font-size:12px; line-height:1.5; }}
  .news-affect-label {{ color:#b9a8ff; font-weight:600; }}
  .news-affect-names {{ color:#a9b6c9; }}
  .news-affect-link {{ color:#8fd0ff !important; text-decoration:none !important; margin-left:auto;
                       white-space:nowrap; font-weight:600; }}
  .news-affect-link:hover {{ color:#fff !important; }}

  /* 消息详情页：顶部返回/分享、标题卡、概念卡与四列成份股方块 */
  .st-key-detail_topbar .detail-back {{ display:inline-flex; align-items:center; height:34px; padding:0 12px;
    border-radius:999px; background:#121927; border:1px solid #232b3a; color:#d7dfec !important;
    font-size:13px; text-decoration:none !important; white-space:nowrap; }}
  .st-key-detail_topbar .detail-back:hover {{ border-color:#6c4bd8; color:#fff !important; }}
  .st-key-detail_topbar [data-testid="stColumn"] {{ min-width:0 !important; }}
  .st-key-detail_topbar [data-testid="stHorizontalBlock"] {{ align-items:center; gap:.5rem; }}
  .st-key-detail_topbar button {{ background:#121927 !important; border:1px solid #232b3a !important;
    border-radius:999px !important; color:#d7dfec !important; min-height:34px !important; height:34px;
    padding:0 12px !important; font-size:13px !important; width:100%; }}
  .st-key-detail_topbar button:hover {{ border-color:#6c4bd8 !important; color:#fff !important; }}
  .st-key-detail_topbar [data-testid="stPopover"] {{ width:100%; }}
  .detail-hero {{ display:flex; gap:14px; align-items:stretch; background:#05070d;
    border:1px solid #1b2230; border-radius:16px; padding:16px 18px; margin:8px 0 14px; }}
  .detail-hero-tag {{ flex:none; align-self:flex-start; display:flex; align-items:center;
    justify-content:center; writing-mode:vertical-rl; letter-spacing:3px;
    background:linear-gradient(180deg,#ff5b5b,#d92d2d); color:#fff; font-size:12px; font-weight:700;
    border-radius:8px; padding:10px 7px; }}
  .detail-hero-body {{ flex:1; min-width:0; }}
  .detail-hero-title {{ color:#f4f6fb; font-size:19px; font-weight:800; line-height:1.5; }}
  .detail-hero-meta {{ color:#7c8aa0; font-size:11.5px; margin-top:8px; }}
  .detail-hero-summary {{ color:#a9b6c9; font-size:12.5px; line-height:1.7; margin:-4px 0 14px;
    padding:0 4px; }}
  .detail-hero-tags {{ margin-top:2px; }}
  .detail-mention-row {{ display:flex; flex-wrap:wrap; align-items:center; gap:6px; margin:-4px 0 12px; }}
  .detail-mention-label {{ color:#8b9ab3; font-size:11.5px; }}
  .concept-card {{ background:#0e1420; border:1px solid #1b2230; border-radius:14px;
    padding:12px 14px; margin-bottom:10px; }}
  .concept-head {{ display:flex; align-items:center; justify-content:space-between; gap:10px;
    margin-bottom:10px; }}
  .concept-name {{ color:#eef2f9; font-size:15px; font-weight:700; }}
  .concept-name::before {{ content:''; display:inline-block; width:3px; height:13px; margin-right:7px;
    border-radius:2px; background:#b18cff; vertical-align:-2px; }}
  .concept-meta {{ color:#7c8aa0; font-size:11px; white-space:nowrap; }}
  .concept-empty {{ color:#6f7f96; font-size:12px; padding:14px 4px; }}
  .stock-grid {{ display:grid; grid-template-columns:repeat(4, minmax(0,1fr)); gap:8px; }}
  .stock-tile {{ position:relative; display:flex; flex-direction:column; align-items:center; gap:3px;
    padding:9px 4px 8px; background:#131c2c; border:1px solid #1e2a3e; border-radius:10px;
    text-decoration:none !important; min-width:0; }}
  .stock-tile:hover {{ border-color:#6c4bd8; background:#172133; }}
  .tile-name {{ color:#eef2f9; font-size:13px; font-weight:700; max-width:100%; overflow:hidden;
    text-overflow:ellipsis; white-space:nowrap; }}
  .tile-pct {{ font-size:12.5px; font-weight:700; }}
  .tile-code {{ color:#6f7f96; font-size:10px; }}
  .tile-badge {{ position:absolute; top:-6px; right:-4px; padding:1px 6px; border-radius:999px;
    font-size:9.5px; font-weight:700; line-height:1.4; white-space:nowrap; }}
  .tile-badge.zt {{ background:#ff4d4f; color:#fff; }}
  .tile-badge.vol {{ background:#1e6bff; color:#fff; }}
  .tile-badge.mv {{ background:#7a5cff; color:#fff; }}
  .detail-tab-spacer {{ height:86px; }}
  .st-key-detail_tabs {{ position:fixed; left:0; right:0; bottom:64px; z-index:999;
    background:#0d1220; border-top:1px solid #232b3a; padding:6px 10px; }}
  .st-key-detail_tabs [data-testid="stButtonGroup"],
  .st-key-detail_tabs [data-testid="stPills"] {{ width:100%; justify-content:center;
    gap:6px; flex-wrap:nowrap; }}
  .st-key-detail_tabs button {{ border-radius:999px !important; font-size:13px !important;
    padding:5px 14px !important; min-height:34px; }}
  .bottom-nav {{
    position: fixed; bottom: 0; left: 0; right: 0; height: 64px; z-index: 1000;
    display: flex; justify-content: space-around; align-items: center;
    background: #0d1220; border-top: 1px solid #232b3a;
  }}
  .bottom-nav a {{ color:#7c8aa0; text-decoration:none; font-size:11px; text-align:center; min-width:60px; }}
  .bottom-nav a.active {{ color:#b18cff; font-weight:700; }}
  .bottom-nav .ico {{ display:block; font-size:20px; line-height:1.4; }}
  .fab {{ position:fixed; right:24px; bottom:84px; z-index:1001; }}
  .fab a {{ display:inline-flex; width:52px; height:52px; border-radius:50%; align-items:center; justify-content:center;
            background:linear-gradient(145deg,#8a6cf5,#5f4bd8); color:#fff; font-size:24px; text-decoration:none;
            box-shadow:0 6px 18px rgba(0,0,0,0.45); }}
  /* 胶囊筛选（题材标签 / 概念筛选） */
  .pill-row {{ display: flex; flex-wrap: wrap; gap: 6px; margin: 4px 0 12px; }}
  .pill {{ display: inline-block; padding: 4px 11px; border-radius: 999px; font-size: 12px;
           color: #cfd6e4; border: 1px solid #2b3446; background: #131c2c; white-space: nowrap; }}
  .pill.active {{ color: #fff; border-color: var(--pill, #6c4bd8); background: var(--pill, #6c4bd8); }}

  /* 跨日对比表：题材轮动矩阵 / 连板梯队 */
  .table-wrap {{ overflow-x: auto; margin: 6px 0 14px; border: 1px solid #1d2637;
                 border-radius: 12px; background: #0d1524; }}
  table.grid-table {{ border-collapse: collapse; width: 100%; font-size: 12.5px; min-width: 500px; }}
  table.grid-table th {{ background: #111a2a; color: #8b9ab3; font-weight: 600; padding: 7px 6px;
                         text-align: center; border-bottom: 1px solid #1d2637; white-space: nowrap; }}
  table.grid-table td {{ padding: 6px; text-align: center; border-bottom: 1px solid #16202f;
                         color: #d7dfec; vertical-align: middle; }}
  table.grid-table tbody tr:last-child td {{ border-bottom: none; }}
  table.grid-table td.today, table.grid-table th.today {{ background: #141f31; }}
  table.grid-table th.today {{ color: #b18cff; }}
  table.grid-table td.hot {{ background: rgba(255,77,79,0.10); }}
  table.grid-table td.warm {{ background: rgba(255,176,32,0.08); }}
  .rank-col {{ width: 34px; color: #7c8aa0; font-size: 11px; }}
  .stock-link {{ color: #8fd0ff !important; text-decoration: none !important;
                 border-bottom: 1px dotted #4aa3df; }}
  .stock-link:hover {{ color: #fff !important; border-bottom-style: solid; }}
  .ext-links {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center;
                margin: 4px 0 10px; font-size: 12.5px; line-height: 1.6; }}
  .ext-links a {{ display: inline-flex; align-items: center; padding: 4px 12px;
                  border: 1px solid #2b5172 !important; border-radius: 999px;
                  background: #122033; }}
  .ext-links a:hover {{ color: #fff !important; border-color: #4aa3df !important; }}
  .ext-links a.ext-fallback {{ color: #9fb0c8 !important; background: #101a2a;
                               border-color: #2b3547 !important; font-size: 12px; }}
  /* 手机端表格上方直跳东财 App 的股票胶囊条 */
  .stock-app-bar {{ display: flex; flex-wrap: nowrap; align-items: center; gap: 8px;
                    overflow-x: auto; padding: 2px 0 8px; -webkit-overflow-scrolling: touch; }}
  .stock-app-bar::-webkit-scrollbar {{ height: 4px; }}
  .stock-app-bar-label {{ flex: none; color: #ffb020; font-size: 12px; font-weight: 700;
                          white-space: nowrap; }}
  .stock-app-chip {{ flex: none; display: inline-flex; align-items: center; min-height: 38px;
                     padding: 7px 15px; border-radius: 999px; background: #122033;
                     border: 1px solid #2b5172 !important; color: #8fd0ff !important;
                     font-size: 13.5px; font-weight: 700; white-space: nowrap;
                     text-decoration: none !important; }}
  .stock-app-chip:active, .stock-app-chip:hover {{ color: #fff !important;
                                                  border-color: #4aa3df !important;
                                                  background: #172a44; }}
  .stock-app-tip {{ margin: -2px 0 10px; color: #9aa9bf; font-size: 11.5px;
                    line-height: 1.55; }}
  .stock-app-tip b {{ color: #ffb020; font-weight: 700; }}
  /* 手机端股票表格：名称列是主文档真实锚点，滚动区域内固定表头并放大点击区域 */
  .stock-table-wrap {{ overflow: auto; -webkit-overflow-scrolling: touch; }}
  .stock-table-wrap thead th {{ position: sticky; top: 0; z-index: 1; }}
  table.grid-table.stock-table {{ min-width: 0; width: max-content; }}
  table.grid-table.stock-table th, table.grid-table.stock-table td {{ white-space: nowrap;
                                                                      padding: 7px 8px; }}
  table.grid-table.stock-table td.name-col {{ padding: 4px 6px; }}
  table.grid-table.stock-table td.name-col .stock-link {{ display: inline-block; padding: 7px 10px;
    border-bottom: none; border-radius: 8px; background: #122033; color: #8fd0ff !important;
    font-weight: 700; font-size: 13px; }}
  table.grid-table.stock-table td.name-col .stock-link:active,
  table.grid-table.stock-table td.name-col .stock-link:hover {{ background: #172a44;
    color: #fff !important; }}
  .cell-name {{ font-weight: 700; color: #eef2f9; font-size: 12.5px; line-height: 1.3; }}
  .cell-meta {{ font-size: 10.5px; color: #8b9ab3; margin-top: 2px; }}
  .cell-code {{ font-size: 10px; color: #6b7a92; }}
  .up {{ color: #ff5b5b; }} .down {{ color: #4bd18a; }}
  .flat {{ color: #9aa7bb; }} .muted {{ color: #5f6d84; }}
  .lb {{ display: inline-block; padding: 1px 7px; border-radius: 6px; font-size: 11px; font-weight: 700; }}
  .lb.first {{ color: #9aa7bb; background: #1a2434; }}
  .lb.mid {{ color: #ffd28a; background: rgba(255,176,32,0.14); }}
  .lb.strong {{ color: #ff8a8a; background: rgba(255,77,79,0.16); }}
  .name-col {{ text-align: left !important; white-space: nowrap; }}
  .reason-col {{ text-align: left !important; min-width: 150px; font-size: 11px; color: #a9b6c9; }}
  .mini-tag {{ display: inline-block; margin: 3px 4px 0 0; padding: 1px 6px; border-radius: 4px;
               background: #16202f; border: 1px solid #223047; color: #8fa1ba; font-size: 10px; }}

  /* 资金条形榜 */
  .bar-list {{ border: 1px solid #1d2637; border-radius: 12px; background: #0d1524; padding: 8px 12px; }}
  .bar-row {{ display: flex; align-items: center; gap: 10px; padding: 7px 0;
              border-bottom: 1px dashed #16202f; }}
  .bar-row:last-child {{ border-bottom: none; }}
  .bar-rank {{ width: 18px; color: #6b7a92; font-size: 11px; text-align: right; }}
  .bar-body {{ flex: 1; min-width: 0; }}
  .bar-label {{ font-size: 12.5px; color: #e3e9f3; display: flex; align-items: center;
                gap: 6px; flex-wrap: wrap; }}
  .bar-sub {{ color: #72809a; font-size: 10.5px; }}
  .bar-badge {{ padding: 0 5px; border-radius: 4px; background: var(--badge, #6c4bd8);
                color: #fff; font-size: 10px; }}
  .bar-track {{ height: 8px; margin-top: 4px; border-radius: 6px; background: #16202f; overflow: hidden; }}
  .bar-fill {{ height: 100%; border-radius: 6px; }}
  .bar-value {{ min-width: 76px; text-align: right; font-size: 12px; font-weight: 700; color: #ffb020; }}

  /* 我的 · 页面入口卡片 */
  .entry-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(190px, 1fr));
                 gap: 8px; margin: 8px 0 16px; }}
  .entry-card {{ display: flex; align-items: center; gap: 10px; padding: 11px 13px;
                 background: #101a2a; border: 1px solid #1d2637; border-radius: 10px;
                 text-decoration: none !important; }}
  .entry-card:hover {{ border-color: #3a4661; }}
  .entry-card .ico {{ font-size: 20px; }}
  .entry-body {{ display: flex; flex-direction: column; line-height: 1.35; }}
  .entry-body b {{ color: #eef2f9; font-size: 13.5px; }}
  .entry-body i {{ color: #7c8aa0; font-size: 10.5px; font-style: normal; }}

  .stDataFrame {{ border: 1px solid #232b3a; border-radius: 10px; }}
  hr {{ border-color: #232b3a; }}
  ::-webkit-scrollbar {{ width: 9px; height: 9px; }}
  ::-webkit-scrollbar-track {{ background: #0b0f19; }}
  ::-webkit-scrollbar-thumb {{ background: linear-gradient(#2f6fed, #a855f7); border-radius: 6px; }}

  /* 手机窄屏适配：压缩留白、榜单卡片与底部导航，表格允许横向滑动 */
  @media (max-width: 768px) {{
    .block-container {{ padding: 0.3rem 0.7rem 80px !important; }}
    .app-header {{ display: none !important; }}
    .app-logo {{ font-size: 18px; }}
    .app-search-form {{ display: none; }}
    h1 {{ font-size: 1.15rem !important; margin-top: 0.3rem !important; text-align: center; }}
    h3 {{ font-size: 1.05rem !important; border-left-width: 3px; padding-left: 7px; }}
    .pill-row {{ flex-wrap: nowrap; overflow-x: auto; padding-bottom: 4px; }}
    .pill {{ font-size: 11px; padding: 3px 9px; }}
    /* 日期胶囊与同步按钮保持同一行 */
    [data-testid="stHorizontalBlock"]:has(button[data-variant="pills"]) > [data-testid="stColumn"] {{
      min-width: 0 !important;
    }}
    table.grid-table {{ font-size: 11px; min-width: 0; width: 100%; }}
    table.grid-table th {{ padding: 5px 3px; }}
    table.grid-table td {{ padding: 4px 3px; }}
    table.grid-table.ladder {{ table-layout: fixed; }}
    table.grid-table.ladder .name-col {{ width: 68px; }}
    table.grid-table.ladder th:not(.name-col):not(.reason-col) {{ width: 52px; }}
    table.grid-table.ladder .reason-col {{ min-width: 0; font-size: 10px; }}
    .cell-name {{ font-size: 11.5px; }}
    .cell-meta {{ font-size: 9.5px; }}
    .cell-code {{ display: none; }}
    .lb {{ font-size: 10px; padding: 1px 4px; }}
    .mini-tag {{ font-size: 9px; padding: 0 4px; }}
    .entry-grid {{ grid-template-columns: repeat(2, 1fr) !important; gap: 6px; }}
    .entry-card {{ padding: 9px 10px; }}
    .entry-body b {{ font-size: 12.5px; }}
    .entry-body i {{ display: none; }}
    .reason-col {{ min-width: 96px; font-size: 10.5px; }}
    .bar-value {{ min-width: 62px; font-size: 11.5px; }}
    .bar-label {{ font-size: 12px; }}
    .stock-app-bar {{ gap: 6px; padding-bottom: 6px; }}
    .stock-app-bar-label {{ font-size: 11px; }}
    .stock-app-chip {{ min-height: 38px; padding: 7px 13px; font-size: 13px; }}
    .stock-app-tip {{ font-size: 11px; margin-bottom: 8px; }}
    table.grid-table.stock-table {{ width: max-content; font-size: 11.5px; }}
    table.grid-table.stock-table th, table.grid-table.stock-table td {{ padding: 6px 6px; }}
    table.grid-table.stock-table td.name-col .stock-link {{ padding: 8px 11px; font-size: 13.5px; }}
    .rank-card {{ padding: 10px 11px; gap: 8px; margin-bottom: 6px; }}
    .rank-num {{ min-width: 22px; font-size: 18px; }}
    .rank-title {{ font-size: 13px; }}
    .news-tag {{ font-size: 11px; padding: 2px 7px; margin-top: 5px; }}
    .news-affect-line {{ font-size: 11px; gap: 5px; }}
    .news-affect-link {{ margin-left: 0; }}
    .st-key-detail_topbar .detail-back {{ height: 32px; padding: 0 10px; font-size: 12px; }}
    .st-key-detail_topbar button {{ height: 32px !important; min-height: 32px !important;
                                    padding: 0 10px !important; font-size: 12px !important; }}
    .detail-hero {{ padding: 12px; gap: 10px; border-radius: 12px; }}
    .detail-hero-tag {{ font-size: 11px; padding: 8px 5px; letter-spacing: 2px; }}
    .detail-hero-title {{ font-size: 15.5px; }}
    .detail-hero-summary {{ font-size: 11.5px; }}
    .concept-card {{ padding: 10px; }}
    .concept-name {{ font-size: 13.5px; }}
    .concept-meta {{ font-size: 10px; }}
    .stock-grid {{ gap: 5px; }}
    .stock-tile {{ padding: 7px 2px 6px; border-radius: 8px; }}
    .tile-name {{ font-size: 11.5px; }}
    .tile-pct {{ font-size: 11px; }}
    .tile-code {{ display: none; }}
    .tile-badge {{ font-size: 8.5px; padding: 0 4px; top: -5px; right: -2px; }}
    .detail-tab-spacer {{ height: 92px; }}
    .st-key-detail_tabs {{ padding: 5px 6px; }}
    .st-key-detail_tabs button {{ font-size: 11.5px !important; padding: 4px 8px !important;
                                  flex: 1 1 0; }}
    .rank-meta {{ font-size: 10px; }}
    .chip {{ font-size: 0.72rem; padding: 2px 8px; margin: 2px 3px 2px 0; }}
    /* 指标卡压缩，横向等分排布，避免大字号挤成几屏 */
    [data-testid="stHorizontalBlock"]:has(.stMetric) {{
      display: grid !important;
      grid-template-columns: repeat(auto-fit, minmax(84px, 1fr)) !important;
      gap: 6px !important;
    }}
    [data-testid="stHorizontalBlock"]:has(.stMetric) > [data-testid="stColumn"] {{
      width: auto !important; min-width: 0 !important; flex: none !important;
    }}
    /* 四个指标时用 2×2，避免窄卡片把名称截断 */
    [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"]:nth-child(4):last-child),
    [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"]:nth-child(5):last-child) {{
      grid-template-columns: repeat(2, 1fr) !important;
    }}
    .stMetric {{ padding: 8px 9px !important; }}
    .stMetric label {{ font-size: 0.68rem !important; white-space: normal !important;
                       overflow: visible !important; text-overflow: clip !important; }}
    .stMetric [data-testid="stMetricValue"] {{ font-size: 1.16rem !important;
                                               overflow: visible !important; text-overflow: clip !important; }}
    [data-testid="stHorizontalBlock"] {{ flex-wrap: wrap; gap: 0.35rem; }}
    [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {{ min-width: 46%; }}
    .stDataFrame {{ font-size: 11px; overflow-x: auto; max-height: 340px; }}
    .bottom-nav {{ height: 64px; bottom: 0; z-index: 9999; }}
    .bottom-nav a {{ font-size: 9.5px; min-width: 15%; padding: 0 2px; }}
    .bottom-nav .ico {{ font-size: 17px; }}
    .fab {{ right: 12px; bottom: 76px; z-index: 9998; }}
    .fab a {{ width: 44px; height: 44px; font-size: 20px; }}
    /* 隐藏云端 Deploy 等外部按钮，保留侧边栏汉堡菜单 */
    header a[href*="github"], header button[data-testid="stHeaderButton"],
    [data-testid="stAppDeployButton"] {{ display: none !important; }}
    /* 图表在手机上降低高度 */
    .js-plotly-plot .plotly {{ max-height: 340px !important; }}
    /* 表格横向滑动提示 */
    [data-testid="stDataFrame"]::after {{
      content: '← 左右滑动查看完整表格 →'; display: block; text-align: center;
      color: #6f7f96; font-size: 10px; padding: 4px 0;
    }}
  }}
</style>
"""


NAV_ITEMS = [
    ("news", "📰", "消息面", "/消息面"),
    ("sector", "🔄", "题材轮动", "/题材轮动"),
    ("bigdata", "📊", "大数据", "/大数据"),
    ("tier", "🪜", "连板梯队", "/连板梯队"),
    ("sentiment", "🌡️", "情绪", "/情绪周期"),
    ("picker", "🎯", "选股", "/自动选股"),
    ("me", "👤", "我", "/我的"),
]


def apply_theme(current: str = "") -> None:
    """注入消息面榜单风格主题，并渲染顶部搜索头与底部导航。"""
    # THEME_CSS 以 {{ }} 书写以便未来做格式化占位，注入前还原为合法 CSS 花括号。
    st.markdown(THEME_CSS.replace("{{", "{").replace("}}", "}"), unsafe_allow_html=True)
    st.markdown(
        '<div class="app-header"><div class="app-logo">复盘盒子</div>'
        f'<form class="app-search-form" action="{site_path("")}" method="get">'
        '<input class="app-search" type="search" name="q" placeholder="🔍 搜索题材、概念、个股、消息" />'
        '<button class="app-search-btn" type="submit">搜索</button></form></div>',
        unsafe_allow_html=True,
    )
    links = "".join(
        f'<a class="{"active" if key == current else ""}" href="{site_path(href)}">'
        f'<span class="ico">{icon}</span>{label}</a>'
        for key, icon, label, href in NAV_ITEMS
    )
    st.markdown(f'<div class="bottom-nav">{links}</div>', unsafe_allow_html=True)


def bar_column(label: str, color: str = "#ff4d4f", y_max: float | None = None):
    """数值列内嵌彩色迷你条形图；旧版 Streamlit 自动退化为普通数值列。"""
    cls = getattr(st.column_config, "BarChartColumn", None)
    if cls is None:
        return st.column_config.NumberColumn(label)
    kwargs = {"label": label, "color": color, "y_min": 0}
    if y_max is not None:
        kwargs["y_max"] = y_max
    return cls(**kwargs)


def progress_column(label: str, color: str = "#ffb020", max_value: float = 100):
    """数值列内嵌彩色进度条；旧版 Streamlit 自动退化为普通数值列。"""
    cls = getattr(st.column_config, "ProgressColumn", None)
    if cls is None:
        return st.column_config.NumberColumn(label)
    return cls(label, format="%.1f%%", min_value=0, max_value=max_value, color=color)


def color_chip(text: str, color: str) -> str:
    """生成一个彩色标签的 HTML 片段。"""
    return f'<span class="chip" style="--chip:{color}">{text}</span>'


@st.cache_data(ttl=1800, show_spinner=False)
def auto_refresh() -> dict:
    """打开应用时低频检查最新交易日；30 分钟内页面切换不重复联网。

    将 AkShare 数据拉取模块延迟到检查时导入，避免仅加载首页模块就初始化
    全套行情依赖。情绪历史仅在数据更新或计算口径升级时补算。
    """
    from data_pipeline.fetch_daily import initialize, refresh_latest

    dates = db.get_available_dates()
    had_data = bool(dates)
    if not dates:
        result = initialize()
    else:
        try:
            result = refresh_latest(days=1, force=False)
        except Exception as exc:  # noqa: BLE001 - 联网失败时沿用本地数据
            result = {
                "updated": False, "latest": dates[0], "dates": dates,
                "errors": [f"自动检查最新交易日失败：{exc}"],
            }
    try:
        from data_pipeline.market_data import refresh_market_data

        if result.get("updated"):
            refresh_market_data()
    except Exception:  # noqa: BLE001 - 市场数据缺失不应阻断页面
        pass
    try:
        from data_pipeline.sentiment import compute_all_sentiment

        if (not had_data) or result.get("updated") or db.get_meta("sentiment_version") != "2":
            compute_all_sentiment()
    except Exception:  # noqa: BLE001 - 情绪指标缺失不应阻断页面
        pass
    return result


def ensure_metrics(trade_date: str) -> None:
    """保证指定日期的派生指标已计算（直接打开子页面时也能用）。"""
    if db.read_table("limit_up", trade_date).empty and not db.read_table("zt_pool", trade_date).empty:
        from data_pipeline.limit_up import compute_limit_up

        compute_limit_up(trade_date)
    if db.read_table("sector_heat", trade_date).empty and not db.read_table("limit_up", trade_date).empty:
        from data_pipeline.sector_heat import compute_sector_heat

        compute_sector_heat(trade_date)
    if db.read_table("board_tier", trade_date).empty and not db.read_table("limit_up", trade_date).empty:
        from data_pipeline.board_tier import compute_board_tier

        compute_board_tier(trade_date)


def sync_latest_data() -> None:
    """拉取最新交易日并强制把复盘日切到最新，避免刷新后仍停留在旧日期。"""
    try:
        with st.spinner("正在同步最新交易日…"):
            info = refresh_latest(days=1, force=True)
        latest = db.get_available_dates()[0]
        message = f"同步完成，复盘日已切换到 {latest}"
        errors = info.get("errors") if isinstance(info, dict) else None
        if errors:
            message += f"；复盘数据告警：{str(errors)[:120]}"
        from data_pipeline.market_data import refresh_market_data

        market = refresh_market_data()
        if market.get("errors"):
            message += f"；市场数据告警：{str(market['errors'])[:120]}"
        else:
            message += "；指数/宽度/情绪已更新"
    except Exception as exc:  # noqa: BLE001
        message = f"同步失败：{exc}"
    auto_refresh.clear()
    st.cache_data.clear()
    st.session_state["sync_message"] = message
    st.query_params["date"] = db.get_available_dates()[0]
    st.rerun()


def render_sidebar() -> str | None:
    """渲染交易日期控制与侧边栏，返回选中的交易日期。"""
    refresh_info: dict = {}
    try:
        with st.spinner("正在检查最新交易日…"):
            refresh_info = auto_refresh()
    except Exception as exc:  # noqa: BLE001
        st.sidebar.error(f"数据检查失败：{exc}")

    dates = db.get_available_dates()
    if not dates:
        st.sidebar.warning("数据库暂无交易日数据，请点击下方按钮重试。")
        if st.sidebar.button("立即初始化"):
            sync_latest_data()
        return None

    latest = dates[0]
    param_date = str(st.query_params.get("date", ""))
    # 自动同步到新交易日时只强制跳转一次；之后尊重用户手动选择的历史日期
    jump_key = f"auto_refresh_jumped:{refresh_info.get('latest', '')}"
    if refresh_info.get("updated") and not st.session_state.get(jump_key):
        param_date = latest
        st.session_state[jump_key] = True
        st.session_state["auto_refresh_note"] = f"已自动刷新到最新交易日 {latest}"
    elif param_date not in dates:
        param_date = latest
    selected = param_date
    st.session_state["trade_date"] = selected
    st.query_params["date"] = selected
    ensure_metrics(selected)
    auto_note = st.session_state.pop("auto_refresh_note", "")
    if auto_note:
        st.caption(auto_note)
    refresh_errors = refresh_info.get("errors") or []
    if refresh_errors:
        st.sidebar.caption(f"自动同步告警：{str(refresh_errors)[:120]}")

    # 主区域日期条：手机端侧边栏收起时也能直接切换交易日
    recent = list(dict.fromkeys([selected] + dates[:3]))[:3]
    options = sorted(recent)
    stale = f"（最新 {latest[5:]}）" if selected != latest else ""
    picker, action = st.columns([4, 1], vertical_alignment="center")
    with picker:
        st.caption(f"复盘日 {stale}" if stale else "复盘日")
        chosen = st.pills(
            "复盘日", options, format_func=lambda d: d[5:],
            default=selected if selected in options else options[0],
            selection_mode="single", label_visibility="collapsed",
        )
        if chosen and chosen != selected:
            st.query_params["date"] = chosen
            st.rerun()
    with action:
        if st.button("↻ 同步", use_container_width=True, help="联网拉取最新交易日并自动切换"):
            sync_latest_data()
    sync_msg = st.session_state.pop("sync_message", "")
    if sync_msg:
        st.caption(sync_msg)

    st.sidebar.markdown("---")
    st.sidebar.markdown("### 导航")
    st.sidebar.markdown(
        "".join(
            [
                color_chip("消息面", "#2f6fed"), color_chip("情绪周期", "#16b979"),
                color_chip("题材轮动", "#a855f7"), color_chip("大数据", "#ffb020"),
                color_chip("连板梯队", "#ff4d4f"), color_chip("昨涨停表现", "#ff7a45"),
                color_chip("历史回测", "#36d1dc"),
                color_chip("自动选股", "#ff7a45"),
                color_chip("盘中选股", "#ff4d4f"),
                color_chip("涨停回调", "#36d1dc"),
                color_chip("自选股", "#ffb020"),
                color_chip("复盘笔记", "#16b979"),
                color_chip("多股对比", "#2f6fed"),
                color_chip("自定义看板", "#a855f7"),
            ]
        ),
        unsafe_allow_html=True,
    )
    st.sidebar.caption("也可使用页面左上角菜单切换。")
    sidebar_pick = st.sidebar.selectbox("更多交易日", dates, index=dates.index(selected))
    if sidebar_pick != selected:
        st.query_params["date"] = sidebar_pick
        st.rerun()
    st.sidebar.markdown("---")
    st.sidebar.caption(
        f"最新交易日：{latest}\n"
        f"最后刷新：{db.get_meta('last_refreshed_at') or db.get_meta('initialized_at') or '—'}\n"
        f"交易日：{len(dates)} 天"
    )
    errors = db.get_meta("last_init_errors", "")
    if errors:
        with st.sidebar.expander("最近刷新告警"):
            st.caption(errors)

    c1, c2 = st.sidebar.columns(2)
    if c1.button("刷新最新", use_container_width=True):
        sync_latest_data()
    if c2.button("回到最新", use_container_width=True):
        st.query_params["date"] = latest
        st.rerun()
    if st.sidebar.button("全量重建（5日）", use_container_width=True):
        with st.spinner("正在全量重建最近 5 个交易日…"):
            from data_pipeline.fetch_daily import initialize
            initialize(force=True)
        auto_refresh.clear()
        st.cache_data.clear()
        st.query_params["date"] = db.get_available_dates()[0]
        st.rerun()
    return selected


def _overview(date: str) -> None:
    limit_up = db.read_table("limit_up", date)
    tier = db.read_table("board_tier", date)
    heat = db.read_table("sector_heat", date)
    promotion = db.read_table("promotion", date)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("涨停家数", len(limit_up))
    c2.metric("最高连板", int(tier["lianban"].max()) if not tier.empty else 0)
    c3.metric("活跃题材", len(heat[heat["zt_count"] > 0]) if not heat.empty else 0)
    c4.metric("首板晋级率", f"{float(promotion.iloc[0]['rate']) * 100:.1f}%"
              if not promotion.empty and promotion.iloc[0]["rate"] == promotion.iloc[0]["rate"] else "—")

    st.markdown(
        "".join(
            [
                color_chip(f"复盘日 {date}", "#2f6fed"),
                color_chip(f"封板资金 Top · {int(limit_up['is_yizi'].sum()) if not limit_up.empty else 0} 只一字", "#ff4d4f"),
                color_chip(f"题材 {len(heat[heat['zt_count'] > 0]) if not heat.empty else 0} 个活跃", "#a855f7"),
            ]
        ),
        unsafe_allow_html=True,
    )

    from data_pipeline.sentiment import PHASE_COLORS, load_sentiment

    try:
        sentiment = load_sentiment(date)
    except Exception:  # noqa: BLE001 - 情绪指标失败不影响总览
        sentiment = {}
    if sentiment:
        phase = str(sentiment.get("phase") or "—")
        premium = sentiment.get("premium_rate")
        if premium is not None and pd.notna(premium):
            earn_label = f"昨涨停溢价 {float(premium) * 100:+.2f}%"
            earn_color = "#ff5b5b" if float(premium) > 0 else "#16b979"
        else:
            earn_label = f"连板延续 {(float(sentiment.get('continuity_rate') or 0) * 100):.1f}%"
            earn_color = "#16b979"
        st.markdown(
            "".join(
                [
                    color_chip(
                        f"情绪温度 {float(sentiment.get('sentiment_score') or 0):.0f} · {phase}",
                        PHASE_COLORS.get(phase, "#a855f7"),
                    ),
                    color_chip(earn_label, earn_color),
                    color_chip(
                        f"炸板率 {(float(sentiment.get('break_rate') or 0) * 100):.1f}%",
                        "#ff4d4f",
                    ),
                ]
            ),
            unsafe_allow_html=True,
        )

    st.markdown("### 近期市场温度")
    dates = sorted(db.get_available_dates())[-15:]
    zt_counts, max_tiers = [], []
    if dates:
        placeholders = ",".join("?" for _ in dates)
        history = db.query(
            "WITH selected(trade_date) AS (VALUES "
            + ",".join("(?)" for _ in dates)
            + ") "
            "SELECT selected.trade_date, "
            "(SELECT COUNT(*) FROM limit_up lu WHERE lu.trade_date = selected.trade_date) AS zt_count, "
            "COALESCE((SELECT MAX(bt.lianban) FROM board_tier bt "
            "WHERE bt.trade_date = selected.trade_date), 0) AS max_lianban "
            "FROM selected ORDER BY selected.trade_date",
            tuple(dates),
        )
        zt_counts = history["zt_count"].astype(int).tolist()
        max_tiers = history["max_lianban"].astype(int).tolist()
    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            x=dates, y=zt_counts, name="涨停家数",
            marker=dict(
                color=zt_counts,
                colorscale=[[0, "#2f6fed"], [0.45, "#a855f7"], [1, "#ff4d4f"]],
                showscale=False,
                line=dict(color="#ffffff", width=0.4),
            ),
        )
    )
    fig.add_trace(
        go.Scatter(
            x=dates, y=max_tiers, name="最高连板", yaxis="y2",
            mode="lines+markers",
            line=dict(color="#36d1dc", width=3),
            marker=dict(size=9, color="#ffb020", line=dict(color="#0e1117", width=1)),
        )
    )
    fig.update_layout(
        template="plotly_dark", height=320, paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="#0e1117", margin=dict(l=34, r=34, t=46, b=46),
        legend=dict(orientation="h", yanchor="bottom", y=1.0, x=0),
        yaxis=dict(title="家数", gridcolor="#232a35"),
        xaxis=dict(tickformat="%m-%d", nticks=8, gridcolor="#1b2230"),
        yaxis2=dict(title="连板", overlaying="y", side="right", showgrid=False),
    )
    st.plotly_chart(fig, use_container_width=True, config=PLOTLY_CONFIG)

    from data_pipeline.sentiment import sentiment_history

    try:
        senti = sentiment_history().tail(15)
    except Exception:  # noqa: BLE001
        senti = pd.DataFrame()
    if not senti.empty:
        st.markdown("### 情绪温度曲线")
        sfig = go.Figure()
        sfig.add_trace(
            go.Scatter(
                x=senti["trade_date"], y=senti["sentiment_score"],
                mode="lines+markers", name="温度分",
                line=dict(color="#b18cff", width=3), marker=dict(size=8, color="#ffb020"),
                fill="tozeroy", fillcolor="rgba(177,140,255,0.10)",
            )
        )
        sfig.update_layout(
            template="plotly_dark", height=180, paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="#0e1117", margin=dict(l=20, r=20, t=12, b=30),
            yaxis=dict(title="温度", range=[0, 100], gridcolor="#232a35"),
            xaxis=dict(tickformat="%m-%d", gridcolor="#1b2230"),
            showlegend=False,
        )
        st.plotly_chart(sfig, use_container_width=True, config=PLOTLY_CONFIG)


@st.cache_data(ttl=600, show_spinner=False)
def _search_news_cache() -> pd.DataFrame:
    from data_pipeline.news import fetch_news

    return fetch_news()


def _global_search(q: str) -> None:
    """全局搜索：题材、个股、快讯三类结果直接跳转到对应页面。"""
    import html
    from urllib.parse import quote

    from web.components.ui import detail_url

    q = str(q or "").strip()
    if not q:
        return
    st.markdown(f"### 搜索「{html.escape(q)}」")
    if st.button("清除搜索"):
        if "q" in st.query_params:
            del st.query_params["q"]
        st.rerun()
    dates = db.get_available_dates()
    latest = dates[0] if dates else ""
    found = False

    board_cards = []
    if latest:
        heat = db.read_table("sector_heat", latest)
        if not heat.empty:
            hit = heat[heat["board_name"].astype(str).str.contains(q, regex=False)]
            hit = hit.sort_values("heat_score", ascending=False).head(12)
            for rec in hit.itertuples(index=False):
                href = site_path(f"{quote('题材轮动')}?date={latest}&concept={quote(str(rec.board_name))}")
                score = float(rec.heat_score or 0) if pd.notna(rec.heat_score) else 0
                board_cards.append(
                    f'<a class="entry-card" href="{href}"><span class="ico">🔄</span>'
                    f'<span class="entry-body"><b>{html.escape(str(rec.board_name))}</b>'
                    f'<i>{int(rec.zt_count)} 涨停 · 热度 {score:.0f}</i></span></a>'
                )
    if board_cards:
        found = True
        st.markdown("#### 概念题材")
        st.markdown(f'<div class="entry-grid">{"".join(board_cards)}</div>', unsafe_allow_html=True)

    stock_cards = []
    universe = db.BASE_DIR / "data" / "stock_universe.csv"
    if universe.exists():
        df = pd.read_csv(universe, dtype={"code": str})
        hit = df[df["code"].str.contains(q, regex=False)
                 | df["name"].astype(str).str.contains(q, regex=False)].head(12)
        zt_codes = set(db.read_table("limit_up", latest)["code"].astype(str)) if latest else set()
        for rec in hit.itertuples(index=False):
            code = str(rec.code).zfill(6)
            tag = "当日涨停" if code in zt_codes else "个股详情"
            stock_cards.append(
                f'<a class="entry-card" href="{html.escape(detail_url(code))}"><span class="ico">📈</span>'
                f'<span class="entry-body"><b>{html.escape(str(rec.name))} · {code}</b>'
                f'<i>{tag}</i></span></a>'
            )
    if stock_cards:
        found = True
        st.markdown("#### 个股")
        st.markdown(f'<div class="entry-grid">{"".join(stock_cards)}</div>', unsafe_allow_html=True)

    try:
        news = _search_news_cache()
        text_cols = [c for c in ("title", "summary", "content") if c in news.columns]
        if not news.empty and text_cols:
            mask = news[text_cols].fillna("").astype(str).apply(
                lambda col: col.str.contains(q, regex=False)
            ).any(axis=1)
            hits = news[mask].head(8)
            if not hits.empty:
                found = True
                st.markdown("#### 相关快讯")
                for rec in hits.itertuples(index=False):
                    title = html.escape(str(getattr(rec, "title", "")))
                    meta = html.escape(
                        f"{getattr(rec, 'time', '')} · {getattr(rec, 'source', '')}"
                    )
                    st.markdown(
                        f'<div class="rank-card"><div class="rank-body">'
                        f'<div class="rank-title">{title}</div>'
                        f'<div class="rank-meta">{meta}</div></div></div>',
                        unsafe_allow_html=True,
                    )
    except Exception:  # noqa: BLE001 - 快讯不可用时不阻断搜索
        pass
    if not found:
        st.caption("未找到相关题材、个股或快讯，可尝试更短的关键词。")
    st.markdown("---")


if __name__ == "__main__":
    st.set_page_config(
        page_title="复盘盒子 · 盘后复盘",
        page_icon="📊",
        layout="wide",
        initial_sidebar_state="auto",
    )
    apply_theme("home")
    st.title("复盘总览")
    st.caption("数据来源：AkShare 公开接口 | 仅用于盘后复盘研究，不构成投资建议")
    _global_search(st.query_params.get("q", ""))
    selected_date = render_sidebar()
    if selected_date:
        _overview(selected_date)
