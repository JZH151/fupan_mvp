"""消息面榜单：聚合 AkShare 公开财经快讯，按题材关键词打标签并排序。"""
from __future__ import annotations

import html
import os
import re
import sys
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from urllib.request import Request, urlopen

import akshare as ak
import numpy as np
import pandas as pd

from data_pipeline.fetch_daily import safe_call

STRONG_BULL = (
    "中标", "获批", "增持", "回购", "预增", "预盈", "扭亏", "超预期", "拟收购",
    "重组", "涨价", "创新高", "涨停", "大涨", "签署", "落地",
)
WEAK_BULL = (
    "订单", "合作", "突破", "投产", "量产", "首次", "达成", "增长", "拉升",
    "分红", "扩产", "扩张", "新高", "签约", "中标",
)
BEARISH = ("减持", "亏损", "跌停", "下滑", "处罚", "立案", "退市", "预亏", "终止", "涉嫌", "风险提示")


def _norm(text: str) -> str:
    return (
        str(text).replace("Ａ", "A").replace("Ｂ", "B").replace("Ｃ", "C")
        .replace("Ｄ", "D").replace("Ｅ", "E")
    ).replace(" ", "").replace("\u3000", "").lower()


def _universe_csv_path() -> Path | None:
    """按 用户数据目录 -> 打包资源目录 -> 源码目录 的顺序查找本地股票表。"""
    candidates: list[Path] = []
    data_dir = os.getenv("FUPAN_DATA_DIR")
    if data_dir:
        candidates.append(Path(data_dir) / "stock_universe.csv")
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "data" / "stock_universe.csv")
    candidates.append(Path(__file__).resolve().parents[1] / "data" / "stock_universe.csv")
    for path in candidates:
        if path.exists():
            return path
    return None


def _build_universe(df: pd.DataFrame) -> tuple[dict[str, str], dict[str, str], set[str]]:
    name_to_code: dict[str, str] = {}
    code_to_name: dict[str, str] = {}
    for row in df.itertuples(index=False):
        code = str(row.code).zfill(6)
        display = str(row.name)
        code_to_name[code] = display
        key = _norm(display)
        if len(key) >= 3:
            name_to_code[key] = code
    return name_to_code, code_to_name, set(code_to_name)


@lru_cache(maxsize=1)
def load_stock_universe() -> tuple[dict[str, str], dict[str, str], set[str]]:
    """返回 (标准化名称->代码, 代码->展示名称, 代码集合)，进程内只加载一次。

    优先读随包附带的本地股票表（毫秒级）；仅在缺失时才联网拉取并落盘。
    """
    path = _universe_csv_path()
    if path is not None:
        try:
            df = pd.read_csv(path, dtype={"code": str})
            if not df.empty and {"code", "name"}.issubset(df.columns):
                df["code"] = df["code"].str.zfill(6)
                return _build_universe(df)
        except Exception:  # noqa: BLE001 - 本地表损坏时走网络兜底
            pass

    df = safe_call(ak.stock_info_a_code_name, tries=1)
    if df is None or df.empty:
        return {}, {}, set()
    out = pd.DataFrame({
        "code": df["code"].astype(str).str.zfill(6),
        "name": df["name"].astype(str),
    })
    target = Path(os.getenv("FUPAN_DATA_DIR") or str(Path(__file__).resolve().parents[1] / "data")) / "stock_universe.csv"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        out.to_csv(target, index=False, encoding="utf-8")
    except Exception:  # noqa: BLE001 - 只读目录时忽略落盘失败
        pass
    return _build_universe(out)

TOPIC_KEYWORDS: dict[str, tuple[str, ...]] = {
    "数据安全": ("数据安全", "网络安全", "信息安全", "密码"),
    "量子科技": ("量子",),
    "数字货币": ("数字货币", "稳定币", "比特币", "加密货币", "数字货币"),
    "华为昇腾": ("昇腾", "华为", "鸿蒙"),
    "国产芯片": ("国产芯片", "半导体", "芯片", "光刻", "晶圆"),
    "算力租赁": ("算力", "液冷", "数据中心", "IDC", "服务器"),
    "人工智能": ("人工智能", "AI", "大模型", "DeepSeek", "AIGC", "智能体"),
    "机器人": ("机器人", "人形机器人", "减速器", "丝杠", "灵巧手"),
    "存储芯片": ("存储芯片", "HBM", "DRAM", "NAND"),
    "军工": ("军工", "国防", "导弹", "航空发动机"),
    "低空经济": ("低空经济", "eVTOL", "无人机", "通航"),
    "新能源": ("光伏", "储能", "锂电", "固态电池", "风电"),
    "自动驾驶": ("自动驾驶", "智能驾驶", "车路云", "无人驾驶"),
    "教育": ("教育", "基础教育", "高校"),
    "化工": ("化工", "特种化工", "化肥", "磷化工"),
    "消费": ("消费", "白酒", "零售", "免税"),
    "医药": ("医药", "创新药", "医疗", "生物医药"),
    "房地产": ("房地产", "楼市", "地产"),
    "有色": ("铜", "铝", "黄金", "稀土", "锂矿"),
    "政策": ("国务院", "发改委", "证监会", "央行", "财政部", "政策", "规划"),
}


def _pub_time(value) -> pd.Timestamp:
    if value is None or value is pd.NaT:
        return pd.NaT
    return pd.to_datetime(str(value), errors="coerce")


def _news_em() -> pd.DataFrame:
    df = safe_call(__import__("akshare").stock_news_global_em, tries=2)
    if df is None or df.empty:
        return pd.DataFrame()
    return pd.DataFrame({
        "title": df.get("标题", "").astype(str),
        "summary": df.get("摘要", "").astype(str),
        "pub_time": df.get("发布时间", "").map(_pub_time),
        "source": "东方财富",
        "url": df.get("链接", "").astype(str) if "链接" in df else "",
    })


def _news_cls() -> pd.DataFrame:
    df = safe_call(__import__("akshare").stock_news_global_cls, tries=2)
    if df is None or df.empty:
        return pd.DataFrame()
    pub = df.get("发布日期", "").astype(str) + " " + df.get("发布时间", "").astype(str)
    return pd.DataFrame({
        "title": df.get("标题", "").astype(str),
        "summary": df.get("内容", "").astype(str),
        "pub_time": pub.map(_pub_time),
        "source": "财联社",
        "url": "",
    })


def _news_ths() -> pd.DataFrame:
    df = safe_call(__import__("akshare").stock_news_global_ths, tries=2)
    if df is None or df.empty:
        return pd.DataFrame()
    return pd.DataFrame({
        "title": df.get("标题", "").astype(str),
        "summary": df.get("内容", "").astype(str),
        "pub_time": df.get("发布时间", "").map(_pub_time),
        "source": "同花顺",
        "url": df.get("链接", "").astype(str) if "链接" in df else "",
    })


def _news_sina() -> pd.DataFrame:
    df = safe_call(__import__("akshare").stock_news_global_sina, tries=2)
    if df is None or df.empty:
        return pd.DataFrame()
    return pd.DataFrame({
        "title": df.get("内容", "").astype(str),
        "summary": "",
        "pub_time": df.get("时间", "").map(_pub_time),
        "source": "新浪财经",
        "url": "",
    })


def _fetch_news_raw() -> pd.DataFrame:
    """并行聚合东方财富 / 财联社 / 同花顺 / 新浪快讯，返回标准化消息表。"""
    frames: list[pd.DataFrame] = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(fn) for fn in (_news_em, _news_cls, _news_ths, _news_sina)]
        for future in futures:
            try:
                df = future.result()
            except Exception:  # noqa: BLE001 - 单源失败不影响其他来源
                df = pd.DataFrame()
            if df is not None and not df.empty:
                frames.append(df)

    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames, ignore_index=True)
    out["title"] = out["title"].fillna("").astype(str).str.strip()
    out = out[out["title"].str.len() > 4]
    out = out.drop_duplicates("title", keep="first")
    out["pub_time"] = pd.to_datetime(out["pub_time"], errors="coerce")
    return out.sort_values("pub_time", ascending=False).reset_index(drop=True)


_NEWS_CACHE: dict[str, object] = {"date": "", "frame": None}


def fetch_news(force: bool = False) -> pd.DataFrame:
    """按自然日缓存当日新闻；同一日期内重复调用直接返回缓存副本。

    新闻页需要新鲜快讯时传 force=True 强刷；选股等内部调用走缓存，
    避免每次交互都重复拉取四路接口（约 5 秒）。
    """
    today = datetime.now().strftime("%Y-%m-%d")
    if not force and _NEWS_CACHE["date"] == today and _NEWS_CACHE["frame"] is not None:
        return _NEWS_CACHE["frame"].copy()  # type: ignore[union-attr]
    frame = _fetch_news_raw()
    _NEWS_CACHE["date"] = today
    _NEWS_CACHE["frame"] = frame
    return frame.copy()


def tag_text(text: str) -> list[str]:
    """根据关键词词典返回命中的题材标签。"""
    tags = []
    for topic, keywords in TOPIC_KEYWORDS.items():
        if any(keyword.lower() in text.lower() for keyword in keywords):
            tags.append(topic)
    return tags


def rank_news(news: pd.DataFrame, top: int = 30, keyword: str = "", topic: str = "") -> pd.DataFrame:
    """按题材命中数量与时间新鲜度排序。"""
    if news is None or news.empty:
        return pd.DataFrame()
    df = news.copy()
    if keyword.strip():
        kw = keyword.strip().lower()
        df = df[df["title"].str.lower().str.contains(kw, regex=False)
                | df["summary"].fillna("").str.lower().str.contains(kw, regex=False)]
    if topic and topic != "全部":
        df = df[df["tags"].apply(lambda tags: topic in tags)]

    now = pd.Timestamp.now()
    def freshness(t: pd.Timestamp) -> float:
        if pd.isna(t):
            return 0.0
        delta = now - t
        if delta < timedelta(hours=2):
            return 8.0
        if delta < timedelta(hours=6):
            return 5.0
        if delta < timedelta(days=1):
            return 3.0
        return 0.0

    df["score"] = df["tags"].apply(len) * 10 + df["pub_time"].apply(freshness)
    return df.sort_values(["score", "pub_time"], ascending=False).head(top).reset_index(drop=True)


def with_tags(news: pd.DataFrame) -> pd.DataFrame:
    if news is None or news.empty:
        return pd.DataFrame()
    df = news.copy()
    df["tags"] = df.apply(lambda r: tag_text(f"{r['title']} {r.get('summary', '')}"), axis=1)
    return df


def _quote_symbol(code: str) -> str:
    """把 6 位 A 股代码转成腾讯行情代码。"""
    if code.startswith(("6", "9")):
        return "sh" + code
    if code.startswith(("4", "8")):
        return "bj" + code
    return "sz" + code


def fetch_latest_prices(codes: Iterable[str] | None = None) -> dict[str, dict[str, float]]:
    """返回 代码 -> {最新价, 涨跌幅}。

    传入代码列表时走腾讯批量报价（一次请求最多 60 只，毫秒级）；
    不传代码时保留全市场快照兜底。
    """
    if codes is None:
        df = safe_call(ak.stock_zh_a_spot_tx, tries=2)
        if df is None or df.empty:
            return {}
        out: dict[str, dict[str, float]] = {}
        for row in df.itertuples(index=False):
            code = re.sub(r"^(sh|sz|bj)", "", str(row.code))
            if len(code) != 6 or not code.isdigit():
                continue
            def val(name: str) -> float:
                try:
                    v = float(getattr(row, name))
                    return v if np.isfinite(v) else np.nan
                except (AttributeError, TypeError, ValueError):
                    return np.nan
            out[code] = {"price": val("zxj"), "pct": val("zdf")}
        return out

    wanted: list[str] = []
    for raw in codes:
        code = re.sub(r"^(sh|sz|bj)", "", str(raw)).strip()
        if len(code) == 6 and code.isdigit() and code not in wanted:
            wanted.append(code)
    if not wanted:
        return {}

    out: dict[str, dict[str, float]] = {}
    for start in range(0, len(wanted), 60):
        batch = wanted[start:start + 60]
        url = "https://qt.gtimg.cn/q=" + ",".join(_quote_symbol(c) for c in batch)
        try:
            request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urlopen(request, timeout=6) as response:
                text = response.read().decode("gbk", errors="ignore")
        except Exception:  # noqa: BLE001 - 单批失败不影响其他批次
            continue
        for line in text.split(";"):
            line = line.strip()
            if not line.startswith("v_") or "=" not in line:
                continue
            code = re.sub(r"^(sh|sz|bj)", "", line[2:line.index("=")])
            payload = line.split("=", 1)[1].strip().strip('"')
            fields = payload.split("~")
            if len(fields) <= 32:
                continue
            try:
                price = float(fields[3])
                pct = float(fields[32])
            except (TypeError, ValueError):
                continue
            out[code] = {
                "price": price if np.isfinite(price) else np.nan,
                "pct": pct if np.isfinite(pct) else np.nan,
            }
    return out


def extract_bullish_stocks(news: pd.DataFrame, top: int = 60) -> pd.DataFrame:
    """从快讯中提取利好个股：识别股票名称/代码 + 利好关键词，给出消息驱动分。"""
    if news is None or news.empty:
        return pd.DataFrame()
    name_to_code, code_to_name, codes = load_stock_universe()
    if not codes:
        return pd.DataFrame()

    names = list(name_to_code)
    now = pd.Timestamp.now()
    rows: list[dict] = []
    for news_row in news.itertuples(index=False):
        # 只解析标题，避免正文里顺带提到的其他公司被误判为利好个股。
        text = _norm(news_row.title)
        if not text:
            continue
        bull = [kw for kw in STRONG_BULL if kw in text]
        bull += [kw for kw in WEAK_BULL if kw in text and kw not in bull]
        bear = [kw for kw in BEARISH if kw in text]
        if not bull:
            continue
        net = len([k for k in bull if k in STRONG_BULL]) * 3 + len([k for k in bull if k not in STRONG_BULL]) - 2 * len(bear)
        if net <= 0:
            continue

        hit_codes = {c for c in re.findall(r"(?<!\d)\d{6}(?!\d)", text) if c in codes}
        hit_codes.update(name_to_code[n] for n in names if len(n) >= 3 and n in text)
        if not hit_codes:
            continue

        pub = getattr(news_row, "pub_time", pd.NaT)
        fresh = 0.0
        if isinstance(pub, pd.Timestamp) and not pd.isna(pub):
            delta = now - pub
            fresh = 6.0 if delta < timedelta(hours=2) else (4.0 if delta < timedelta(hours=6) else 2.0)
        tags = getattr(news_row, "tags", []) or []
        for code in hit_codes:
            rows.append({
                "代码": code,
                "名称": code_to_name.get(code, code),
                "利好标题": str(news_row.title),
                "利好关键词": "、".join(sorted(set(bull))[:6]),
                "题材": "、".join(tags[:4]),
                "时间": pub.strftime("%m-%d %H:%M") if isinstance(pub, pd.Timestamp) and not pd.isna(pub) else "",
                "来源": getattr(news_row, "source", ""),
                "消息分": round(float(net + fresh + min(len(tags), 3)), 1),
            })

    if not rows:
        return pd.DataFrame()
    out = pd.DataFrame(rows).drop_duplicates(["代码", "利好标题"], keep="first")
    return out.sort_values("消息分", ascending=False).head(top).reset_index(drop=True)


def rank_card_html(row: pd.Series, index: int) -> str:
    """生成消息面榜单卡片 HTML。"""
    rank = index + 1
    top_class = f" top{rank}" if rank <= 3 else ""
    tags = row.get("tags", []) or []
    tag_html = "".join(
        f'<span class="news-tag {"hot" if i < 2 else ""}">{html.escape(str(t))}</span>'
        for i, t in enumerate(tags[:5])
    )
    title = html.escape(str(row.get("title", "")))
    summary = html.escape(str(row.get("summary", "") or "").strip())
    if len(summary) > 80:
        summary_html = (
            '<details class="rank-detail"><summary>展开详情</summary>'
            f"<p>{summary}</p></details>"
        )
    elif summary:
        summary_html = f'<div class="rank-summary">{summary}</div>'
    else:
        summary_html = ""
    pub = row.get("pub_time")
    pub_text = pub.strftime("%m-%d %H:%M") if isinstance(pub, pd.Timestamp) and not pd.isna(pub) else ""
    source = html.escape(str(row.get("source", "")))
    return (
        f'<div class="rank-card{top_class}">'
        f'<div class="rank-num">{rank}</div>'
        f'<div class="rank-body">'
        f'<div class="rank-title">{title}</div>'
        f'<div class="rank-tags">{tag_html}</div>'
        f"{summary_html}"
        f'<div class="rank-meta">{pub_text} · {source}</div>'
        f'</div></div>'
    )
