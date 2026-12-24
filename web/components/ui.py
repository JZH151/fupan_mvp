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
    """可点击的股票名称 HTML：手机端直跳东财 App，电脑端与内置浏览器打开站内个股详情。"""
    scheme = _app_scheme(code, _client_platform())
    if scheme:
        return (
            f'<a class="stock-link" href="{_esc(scheme)}" target="_self" '
            f'rel="noopener">{_esc(name)}</a>'
        )
    return (
        f'<a class="stock-link" href="{_esc(detail_url(code))}" target="_blank" '
        f'rel="noopener">{_esc(name)}</a>'
    )


def _code6(code: object) -> str:
    text = str(code or "").strip()
    if text.isdigit():
        return text.zfill(6)
    try:
        return f"{int(float(text)):06d}"
    except (TypeError, ValueError):
        return text.zfill(6)


def _eastmoney_parts(code: object) -> tuple[str, str, str]:
    """返回 (东财网页前缀, 东财 App 市场号, 六位代码)：沪市 sh/1，深市与北交所 sz|bj/0。"""
    from data_pipeline.stock_kline import market_prefix

    code_text = _code6(code)
    prefix = "bj" if code_text.startswith("92") else market_prefix(code_text)
    market = "1" if prefix == "sh" else "0"
    return prefix, market, code_text


def _client_platform() -> str:
    """从当前请求 User-Agent 识别移动端系统：ios / android / ""。

    微信、QQ、微博等内置浏览器会拦截自定义 URL Scheme，按桌面端处理并回退东财网页行情。
    """
    try:
        import streamlit as st

        headers = st.context.headers
        ua = str(headers.get("User-Agent") or "")
        if not ua:
            for key, value in headers.items():
                if str(key).lower() == "user-agent":
                    ua = str(value or "")
                    break
    except Exception:  # noqa: BLE001 - 裸运行环境没有 ScriptRunContext
        return ""
    ua = ua.lower()
    if any(tag in ua for tag in ("micromessenger", "qq/", "weibo", "dingtalk", "alipayclient")):
        return ""
    if any(tag in ua for tag in ("iphone", "ipad", "ipod")):
        return "ios"
    if "android" in ua:
        return "android"
    return ""


def _eastmoney_web_url(prefix: str, code_text: str) -> str:
    if prefix == "bj":
        return f"https://quote.eastmoney.com/bj/{code_text}.html"
    return f"https://quote.eastmoney.com/{prefix}{code_text}.html"


def eastmoney_quote_url(code: object) -> str:
    """东方财富网页行情页链接，PC 与手机浏览器均可打开。"""
    prefix, _, code_text = _eastmoney_parts(code)
    return _eastmoney_web_url(prefix, code_text)


def _app_scheme(code: object, platform: str) -> str:
    """东方财富 App 个股深链；非移动端或内置浏览器返回空串。"""
    if platform not in ("ios", "android"):
        return ""
    _, market, code_text = _eastmoney_parts(code)
    if platform == "ios":
        return f"eastmoney://page/stockpage?code={code_text}&market={market}"
    return f"dfcft://stock?market={market}&code={code_text}"


def _tap_url(code: object, platform: str) -> str:
    """点击个股的跳转目标：手机端直跳东财 App 个股行情，其余打开站内个股详情。"""
    return _app_scheme(code, platform) or detail_url(code)


def eastmoney_app_url(code: object) -> str:
    """东方财富 App 个股行情深链；非移动端回退到东财网页行情页。"""
    scheme = _app_scheme(code, _client_platform())
    return scheme or eastmoney_quote_url(code)


def stock_tap_url(code: object) -> str:
    """点击个股名称的跳转地址：手机端（东财 App 已安装）直接唤起东财 App 个股页。"""
    return _tap_url(code, _client_platform())


def eastmoney_link_html(code: object) -> str:
    """K 线区域下方的东方财富入口：手机端唤起 App，另附东财网页行情回退。"""
    app_url = eastmoney_app_url(code)
    web_url = eastmoney_quote_url(code)
    if app_url != web_url:
        links = [
            f'<a class="stock-link" href="{_esc(app_url)}" target="_self" '
            'rel="noopener">在东方财富 APP 看 K 线 →</a>',
            f'<a class="stock-link ext-fallback" href="{_esc(web_url)}" '
            f'target="_blank" rel="noopener">东财网页行情（备选）</a>',
        ]
    else:
        links = [
            f'<a class="stock-link" href="{_esc(web_url)}" target="_blank" '
            'rel="noopener">东方财富网页看 K 线 →</a>',
        ]
    return f'<div class="ext-links">{"".join(links)}</div>'


def stock_pick_hint() -> str:
    """表格下方操作提示：手机端点击股票名称/胶囊直跳东财 App，电脑端打开站内详情。"""
    if _client_platform():
        return "点上方股票胶囊或表格名称直跳东方财富 APP；点左侧复选框在本页展开 K 线"
    return "点股票名称打开个股详情；点左侧复选框在本页展开 K 线"


# Streamlit 的 LinkColumn 点击走 window.open(url, "_blank")：手机浏览器会新开空白标签，
# 首次能唤起东财 App，返回后再次点击容易因弹窗/外链限制失效。这里在同源 iframe 里
# 改写父页面 window.open，把东财自定义 Scheme 改为：
#   Android：父页面内隐藏 iframe 导航（Android 厂商浏览器直接导航到 dfcft:// 会把当前
#            标签页停在空白/报错页，iframe 触发则当前页面保持不动，可反复点击）；
#   iOS/其它：原生 <a target="_self"> 同页跳转（不新建标签）。
# Android 下还会在父页面捕获阶段监听深链锚点点击，阻止当前标签页跳转并改为隐藏 iframe，
# 覆盖 html 榜单、K 线入口与表格上方胶囊等所有 dfcft:// 链接。
EASTMONEY_OPEN_HOOK_HTML = """<script>
(function () {
  try {
    var p = window.parent;
    if (!p || p === window) return;
    var useIframe = __USE_IFRAME__;
    function launch(url) {
      url = String(url || "").trim().split("#")[0];
      if (!/^(dfcft|eastmoney):/i.test(url)) return false;
      try {
        var doc = p.document;
        var frame = doc.createElement("iframe");
        frame.style.position = "absolute";
        frame.style.left = "-9999px";
        frame.style.top = "-9999px";
        frame.style.width = "1px";
        frame.style.height = "1px";
        frame.style.border = "0";
        frame.style.opacity = "0";
        frame.setAttribute("aria-hidden", "true");
        frame.setAttribute("tabindex", "-1");
        (doc.body || doc.documentElement).appendChild(frame);
        frame.src = url;
        p.setTimeout(function () {
          if (frame.parentNode) frame.parentNode.removeChild(frame);
        }, 2000);
        return true;
      } catch (e) {
        return false;
      }
    }
    function clickAnchor(url) {
      try {
        var doc = p.document;
        var a = doc.createElement("a");
        a.href = url;
        a.target = "_self";
        a.rel = "noopener";
        a.style.display = "none";
        (doc.body || doc.documentElement).appendChild(a);
        a.click();
        p.setTimeout(function () {
          if (a.parentNode) a.parentNode.removeChild(a);
        }, 120);
      } catch (e) {}
    }
    if (p.__fupanEmHook) return;
    p.__fupanEmHook = true;
    if (useIframe) {
      // Android：st.markdown 会清除内联 onclick，所以由父页面捕获阶段监听统一接管深链锚点，
      // 阻止当前标签页跳转，改用隐藏 iframe 唤起东财 App。
      p.document.addEventListener("click", function (ev) {
        var el = ev.target;
        while (el && el.nodeType === 1) {
          if (el.tagName === "A") {
            var href = el.getAttribute("href") || "";
            if (/^(dfcft|eastmoney):/i.test(href.trim())) {
              ev.preventDefault();
              launch(href);
              return;
            }
          }
          el = el.parentNode;
        }
      }, true);
    }
    var orig = p.open;
    p.open = function (url, target, features) {
      if (typeof url === "string" && /^(dfcft|eastmoney):/i.test(url.trim())) {
        url = url.trim().split("#")[0];
        if (useIframe) { launch(url); } else { clickAnchor(url); }
        return null;
      }
      return orig.apply(p, arguments);
    };
  } catch (e) {}
})();
</script>"""


def eastmoney_open_hook_html(platform: str | None = None) -> str:
    """按客户端平台生成深链钩子脚本：Android 走隐藏 iframe，其余走原生锚点。"""
    if platform is None:
        platform = _client_platform()
    flag = "true" if platform == "android" else "false"
    return EASTMONEY_OPEN_HOOK_HTML.replace("__USE_IFRAME__", flag)


def stock_app_links(
    df: pd.DataFrame, *, code_col: str = "代码", name_col: str = "名称"
) -> None:
    """手机端表格上方的大号个股胶囊：点击直跳东财 App（Android 由钩子改用隐藏 iframe 触发）。

    表格 LinkColumn 的可点区域只覆盖文字本身，手指稍偏就会选中单元格而不是唤起 App；
    胶囊有独立的大点击区域、横向排列，可单手连续点开多只个股。
    """
    platform = _client_platform()
    if platform not in ("ios", "android"):
        return
    if df is None or df.empty or code_col not in df.columns or name_col not in df.columns:
        return
    import streamlit as st

    chips: list[str] = []
    seen: set[str] = set()
    for code, name in zip(df[code_col], df[name_col]):
        if code is None:
            continue
        raw_code = str(code).strip()
        if not raw_code or raw_code.lower() in ("nan", "none"):
            continue
        code_text = _code6(code)
        if (
            not (len(code_text) == 6 and code_text.isdigit())
            or code_text == "000000"
            or code_text in seen
        ):
            continue
        seen.add(code_text)
        scheme = _app_scheme(code_text, platform)
        if not scheme:
            continue
        label = str(name)
        chips.append(
            f'<a class="stock-app-chip" href="{_esc(scheme)}" target="_self" '
            f'rel="noopener" title="{_esc(label)} {_esc(code_text)}">{_esc(label)}</a>'
        )
    if not chips:
        return
    st.markdown(
        '<div class="stock-app-bar"><span class="stock-app-bar-label">⚡ 直跳东财 APP</span>'
        + "".join(chips)
        + "</div>",
        unsafe_allow_html=True,
    )


def stock_name_links(
    df: pd.DataFrame, *, code_col: str = "代码", name_col: str = "名称"
) -> pd.DataFrame:
    """展示副本：把名称列换成可点击链接值，由 stock_link_column 还原显示股票名称。

    手机端链接为东财 App 深链，点击直接跳转东方财富 App 个股行情；
    电脑端与微信等内置浏览器链接为站内个股详情页（含 K 线与东财入口）。
    """
    out = df.copy()
    if code_col in out.columns and name_col in out.columns:
        platform = _client_platform()
        out[name_col] = [
            f"{_tap_url(code, platform)}#{str(name)}"
            for code, name in zip(out[code_col], out[name_col])
        ]
    return out


EASTMONEY_BATCH_HINT = (
    "东方财富 APP → 自选 → 右上角 + → 批量添加 → 粘贴下方代码（一行一个）→ 确定，"
    "可先新建分组；电脑端：功能 → 盘口窗口 → 自选导入 → 添加文档 .txt（仅 A/B 股）。"
    "东财同一通行证账号下 App/电脑/网页自选自动云同步。"
)


def eastmoney_batch_codes(df: pd.DataFrame, *, code_col: str = "代码") -> list[str]:
    """提取去重后的 6 位代码清单，供东方财富 App「批量添加」自选股使用。"""
    if df is None or df.empty or code_col not in df.columns:
        return []
    codes: list[str] = []
    seen: set[str] = set()
    for value in df[code_col].tolist():
        if value is None:
            continue
        raw = str(value).strip()
        if not raw or raw.lower() in ("nan", "none"):
            continue
        code = _code6(value)
        if (
            not (len(code) == 6 and code.isdigit())
            or code == "000000"
            or code in seen
        ):
            continue
        seen.add(code)
        codes.append(code)
    return codes


def eastmoney_batch_watchlist(
    df: pd.DataFrame,
    *,
    code_col: str = "代码",
    filename: str = "东方财富自选代码.txt",
    title: str = "批量添加到东方财富 APP 自选",
) -> None:
    """生成东财自选批量添加用的纯代码清单：一键复制或导出 txt 后粘贴到东财 App。

    东财 App 不支持通过 URL Scheme 或网页接口直接写入自选股，官方路径是在 App 内
    「自选 → + → 批量添加」粘贴多行代码；这里负责把当前列表整理成该格式。
    """
    codes = eastmoney_batch_codes(df, code_col=code_col)
    if not codes:
        return
    import streamlit as st

    text = "\n".join(codes)
    with st.expander(f"{title}（{len(codes)} 只）"):
        st.caption(EASTMONEY_BATCH_HINT)
        st.code(text, language=None)
        st.download_button(
            "导出东财自选代码 TXT",
            data=(text + "\n").encode("utf-8"),
            file_name=filename,
            mime="text/plain",
            key=f"em_batch_{filename}",
        )


def stock_link_column(label: str = "名称"):
    """dataframe 名称链接列配置：URL 以 #股票名称 结尾，显示时取出名称文本。"""
    import streamlit as st

    return st.column_config.LinkColumn(label, display_text=r"#(.*)$")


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
