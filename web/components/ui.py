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


def _site_base() -> str:
    """当前站点的根地址，保留 Streamlit 社区云独立入口前缀 /~/+/。

    Streamlit 社区云会把应用套在 share.streamlit.io 的外层页面里（iframe），
    应用实际运行在 https://<app>.streamlit.app/~/+/… ；外层 iframe 的 sandbox
    禁止顶层跳转、也不允许从子框架唤起外部 App，所以手机浏览器要直接打开
    /~/+/ 独立入口。站内硬编码的绝对链接统一补上这个前缀，本地运行则为
    http://host:port/。
    """
    origin = ""
    path = ""
    try:
        import streamlit as st

        parsed = urlparse(st.context.url)
        origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.netloc else ""
        path = parsed.path or ""
    except Exception:  # noqa: BLE001 - 裸运行环境没有 ScriptRunContext
        pass
    if "/~/+/" in path:
        base_path = path.split("/~/+/", 1)[0] + "/~/+/"
    elif ".streamlit.app" in origin:
        base_path = "/~/+/"
    else:
        base_path = "/"
    return f"{origin}{base_path}"


def site_path(path: str = "") -> str:
    """把站内页面路径拼成带部署前缀的完整地址，如 site_path("涨停池?date=…")。"""
    return f"{_site_base()}{str(path or '').lstrip('/')}"


def detail_url(code: object) -> str:
    """个股详情页链接；在 Streamlit 中保留当前站点及其部署前缀。"""
    code_text = str(code or "").zfill(6)
    return site_path(f"{quote('个股详情')}?code={code_text}")


def news_detail_url(title: object) -> str:
    """消息详情页链接；按快讯标题定位单条消息，保留当前站点及其部署前缀。"""
    return site_path(f"{quote('消息详情')}?title={quote(str(title or ''), safe='')}")


def stock_link(code: object, name: object) -> str:
    """可点击的股票名称 HTML：手机端直跳东财 App，电脑端与内置浏览器打开站内个股详情。"""
    href = _app_href(code, _client_platform())
    if href:
        return (
            f'<a class="stock-link" href="{_esc(href)}" target="_self" '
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


def _market_code(code: object) -> tuple[str, str]:
    """返回东财 App 深链使用的 (市场前缀 SH/SZ/BJ, 六位代码)，如 ("SZ", "002010")。"""
    prefix, _, code_text = _eastmoney_parts(code)
    return {"sh": "SH", "sz": "SZ", "bj": "BJ"}.get(prefix, "SZ"), code_text


def _app_scheme(code: object, platform: str) -> str:
    """东方财富 App 个股深链；非移动端或内置浏览器返回空串。

    参数对齐东财手机站官方唤端脚本（emwapas.min.js 的 getQuoteAppLink 与
    h52n/nlink.html 的 linkEmUrl）：
      iOS 官方：eastmoney://page/stockpage?code=SZ002010（code 带市场前缀，无 market）；
      Android 官方在 App 内用 dfcft://stock?stockcode=SZ002010&isSingleStock=true，
      外部浏览器唤起时中转页会把前缀换成 dfcf18://（外部可解析的 Scheme），这里直接
      产出 dfcf18:// 交给 _android_intent_url 指定包名。
    """
    if platform not in ("ios", "android"):
        return ""
    market, code_text = _market_code(code)
    if platform == "ios":
        return f"eastmoney://page/stockpage?code={market}{code_text}"
    return f"dfcf18://stock?stockcode={market}{code_text}&isSingleStock=true"


EASTMONEY_ANDROID_PACKAGE = "com.eastmoney.android.berlin"


def _android_intent_url(scheme_url: str, fallback_url: str = "") -> str:
    """把 Android 自定义 Scheme 深链转成 Chromium 内核识别的 intent:// 链接。

    狐猴、Chrome 等 Chromium 内核浏览器直接顶层导航 dfcf18:// 会把当前标签页停在
    空白/报错页，子框架（iframe）导航又会被内核拦截；intent:// 由浏览器拦截后交给
    系统唤起东财 App，当前页面保持不动。

    显式指定东财 App 包名，避免系统解析歧义；并附带 S.browser_fallback_url：当
    外部应用无法启动、被浏览器拦截或重复唤起失败时，当前标签页改为回退到东财
    网页行情，而不是停留在空白/报错页。
    """
    prefix, sep, rest = scheme_url.partition("://")
    if not sep or prefix.lower() not in ("dfcft", "dfcf18", "eastmoney"):
        return scheme_url
    scheme = prefix.lower()
    tail = [f"scheme={scheme}"]
    if scheme in ("dfcft", "dfcf18"):
        tail.append(f"package={EASTMONEY_ANDROID_PACKAGE}")
    if fallback_url:
        tail.append(f"S.browser_fallback_url={quote(fallback_url, safe='')}")
    return f"intent://{rest}#Intent;{';'.join(tail)};end"


def _app_href(code: object, platform: str) -> str:
    """写入 <a href> 的东财 App 唤起地址：Android 转 intent://，iOS 用原生 Scheme。"""
    scheme = _app_scheme(code, platform)
    if not scheme:
        return ""
    if platform == "android":
        return _android_intent_url(scheme, eastmoney_quote_url(code))
    return scheme


def _tap_url(code: object, platform: str) -> str:
    """点击个股的跳转目标：手机端直跳东财 App 个股行情，其余打开站内个股详情。

    手机端表格由 stock_table 在主文档直接渲染 <a> 锚点（_app_href）；这里集中给 HTML
    榜单（stock_link）、东财行情入口与电脑端 dataframe 链接值复用同一套地址规则。
    """
    return _app_href(code, platform) or detail_url(code)


def eastmoney_app_url(code: object) -> str:
    """东方财富 App 个股行情唤起地址；非移动端回退到东财网页行情页。"""
    return _app_href(code, _client_platform()) or eastmoney_quote_url(code)


def stock_tap_url(code: object) -> str:
    """点击个股名称的跳转地址：手机端（东财 App 已安装）直接唤起东财 App 个股页。"""
    return _tap_url(code, _client_platform())


def eastmoney_link_html(code: object) -> str:
    """东方财富行情入口：手机端唤起 App，另附东财网页行情回退。"""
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


def eastmoney_kline_block(code: object, name: str = "") -> str:
    """选中个股后的东方财富行情入口块；K 线统一在东方财富查看，不再自绘。"""
    code_str = str(code or "").strip()
    digits = code_str.zfill(6) if code_str.isdigit() else code_str
    title = " · ".join(x for x in (str(name or "").strip(), digits, "东方财富行情") if x)
    return f"<h3>{_esc(title)}</h3>{eastmoney_link_html(digits)}"


def stock_pick_hint(*, show_full_hint: bool = True) -> str:
    """表格下方操作提示：手机端点击股票名称/胶囊直跳东财 App，电脑端打开站内详情。"""
    if _client_platform():
        hint = (
            "直接点下方表格里的股票名称或上方胶囊跳转东方财富 APP（未能唤起时回退东财网页行情）"
        )
        return hint + ("；展开「完整表格」可排序并勾选个股查看东财行情入口" if show_full_hint else "")
    return "点股票名称打开个股详情" + ("；点左侧复选框可勾选个股查看东财行情入口" if show_full_hint else "")


def _table_cell_text(value: object) -> str:
    """表格单元格展示文本：空值用 —，浮点数保留两位并去掉无意义的小数尾巴。"""
    if value is None:
        return "—"
    if isinstance(value, float):
        if value != value:
            return "—"
        if abs(value - round(value)) < 1e-9:
            return str(int(round(value)))
        return f"{value:.2f}"
    text = str(value).strip()
    if not text or text.lower() in ("nan", "none", "nat"):
        return "—"
    return text


def stock_table_html(
    df: pd.DataFrame,
    *,
    code_col: str = "代码",
    name_col: str = "名称",
    max_height: int | None = None,
    max_rows: int = 400,
) -> str:
    """手机端只读股票表格：名称列是主文档里的真实 <a> 链接。

    Streamlit dataframe 的 LinkColumn 在 canvas 上由点击触发 window.open(url, "_blank")：
    新标签里的自定义 Scheme / intent:// 缺少主文档用户手势，手机浏览器唤起不了东财 App，
    只会停在空白页；即使同源 iframe 里改写 window.open，跳转由 iframe 脚本发起同样受
    沙箱与手势限制。这里直接渲染主文档 HTML，名称锚点由手指点击原生导航：Android 为
    完整 intent://（含包名与 S.browser_fallback_url），iOS 为 eastmoney://，点击区域也更大。
    """
    if df is None or df.empty:
        return ""
    platform = _client_platform()
    has_code = code_col in df.columns
    columns = list(df.columns)
    head = "".join(f"<th>{_esc(col)}</th>" for col in columns)
    rows: list[str] = []
    for _, row in df.head(max_rows).iterrows():
        cells: list[str] = []
        for col in columns:
            if col == name_col:
                label = _esc(_table_cell_text(row[col]))
                code = row[code_col] if has_code else ""
                href = _app_href(code, platform) if platform in ("ios", "android") else ""
                if href:
                    cells.append(
                        f'<td class="name-col"><a class="stock-link" '
                        f'href="{_esc(href)}" target="_self" rel="noopener">'
                        f"{label}</a></td>"
                    )
                else:
                    cells.append(f'<td class="name-col">{label}</td>')
            else:
                cells.append(f"<td>{_esc(_table_cell_text(row[col]))}</td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    style = f' style="max-height:{int(max_height)}px"' if max_height else ""
    return (
        f'<div class="table-wrap stock-table-wrap"{style}>'
        f'<table class="grid-table stock-table"><thead><tr>{head}</tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table></div>'
    )


def stock_table(
    df: pd.DataFrame,
    *,
    height: int = 420,
    hide_index: bool = True,
    column_config: dict | None = None,
    full_table: bool = True,
):
    """股票表格：手机端用真实锚点 HTML 表，电脑端保持可排序 dataframe。

    手机端名称列是主文档 <a href="intent://…">（iOS 为 eastmoney://），手指点击即原生
    导航唤起东财 App，不再经过 canvas window.open 或 iframe 钩子；默认提供「完整表格」
    折叠区供排序与勾选行查看东财行情入口（其中名称列为纯文本，避免误触空白页），
    传 ``full_table=False`` 可只保留 HTML 表格、返回 None。返回值仍是 st.dataframe
    的选择状态，调用方继续用 ``selected.selection.rows`` 读取行号。
    """
    import streamlit as st

    platform = _client_platform()
    cfg = dict(column_config or {})
    if platform in ("ios", "android"):
        html_table = stock_table_html(df, max_height=height)
        if html_table:
            st.markdown(html_table, unsafe_allow_html=True)
        if not full_table:
            return None
        cfg.pop("名称", None)
        with st.expander("完整表格：排序 / 勾选行查看东财行情", expanded=False):
            frame_kwargs: dict = dict(
                use_container_width=True,
                hide_index=hide_index,
                height=height,
                on_select="rerun",
                selection_mode="single-row",
            )
            if cfg:
                frame_kwargs["column_config"] = cfg
            return st.dataframe(df, **frame_kwargs)
    cfg.setdefault("名称", stock_link_column("名称"))
    return st.dataframe(
        stock_name_links(df),
        use_container_width=True,
        hide_index=hide_index,
        height=height,
        on_select="rerun",
        selection_mode="single-row",
        column_config=cfg,
    )


def stock_app_links(
    df: pd.DataFrame, *, code_col: str = "代码", name_col: str = "名称"
) -> None:
    """手机端表格上方的大号个股胶囊：点击直跳东财 App（Android 用 intent:// 链接）。

    表格 LinkColumn 的可点区域只覆盖文字本身，手指稍偏就会选中单元格而不是唤起 App；
    胶囊有独立的大点击区域、横向排列，可单手连续点开多只个股。

    Android 胶囊条下方附一行排查提示：狐猴浏览器默认不允许网页打开外部应用，需到
    「设置 → 更多设置 → 打开外部应用」勾选「允许网站打开外部应用」，否则点击只会
    按 S.browser_fallback_url 回落东财网页行情（手机 UA 下再跳 wap 手机站）。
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
        href = _app_href(code_text, platform)
        if not href:
            continue
        label = str(name)
        chips.append(
            f'<a class="stock-app-chip" href="{_esc(href)}" target="_self" '
            f'rel="noopener" title="{_esc(label)} {_esc(code_text)}">{_esc(label)}</a>'
        )
    if not chips:
        return
    tip = ""
    if platform == "android":
        tip = (
            '<div class="stock-app-tip">点股票只跳到东财网页？狐猴浏览器请先到 '
            "<b>设置 → 更多设置 → 打开外部应用</b> 勾选「允许网站打开外部应用」后重试；"
            "若系统弹出「用其他应用打开」，选择「东方财富」。</div>"
        )
    st.markdown(
        '<div class="stock-app-bar"><span class="stock-app-bar-label">⚡ 直跳东财 APP</span>'
        + "".join(chips)
        + "</div>"
        + tip,
        unsafe_allow_html=True,
    )


def _cell_link(code: object, name: object, platform: str) -> str:
    """表格名称列的链接值：URL 内携带展示名称，由 stock_link_column 按正则还原。

    Android 的 intent:// 链接本身以 ``;end`` 结束，不能再追加 ``#名称``（会破坏 Intent
    语法），改用 Intent 字符串 extra ``S.fupan_display`` 携带展示名称（Chromium 解析后
    作为普通 extra 传给东财 App，App 会忽略未识别字段）；iOS 与站内链接仍用 ``#名称``。
    """
    url = _tap_url(code, platform)
    label = str(name)
    if url.startswith("intent://") and url.endswith(";end"):
        safe = label.replace(";", " ").replace("#", " ").strip() or "个股"
        return f"{url[:-4]};S.fupan_display={safe};end"
    return f"{url}#{label}"


def stock_name_links(
    df: pd.DataFrame, *, code_col: str = "代码", name_col: str = "名称"
) -> pd.DataFrame:
    """展示副本：把名称列换成链接值，供电脑端站内详情表格 + LinkColumn 使用。

    手机端表格由 stock_table 渲染主文档真实锚点，不再使用 dataframe LinkColumn（其
    canvas window.open 在手机浏览器会新开空白标签且无法稳定唤起东财 App）；电脑端与
    微信等内置浏览器的链接值为站内个股详情页（以 ``#名称`` 结尾供 LinkColumn 还原显示）。
    """
    out = df.copy()
    if code_col in out.columns and name_col in out.columns:
        platform = _client_platform()
        out[name_col] = [
            _cell_link(code, name, platform)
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
    """dataframe 名称链接列配置：从 ``#名称`` 片段还原股票名称作为展示文本。

    供电脑端 stock_table 的站内详情链接列使用；手机端表格名称列已是主文档真实锚点，
    不经过 LinkColumn。
    """
    import streamlit as st

    if _client_platform() == "android":
        return st.column_config.LinkColumn(
            label, display_text=r"S\.fupan_display=([^;]*);end"
        )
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
