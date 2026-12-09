"""股票分析正确顺序：宏观 / 资金 / 行业 / 公司 / 技术 + 市场情绪校验。"""
from __future__ import annotations

import html
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st

st.set_page_config(page_title="分析框架 · fupan_mvp", page_icon="🧭", layout="wide", initial_sidebar_state="auto")

from data_pipeline import db
from data_pipeline.analysis import all_layers
from web.app import apply_theme, color_chip, render_sidebar

apply_theme("analysis")
st.title("股票分析正确顺序")
st.caption("按「宏观 → 资金 → 行业 → 公司 → 技术」顺序决策，最后用市场情绪校验容错率")

trade_date = render_sidebar()
if not trade_date:
    st.stop()

st.markdown(
    " → ".join(
        [
            color_chip("1 宏观", "#f5b82e"), color_chip("2 资金", "#7ac74f"),
            color_chip("3 行业", "#4aa3df"), color_chip("4 公司", "#a777e3"),
            color_chip("5 技术", "#ff6b6b"), color_chip("✓ 情绪校验", "#36d1dc"),
        ]
    ),
    unsafe_allow_html=True,
)

tier = db.read_table("board_tier", trade_date)
default_code = str(tier.iloc[0]["code"]) if not tier.empty else "000001"
code = st.text_input("输入要分析的股票代码", value=default_code, max_chars=6)

with st.spinner("正在按五层框架分析（宏观 / 财务 / 技术接口可能需要几秒）…"):
    layers = all_layers(trade_date, code)

STATUS_COLOR = {"ok": "#16b979", "warn": "#ffb020", "bad": "#ff4d4f", "missing": "#6f7f96", "neutral": "#8b95a5"}
STATUS_ICON = {"ok": "●", "warn": "▲", "bad": "✕", "missing": "○", "neutral": "•"}


def layer_html(layer: dict) -> str:
    color = layer["color"]
    items_html = "".join(
        f'<li style="margin:5px 0;color:#c9d3e3;font-size:13px;">'
        f'<span style="color:{STATUS_COLOR.get(item["status"], "#8b95a5")};margin-right:6px;">'
        f'{STATUS_ICON.get(item["status"], "•")}</span>'
        f'<b style="color:#e8ecf3;">{html.escape(item["name"])}</b>：'
        f'{html.escape(item["detail"])}</li>'
        for item in layer["items"]
    )
    pct = max(0, min(100, layer["score"] / 20 * 100))
    note = f'<div style="color:#6f7f96;font-size:11px;margin-top:6px;">{html.escape(layer["note"])}</div>' if layer.get("note") else ""
    return (
        f'<div style="background:#121927;border:1px solid #232b3a;border-left:5px solid {color};'
        f'border-radius:10px;padding:14px 16px;margin-bottom:12px;">'
        f'<div style="display:flex;justify-content:space-between;align-items:center;">'
        f'<b style="color:{color};font-size:17px;">{html.escape(layer["title"])}</b>'
        f'<span style="color:#f4f6fb;font-weight:700;">{layer["score"]:.1f} / 20</span></div>'
        f'<div style="color:#93a3bb;font-size:13px;margin:6px 0 8px;">{html.escape(layer["one_liner"])}</div>'
        f'<ul style="margin:0;padding-left:18px;">{items_html}</ul>{note}'
        f'<div style="height:6px;background:#1b2230;border-radius:3px;margin-top:10px;">'
        f'<div style="width:{pct:.0f}%;height:6px;background:{color};border-radius:3px;"></div></div>'
        f'</div>'
    )


for layer in layers:
    st.markdown(layer_html(layer), unsafe_allow_html=True)

total = sum(l["score"] for l in layers) / len(layers) if layers else 0
c1, c2, c3 = st.columns(3)
c1.metric("综合评分", f"{total:.1f} / 20")
c2.metric("通过层级", f"{sum(1 for l in layers if l['score'] >= 10)} / {len(layers)}")
verdict = "结构良好，可继续跟踪" if total >= 12 else ("结构一般，等待确认" if total >= 7 else "条件不足，保持观望")
c3.metric("决策建议", verdict)

st.markdown("### 一句话顺序")
st.caption("宏观定水位 → 资金定方向 → 行业定池子 → 公司定标的 → 技术定时点 → 情绪定仓位。")
