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

import plotly.graph_objects as go
import streamlit as st

from data_pipeline import db
from data_pipeline.fetch_daily import initialize, refresh_latest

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
  .app-search {{
    flex: 1; max-width: 620px; background: #151c2b; color: #6f7f96; border-radius: 22px;
    padding: 8px 16px; font-size: 14px; border: 1px solid #232b3a;
  }}
  .block-container {{ padding-top: 1.2rem; padding-bottom: 90px; max-width: 1500px; }}
  h1 {{ color: #f4f6fb; font-weight: 800; letter-spacing: 1px; }}
  h2, h3 {{ color: #e8ecf3; font-weight: 600; }}
  h3 {{ border-left: 4px solid #b18cff; padding-left: 10px; }}
  .stMetric {{
    background: #121927; border: 1px solid #232b3a; border-left: 4px solid var(--accent, #2f6fed);
    border-radius: 10px; padding: 12px 14px;
  }}
  .stMetric:nth-of-type(5n+1) {{ --accent: #ff4d4f; }}
  .stMetric:nth-of-type(5n+2) {{ --accent: #ffb020; }}
  .stMetric:nth-of-type(5n+3) {{ --accent: #36d1dc; }}
  .stMetric:nth-of-type(5n+4) {{ --accent: #a855f7; }}
  .stMetric:nth-of-type(5n+5) {{ --accent: #16b979; }}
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
  .stDataFrame {{ border: 1px solid #232b3a; border-radius: 10px; }}
  hr {{ border-color: #232b3a; }}
  ::-webkit-scrollbar {{ width: 9px; height: 9px; }}
  ::-webkit-scrollbar-track {{ background: #0b0f19; }}
  ::-webkit-scrollbar-thumb {{ background: linear-gradient(#2f6fed, #a855f7); border-radius: 6px; }}

  /* 手机窄屏适配：压缩留白、榜单卡片与底部导航，表格允许横向滑动 */
  @media (max-width: 768px) {{
    .block-container {{ padding: 0.6rem 0.7rem 110px !important; }}
    .app-header {{ display: none !important; }}
    .app-logo {{ font-size: 18px; }}
    .app-search {{ display: none; }}
    h1 {{ font-size: 1.5rem !important; margin-top: 0.5rem !important; }}
    h3 {{ font-size: 1.05rem !important; border-left-width: 3px; padding-left: 7px; }}
    .rank-card {{ padding: 10px 11px; gap: 8px; margin-bottom: 6px; }}
    .rank-num {{ min-width: 22px; font-size: 18px; }}
    .rank-title {{ font-size: 13px; }}
    .news-tag {{ font-size: 11px; padding: 2px 7px; margin-top: 5px; }}
    .rank-meta {{ font-size: 10px; }}
    .chip {{ font-size: 0.72rem; padding: 2px 8px; margin: 2px 3px 2px 0; }}
    .stMetric {{ padding: 9px 10px; }}
    [data-testid="stHorizontalBlock"] {{ flex-wrap: wrap; gap: 0.35rem; }}
    [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {{ min-width: 46%; }}
    .stDataFrame {{ font-size: 11px; overflow-x: auto; }}
    .bottom-nav {{ height: 64px; bottom: 48px; z-index: 9999; }}
    .bottom-nav a {{ font-size: 10px; min-width: 18%; padding: 0 2px; }}
    .bottom-nav .ico {{ font-size: 17px; }}
    .fab {{ right: 12px; bottom: 120px; z-index: 9998; }}
    .fab a {{ width: 44px; height: 44px; font-size: 20px; }}
    /* 仅隐藏 Fork/GitHub 等外部按钮，保留侧边栏汉堡菜单 */
    header a[href*="github"], header button[data-testid="stHeaderButton"] {{ display: none !important; }}
    /* 图表在手机上降低高度 */
    .js-plotly-plot .plotly {{ max-height: 320px !important; }}
    /* 表格横向滑动提示 */
    [data-testid="stDataFrame"]::after {{
      content: '← 左右滑动查看完整表格 →'; display: block; text-align: center;
      color: #6f7f96; font-size: 10px; padding: 4px 0;
    }}
  }}
</style>
"""


NAV_ITEMS = [
    ("home", "🏠", "总览", "/"),
    ("news", "📰", "消息面", "/消息面"),
    ("sector", "🔄", "题材轮动", "/题材热度"),
    ("tier", "🪜", "连板梯队", "/连板梯队"),
    ("analysis", "🧭", "分析框架", "/分析框架"),
]


def apply_theme(current: str = "") -> None:
    """注入消息面榜单风格主题，并渲染顶部搜索头与底部导航。"""
    # THEME_CSS 以 {{ }} 书写以便未来做格式化占位，注入前还原为合法 CSS 花括号。
    st.markdown(THEME_CSS.replace("{{", "{").replace("}}", "}"), unsafe_allow_html=True)
    st.markdown(
        '<div class="app-header"><div class="app-logo">复盘盒子</div>'
        '<div class="app-search">🔍 题材、概念、个股、消息　—　盘后复盘系统</div></div>',
        unsafe_allow_html=True,
    )
    links = "".join(
        f'<a class="{"active" if key == current else ""}" href="{href}">'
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


@st.cache_data(ttl=300, show_spinner=False)
def auto_refresh() -> dict:
    """每次打开页面检查最新交易日。

    只做轻量检查：有数据时用缓存的交易日判断，不阻塞页面渲染；
    真正拉取数据由用户点「刷新最新」触发，或首次空库时初始化。
    """
    dates = db.get_available_dates()
    if not dates:
        return initialize()
    # 有数据时不主动联网刷新，避免每次打开都卡在"正在检查…"
    return {"updated": False, "latest": dates[0], "dates": dates, "errors": []}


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


def render_sidebar() -> str | None:
    """渲染全局侧边栏，返回选中交易日期。"""
    refresh_info: dict = {}
    try:
        with st.spinner("正在检查并刷新最新交易日…"):
            refresh_info = auto_refresh()
    except Exception as exc:  # noqa: BLE001
        st.sidebar.error(f"数据刷新失败：{exc}")

    dates = db.get_available_dates()
    if not dates:
        st.sidebar.warning("数据库暂无交易日数据，请点击下方按钮重试。")
        if st.sidebar.button("立即初始化"):
            auto_refresh.clear()
            st.rerun()
        return None

    latest = dates[0]
    param_date = str(st.query_params.get("date", ""))
    if refresh_info.get("updated") and param_date not in dates:
        param_date = latest
    index = dates.index(param_date) if param_date in dates else 0
    selected = st.sidebar.selectbox("交易日期", dates, index=index, key="global_trade_date")
    st.session_state["trade_date"] = selected
    st.query_params["date"] = selected
    ensure_metrics(selected)

    st.sidebar.markdown("---")
    st.sidebar.markdown("### 导航")
    st.sidebar.markdown(
        "".join(
            [
                color_chip("涨停池", "#ff4d4f"), color_chip("连板梯队", "#ffb020"),
                color_chip("题材热度", "#a855f7"), color_chip("历史回测", "#36d1dc"),
            ]
        ),
        unsafe_allow_html=True,
    )
    st.sidebar.caption("也可使用页面左上角菜单切换。")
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
        with st.spinner("正在刷新最新交易日…"):
            refresh_latest(days=1, force=True)
        auto_refresh.clear()
        st.cache_data.clear()
        st.rerun()
    if c2.button("回到最新", use_container_width=True):
        st.query_params["date"] = latest
        st.rerun()
    if st.sidebar.button("全量重建（5日）", use_container_width=True):
        with st.spinner("正在全量重建最近 5 个交易日…"):
            initialize(force=True)
        auto_refresh.clear()
        st.cache_data.clear()
        st.rerun()
    return selected


def _overview(date: str) -> None:
    limit_up = db.read_table("limit_up", date)
    tier = db.read_table("board_tier", date)
    heat = db.read_table("sector_heat", date)
    promotion = db.read_table("promotion", date)

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("涨停家数", len(limit_up))
    c2.metric("最高连板", int(tier["lianban"].max()) if not tier.empty else 0)
    c3.metric("一字板", int(limit_up["is_yizi"].sum()) if not limit_up.empty else 0)
    c4.metric("活跃题材", len(heat[heat["zt_count"] > 0]) if not heat.empty else 0)
    c5.metric("首板晋级率", f"{float(promotion.iloc[0]['rate']) * 100:.1f}%"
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

    st.markdown("### 近期市场温度")
    dates = sorted(db.get_available_dates())[-15:]
    zt_counts, max_tiers = [], []
    for d in dates:
        lu = db.read_table("limit_up", d)
        tr = db.read_table("board_tier", d)
        zt_counts.append(len(lu))
        max_tiers.append(int(tr["lianban"].max()) if not tr.empty else 0)
    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            x=dates, y=zt_counts, name="涨停家数",
            marker=dict(
                color=zt_counts,
                colorscale=[[0, "#2f6fed"], [0.45, "#a855f7"], [1, "#ff4d4f"]],
                colorbar=dict(title="涨停", thickness=10, len=0.6),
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
        template="plotly_dark", height=360, paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="#0e1117", margin=dict(l=40, r=40, t=20, b=40),
        legend=dict(orientation="h", y=1.08, x=0),
        yaxis=dict(title="家数", gridcolor="#232a35"),
        yaxis2=dict(title="连板", overlaying="y", side="right", showgrid=False),
    )
    st.plotly_chart(fig, use_container_width=True)


if __name__ == "__main__":
    st.set_page_config(
        page_title="A股盘后复盘 · fupan_mvp",
        page_icon="📊",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    apply_theme("home")
    st.title("A 股盘后复盘 MVP")
    st.caption("数据来源：AkShare 公开接口 | 仅用于盘后复盘研究，不构成投资建议")
    selected_date = render_sidebar()
    if selected_date:
        _overview(selected_date)
