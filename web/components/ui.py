"""轻量 HTML 组件：跨日题材轮动矩阵、连板梯队表、资金条形榜。

表格用原生 HTML 渲染，比 st.dataframe 更接近 App 的紧凑观感，
并可在手机上横向滑动查看。
"""
from __future__ import annotations

import html
from typing import Iterable, Sequence
from urllib.parse import quote, urlparse

import pandas as pd

# 仅保留 Plotly 图片导出与全屏按钮，避免图表缩放干扰页面滚动
PLOTLY_CONFIG = {
    "displayModeBar": True,
    "displaylogo": False,
    "modeBarButtonsToRemove": [
        "zoom2d", "pan2d", "select2d", "lasso2d", "zoomIn2d", "zoomOut2d",
        "autoScale2d", "resetScale2d", "hoverClosestCartesian",
        "hoverCompareCartesian", "toggleSpikelines",
    ],
}


def download_csv(df: pd.DataFrame, filename: str, label: str = "导出 CSV") -> None:
    """把当前表格导出为 UTF-8 BOM CSV，Excel 打开中文不乱码。"""
    if df is None or df.empty:
        return
    import streamlit as st

    st.download_button(
        label,
        data=df.to_csv(index=False).encode("utf-8-sig"),
        file_name=filename,
        mime="text/csv",
    )


def _esc(value: object) -> str:
    return html.escape(str(value if value is not None else ""))


def detail_url(code: object) -> str:
    """个股详情页链接；在 Streamlit 中保留当前站点 origin。"""
    code_text = str(code or "").zfill(6)
    try:
        import streamlit as st

        parsed = urlparse(st.context.url)
        origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.netloc else ""
    except Exception:  # noqa: BLE001 - 裸运行环境没有 ScriptRunContext
        origin = ""
    return f"{origin}{quote('/个股详情')}?code={code_text}"


def news_detail_url(title: object) -> str:
    """消息详情页链接；按快讯标题定位单条消息。"""
    try:
        import streamlit as st

        parsed = urlparse(st.context.url)
        origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.netloc else ""
    except Exception:  # noqa: BLE001 - 裸运行环境没有 ScriptRunContext
        origin = ""
    return f"{origin}{quote('/消息详情')}?title={quote(str(title or ''), safe='')}"


def stock_link(code: object, name: object) -> str:
    """可点击的股票名称 HTML。"""
    return (
        f'<a class="stock-link" href="{_esc(detail_url(code))}" target="_blank" '
        f'rel="noopener">{_esc(name)}</a>'
    )


def pills(items: Iterable[tuple[str, str]], active: str = "") -> str:
    """渲染一行胶囊标签；items 为 (文本, 颜色) 序列。"""
    spans = []
    for text, color in items:
        cls = "pill active" if text == active else "pill"
        spans.append(
            f'<span class="{cls}" style="--pill:{_esc(color)}">{_esc(text)}</span>'
        )
    return f'<div class="pill-row">{"".join(spans)}</div>'


def _pct_span(value: object) -> str:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return '<span class="muted">—</span>'
    if num != num:
        return '<span class="muted">—</span>'
    cls = "up" if num > 0 else ("down" if num < 0 else "flat")
    return f'<span class="{cls}">{num:+.2f}%</span>'


def rotation_matrix(
    dates: Sequence[str],
    grid: dict[str, list[dict]],
    today: str,
    top_n: int = 10,
) -> str:
    """题材轮动矩阵：每行是同一排名在各交易日的板块，横向对比轮动。"""
    head = ['<th class="rank-col">强度</th>']
    for date in dates:
        cls = "today" if date == today else ""
        head.append(f'<th class="{cls}">{_esc(date[5:])}</th>')
    body = []
    for i in range(top_n):
        row = [f'<td class="rank-col"><b>{i + 1}</b></td>']
        for date in dates:
            cells = grid.get(date, [])
            cls = "today" if date == today else ""
            if i >= len(cells):
                row.append(f'<td class="{cls} muted">—</td>')
                continue
            cell = cells[i]
            name = _esc(cell["name"])
            zt = int(cell.get("zt", 0))
            level = "hot" if zt >= 5 else ("warm" if zt >= 3 else "")
            row.append(
                f'<td class="{cls} {level}">'
                f'<div class="cell-name">{name}</div>'
                f'<div class="cell-meta"><span class="up">{zt} 涨停</span> '
                f'{_pct_span(cell.get("pct"))}</div>'
                f"</td>"
            )
        body.append("<tr>" + "".join(row) + "</tr>")
    return (
        '<div class="table-wrap"><table class="grid-table">'
        f'<thead><tr>{"".join(head)}</tr></thead>'
        f'<tbody>{"".join(body)}</tbody></table></div>'
    )


def ladder_table(
    dates: Sequence[str],
    rows: Sequence[dict],
    today: str,
) -> str:
    """连板梯队表：名称 + 各交易日连板数 + 概念/原因。"""
    head = ['<th class="name-col">名称</th>']
    for date in dates:
        cls = "today" if date == today else ""
        head.append(f'<th class="{cls}">{_esc(date[5:])}</th>')
    head.append('<th class="reason-col">概念/原因</th>')

    body = []
    for row in rows:
        cells = [f'<td class="name-col"><b>{stock_link(row.get("code", ""), row["name"])}</b>'
                 f'<div class="cell-code">{_esc(row.get("code", ""))}</div></td>']
        for date in dates:
            lianban = int(row.get("lianban", {}).get(date, 0) or 0)
            cls = "today" if date == today else ""
            if lianban <= 0:
                cells.append(f'<td class="{cls} muted">—</td>')
            elif lianban == 1:
                cells.append(f'<td class="{cls}"><span class="lb first">首板</span></td>')
            else:
                tone = "strong" if lianban >= 3 else "mid"
                cells.append(
                    f'<td class="{cls}"><span class="lb {tone}">{lianban} 板</span></td>'
                )
        tags = [t for t in str(row.get("tags", "")).split(",") if t][:3]
        reason = _esc(row.get("reason", ""))
        tag_html = "".join(f'<span class="mini-tag">{_esc(t)}</span>' for t in tags)
        cells.append(
            f'<td class="reason-col"><div>{reason}</div><div>{tag_html}</div></td>'
        )
        body.append("<tr>" + "".join(cells) + "</tr>")
    return (
        '<div class="table-wrap"><table class="grid-table ladder">'
        f'<thead><tr>{"".join(head)}</tr></thead>'
        f'<tbody>{"".join(body)}</tbody></table></div>'
    )


def bar_list(items: Sequence[dict]) -> str:
    """横向条形资金榜；items 需含 label/value/ratio，可选 sub、badge、color。"""
    max_ratio = max([float(i.get("ratio", 0) or 0) for i in items] + [0]) or 1.0
    out = []
    for i, item in enumerate(items, start=1):
        width = max(2.0, float(item.get("ratio", 0) or 0) / max_ratio * 100)
        color = item.get("color", "#e8833a")
        badge = item.get("badge", "")
        badge_html = (
            f'<span class="bar-badge" style="--badge:{_esc(item.get("badge_color", "#6c4bd8"))}">'
            f"{_esc(badge)}</span>"
            if badge
            else ""
        )
        label = item.get("label", "")
        if item.get("code"):
            label_html = stock_link(item["code"], label)
        else:
            label_html = _esc(label)
        out.append(
            '<div class="bar-row">'
            f'<div class="bar-rank">{i}</div>'
            '<div class="bar-body">'
            f'<div class="bar-label">{label_html}'
            f'<span class="bar-sub">{_esc(item.get("sub", ""))}</span>{badge_html}</div>'
            f'<div class="bar-track"><div class="bar-fill" style="width:{width:.1f}%;'
            f'background:{_esc(color)}"></div></div>'
            "</div>"
            f'<div class="bar-value">{_esc(item.get("value", ""))}</div>'
            "</div>"
        )
    return f'<div class="bar-list">{"".join(out)}</div>'


def num_list(items: Sequence[dict]) -> str:
    """纯数字榜单（不带条形）：items 需含 label/value，可选 sub、badge、code、badge_color。"""
    out = []
    for i, item in enumerate(items, start=1):
        badge = item.get("badge", "")
        badge_html = (
            f'<span class="bar-badge" style="--badge:{_esc(item.get("badge_color", "#6c4bd8"))}">'
            f"{_esc(badge)}</span>"
            if badge
            else ""
        )
        label = item.get("label", "")
        if item.get("code"):
            label_html = stock_link(item["code"], label)
        else:
            label_html = _esc(label)
        out.append(
            '<div class="bar-row">'
            f'<div class="bar-rank">{i}</div>'
            '<div class="bar-body">'
            f'<div class="bar-label">{label_html}'
            f'<span class="bar-sub">{_esc(item.get("sub", ""))}</span>{badge_html}</div>'
            "</div>"
            f'<div class="bar-value">{_esc(item.get("value", ""))}</div>'
            "</div>"
        )
    return f'<div class="bar-list">{"".join(out)}</div>'
