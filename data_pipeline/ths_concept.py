"""同花顺概念题材数据源：概念列表、个股所属概念、概念板块涨幅/涨跌家数/成交额。

东方财富概念接口（stock_board_concept_*_em）常被限流；这里直接抓取同花顺
公开页面作为概念数据源，写入 concept_board / concept_member /
concept_board_daily，供题材热度、连板梯队与题材轮动页使用。
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import lru_cache

import numpy as np
import pandas as pd
import requests

from data_pipeline import db

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                         "AppleWebKit/537.36 Chrome/120 Safari/537.36"}
CONCEPT_LIST_URL = "https://q.10jqka.com.cn/gn/detail/code/307822/"
CONCEPT_TIMELINE_URL = "https://q.10jqka.com.cn/gn/index/field/addtime/order/desc/page/{page}/"
CONCEPT_DETAIL_URL = "https://q.10jqka.com.cn/gn/detail/code/{code}/"
CONCEPT_QUOTE_URL = "https://d.10jqka.com.cn/v6/line/bk_{clid}/01/last.js"
STOCK_CONCEPT_URL = "https://basic.10jqka.com.cn/{code}/concept.html"


def _get(url: str, timeout: int = 10) -> str:
    resp = requests.get(url, headers=HEADERS, timeout=timeout)
    resp.encoding = "gbk"
    return resp.text if resp.status_code == 200 else ""


def _timeline_concepts(page: int) -> list[tuple[str, str]]:
    """概念时间表一页：[(概念名称, 概念代码)]。第 6 页起会被反爬拦截，返回空。"""
    html = _get(CONCEPT_TIMELINE_URL.format(page=page))
    if not html or "m-pager-table" not in html:
        return []
    seg = html[html.find("m-pager-table"):]
    rows = re.findall(r'/gn/detail/code/(\d+)/"[^>]*>([^<]+)</a>', seg)
    return [(re.sub(r"\s+", "", name), code) for code, name in rows if name.strip()]


@lru_cache(maxsize=1)
def _fetch_concept_catalog_uncached() -> dict[str, str]:
    html = _get(CONCEPT_LIST_URL)
    items = re.findall(r'href="[^"]*/code/(\d+)/"[^>]*>([^<]+)</a>', html)
    mapping = {name.strip(): code for code, name in items if name.strip()}
    with ThreadPoolExecutor(max_workers=5) as pool:
        for pairs in pool.map(_timeline_concepts, range(1, 6)):
            for name, code in pairs:
                mapping.setdefault(name, code)
    return mapping


def fetch_concept_catalog() -> dict[str, str]:
    """同花顺概念名称 → 概念代码 映射（进程内缓存，失败不缓存空结果）。

    概念详情索引页只有 351 个旧概念；新概念（如 DeepSeek、AI 眼镜等）只在
    「概念时间表」里出现，合并前 5 页补全。
    """
    mapping = _fetch_concept_catalog_uncached()
    if not mapping:
        _fetch_concept_catalog_uncached.cache_clear()
    return mapping


def fetch_stock_concept_map(code: str) -> dict[str, str]:
    """个股所属同花顺概念：{概念名称: clid}，clid 为 88xxxx 行情代码。"""
    html = _get(STOCK_CONCEPT_URL.format(code=code))
    table = re.search(r'<table class="gnContent">(.*?)</table>', html, re.S)
    if not table:
        return {}
    pairs = re.findall(r'<td class="gnName"[^>]*clid="(\d+)"[^>]*>\s*([^<]+?)\s*</td>',
                       table.group(1))
    return {name.strip(): clid for clid, name in pairs if name.strip()}


def fetch_stock_concepts(code: str) -> list[str]:
    """个股所属同花顺概念名称列表。"""
    return list(fetch_stock_concept_map(code))


def fetch_concept_overview(code: str) -> dict:
    """概念详情页：板块涨幅、涨跌家数、成交额(亿)、细分题材(产业链节点)数、成分股数。"""
    if not code:
        return {}
    html = _get(CONCEPT_DETAIL_URL.format(code=code))
    if not html or "板块涨幅" not in html:
        return {}
    kv = {
        m.group(1).strip(): " ".join(re.sub(r"<[^>]+>", " ", m.group(2)).split())
        for m in re.finditer(r"<dt>(.*?)</dt>\s*<dd[^>]*>(.*?)</dd>", html, re.S)
    }
    out: dict = {}
    pct = kv.get("板块涨幅", "").replace("%", "")
    try:
        out["pct"] = float(pct)
    except ValueError:
        pass
    updown = kv.get("涨跌家数", "").split()
    if len(updown) == 2 and all(x.isdigit() for x in updown):
        out["up_count"] = int(updown[0])
        out["down_count"] = int(updown[1])
        out["member_count"] = out["up_count"] + out["down_count"]
    amount = kv.get("成交额(亿)", "")
    try:
        out["amount"] = float(amount) * 1e8
    except ValueError:
        pass
    m = re.search(r"(\d+)\s*/\s*(\d+)", kv.get("涨幅排名", ""))
    if m:
        out["pct_rank"] = int(m.group(1))
    series = re.search(r'<table class="series-table">(.*?)</table>', html, re.S)
    if series:
        out["sub_themes"] = len(re.findall(r'<p class="title">([^<]+)</p>', series.group(1)))
    return out


def fetch_concept_quote(clid: str, trade_date: str) -> dict:
    """按 clid 取概念板块日线（行情接口兜底，仅返回 pct / amount）。"""
    if not clid:
        return {}
    js = _get(CONCEPT_QUOTE_URL.format(clid=clid))
    m = re.search(r'"data":"([^"]+)"', js)
    if not m:
        return {}
    rows = [r for r in m.group(1).split(";") if r]
    target = trade_date.replace("-", "")
    for i, row in enumerate(rows):
        parts = row.split(",")
        if parts[0] != target or i == 0:
            continue
        try:
            close = float(parts[4])
            prev = float(rows[i - 1].split(",")[4])
        except (ValueError, IndexError):
            return {}
        out: dict = {}
        if prev > 0:
            out["pct"] = round((close / prev - 1) * 100, 2)
        try:
            out["amount"] = float(parts[6])
        except (ValueError, IndexError):
            pass
        return out
    return {}


def build_ths_concepts(trade_date: str, max_boards: int = 80, workers: int = 8) -> dict:
    """抓取指定交易日涨停股的同花顺概念并落库。

    - 个股→概念：仅涨停股（每日数十只），写入 concept_member；
    - 有涨停的概念：最新交易日抓详情页板块涨幅/涨跌家数/成交额/细分题材数；
      历史日期详情页只有当日行情，改用行情接口按日取板块涨幅与成交额。
    """
    limit_up = db.read_table("limit_up", trade_date)
    if limit_up.empty:
        return {"concepts": 0, "boards": 0}
    codes = limit_up["code"].astype(str).tolist()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        stock_maps = dict(zip(codes, pool.map(fetch_stock_concept_map, codes)))

    now = datetime.now().isoformat(timespec="seconds")
    name_map = dict(zip(limit_up["code"].astype(str), limit_up["name"].astype(str)))
    member_rows = [
        {"board_name": name, "code": code, "name": name_map.get(code, ""), "updated_at": now}
        for code, cmap in stock_maps.items()
        for name in cmap
    ]
    if not member_rows:
        return {"concepts": 0, "boards": 0}
    members = pd.DataFrame(member_rows).drop_duplicates(["board_name", "code"])
    db.save_df("concept_member", members, replace_partition=False)

    # 各概念被当前涨停股覆盖的数量 + 记录 clid
    counts: dict[str, int] = {}
    clid_map: dict[str, str] = {}
    for cmap in stock_maps.values():
        for name, clid in cmap.items():
            counts[name] = counts.get(name, 0) + 1
            clid_map.setdefault(name, clid)
    hot = sorted(counts, key=lambda n: -counts[n])[:max_boards]

    catalog = fetch_concept_catalog()
    latest = (db.get_available_dates() or [trade_date])[0]
    board_rows: list[dict] = []
    daily_rows: list[dict] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        overviews: dict[str, dict] = {}
        if trade_date == latest:
            # 只有最新交易日的详情页是当日数据；历史日期只能用行情接口按日取涨幅
            overviews = dict(zip(hot, pool.map(
                lambda n: fetch_concept_overview(catalog.get(n, "")), hot)))
            overviews = {n: (v or {}) for n, v in overviews.items()}
        missing = [n for n in hot if "pct" not in overviews.get(n, {})]
        quotes = dict(zip(missing, pool.map(
            lambda n: fetch_concept_quote(clid_map.get(n, ""), trade_date), missing)))
    for name in hot:
        info = dict(overviews.get(name) or {})
        if "pct" not in info:
            info.update(quotes.get(name) or {})
        board_rows.append({
            "trade_date": trade_date,
            "board_code": catalog.get(name) or clid_map.get(name, ""),
            "board_name": name,
            "pct": info.get("pct", np.nan),
            "amount": info.get("amount", np.nan),
            "turnover": np.nan,
            "up_count": info.get("up_count", 0),
            "down_count": info.get("down_count", 0),
            "leader": "",
            "leader_pct": np.nan,
            "member_count": info.get("member_count", 0),
            "sub_themes": info.get("sub_themes", 0),
        })
        if "pct" in info:
            daily_rows.append({
                "trade_date": trade_date, "board_name": name,
                "open": np.nan, "close": np.nan, "high": np.nan, "low": np.nan,
                "amount": info.get("amount", np.nan), "pct": info.get("pct", np.nan),
                "turnover": np.nan,
            })
    if board_rows:
        db.save_df("concept_board", pd.DataFrame(board_rows), trade_date=trade_date)
    if daily_rows:
        db.save_df("concept_board_daily", pd.DataFrame(daily_rows), replace_partition=False)
    return {"concepts": len(members), "boards": len(board_rows)}


_MEMBER_TABLE_RE = re.compile(r'<table class="m-table m-pager-table">(.*?)</table>', re.S)
_PAGE_INFO_RE = re.compile(r'<span class="page_info">\s*(\d+)\s*/\s*(\d+)\s*</span>')


def _clean_cell(fragment: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", fragment.replace("&nbsp;", " ")).split())


def _parse_float(text: str) -> float:
    try:
        val = float(str(text).replace("%", "").strip())
    except ValueError:
        return np.nan
    return val if np.isfinite(val) else np.nan


def _parse_amount(text: str) -> float:
    s = str(text).strip()
    if not s or s == "--":
        return np.nan
    try:
        if s.endswith("亿"):
            return float(s[:-1]) * 1e8
        if s.endswith("万"):
            return float(s[:-1]) * 1e4
        return float(s)
    except ValueError:
        return np.nan


def fetch_concept_members_page(code: str, page: int = 1) -> tuple[list[dict], int]:
    """抓取同花顺概念详情页单页成分股，返回 (rows, total_pages)。"""
    base = CONCEPT_DETAIL_URL.format(code=code)
    url = base if page <= 1 else f"{base}page/{page}/"
    html = _get(url)
    if not html:
        return [], 0
    table = _MEMBER_TABLE_RE.search(html)
    if not table:
        return [], 0
    info = _PAGE_INFO_RE.search(html)
    total_pages = int(info.group(2)) if info else 1
    rows: list[dict] = []
    for tr in re.findall(r"<tr>(.*?)</tr>", table.group(1), re.S):
        cells = [_clean_cell(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        if len(cells) < 5 or not cells[1].isdigit():
            continue
        try:
            rank = int(cells[0])
        except ValueError:
            rank = 0
        rows.append({
            "rank": rank,
            "code": cells[1].zfill(6),
            "name": cells[2],
            "pct": _parse_float(cells[4]),
            "turnover": _parse_float(cells[7]) if len(cells) > 7 else np.nan,
            "amount": _parse_amount(cells[10]) if len(cells) > 10 else np.nan,
        })
    return rows, total_pages


def _fetch_em_members(board_name: str) -> pd.DataFrame:
    """东方财富概念成分（单次请求拿全量名单，限流时返回空表）。"""
    try:
        import akshare as ak

        df = ak.stock_board_concept_cons_em(symbol=board_name)
    except Exception:  # noqa: BLE001 - 东财限流时回退同花顺
        return pd.DataFrame()
    if df is None or df.empty:
        return pd.DataFrame()
    code_col = next((c for c in ("代码", "股票代码") if c in df.columns), None)
    name_col = next((c for c in ("名称", "股票简称") if c in df.columns), None)
    if not code_col or not name_col:
        return pd.DataFrame()
    out = pd.DataFrame({
        "rank": range(1, len(df) + 1),
        "code": df[code_col].astype(str).str.zfill(6),
        "name": df[name_col].astype(str),
        "pct": np.nan,
        "amount": np.nan,
        "turnover": np.nan,
    })
    return out[out["code"] != "000000"].drop_duplicates("code", keep="last")


def _fetch_ths_members(
    board_name: str,
    catalog: dict[str, str] | None = None,
    max_pages: int = 5,
    workers: int = 5,
) -> pd.DataFrame:
    """同花顺概念详情页前几页成分股（含当日涨幅、成交额、换手率；第 6 页起需登录）。"""
    catalog = catalog if catalog is not None else fetch_concept_catalog()
    code = catalog.get(board_name)
    if not code:
        hit = db.query(
            "SELECT board_code FROM concept_board "
            "WHERE board_name = ? AND board_code != '' ORDER BY trade_date DESC LIMIT 1",
            (board_name,),
        )
        if not hit.empty:
            code = str(hit.iloc[0]["board_code"])
    if not code:
        return pd.DataFrame()
    first, total = fetch_concept_members_page(code, 1)
    if not first:
        return pd.DataFrame()
    pages = min(max(total, 1), max_pages)
    rows = list(first)
    if pages > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for part, _ in pool.map(
                lambda p: fetch_concept_members_page(code, p), range(2, pages + 1)
            ):
                rows.extend(part)
    return pd.DataFrame(rows).drop_duplicates("code", keep="last")


def fetch_concept_all_members(
    board_name: str,
    catalog: dict[str, str] | None = None,
    max_pages: int = 5,
    workers: int = 5,
) -> pd.DataFrame:
    """合并多源概念成分：东财全量名单 + 同花顺当日涨幅榜 + 本地历史成分。"""
    em = _fetch_em_members(board_name)
    ths = _fetch_ths_members(board_name, catalog=catalog, max_pages=max_pages, workers=workers)
    frames = [f for f in (em, ths) if not f.empty]
    known = db.query("SELECT code, name FROM concept_member WHERE board_name = ?", (board_name,))
    if not known.empty:
        frames.append(
            pd.DataFrame({
                "rank": range(1, len(known) + 1),
                "code": known["code"].astype(str).str.zfill(6),
                "name": known["name"].astype(str),
                "pct": np.nan, "amount": np.nan, "turnover": np.nan,
            })
        )
    if not frames:
        return pd.DataFrame()
    merged = pd.concat(frames, ignore_index=True)
    merged["code"] = merged["code"].astype(str).str.zfill(6)
    merged = merged.sort_values("rank").drop_duplicates("code", keep="first")
    # 同花顺页面给出的当日行情优先于空值
    quote = ths.set_index("code")[["pct", "amount", "turnover", "rank"]] if not ths.empty else pd.DataFrame()
    if not quote.empty:
        for col in ("pct", "amount", "turnover"):
            merged.loc[merged["code"].isin(quote.index), col] = merged["code"].map(quote[col])
        merged.loc[merged["code"].isin(quote.index), "rank"] = merged["code"].map(quote["rank"])
    merged = merged[merged["code"].str.len() == 6].sort_values("rank").reset_index(drop=True)
    merged["board_name"] = board_name
    return merged


def load_concept_members(
    trade_date: str,
    board_name: str,
    catalog: dict[str, str] | None = None,
    refresh: bool = False,
) -> pd.DataFrame:
    """读取指定交易日、概念的全部成分股；本地无快照时按同花顺分页抓取并落库。

    历史交易日的行情列不写入实时抓取值，避免把当前行情误当作历史行情。
    """
    if not refresh:
        cached = db.query(
            "SELECT * FROM concept_member_daily WHERE trade_date = ? AND board_name = ?",
            (trade_date, board_name),
        )
        if not cached.empty:
            # 新增交易日之后，旧快照里的实时行情不再属于该历史日期
            if trade_date != (db.get_latest_date() or trade_date):
                for col in ("pct", "amount", "turnover"):
                    cached[col] = np.nan
            return cached.sort_values("rank").reset_index(drop=True)
    df = fetch_concept_all_members(board_name, catalog=catalog)
    if df.empty:
        return pd.DataFrame()
    is_latest = trade_date == (db.get_latest_date() or trade_date)
    now = datetime.now().isoformat(timespec="seconds")
    out = pd.DataFrame({
        "trade_date": trade_date,
        "board_name": board_name,
        "code": df["code"],
        "name": df["name"],
        "rank": df["rank"],
        "pct": df["pct"] if is_latest else np.nan,
        "amount": df["amount"] if is_latest else np.nan,
        "turnover": df["turnover"] if is_latest else np.nan,
        "updated_at": now,
    })
    db.save_df("concept_member_daily", out, replace_partition=False)
    db.save_df(
        "concept_member",
        pd.DataFrame({
            "board_name": board_name, "code": df["code"],
            "name": df["name"], "updated_at": now,
        }),
        replace_partition=False,
    )
    return out
