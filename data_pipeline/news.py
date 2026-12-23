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
from urllib.parse import quote
from urllib.request import Request, urlopen

import akshare as ak
import numpy as np
import pandas as pd

from data_pipeline import db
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

# 快讯题材标签 → 本地概念/板块名称关键字：同花顺概念名多带「概念」后缀或细分方向，
# 用别名子串匹配把「机器人」映射到 机器人概念 / 人形机器人 / 减速器 等全部板块成分。
THEME_BOARD_ALIASES: dict[str, tuple[str, ...]] = {
    "数据安全": ("数据安全", "网络安全", "信息安全", "国产操作系统", "信创", "电子身份证", "数据确权", "数字水印"),
    "量子科技": ("量子",),
    "数字货币": ("数字货币", "跨境支付", "Web3.0", "移动支付", "区块链", "电子身份证"),
    "华为昇腾": ("华为", "鸿蒙", "昇腾"),
    "国产芯片": ("芯片", "半导体", "光刻", "晶圆", "先进封装", "MCU", "中芯国际"),
    "算力租赁": ("算力", "数据中心", "液冷", "服务器", "云计算", "东数西算", "IDC", "CPO", "铜缆高速连接"),
    "人工智能": ("人工智能", "AI", "AIGC", "ChatGPT", "多模态", "DeepSeek", "智谱", "大模型"),
    "机器人": ("机器人", "减速器", "机器视觉", "灵巧手", "工业母机", "PEEK材料"),
    "存储芯片": ("存储芯片", "HBM", "DRAM", "NAND", "先进封装", "半导体", "芯片"),
    "军工": ("军工", "国防", "军民融合", "大飞机", "航空发动机", "国产航母", "商业航天", "卫星导航"),
    "低空经济": ("低空经济", "无人机", "飞行汽车", "eVTOL", "通航", "卫星导航", "碳纤维"),
    "新能源": ("新能源", "光伏", "储能", "锂电", "固态电池", "风电", "钠离子电池", "充电桩", "氢能", "核电", "电力", "电池"),
    "自动驾驶": ("自动驾驶", "无人驾驶", "车联网", "智能座舱", "智能驾驶", "汽车电子", "汽车热管理", "毫米波雷达"),
    "教育": ("教育", "高校", "职业", "体育产业"),
    "化工": ("化工", "化肥", "磷化工", "氟化工", "煤化工", "草甘膦", "有机硅", "染料", "环氧丙烷", "PVDF", "民爆"),
    "消费": ("消费", "白酒", "零售", "免税", "旅游", "预制菜", "家电", "家用电器", "食品", "啤酒", "乳业",
             "宠物经济", "网红经济", "电商", "三胎", "冰雪", "IP经济", "谷子经济", "短剧", "游戏"),
    "医药": ("医药", "创新药", "医疗", "生物医药", "医疗器械", "减肥药", "仿制药", "CRO", "疫苗", "细胞免疫",
             "眼科", "脑机接口", "基因测序", "中药", "猴痘", "流感", "肝炎", "维生素", "辅助生殖", "医美"),
    "房地产": ("房地产", "楼市", "地产", "物业", "建筑", "水泥", "房屋检测", "装配式建筑", "建筑节能",
               "新型城镇化", "城中村", "装修", "家居"),
    "有色": ("有色", "黄金", "稀土", "锂矿", "铜", "铝", "小金属", "金属钴", "金属镍", "金属铅",
             "盐湖提锂", "永磁", "钨", "钛", "石墨烯"),
    "政策": ("国企改革", "央企", "中字头", "自贸区", "一带一路", "西部大开发", "乡村振兴", "统一大市场",
             "新型城镇化", "雄安", "京津冀", "粤港澳", "长三角", "专精特新", "创投", "参股", "并购重组", "股权转让"),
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

    def batch_quotes(batch: list[str]) -> dict[str, dict[str, float]]:
        url = "https://qt.gtimg.cn/q=" + ",".join(_quote_symbol(c) for c in batch)
        try:
            request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urlopen(request, timeout=6) as response:
                text = response.read().decode("gbk", errors="ignore")
        except Exception:  # noqa: BLE001 - 单批失败不影响其他批次
            return {}
        part: dict[str, dict[str, float]] = {}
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
            part[code] = {
                "price": price if np.isfinite(price) else np.nan,
                "pct": pct if np.isfinite(pct) else np.nan,
            }
        return part

    batches = [wanted[i:i + 60] for i in range(0, len(wanted), 60)]
    out: dict[str, dict[str, float]] = {}
    if not batches:
        return out
    if len(batches) == 1:
        return batch_quotes(batches[0])
    with ThreadPoolExecutor(max_workers=min(4, len(batches))) as pool:
        for part in pool.map(batch_quotes, batches):
            out.update(part)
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


@lru_cache(maxsize=1)
def _name_matcher() -> tuple[re.Pattern | None, dict[str, str], dict[str, str], set[str]]:
    """一次性编译全市场股票名正则，返回 (名称正则, 标准化名称->代码, 代码->名称, 代码集)。"""
    name_to_code, code_to_name, codes = load_stock_universe()
    pattern = None
    if name_to_code:
        ordered = sorted(name_to_code, key=len, reverse=True)
        pattern = re.compile("|".join(re.escape(n) for n in ordered))
    return pattern, name_to_code, code_to_name, codes


def _mentioned_codes(text: str) -> set[str]:
    """从标准化文本中识别股票名称与 6 位代码（仅保留全市场股票表内代码）。"""
    pattern, name_to_code, _, codes = _name_matcher()
    if not text or not codes:
        return set()
    hits = {c for c in re.findall(r"(?<!\d)\d{6}(?!\d)", text) if c in codes}
    if pattern is not None:
        for match in pattern.finditer(text):
            code = name_to_code.get(match.group(0))
            if code:
                hits.add(code)
    return hits


def load_concept_members() -> tuple[dict[str, str], dict[str, list[str]]]:
    """读取本地概念成分表：返回 (代码->名称, 概念名->成分代码列表)。

    成分来自同花顺概念页（近期涨停股覆盖的概念），用于把消息题材映射到可能受影响的成份股。
    """
    members = db.read_table("concept_member")
    if members.empty:
        return {}, {}
    members = members.copy()
    members["code"] = members["code"].astype(str).str.zfill(6)
    names = dict(zip(members["code"], members["name"].astype(str)))
    boards: dict[str, list[str]] = {}
    for board, group in members.groupby("board_name", sort=False):
        boards[str(board)] = list(dict.fromkeys(group["code"].tolist()))
    return names, boards


def _match_theme_boards(tags: Iterable[str], board_names: list[str]) -> dict[str, list[str]]:
    """把单个题材标签按别名映射到本地概念板块名称列表。"""
    matched: dict[str, list[str]] = {}
    for tag in tags or []:
        text = str(tag)
        aliases = THEME_BOARD_ALIASES.get(text, (text,))
        hits = [
            board for board in board_names
            if any(alias.lower() in board.lower() for alias in aliases)
        ]
        if hits:
            matched[text] = hits
    return matched


def _finite(value) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return float("nan")
    return num if np.isfinite(num) else float("nan")


def collect_affected(news: pd.DataFrame) -> tuple[dict[str, dict], list[str]]:
    """为每条快讯匹配可能影响的成份股：标题/摘要提及 + 题材概念成分。

    返回 (按标题索引的候选映射 {title: {"total", "stocks"}}, 需要补充行情的代码列表)。
    候选未截断，由 finalize_affected 附加行情、排序并截取展示数量。
    """
    if news is None or news.empty:
        return {}, []
    _, _, code_to_name, _ = _name_matcher()
    member_names, board_codes = load_concept_members()
    board_names = sorted(board_codes)

    all_tags: set[str] = set()
    for tags in news.get("tags", []):
        for tag in tags or []:
            all_tags.add(str(tag))
    tag_boards_all: dict[str, list[str]] = {}
    for tag in all_tags:
        hit = _match_theme_boards([tag], board_names)
        tag_boards_all[tag] = hit.get(tag, [])

    affected: dict[str, dict] = {}
    wanted: list[str] = []
    seen_codes: set[str] = set()
    for rec in news.itertuples(index=False):
        title = str(getattr(rec, "title", "") or "")
        summary = str(getattr(rec, "summary", "") or "")
        tags = getattr(rec, "tags", []) or []

        board_hits: dict[str, list[str]] = {}
        for tag in tags:
            for board in tag_boards_all.get(str(tag), []):
                for code in board_codes.get(board, []):
                    boards = board_hits.setdefault(code, [])
                    if board not in boards:
                        boards.append(board)

        title_hits = _mentioned_codes(_norm(title))
        summary_hits = _mentioned_codes(_norm(summary)) - title_hits

        stocks: list[dict] = []
        used: set[str] = set()
        for hits, reason, tier in (
            (title_hits, "标题提及", 0),
            (summary_hits, "摘要提及", 1),
        ):
            for code in sorted(hits):
                boards = board_hits.get(code, [])
                stocks.append({
                    "code": code,
                    "name": code_to_name.get(code) or member_names.get(code) or code,
                    "reason": reason,
                    "tier": tier,
                    "boards": boards[:2],
                    "hits": len(boards),
                })
                used.add(code)
        for code, boards in board_hits.items():
            if code in used:
                continue
            stocks.append({
                "code": code,
                "name": code_to_name.get(code) or member_names.get(code) or code,
                "reason": "题材成分",
                "tier": 2,
                "boards": boards[:2],
                "hits": len(boards),
            })
            used.add(code)

        for stock in stocks:
            if stock["code"] not in seen_codes:
                seen_codes.add(stock["code"])
                wanted.append(stock["code"])
        affected[title] = {"total": len(stocks), "stocks": stocks}
    return affected, wanted


def _affected_sort_key(stock: dict) -> tuple:
    """标题提及 > 摘要提及 > 题材成分；同层按题材重合数、当日涨幅排序。"""
    pct = stock.get("pct", float("nan"))
    has_pct = np.isfinite(pct)
    return (
        int(stock.get("tier", 2)),
        -int(stock.get("hits", 0)),
        0 if has_pct else 1,
        -(float(pct) if has_pct else 0.0),
        str(stock.get("code", "")),
    )


def finalize_affected(
    affected: dict[str, dict],
    quotes: dict[str, dict[str, float]] | None = None,
    limit: int = 12,
) -> dict[str, dict]:
    """为候选成份股补充最新价/涨跌幅，按相关性排序后每条消息最多保留 limit 只。"""
    quotes = quotes or {}
    out: dict[str, dict] = {}
    for title, info in affected.items():
        stocks = info.get("stocks", [])
        for stock in stocks:
            quote = quotes.get(stock["code"]) or {}
            stock["pct"] = _finite(quote.get("pct"))
            stock["price"] = _finite(quote.get("price"))
        stocks.sort(key=_affected_sort_key)
        out[title] = {
            "total": int(info.get("total", len(stocks))),
            "stocks": stocks[:limit],
        }
    return out


def _affected_html(affected: dict | None, stock_url=None) -> str:
    """生成卡片内「可能影响成份股」展开区的 HTML。"""
    if not affected:
        return ""
    stocks = affected.get("stocks") or []
    if not stocks:
        return ""
    total = int(affected.get("total", len(stocks)))
    items = []
    for stock in stocks:
        code = str(stock.get("code", ""))
        name = html.escape(str(stock.get("name", code)))
        href = html.escape(stock_url(code) if stock_url else f"/{quote('个股详情')}?code={code}")
        pct = stock.get("pct", float("nan"))
        if pct == pct and np.isfinite(pct):
            cls = "up" if pct > 0 else ("down" if pct < 0 else "flat")
            pct_html = f'<span class="{cls}">{pct:+.2f}%</span>'
        else:
            pct_html = ""
        boards = [str(b) for b in (stock.get("boards") or []) if b]
        board_html = ""
        if boards:
            board_name = boards[0]
            board_html = (
                f'<span class="affect-tag" title="{html.escape("、".join(boards))}">'
                f'{html.escape(board_name[:14])}{"…" if len(board_name) > 14 else ""}</span>'
            )
        reason = html.escape(str(stock.get("reason", "")))
        items.append(
            f'<a class="affect-stock" href="{href}" target="_blank" rel="noopener" title="{reason}">'
            f'<span class="affect-name">{name}</span>'
            f'<span class="affect-code">{code}</span>'
            f"{pct_html}{board_html}</a>"
        )
    note = "标题/摘要提及优先，题材成分按概念重合度与当日涨幅排序；点名称查看个股详情"
    if total > len(stocks):
        note = f"共匹配 {total} 只，展示权重最高的 {len(stocks)} 只；{note}"
    return (
        '<details class="rank-detail rank-affect">'
        f"<summary>可能影响成份股 · {total} 只</summary>"
        f'<div class="affect-list">{"".join(items)}</div>'
        f'<div class="affect-note">{note}</div>'
        "</details>"
    )


def rank_card_html(
    row: pd.Series,
    index: int,
    affected: dict | None = None,
    stock_url=None,
) -> str:
    """生成消息面榜单卡片 HTML；affected 为可能影响成份股展开区数据。"""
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
    stock_html = _affected_html(affected, stock_url=stock_url)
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
        f"{stock_html}"
        f'<div class="rank-meta">{pub_text} · {source}</div>'
        f'</div></div>'
    )
