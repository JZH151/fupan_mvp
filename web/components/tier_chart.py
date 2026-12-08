"""连板梯队阶梯图（Plotly）。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go


def render_tier_chart(
    tier_df: pd.DataFrame,
    promotion_df: pd.DataFrame | None = None,
    height: int = 460,
) -> go.Figure:
    """按连板数分层绘制梯队，高亮最高连板，并在层间标注晋级率。"""
    fig = go.Figure()
    if tier_df is None or tier_df.empty:
        fig.update_layout(
            template="plotly_dark", height=height, paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="#0e1117", title=dict(text="暂无梯队数据", x=0.5),
        )
        return fig

    df = tier_df.copy()
    df["lianban"] = pd.to_numeric(df["lianban"], errors="coerce").fillna(1).astype(int)
    tiers = sorted(df["lianban"].unique())
    counts = df.groupby("lianban").size()
    max_tier = max(tiers)
    x_labels = [str(t) for t in tiers]

    colors = []
    for t in tiers:
        if t == max_tier:
            colors.append("#ff4d4f")
        elif t >= 3:
            colors.append("#ff7a45")
        elif t == 2:
            colors.append("#a855f7")
        else:
            colors.append("#2f6fed")

    fig.add_trace(
        go.Bar(
            x=list(range(len(tiers))),
            y=[int(counts[t]) for t in tiers],
            name="家数",
            marker=dict(color=colors, line=dict(color="#2b3442", width=1)),
            opacity=0.72,
            hovertemplate="%{x} 板：%{y} 家<extra></extra>",
        )
    )

    # 个股散点：同一层内纵向错开，并做轻微横向抖动避免重叠。
    xs: list[float] = []
    ys: list[float] = []
    texts: list[str] = []
    hover: list[str] = []
    for pos, tier in enumerate(tiers):
        group = df[df["lianban"] == tier].reset_index(drop=True)
        n = len(group)
        for i, row in group.iterrows():
            jitter = 0.0 if n == 1 else (i / max(1, n - 1) - 0.5) * 0.34
            xs.append(pos + jitter)
            ys.append(i + 0.6)
            ratio_raw = row.get("seal_amount_ratio", np.nan)
            ratio = float(ratio_raw) if ratio_raw is not None else np.nan
            ratio_text = f"{ratio * 100:.1f}%" if np.isfinite(ratio) else "—"
            texts.append(str(row.get("name", "")))
            hover.append(
                f"{row.get('name', '')}（{row.get('code', '')}）<br>"
                f"{tier} 板 · {row.get('limit_type', '')}<br>"
                f"主线：{row.get('main_theme', '')}<br>"
                f"封单/成交额：{ratio_text}<extra></extra>"
            )
    fig.add_trace(
        go.Scatter(
            x=xs, y=ys, mode="markers+text", name="个股",
            text=texts, textposition="top center",
            textfont=dict(size=10, color="#e8ecf3"),
            marker=dict(
                size=11,
                color=[
                    "#ffd166" if t == max_tier else ("#ff7a45" if t >= 3 else ("#a855f7" if t == 2 else "#36d1dc"))
                    for t in tiers for _ in range(int(counts[t]))
                ],
                line=dict(color="#0e1117", width=1),
            ),
            hovertemplate="%{customdata}<extra></extra>",
            customdata=hover,
            yaxis="y",
        )
    )

    annotations = []
    if promotion_df is not None and not promotion_df.empty:
        for row in promotion_df.itertuples(index=False):
            frm = int(getattr(row, "from_board", 0))
            to = int(getattr(row, "to_board", 0))
            rate_raw = getattr(row, "rate", np.nan)
            rate = float(rate_raw) if rate_raw is not None else np.nan
            if frm not in tiers or to not in tiers or not np.isfinite(rate):
                continue
            x_mid = tiers.index(frm) + 0.5
            annotations.append(
                dict(
                    x=x_mid, y=max(int(counts[t]) for t in tiers) + 1.2,
                    text=f"{frm}→{to}<br>{rate * 100:.0f}%",
                    showarrow=False,
                    font=dict(size=10, color="#36d1dc"),
                    bgcolor="rgba(22,27,36,0.9)",
                    bordercolor="#a855f7", borderwidth=1,
                )
            )

    fig.update_layout(
        template="plotly_dark",
        height=height,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="#0e1117",
        margin=dict(l=50, r=30, t=60 if annotations else 30, b=50),
        barmode="overlay",
        showlegend=False,
        annotations=annotations,
        shapes=[
            dict(
                type="rect", xref="x", yref="paper",
                x0=tiers.index(max_tier) - 0.46, x1=tiers.index(max_tier) + 0.46,
                y0=0, y1=1, fillcolor="rgba(255,77,79,0.12)",
                line=dict(width=0), layer="below",
            )
        ],
        xaxis=dict(title="连板数", tickmode="array", tickvals=list(range(len(tiers))),
                   ticktext=x_labels, gridcolor="#1b222d"),
        yaxis=dict(title="家数 / 层级分布", gridcolor="#232a35", zeroline=False),
        hovermode="closest",
    )
    return fig
