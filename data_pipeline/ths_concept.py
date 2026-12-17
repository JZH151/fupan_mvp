"""同花顺概念题材数据源：概念列表、个股所属概念、概念板块涨幅/涨跌家数/成交额。

东方财富概念接口（stock_board_concept_*_em）常被限流；这里直接抓取同花顺
公开页面作为概念数据源，写入 concept_board / concept_member /
concept_board_daily，供题材热度、连板梯队与题材轮动页使用。
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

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


def fetch_concept_catalog() -> dict[str, str]:
    """同花顺概念名称 → 概念代码 映射。

    概念详情索引页只有 351 个旧概念；新概念（如 DeepSeek、AI 眼镜等）只在
    「概念时间表」里出现，合并前 5 页补全。
    """
    html = _get(CONCEPT_LIST_URL)
    items = re.findall(r'href="[^"]*/code/(\d+)/"[^>]*>([^<]+)</a>', html)
    mapping = {name.strip(): code for code, name in items if name.strip()}
    with ThreadPoolExecutor(max_workers=5) as pool:
        for pairs in pool.map(_timeline_concepts, range(1, 6)):
            for name, code in pairs:
                mapping.setdefault(name, code)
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
