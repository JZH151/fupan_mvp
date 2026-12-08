"""题材热力图组件（Plotly Treemap）。"""
from __future__ import annotations

import pandas as pd
import plotly.express as px


def render_heat_map(heat_df: pd.DataFrame, top_n: int = 40, height: int = 560):
    """按热度分绘制概念板块矩形树图，颜色越红表示热度越高。"""
    empty_layout = dict(
        template="plotly_dark", height=height, paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="#0e1117", title=dict(text="暂无题材热度数据", x=0.5),
    )
    if heat_df is None or heat_df.empty:
        import plotly.graph_objects as go

        return go.Figure(layout=empty_layout)

    data = heat_df.copy()
    data["heat_score"] = pd.to_numeric(data["heat_score"], errors="coerce").fillna(0).clip(0, 100)
    data["zt_count"] = pd.to_numeric(data.get("zt_count", 0), errors="coerce").fillna(0).astype(int)
    data["median_pct"] = pd.to_numeric(data.get("median_pct", 0), errors="coerce").fillna(0)
    data["leader_name"] = data.get("leader_name", "").fillna("").astype(str)
    data = data.sort_values("heat_score", ascending=False).head(top_n)
    if data.empty:
        import plotly.graph_objects as go

        return go.Figure(layout=empty_layout)

    data["板块"] = data["board_name"].astype(str)
    data["面积"] = data["heat_score"] + 1

    fig = px.treemap(
        data,
        path=[px.Constant("题材热度"), "板块"],
        values="面积",
        color="heat_score",
        color_continuous_scale=["#1b2a4a", "#2f6fed", "#a855f7", "#ff7a45", "#ff4d4f"],
        range_color=[0, 100],
        hover_data={
            "heat_score": ":.1f", "zt_count": True, "median_pct": ":.2f",
            "leader_name": True, "面积": False, "板块": False,
        },
    )
    fig.update_traces(
        texttemplate="%{label}<br>%{value:.0f}",
        textfont=dict(size=12),
        marker=dict(line=dict(width=1, color="#0e1117")),
        hovertemplate=(
            "<b>%{label}</b><br>热度分：%{color:.1f}<br>"
            "涨停家数：%{customdata[1]}<br>涨幅中位数：%{customdata[2]:.2f}%<br>"
            "龙头：%{customdata[3]}<extra></extra>"
        ),
    )
    fig.update_layout(
        template="plotly_dark",
        height=height,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="#0e1117",
        margin=dict(l=10, r=10, t=10, b=10),
        coloraxis_colorbar=dict(title="热度分", thickness=14, len=0.85),
    )
    return fig
