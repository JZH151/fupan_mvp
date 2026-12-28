"""盘中选股：交易时段实时行情快照 + 多因子评分，输出实时候选池。

数据源与口径：
- 实时快照：腾讯行情排行接口（16 线程并发分页 + 连接复用，全市场约 5500 只、
  约 3~4 秒；含量比、涨速、换手率、成交额、流通市值、主力净流入与最新价/涨跌额），失败时退回
  AkShare 东财 ``stock_zh_a_spot_em``（含今开/最高/最低/5 分钟涨跌，但 push2
  经常限流）。两种快照归一化为同一字段表，缺失字段在评分里按中性分处理。
- 盘中涨停池/炸板池：东财 ``stock_zt_pool_em`` / ``stock_zt_pool_zbgc_em``
  （当日日期），补充封板资金、首次封板时间、炸板次数与连板数；只在周一至周五
  拉取（周末快照为最近交易日收盘数据，与当日涨停池不匹配，封单维度按涨停价推断）。
- 题材映射：复用本地最近交易日的 ``sector_heat`` 与 ``concept_member`` /
  ``limit_up`` / ``board_tier`` 概念标签，作为盘中主线题材的近似。
- 实时情绪：用全市场快照估算涨跌家数、涨停/跌停/炸板、涨幅中位数与昨涨停今日
  溢价，按与盘后情绪温度一致的阈值划分阶段，并复用 ``sentiment_gate`` 做仓位
  门控（冰点档不入选）。

所有评分仅使用抓取时刻的公开行情快照，不含未来数据，也不构成投资建议。
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

import akshare as ak
import numpy as np
import pandas as pd
import requests

from data_pipeline import db
from data_pipeline.fetch_daily import safe_call
from data_pipeline.selector import sentiment_gate

BEIJING_TZ = timezone(timedelta(hours=8))
_EPS = 0.005

# 六维评分（满分 100）：盘中资金与封板质量为先，动量/盘口次之，题材与情绪降权
WEIGHTS = {"动量": 20, "资金": 30, "盘口": 15, "封板": 25, "题材": 5, "情绪": 5}

# 高质量精选门槛（默认启用）：排除炸板回落、换手过高与封单不坚决的弱板，宁缺毋滥
QUALITY_LIMITS = {"max_turnover": 12.0, "min_seal_amount_ratio": 0.15}

# 选股模式：对候选池的过滤条件与排序偏好（用户可在页面再叠加最低量比/成交额门槛）
MODES: dict[str, dict] = {
    "综合评分": {
        "min_pct": 3.0, "max_pct": None, "min_lb": 1.2, "max_lb": None,
        "min_amount": 1e8, "state": "any", "above_vwap": False, "min_speed": None,
        "min_amplitude": None, "min_turnover": None, "max_turnover": None,
        "min_range_pos": None, "sort_speed": False,
        "desc": "全市场涨幅≥3%、量比≥1.2、成交额≥1 亿的放量强势股，按六维评分排序",
    },
    "强势涨停": {
        "min_pct": 8.0, "max_pct": None, "min_lb": 1.2, "max_lb": None,
        "min_amount": 1e8, "state": "near_limit", "above_vwap": False, "min_speed": None,
        "min_amplitude": None, "min_turnover": None, "max_turnover": None,
        "min_range_pos": None, "sort_speed": False,
        "desc": "涨停 / 触板 / 距涨停≤1.5% 的冲板股，重点看封单、首封时间与连板地位",
    },
    "半路强势": {
        "min_pct": 4.0, "max_pct": 8.0, "min_lb": 1.5, "max_lb": None,
        "min_amount": 1e8, "state": "unsealed", "above_vwap": True, "min_speed": 0.0,
        "min_amplitude": None, "min_turnover": None, "max_turnover": None,
        "min_range_pos": None, "sort_speed": False,
        "desc": "涨 4%~8% 尚未封板、量比≥1.5、站上分时均价且涨速不为负的半路股",
    },
    "盘中异动": {
        "min_pct": 0.0, "max_pct": None, "min_lb": 1.3, "max_lb": None,
        "min_amount": 8e7, "state": "unsealed", "above_vwap": False, "min_speed": 1.2,
        "min_amplitude": None, "min_turnover": None, "max_turnover": None,
        "min_range_pos": None, "sort_speed": True,
        "desc": "5 分钟涨速≥1.2% 的盘中急拉股（涨幅≥0、量比≥1.3、未封板），按涨速排序",
    },
    "低吸企稳": {
        "min_pct": -3.0, "max_pct": 3.5, "min_lb": 0.7, "max_lb": 2.0,
        "min_amount": 8e7, "state": "any", "above_vwap": True, "min_speed": None,
        "min_amplitude": 2.0, "min_turnover": 1.0, "max_turnover": 8.0,
        "min_range_pos": 0.5, "sort_speed": False,
        "desc": "涨跌 -3%~+3.5%、站上分时均价、量比 0.7~2 且换手适中的盘中企稳标的",
    },
}

_TX_URL = "https://proxy.finance.qq.com/cgi/cgi-bin/rank/hs/getBoardRankList"
_TX_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Referer": "https://stockapp.finance.qq.com/mstats/",
}
_TX_LOCAL = threading.local()
_POOL_CACHE: dict[str, tuple[float, pd.DataFrame, pd.DataFrame]] = {}
_POOL_CACHE_LOCK = threading.Lock()
_POOL_CACHE_TTL = 20.0


# --------------------------------------------------------------------------- #
# 通用工具
# --------------------------------------------------------------------------- #
def _num(frame: pd.DataFrame, col: str) -> pd.Series:
    """安全取列并转数值；缺失列返回全 NaN。"""
    if col not in frame.columns:
        return pd.Series(np.nan, index=frame.index, dtype=float)
    return pd.to_numeric(frame[col], errors="coerce")


def _rank_pct(values: pd.Series) -> pd.Series:
    """0~1 排名百分位；全同值时返回 0，避免把无差异数据当成强弱。"""
    if values.nunique(dropna=False) <= 1:
        return pd.Series(0.0, index=values.index)
    return values.rank(pct=True)


def _fmt_time(text: object) -> str:
    """把 HHMMSS / HH:MM:SS 统一成 HH:MM；无法识别时原样返回。"""
    raw = str(text or "").strip()
    if not raw or raw.lower() in ("nan", "none", "nat"):
        return ""
    digits = raw.replace(":", "")
    if digits.isdigit() and len(digits) >= 4:
        return f"{digits[:2]}:{digits[2:4]}"
    return raw


def _seal_minutes(text: object) -> float:
    """解析首次封板时间为当日分钟数；无法解析返回 NaN。"""
    raw = str(text or "").strip()
    if not raw or raw.lower() in ("nan", "none"):
        return np.nan
    parts = raw.split(":")
    try:
        if len(parts) >= 2:
            return float(int(parts[0]) * 60 + int(parts[1]))
        if len(raw) >= 4 and raw[:4].isdigit():
            return float(int(raw[:2]) * 60 + int(raw[2:4]))
    except (TypeError, ValueError):
        return np.nan
    return np.nan


# --------------------------------------------------------------------------- #
# 交易时段（北京时间）
# --------------------------------------------------------------------------- #
def _now_beijing(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(BEIJING_TZ)
    if now.tzinfo is None:
        return now.replace(tzinfo=BEIJING_TZ)
    return now.astimezone(BEIJING_TZ)


def session_state(now: datetime | None = None) -> dict:
    """按北京时间判断 A 股交易时段（节假日按工作日处理，由快照数据体现）。"""
    bj = _now_beijing(now)
    minutes = bj.hour * 60 + bj.minute
    weekday = bj.weekday() < 5
    if not weekday:
        label, live = "周末休市", False
    elif minutes < 9 * 60 + 15:
        label, live = "盘前", False
    elif minutes < 9 * 60 + 25:
        label, live = "集合竞价", False
    elif minutes < 9 * 60 + 30:
        label, live = "竞价结束待开盘", False
    elif minutes < 11 * 60 + 30:
        label, live = "上午交易", True
    elif minutes < 13 * 60:
        label, live = "午间休市", False
    elif minutes < 15 * 60:
        label, live = "下午交易", True
    else:
        label, live = "已收盘", False
    return {
        "now": bj.strftime("%Y-%m-%d %H:%M:%S"),
        "date": bj.strftime("%Y-%m-%d"),
        "weekday": weekday,
        "is_live": live,
        "label": label,
    }


# --------------------------------------------------------------------------- #
# 实时快照
# --------------------------------------------------------------------------- #
def _tx_session() -> requests.Session:
    """每个请求线程复用一个 Session（HTTP keep-alive），避免每页重复 TLS 握手。"""
    sess = getattr(_TX_LOCAL, "session", None)
    if sess is None:
        sess = requests.Session()
        sess.headers.update(_TX_HEADERS)
        _TX_LOCAL.session = sess
    return sess


def _tx_page(offset: int, count: int = 200, tries: int = 2) -> tuple[int, list[dict]]:
    """腾讯行情排行单页（每页上限 200 条）；失败重试一次。"""
    params = {
        "_appver": "11.17.0", "board_code": "aStock", "sort_type": "price",
        "direct": "down", "offset": str(offset), "count": str(count),
    }
    last: Exception | None = None
    for attempt in range(tries):
        try:
            resp = _tx_session().get(_TX_URL, params=params, timeout=(3, 6))
            resp.raise_for_status()
            data = (resp.json() or {}).get("data") or {}
            return int(data.get("total") or 0), list(data.get("rank_list") or [])
        except Exception as exc:  # noqa: BLE001 - 网络/解析异常统一重试
            last = exc
            _TX_LOCAL.session = None  # 连接异常时丢弃坏连接，下次重建
            if attempt < tries - 1:
                time.sleep(0.2)
    raise last if last is not None else RuntimeError("腾讯快照请求失败")


def _parse_tx(raw: pd.DataFrame) -> pd.DataFrame:
    def num(col: str) -> pd.Series:
        if col not in raw.columns:
            return pd.Series(np.nan, index=raw.index, dtype=float)
        return pd.to_numeric(raw[col], errors="coerce")

    close = num("zxj")
    change = num("zd")
    out = pd.DataFrame({
        "code": raw["code"].astype(str).str.extract(r"(\d{6})", expand=False),
        "name": raw["name"].astype(str) if "name" in raw.columns else "",
        "close": close,
        "pct": num("zdf"),
        "change": change,
        "open": np.nan,
        "high": np.nan,
        "low": np.nan,
        "prev_close": close - change,
        "volume": num("volume") * 100.0,      # 手 -> 股
        "amount": num("turnover") * 1e4,      # 万元 -> 元
        "turnover": num("hsl"),               # 换手率 %
        "volume_ratio": num("lb"),            # 量比
        "speed": num("speed"),                # 涨速 %
        "pct_5min": np.nan,
        "amplitude": num("zf"),               # 振幅 %
        "float_mv": num("ltsz") * 1e8,        # 亿元 -> 元
        "total_mv": num("zsz") * 1e8,
        "main_net": num("zljlr") * 1e4,       # 主力净流入 万元 -> 元
    })
    state = raw["state"].astype(str) if "state" in raw.columns else pd.Series("", index=raw.index)
    out["suspended"] = state.str.upper().eq("S").fillna(False)
    out = out[out["code"].notna() & (out["code"] != "000000")].drop_duplicates("code")
    return out.reset_index(drop=True)


def _fetch_spot_tx() -> pd.DataFrame:
    """腾讯全市场实时快照：16 线程并发分页 + 连接复用（实测约 3.2 秒）。"""
    total, first = _tx_page(0)
    rows = list(first)
    if not rows:
        raise RuntimeError("腾讯实时快照返回空数据")
    if total > len(first):
        offsets = list(range(len(first), total, 200))
    else:
        offsets = []
    if offsets:
        with ThreadPoolExecutor(max_workers=16) as pool:
            futures = [pool.submit(_tx_page, off) for off in offsets]
            for fut in as_completed(futures):
                _, part = fut.result()
                rows.extend(part)
    return _parse_tx(pd.DataFrame(rows))


def _parse_em(raw: pd.DataFrame) -> pd.DataFrame:
    def num(col: str) -> pd.Series:
        if col not in raw.columns:
            return pd.Series(np.nan, index=raw.index, dtype=float)
        return pd.to_numeric(raw[col], errors="coerce")

    out = pd.DataFrame({
        "code": raw["代码"].astype(str).str.extract(r"(\d{6})", expand=False),
        "name": raw["名称"].astype(str) if "名称" in raw.columns else "",
        "close": num("最新价"),
        "pct": num("涨跌幅"),
        "change": num("涨跌额"),
        "open": num("今开"),
        "high": num("最高"),
        "low": num("最低"),
        "prev_close": num("昨收"),
        "volume": num("成交量") * 100.0,      # 手 -> 股
        "amount": num("成交额"),
        "turnover": num("换手率"),
        "volume_ratio": num("量比"),
        "speed": num("涨速"),
        "pct_5min": num("5分钟涨跌"),
        "amplitude": num("振幅"),
        "float_mv": num("流通市值"),
        "total_mv": num("总市值"),
        "main_net": np.nan,
    })
    out["suspended"] = False
    out = out[out["code"].notna() & (out["code"] != "000000")].drop_duplicates("code")
    return out.reset_index(drop=True)


def _fetch_spot_em() -> pd.DataFrame:
    raw = safe_call(ak.stock_zh_a_spot_em, tries=1)
    if raw is None or raw.empty or "代码" not in raw.columns:
        return pd.DataFrame()
    return _parse_em(raw)


def fetch_realtime_snapshot() -> tuple[pd.DataFrame, str, list[str]]:
    """拉取全市场实时快照：腾讯优先，失败时退回东财 push2。"""
    errors: list[str] = []
    try:
        snap = _fetch_spot_tx()
        if not snap.empty:
            return snap, "腾讯实时快照", errors
        errors.append("腾讯实时快照返回空数据")
    except Exception as exc:  # noqa: BLE001 - 任一源可用即可
        errors.append(f"腾讯实时快照失败：{exc}")
    try:
        snap = _fetch_spot_em()
        if not snap.empty:
            return snap, "东财实时快照", errors
        errors.append("东财实时快照返回空数据（push2 可能限流）")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"东财实时快照失败：{exc}")
    return pd.DataFrame(), "无", errors


# --------------------------------------------------------------------------- #
# 盘中涨停池 / 炸板池
# --------------------------------------------------------------------------- #
def _norm_zt(raw: object) -> pd.DataFrame:
    if not isinstance(raw, pd.DataFrame) or raw.empty or "代码" not in raw.columns:
        return pd.DataFrame()

    def num(col: str, fill: float = np.nan) -> pd.Series:
        if col not in raw.columns:
            return pd.Series(fill, index=raw.index, dtype=float)
        return pd.to_numeric(raw[col], errors="coerce").fillna(fill)

    code = raw["代码"].astype(str).str.extract(r"(\d{6})", expand=False).fillna("000000")
    out = pd.DataFrame({
        "code": code,
        "zt_seal_amount": num("封板资金"),
        "zt_break_count": num("炸板次数", 0.0),
        "zt_lianban": num("连板数", 1.0),
        "zt_first_seal": raw.get("首次封板时间", pd.Series("", index=raw.index)).astype(str),
    })
    out = out[out["code"] != "000000"].drop_duplicates("code", keep="last")
    return out.reset_index(drop=True)


def _norm_zb(raw: object) -> pd.DataFrame:
    if not isinstance(raw, pd.DataFrame) or raw.empty or "代码" not in raw.columns:
        return pd.DataFrame()

    def num(col: str, fill: float = np.nan) -> pd.Series:
        if col not in raw.columns:
            return pd.Series(fill, index=raw.index, dtype=float)
        return pd.to_numeric(raw[col], errors="coerce").fillna(fill)

    code = raw["代码"].astype(str).str.extract(r"(\d{6})", expand=False).fillna("000000")
    out = pd.DataFrame({
        "code": code,
        "zb_break_count": num("炸板次数", 1.0),
        "zb_first_seal": raw.get("首次封板时间", pd.Series("", index=raw.index)).astype(str),
    })
    out = out[out["code"] != "000000"].drop_duplicates("code", keep="last")
    return out.reset_index(drop=True)


def _fetch_pools(pool_date: str) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
    """盘中涨停/炸板池；同日 20 秒内复用，避免自动刷新高频冲击东财接口。"""
    errors: list[str] = []
    if not pool_date:
        return pd.DataFrame(), pd.DataFrame(), errors
    with _POOL_CACHE_LOCK:
        cached = _POOL_CACHE.get(pool_date)
    if cached and time.time() - cached[0] < _POOL_CACHE_TTL:
        zt_cached, zb_cached = cached[1], cached[2]
        if not zt_cached.empty or not zb_cached.empty:
            return zt_cached.copy(), zb_cached.copy(), errors
    ak_date = str(pool_date).replace("-", "")
    zt_raw = safe_call(ak.stock_zt_pool_em, date=ak_date, tries=1)
    zb_raw = safe_call(ak.stock_zt_pool_zbgc_em, date=ak_date, tries=1)
    zt = _norm_zt(zt_raw)
    zb = _norm_zb(zb_raw)
    if zt.empty and zb.empty:
        errors.append(f"盘中涨停池/炸板池暂不可用（{pool_date}），封板维度按涨停价推断")
    else:
        with _POOL_CACHE_LOCK:
            _POOL_CACHE.clear()
            _POOL_CACHE[pool_date] = (time.time(), zt.copy(), zb.copy())
    return zt, zb, errors


def _merge_pools(df: pd.DataFrame, zt_pool: pd.DataFrame | None,
                 zb_pool: pd.DataFrame | None) -> pd.DataFrame:
    out = df.copy()
    out["seal_amount"] = np.nan
    out["break_count"] = np.nan
    out["lianban"] = np.nan
    out["first_seal_time"] = ""
    zt = zt_pool if isinstance(zt_pool, pd.DataFrame) else pd.DataFrame()
    if not zt.empty and "code" in zt.columns:
        zt = zt.assign(code=zt["code"].astype(str).str.zfill(6)).drop_duplicates("code")
        zmap = zt.set_index("code")
        if "zt_seal_amount" in zmap.columns:
            out["seal_amount"] = out["code"].map(zmap["zt_seal_amount"]).astype(float)
        if "zt_break_count" in zmap.columns:
            out["break_count"] = out["code"].map(zmap["zt_break_count"]).astype(float)
        if "zt_lianban" in zmap.columns:
            out["lianban"] = out["code"].map(zmap["zt_lianban"]).astype(float)
        if "zt_first_seal" in zmap.columns:
            out["first_seal_time"] = (
                out["code"].map(zmap["zt_first_seal"]).fillna("").astype(str)
            )
    zb = zb_pool if isinstance(zb_pool, pd.DataFrame) else pd.DataFrame()
    if not zb.empty and "code" in zb.columns:
        zb = zb.assign(code=zb["code"].astype(str).str.zfill(6)).drop_duplicates("code")
        zmap = zb.set_index("code")
        if "zb_break_count" in zmap.columns:
            zb_breaks = out["code"].map(zmap["zb_break_count"]).astype(float)
            out["break_count"] = out["break_count"].where(out["break_count"].notna(), zb_breaks)
        if "zb_first_seal" in zmap.columns:
            zb_first = out["code"].map(zmap["zb_first_seal"]).fillna("").astype(str)
            current = out["first_seal_time"].fillna("").astype(str)
            out["first_seal_time"] = current.where(current.str.len() > 0, zb_first)
    return out


# --------------------------------------------------------------------------- #
# 字段派生与股票池
# --------------------------------------------------------------------------- #
def _prepare(snap: pd.DataFrame) -> pd.DataFrame:
    """派生涨停价、分时均价（VWAP）、日内位置等盘口指标，并标记可交易范围。"""
    df = snap.copy()
    df["code"] = df["code"].astype(str).str.extract(r"(\d{6})", expand=False).fillna("")
    df = df[df["code"].str.len() == 6].reset_index(drop=True)
    close = _num(df, "close")
    prev = _num(df, "prev_close")
    pct = _num(df, "pct")
    miss_pct = pct.isna() & prev.gt(0) & close.gt(0)
    pct = pct.where(~miss_pct, (close / prev.where(prev > 0) - 1) * 100)
    df["close"] = close
    df["prev_close"] = prev
    df["pct"] = pct

    board = df["code"].str.startswith(("60", "68", "00", "30"))
    df["limit_pct"] = np.where(df["code"].str.startswith(("30", "68")), 20.0, 10.0)
    df["limit_price"] = (prev * (1 + df["limit_pct"] / 100)).round(2)
    df["limit_down_price"] = (prev * (1 - df["limit_pct"] / 100)).round(2)
    valid = board & prev.gt(0) & close.gt(0) & pct.notna()
    df["is_limit_up"] = (valid & close.ge(df["limit_price"] - _EPS)).astype(bool)
    high = _num(df, "high")
    touched_high = high.ge(df["limit_price"] - _EPS) & valid
    df["is_touched"] = np.where(high.notna(), touched_high, df["is_limit_up"]).astype(bool)
    df["is_broken"] = (df["is_touched"] & ~df["is_limit_up"]).astype(bool)
    df["is_limit_down"] = (valid & close.le(df["limit_down_price"] + _EPS)).astype(bool)

    df["dist_to_limit"] = ((df["limit_price"] / close.where(close > 0) - 1) * 100).clip(lower=0.0)

    vol = _num(df, "volume")
    amt = _num(df, "amount")
    vwap = amt / vol.where(vol > 0)
    df["avg_price"] = vwap.where(vwap > 0, close)
    df["above_vwap"] = (close >= df["avg_price"] * 0.999).astype(bool)
    low = _num(df, "low")
    span = (high - low).where((high - low) > 0)
    df["range_pos"] = ((close - low) / span).where(span.notna()).clip(0.0, 1.0)
    opn = _num(df, "open")
    df["open_pct"] = ((opn / prev.where(prev > 0) - 1) * 100).where(opn > 0)

    name = df["name"].fillna("").astype(str) if "name" in df.columns else pd.Series("", index=df.index)
    if "suspended" in df.columns:
        susp = df["suspended"].fillna(False).astype(bool)
    else:
        susp = pd.Series(False, index=df.index)
    df["tradable"] = (
        valid & ~susp
        & ~name.str.contains("ST|退", regex=True, na=False)
        & ~name.str.match(r"^(N|C)", na=False)
        & amt.fillna(0).gt(0)
    ).astype(bool)
    return df


# --------------------------------------------------------------------------- #
# 题材映射（本地最近交易日热度 × 概念成员 / 概念标签）
# --------------------------------------------------------------------------- #
def _theme_maps(today: str | None = None) -> dict:
    """构建题材热度查找表；本地数据缺失时返回空映射（评分按中性处理）。"""
    maps: dict = {
        "board_heat": {}, "board_rank": {}, "top": set(), "leaders": {},
        "code_boards": {}, "trade_date": "",
    }
    try:
        dates = db.get_available_dates()
        today = today or _now_beijing().strftime("%Y-%m-%d")
        past = [d for d in dates if d <= today]
        trade_date = past[0] if past else (dates[0] if dates else "")
        maps["trade_date"] = trade_date
        heat = db.read_table("sector_heat", trade_date) if trade_date else pd.DataFrame()
        if not heat.empty:
            heat = heat.sort_values("heat_score", ascending=False).reset_index(drop=True)
            scores = pd.to_numeric(heat.get("heat_score"), errors="coerce").fillna(0.0).tolist()
            leaders = heat["leader_code"].astype(str).tolist() if "leader_code" in heat.columns else []
            n = len(heat)
            for i, (board, sc) in enumerate(zip(heat["board_name"].astype(str), scores)):
                maps["board_heat"][board] = float(sc)
                maps["board_rank"][board] = 1.0 - (i / max(1, n - 1))
                leader = str(leaders[i]).strip() if i < len(leaders) else ""
                if leader and leader.lower() not in ("nan", "none"):
                    maps["leaders"][board] = leader.zfill(6)
            maps["top"] = set(heat.head(3)["board_name"].astype(str))
        try:
            members = db.query("SELECT board_name, code FROM concept_member")
        except Exception:  # noqa: BLE001 - 概念成员表缺失时降级
            members = pd.DataFrame()
        if not members.empty:
            for board, code in zip(members["board_name"].astype(str), members["code"].astype(str)):
                maps["code_boards"].setdefault(code.zfill(6), set()).add(board)
        if trade_date:
            for table in ("limit_up", "board_tier"):
                try:
                    rows = db.read_table(table, trade_date)
                except Exception:  # noqa: BLE001
                    rows = pd.DataFrame()
                if rows.empty or "concept_tags" not in rows.columns or "code" not in rows.columns:
                    continue
                for code, tags in zip(rows["code"].astype(str), rows["concept_tags"]):
                    c = code.zfill(6)
                    for tag in str(tags or "").split(","):
                        tag = tag.strip()
                        if tag:
                            maps["code_boards"].setdefault(c, set()).add(tag)
    except Exception:  # noqa: BLE001 - 题材映射失败不影响主流程
        pass
    return maps


def _attach_theme(df: pd.DataFrame, maps: dict) -> pd.DataFrame:
    out = df.copy()
    code_boards = maps.get("code_boards") or {}
    heat = maps.get("board_heat") or {}
    rank = maps.get("board_rank") or {}
    leaders = maps.get("leaders") or {}
    top = maps.get("top") or set()

    theme_name: list[str] = []
    theme_rank: list[float] = []
    theme_heat: list[float] = []
    is_top: list[bool] = []
    is_leader: list[bool] = []
    for code in out["code"].astype(str):
        boards = [b for b in code_boards.get(code, ()) if b in heat]
        if not boards:
            theme_name.append("")
            theme_rank.append(np.nan)
            theme_heat.append(np.nan)
            is_top.append(False)
            is_leader.append(False)
            continue
        best = max(boards, key=lambda b: rank.get(b, 0.0))
        theme_name.append(best)
        theme_rank.append(float(rank.get(best, 0.0)))
        theme_heat.append(float(heat.get(best, 0.0)))
        is_top.append(best in top)
        is_leader.append(any(leaders.get(b) == code for b in boards))
    out["theme_name"] = theme_name
    out["theme_rank"] = theme_rank
    out["theme_heat"] = theme_heat
    out["is_top_theme"] = is_top
    out["is_leader"] = is_leader
    return out


# --------------------------------------------------------------------------- #
# 实时情绪（用全市场快照估算，档位与盘后情绪温度一致）
# --------------------------------------------------------------------------- #
def _intraday_sentiment(full: pd.DataFrame, zt_pool: pd.DataFrame | None,
                        zb_pool: pd.DataFrame | None) -> dict:
    pct = pd.to_numeric(full.get("pct"), errors="coerce") if "pct" in full.columns else pd.Series(dtype=float)
    up = int((pct > 0).sum())
    down = int((pct < 0).sum())
    flat = int((pct == 0).sum())
    zt_snap = int(full["is_limit_up"].sum()) if "is_limit_up" in full.columns else 0
    dt_count = int(full["is_limit_down"].sum()) if "is_limit_down" in full.columns else 0
    broken_snap = int(full["is_broken"].sum()) if "is_broken" in full.columns else 0

    zt = zt_pool if isinstance(zt_pool, pd.DataFrame) else pd.DataFrame()
    zb = zb_pool if isinstance(zb_pool, pd.DataFrame) else pd.DataFrame()
    if not zt.empty and "code" in zt.columns:
        zt_count = int(len(zt))
        zt_codes = set(zt["code"].astype(str).str.zfill(6))
        if not zb.empty and "code" in zb.columns:
            zb_codes = set(zb["code"].astype(str).str.zfill(6))
            broken_count = len(zb_codes - zt_codes)
        else:
            broken_count = broken_snap
    else:
        zt_count = zt_snap
        broken_count = broken_snap

    median_pct = float(pct.median()) if pct.notna().any() else 0.0
    amount_total = (
        float(pd.to_numeric(full["amount"], errors="coerce").fillna(0).sum())
        if "amount" in full.columns else 0.0
    )

    # 昨涨停今日实时溢价：本地最近一个已收盘交易日的涨停池代码对照当前快照涨跌幅
    premium = None
    try:
        today = _now_beijing().strftime("%Y-%m-%d")
        dates = [d for d in db.get_available_dates() if d < today]
        if dates and "code" in full.columns:
            prev = db.read_table("limit_up", dates[0])
            if prev.empty:
                prev = db.read_table("zt_pool", dates[0])
            if not prev.empty and "code" in prev.columns:
                prev_codes = set(prev["code"].astype(str).str.zfill(6))
                hit = pct[full["code"].astype(str).isin(prev_codes)].dropna()
                if not hit.empty:
                    premium = float(hit.mean())
    except Exception:  # noqa: BLE001 - 昨涨停数据缺失时跳过该分项
        pass

    pieces: list[tuple[float, float]] = []
    total = up + down
    if total > 0:
        ratio = up / total
        pieces.append((float(np.clip((ratio - 0.2) / 0.6, 0.0, 1.0)), 25.0))
    pieces.append((float(np.clip(zt_count / 100.0, 0.0, 1.0)), 25.0))
    if pct.notna().any():
        pieces.append((float(np.clip((median_pct + 3.0) / 6.0, 0.0, 1.0)), 20.0))
    if premium is not None:
        pieces.append((float(np.clip((premium + 5.0) / 10.0, 0.0, 1.0)), 20.0))
    if zt_count + broken_count > 0:
        pieces.append((1.0 - broken_count / (zt_count + broken_count), 10.0))
    weight_sum = sum(w for _, w in pieces)
    score = round(sum(v * w for v, w in pieces) / weight_sum * 100, 1) if weight_sum else 50.0

    if score >= 75:
        phase = "高潮"
    elif score >= 60:
        phase = "发酵"
    elif score >= 45:
        phase = "启动"
    elif score >= 30:
        phase = "退潮"
    else:
        phase = "冰点"
    return {
        "score": score, "phase": phase, "up_count": up, "down_count": down, "flat_count": flat,
        "zt_count": zt_count, "dt_count": dt_count, "broken_count": int(broken_count),
        "median_pct": round(median_pct, 2),
        "premium": None if premium is None else round(premium, 2),
        "amount_total": amount_total, "source": "实时快照估算",
    }


# --------------------------------------------------------------------------- #
# 六维打分
# --------------------------------------------------------------------------- #
def _score(df: pd.DataFrame, env: dict) -> pd.DataFrame:
    out = df.copy()
    close = _num(out, "close")
    pct = _num(out, "pct").fillna(0.0)
    limit_pct = _num(out, "limit_pct").fillna(10.0)
    volume_ratio = _num(out, "volume_ratio")
    speed = _num(out, "speed")
    pct_5min = _num(out, "pct_5min")
    turnover = _num(out, "turnover")
    amount = _num(out, "amount").fillna(0.0)
    main_net = _num(out, "main_net")

    # ---- 动量 20：涨幅相对涨停幅度(10) + 涨速(6) + 5 分钟涨跌(4) ----
    rel = (pct / limit_pct).clip(-0.5, 1.0)
    pct_part = pd.Series(np.interp(rel, [-0.5, 0.0, 0.3, 0.7, 1.0], [0, 1.5, 5, 7.5, 10]), index=out.index)
    speed_part = pd.Series(np.interp(speed.fillna(0.0), [-1.5, 0.0, 0.5, 1.0, 2.0], [0, 2.2, 4, 5.2, 6]), index=out.index)
    m5_part = pd.Series(np.interp(pct_5min.fillna(0.0), [-2.0, 0.0, 0.5, 1.0, 2.0], [0, 1.5, 2.8, 3.6, 4]), index=out.index)
    out["动量分"] = (pct_part + speed_part + m5_part).clip(0, WEIGHTS["动量"])

    # ---- 资金 30：量比(12) + 成交额排名(8) + 主力净流入占比(5) + 换手适中(5) ----
    lb_part = pd.Series(np.interp(volume_ratio.fillna(1.0), [0.5, 1.0, 1.5, 2.5, 4.0], [0, 4, 7.5, 10.5, 12]), index=out.index)
    amt_part = _rank_pct(amount) * 8.0
    net_ratio = main_net / amount.where(amount > 0)
    net_part = pd.Series(np.interp(net_ratio.fillna(0.0), [-0.08, 0.0, 0.03, 0.08], [0, 2.5, 4, 5]), index=out.index)
    net_part = net_part.where(main_net.notna(), 2.5)
    turn_part = pd.Series(np.interp(turnover.fillna(5.0), [0.5, 2.0, 6.0, 12.0, 25.0], [0.5, 2.5, 5.0, 2.5, 0.0]), index=out.index)
    out["资金分"] = (lb_part + amt_part + net_part + turn_part).clip(0, WEIGHTS["资金"])

    # ---- 盘口 15：站上分时均价 VWAP(6) + 日内区间位置(5) + 开盘强度(4) ----
    avg_price = _num(out, "avg_price")
    vwap_gap = (close / avg_price.where(avg_price > 0) - 1.0)
    vwap_part = pd.Series(np.interp(vwap_gap.fillna(0.0).clip(-0.05, 0.05), [-0.02, -0.005, 0.0, 0.01, 0.02], [0, 1.5, 3, 4.8, 6]), index=out.index)
    vwap_part = vwap_part.where(vwap_gap.notna(), 3.0)
    range_pos = _num(out, "range_pos")
    pos_part = range_pos.fillna(0.5).clip(0.0, 1.0) * 5.0
    open_pct = _num(out, "open_pct")
    open_part = pd.Series(np.interp(open_pct.fillna(0.0), [-4, -1, 0, 2, 5], [0, 1.2, 2.0, 3.2, 4]), index=out.index)
    open_part = open_part.where(open_pct.notna(), 2.0)
    out["盘口分"] = (vwap_part + pos_part + open_part).clip(0, WEIGHTS["盘口"])

    # ---- 封板 25：封板状态(10) + 封单强度(10) + 首封时间与连板(5) - 炸板惩罚 ----
    limit_up = out["is_limit_up"].astype(bool)
    touched = out["is_touched"].astype(bool)
    broken = out["is_broken"].astype(bool)
    dist = _num(out, "dist_to_limit")
    state_part = pd.Series(1.0, index=out.index, dtype=float)
    state_part = state_part.where(~(dist <= 3.0), 3.5)
    state_part = state_part.where(~(dist <= 1.5), 5.0)
    state_part = state_part.where(~(dist <= 0.5), 6.5)
    state_part = state_part.where(~(touched & ~limit_up), 3.5)
    state_part = state_part.where(~limit_up, 10.0)

    seal = _num(out, "seal_amount")
    float_mv = _num(out, "float_mv")
    r_float = (seal / float_mv.where(float_mv > 0)).fillna(0.0)
    r_amt = (seal / amount.where(amount > 0)).fillna(0.0)
    curve_float = np.interp(r_float, [0.0, 0.005, 0.015, 0.03], [0.0, 3.0, 7.0, 10.0])
    curve_amt = np.interp(r_amt, [0.0, 0.15, 0.4, 1.0], [0.0, 3.0, 7.0, 10.0])
    seal_part = pd.Series(np.where(float_mv > 0, curve_float, curve_amt), index=out.index)
    seal_part = seal_part.where(~(limit_up & seal.isna()), 5.0)   # 涨停但池数据缺失给中性
    seal_part = seal_part.where(limit_up, 0.0)                   # 未涨停无封单

    first_raw = out["first_seal_time"].fillna("").astype(str) if "first_seal_time" in out.columns else pd.Series("", index=out.index)
    first_min = first_raw.map(_seal_minutes).to_numpy(dtype=float)
    time_arr = np.select(
        [np.isnan(first_min), first_min <= 600, first_min <= 690, first_min <= 810],
        [1.5, 3.0, 2.0, 1.0], default=0.5,
    )
    time_part = pd.Series(time_arr, index=out.index).where(limit_up, 0.0)
    lianban = _num(out, "lianban")
    lb_bonus = pd.Series(np.interp(lianban.fillna(1.0), [1, 2, 3, 4, 5], [0.2, 1.0, 2.0, 2.0, 0.8]), index=out.index)
    lb_bonus = lb_bonus.where(limit_up & lianban.notna(), 0.0)
    breaks = _num(out, "break_count")
    break_pen = breaks.clip(lower=0, upper=3).fillna(0.0) * 3.0
    break_pen = break_pen.where(~(broken & breaks.isna()), 3.0)
    out["封板分"] = (state_part + seal_part + time_part + lb_bonus - break_pen).clip(0, WEIGHTS["封板"])

    # ---- 题材 5：热度排名(2.5) + 主线前三(1.5) + 近期龙头(1.0)；无映射记中性 1.0 ----
    theme_rank = _num(out, "theme_rank")
    is_top = _num(out, "is_top_theme").fillna(0).astype(bool)
    is_leader = _num(out, "is_leader").fillna(0).astype(bool)
    theme_part = theme_rank.fillna(0.0).clip(0, 1) * 2.5 + is_top.astype(float) * 1.5 + is_leader.astype(float) * 1.0
    out["题材分"] = theme_part.where(theme_rank.notna(), 1.0).clip(0, WEIGHTS["题材"])

    # ---- 情绪 5：实时情绪温度直接折算 ----
    out["情绪分"] = float(env.get("score") or 0.0) / 100.0 * WEIGHTS["情绪"]

    out["评分"] = (
        out["动量分"] + out["资金分"] + out["盘口分"] + out["封板分"] + out["题材分"] + out["情绪分"]
    ).round(1)
    return out


# --------------------------------------------------------------------------- #
# 模式过滤与文案
# --------------------------------------------------------------------------- #
def _apply_mode(u: pd.DataFrame, preset: dict, *, min_lb: float,
                min_amount_yi: float, exclude_broken: bool,
                quality: bool = True) -> pd.DataFrame:
    pct = _num(u, "pct")
    amount = _num(u, "amount")
    lb = _num(u, "volume_ratio")
    mask = pct.notna() & amount.notna()
    if preset.get("min_pct") is not None:
        mask &= pct >= float(preset["min_pct"])
    if preset.get("max_pct") is not None:
        mask &= pct <= float(preset["max_pct"])
    preset_lb = float(preset.get("min_lb") or 0.0)
    user_lb = float(min_lb or 0.0)
    eff_lb = max(preset_lb, user_lb)
    if eff_lb > 0:
        if preset_lb >= user_lb:
            # 模式预设门槛：量比缺失（数据源无该字段）按中性放行，避免整池误杀
            mask &= lb.isna() | (lb >= preset_lb)
        else:
            # 用户显式提高门槛：严格过滤，缺失视为不达标
            mask &= lb >= user_lb
    if preset.get("max_lb") is not None:
        mask &= lb.fillna(0.0) <= float(preset["max_lb"])
    eff_amt = max(float(preset.get("min_amount") or 0.0), float(min_amount_yi or 0.0) * 1e8)
    if eff_amt > 0:
        mask &= amount >= eff_amt
    state = preset.get("state", "any")
    if state == "near_limit":
        mask &= u["is_limit_up"] | u["is_touched"] | (_num(u, "dist_to_limit") <= 1.5)
    elif state == "unsealed":
        mask &= ~u["is_limit_up"] & ~u["is_touched"] & (_num(u, "dist_to_limit") > 0.3)
    if preset.get("above_vwap"):
        mask &= u["above_vwap"].astype(bool)
    if preset.get("min_speed") is not None:
        mask &= _num(u, "speed").fillna(0.0) >= float(preset["min_speed"])
    if preset.get("min_amplitude") is not None:
        mask &= _num(u, "amplitude").fillna(0.0) >= float(preset["min_amplitude"])
    if preset.get("min_turnover") is not None:
        mask &= _num(u, "turnover").fillna(0.0) >= float(preset["min_turnover"])
    if preset.get("max_turnover") is not None:
        mask &= _num(u, "turnover").fillna(99.0) <= float(preset["max_turnover"])
    if preset.get("min_range_pos") is not None:
        rp = _num(u, "range_pos")
        # 腾讯快照无最高/最低价时用「站上分时均价」近似日内位置，避免数据源差异误杀
        mask &= (rp >= float(preset["min_range_pos"])) | (rp.isna() & u["above_vwap"].astype(bool))
    if exclude_broken or quality:
        mask &= ~u["is_broken"].astype(bool)
    if quality:
        # 高质量精选：换手过高抛压大；涨停股封单/成交额不过 15% 视为封单不坚决（无封单数据放行）
        mask &= _num(u, "turnover").fillna(0.0) <= QUALITY_LIMITS["max_turnover"]
        seal = _num(u, "seal_amount")
        seal_ratio_amt = seal / amount.replace(0, np.nan)
        mask &= seal.isna() | (seal_ratio_amt >= QUALITY_LIMITS["min_seal_amount_ratio"])
    return u[mask].copy()


def _state_text(r) -> str:
    if bool(getattr(r, "is_limit_up", False)):
        return "涨停封板"
    if bool(getattr(r, "is_broken", False)):
        return "触板回落"
    dist = getattr(r, "dist_to_limit", np.nan)
    pct = float(getattr(r, "pct", 0.0) or 0.0)
    limit_pct = float(getattr(r, "limit_pct", 10.0) or 10.0)
    if pd.notna(dist) and float(dist) <= 1.0:
        return "准涨停"
    rel = pct / limit_pct if limit_pct else 0.0
    if rel >= 0.7:
        return "冲高"
    if rel >= 0.3:
        return "强势"
    if pct >= 0:
        return "红盘"
    if pct >= -3:
        return "震荡"
    return "弱势"


def _labels(r) -> str:
    tags: list[str] = []
    lianban = getattr(r, "lianban", np.nan)
    breaks = getattr(r, "break_count", np.nan)
    if bool(getattr(r, "is_limit_up", False)):
        if pd.notna(lianban) and float(lianban) >= 2:
            tags.append(f"{int(lianban)}连板")
        elif pd.notna(breaks) and float(breaks) >= 1:
            tags.append("回封")
        else:
            tags.append("封板中")
    elif bool(getattr(r, "is_broken", False)):
        tags.append("炸板")
    else:
        dist = getattr(r, "dist_to_limit", np.nan)
        if pd.notna(dist) and float(dist) <= 1.0:
            tags.append("准涨停")
    speed = getattr(r, "speed", np.nan)
    if pd.notna(speed) and float(speed) >= 1.0 and not bool(getattr(r, "is_limit_up", False)):
        tags.append("涨速异动")
    if bool(getattr(r, "is_top_theme", False)):
        tags.append("主线题材")
    if bool(getattr(r, "is_leader", False)):
        tags.append("近期龙头")
    if not tags and bool(getattr(r, "above_vwap", False)) and float(getattr(r, "pct", 0.0) or 0.0) > 0:
        tags.append("站上均价")
    return "·".join(tags[:2]) or _state_text(r)


def _reason(r) -> str:
    parts: list[str] = []
    pct = float(getattr(r, "pct", 0.0) or 0.0)
    if bool(getattr(r, "is_limit_up", False)):
        parts.append("涨停封板")
    elif bool(getattr(r, "is_broken", False)):
        parts.append(f"触板回落(+{pct:.1f}%)")
    else:
        dist = getattr(r, "dist_to_limit", np.nan)
        if pd.notna(dist) and float(dist) <= 1.0:
            parts.append(f"准涨停 距涨停{float(dist):.1f}%")
        else:
            parts.append(f"涨{pct:+.1f}%")
    speed = getattr(r, "speed", np.nan)
    if pd.notna(speed) and float(speed) >= 0.5:
        parts.append(f"涨速+{float(speed):.2f}%")
    lb = getattr(r, "volume_ratio", np.nan)
    if pd.notna(lb) and float(lb) >= 1.1:
        parts.append(f"量比{float(lb):.2f}")
    amount = getattr(r, "amount", np.nan)
    if pd.notna(amount):
        parts.append(f"成交{float(amount) / 1e8:.1f}亿")
    if bool(getattr(r, "above_vwap", False)):
        parts.append("站上分时均价")
    else:
        parts.append("均价下方")
    if bool(getattr(r, "is_limit_up", False)):
        seal = getattr(r, "seal_amount", np.nan)
        if pd.notna(seal):
            text = f"封单{float(seal) / 1e8:.2f}亿"
            fmv = getattr(r, "float_mv", np.nan)
            if pd.notna(fmv) and float(fmv) > 0:
                text += f"(占流通{float(seal) / float(fmv) * 100:.1f}%)"
            parts.append(text)
        fs = _fmt_time(getattr(r, "first_seal_time", ""))
        if fs:
            parts.append(f"首封{fs}")
        lb_board = getattr(r, "lianban", np.nan)
        if pd.notna(lb_board) and float(lb_board) >= 2:
            parts.append(f"{int(lb_board)}连板")
    theme = str(getattr(r, "theme_name", "") or "").strip()
    if theme and theme.lower() not in ("nan", "none"):
        parts.append(("主线题材" if bool(getattr(r, "is_top_theme", False)) else "题材") + f"「{theme}」")
    return "；".join(parts)


def _risk(r, env: dict) -> str:
    risks: list[str] = []
    is_limit_up = bool(getattr(r, "is_limit_up", False))
    is_broken = bool(getattr(r, "is_broken", False))
    breaks = getattr(r, "break_count", np.nan)
    if is_broken:
        text = "触板炸板回落"
        if pd.notna(breaks) and float(breaks) > 0:
            text += f"（炸板{int(breaks)}次）"
        risks.append(text + "，注意反复")
    elif is_limit_up:
        if pd.notna(breaks) and float(breaks) > 0:
            risks.append(f"盘中炸板{int(breaks)}次后回封，封单不稳")
        risks.append("涨停排队买入存在踏空/成交不确定")
        lianban = getattr(r, "lianban", np.nan)
        if pd.notna(lianban) and float(lianban) >= 5:
            risks.append(f"{int(lianban)}连板高位，注意分歧回落")
    else:
        dist = getattr(r, "dist_to_limit", np.nan)
        if pd.notna(dist) and float(dist) <= 1.5:
            risks.append("冲板未封，回落风险大")
    code = str(getattr(r, "code", "") or "")
    if code.startswith(("30", "68")):
        risks.append("20cm 涨跌幅，波动大注意仓位")
    rp = getattr(r, "range_pos", np.nan)
    pct = float(getattr(r, "pct", 0.0) or 0.0)
    if pd.notna(rp) and float(rp) < 0.3 and pct > 3:
        risks.append("自日内高点回落明显")
    lb = getattr(r, "volume_ratio", np.nan)
    if pd.notna(lb) and float(lb) >= 5:
        risks.append(f"量比{float(lb):.1f}，情绪过热")
    turn = getattr(r, "turnover", np.nan)
    if pd.notna(turn) and float(turn) >= 25:
        risks.append(f"换手{float(turn):.0f}%，筹码松动")
    score = env.get("score")
    if score is not None and float(score) < 30:
        risks.append("实时情绪冰点，整体降低仓位")
    if not risks:
        risks.append("盘中行情变化快，注意追高与止损")
    return "；".join(risks)


def _decorate(picks: pd.DataFrame, env: dict) -> pd.DataFrame:
    out = picks.reset_index(drop=True).copy()
    rows = list(out.itertuples(index=False))
    out["状态"] = [_state_text(r) for r in rows]
    out["标签"] = [_labels(r) for r in rows]
    out["选股理由"] = [_reason(r) for r in rows]
    out["风险提示"] = [_risk(r, env) for r in rows]
    limit_up = out["is_limit_up"].astype(bool) if "is_limit_up" in out.columns else pd.Series(False, index=out.index)
    broken = out["is_broken"].astype(bool) if "is_broken" in out.columns else pd.Series(False, index=out.index)
    seal = _num(out, "seal_amount")

    out["现价"] = _num(out, "close").round(2)
    out["涨跌幅(%)"] = _num(out, "pct").round(2)
    out["涨速(%)"] = _num(out, "speed").round(2)
    out["量比"] = _num(out, "volume_ratio").round(2)
    out["换手率(%)"] = _num(out, "turnover").round(2)
    out["成交额(亿)"] = (_num(out, "amount") / 1e8).round(2)
    out["距涨停(%)"] = _num(out, "dist_to_limit").round(2)
    out["封单额(亿)"] = (seal / 1e8).where(limit_up).round(2)
    out["首次封板"] = [
        _fmt_time(getattr(r, "first_seal_time", "")) if (lu or br) else ""
        for r, lu, br in zip(rows, limit_up, broken)
    ]
    out["连板"] = [
        str(int(getattr(r, "lianban"))) if (
            lu and pd.notna(getattr(r, "lianban", np.nan))
            and float(getattr(r, "lianban", np.nan)) > 0
        ) else "—"
        for r, lu in zip(rows, limit_up)
    ]
    out["主力净流入(亿)"] = (_num(out, "main_net") / 1e8).round(2)
    out["分时均价"] = _num(out, "avg_price").round(2)
    theme = out["theme_name"].astype(str) if "theme_name" in out.columns else pd.Series("", index=out.index)
    out["题材"] = theme.fillna("").replace({"": "—", "nan": "—", "None": "—"})
    return out


# --------------------------------------------------------------------------- #
# 数据包与选股入口
# --------------------------------------------------------------------------- #
def fetch_intraday_bundle(now: datetime | None = None) -> dict:
    """抓取一次盘中数据包：实时快照 + 当日涨停/炸板池（可作为页面缓存对象）。"""
    session = session_state(now)
    t0 = time.time()
    zt_pool, zb_pool, pool_date = pd.DataFrame(), pd.DataFrame(), ""
    pool_errors: list[str] = []
    if session["weekday"]:
        pool_date = session["date"]
        # 快照与涨停池互不依赖，并行抓取缩短首屏等待
        with ThreadPoolExecutor(max_workers=2) as pool:
            snap_fut = pool.submit(fetch_realtime_snapshot)
            pool_fut = pool.submit(_fetch_pools, pool_date)
            snap, source, fetch_errors = snap_fut.result()
            zt_pool, zb_pool, pool_errors = pool_fut.result()
    else:
        snap, source, fetch_errors = fetch_realtime_snapshot()
    errors = list(fetch_errors) + list(pool_errors)
    if snap.empty:
        zt_pool, zb_pool, pool_date = pd.DataFrame(), pd.DataFrame(), ""
    return {
        "snapshot": snap,
        "source": source,
        "session": session,
        "zt_pool": zt_pool,
        "zb_pool": zb_pool,
        "pool_date": pool_date,
        "as_of": session["now"],
        "errors": errors,
        "elapsed": round(time.time() - t0, 1),
    }


def pick_intraday(
    *,
    mode: str = "综合评分",
    max_picks: int = 8,
    min_lb: float = 0.0,
    min_amount_yi: float = 0.0,
    gate: bool = True,
    exclude_broken: bool = False,
    quality: bool = True,
    bundle: dict | None = None,
    now: datetime | None = None,
) -> dict:
    """盘中选股：对实时快照做六维评分并按模式过滤，返回候选池。

    返回 dict：env（交易时段、实时情绪、门控）、picks（候选池 DataFrame）、
    universe（可交易股票池大小）、matched（模式过滤后数量）、mode（预设）、
    errors（数据告警）、meta（数据源/快照时间/耗时）；bundle 可由
    ``fetch_intraday_bundle`` 预先抓取以复用缓存。
    """
    bundle = bundle if bundle is not None else fetch_intraday_bundle(now)
    session = bundle.get("session") or session_state(now)
    errors = list(bundle.get("errors") or [])
    preset = MODES.get(mode, MODES["综合评分"])
    meta = {
        "source": bundle.get("source") or "无",
        "as_of": bundle.get("as_of") or session.get("now") or "",
        "snapshot_count": 0,
        "pool_date": bundle.get("pool_date") or "",
        "elapsed": bundle.get("elapsed"),
    }
    snap = bundle.get("snapshot")
    empty_env = {
        "session": session, "as_of": meta["as_of"], "source": meta["source"],
        "pool_date": meta["pool_date"], "score": None, "phase": "—",
        "gate_level": "", "gate_factor": 1.0, "gate_note": "",
    }
    if not isinstance(snap, pd.DataFrame) or snap.empty:
        if not errors:
            errors.append("实时行情快照为空（腾讯与东财接口均未返回数据）")
        return {"env": empty_env, "picks": pd.DataFrame(), "universe": 0, "matched": 0,
                "mode": preset, "errors": errors, "meta": meta}

    df = _prepare(snap)
    meta["snapshot_count"] = int(len(df))
    zt_pool = bundle.get("zt_pool")
    zb_pool = bundle.get("zb_pool")
    df = _merge_pools(df, zt_pool, zb_pool)

    env = _intraday_sentiment(df, zt_pool, zb_pool)
    env["session"] = session
    env["as_of"] = meta["as_of"]
    env["source"] = meta["source"]
    env["pool_date"] = meta["pool_date"]
    gate_info = sentiment_gate(env.get("score"))
    env["gate_factor"] = gate_info["factor"]
    env["gate_level"] = gate_info["level"]
    env["gate_note"] = gate_info["note"]

    universe = df[df["tradable"]].reset_index(drop=True)
    if universe.empty:
        errors.append("可交易股票池为空（行情快照缺少有效价格/成交数据）")
        return {"env": env, "picks": pd.DataFrame(), "universe": 0, "matched": 0,
                "mode": preset, "errors": errors, "meta": meta}

    theme_maps = _theme_maps(today=session.get("date"))
    universe = _attach_theme(universe, theme_maps)
    universe = _score(universe, env)
    matched = _apply_mode(universe, preset, min_lb=min_lb,
                          min_amount_yi=min_amount_yi, exclude_broken=exclude_broken,
                          quality=quality)

    picked = matched.copy()
    prefer = ["speed", "评分", "amount"] if preset.get("sort_speed") else ["评分", "amount", "speed"]
    sort_cols = [c for c in prefer if c in picked.columns]
    if sort_cols:
        picked = picked.sort_values(sort_cols, ascending=[False] * len(sort_cols))
    picked = picked.head(int(max_picks)).reset_index(drop=True)
    if gate and float(gate_info["factor"] or 0) <= 0:
        picked = picked.iloc[0:0].reset_index(drop=True)   # 冰点档不入选，仅作观察池
    if not picked.empty:
        picked = _decorate(picked, env)

    columns = ["code", "name", "评分", "状态", "标签", "现价", "涨跌幅(%)", "涨速(%)",
               "量比", "换手率(%)", "成交额(亿)", "距涨停(%)", "封单额(亿)", "首次封板",
               "连板", "主力净流入(亿)", "分时均价", "题材", "动量分", "资金分",
               "盘口分", "封板分", "题材分", "情绪分", "选股理由", "风险提示"]
    if not picked.empty:
        picked = picked[[c for c in columns if c in picked.columns]]
    return {
        "env": env, "picks": picked, "universe": int(len(universe)),
        "matched": int(len(matched)), "mode": preset, "errors": errors, "meta": meta,
    }
