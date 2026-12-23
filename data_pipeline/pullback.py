"""涨停回调选股：近期曾涨停、当前缩量回踩支撑的二次启动候选。

口径：
- 涨停基因：本地 limit_up / board_tier 中近 window 个交易日内的最近一次涨停记录；
- 行情来源：腾讯前复权日线（并发直连 newfqkline 接口，按代码在进程内缓存），
  只使用复盘日 T 及之前的数据，不使用未来数据；
- 形态：自涨停后最高点的回撤幅度、回调交易日数、回调期均量 / 涨停日量（缩量比）、
  现价相对 MA5/10/20 与涨停日收盘价的位置、今日涨跌幅 / 阳线 / 下影线 / 量能等止跌信号；
- 评分满分 100 = 涨停质量 25 + 回调形态 25 + 量能 20 + 支撑均线 20 + 止跌信号 10。

信号只使用 T 日收盘后数据，仅用于盘后复盘研究，不构成投资建议。
"""
from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from functools import lru_cache

import numpy as np
import pandas as pd
import requests
from requests.adapters import HTTPAdapter

from data_pipeline import db
from data_pipeline.stock_kline import market_prefix

WEIGHTS = {"涨停质量": 25, "回调形态": 25, "量能": 20, "支撑均线": 20, "止跌信号": 10}
_TX_URL = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get"
_KLINE_KEEP = 130
_MAX_WORKERS = 16

PICK_COLUMNS = [
    "code", "name", "评分", "标签", "主线题材", "涨停日", "板数", "涨停类型",
    "回调天数", "最高回撤(%)", "涨停日收盘", "现价", "涨停后高点", "今日涨跌(%)",
    "回调缩量比", "今日量比5日", "MA5", "MA10", "MA20", "距MA5(%)", "距MA10(%)",
    "距MA20(%)", "涨停日封单比(%)", "涨停质量分", "回调形态分", "量能分", "支撑均线分",
    "止跌分", "选股理由", "风险提示",
]

_TLS = threading.local()


def _session() -> requests.Session:
    """每线程复用一个连接池，减少并发拉取时的握手开销。"""
    session = getattr(_TLS, "session", None)
    if session is None:
        session = requests.Session()
        adapter = HTTPAdapter(pool_connections=4, pool_maxsize=4)
        session.mount("https://", adapter)
        _TLS.session = session
    return session


def _tx_symbol(code: str) -> str:
    code = str(code).zfill(6)
    return f"{market_prefix(code)}{code}"


def _request_kline_rows(symbol: str, year: int) -> list:
    """请求某一自然年区间的腾讯前复权日线原始行（带一次重试）。"""
    params = {
        "_var": f"kline_dayqfq{year}",
        "param": f"{symbol},day,{year}-01-01,{year + 1}-12-31,640,qfq",
        "r": "0.8205512681390605",
    }
    for attempt in range(2):
        try:
            resp = _session().get(_TX_URL, params=params, timeout=8)
            resp.raise_for_status()
            text = resp.text
            start = text.find("={")
            if start < 0:
                raise ValueError("腾讯 K 线响应格式异常")
            payload = json.loads(text[start + 1:])
            data = payload.get("data") or {}
            if not isinstance(data, dict) or not data:
                return []
            node = data.get(symbol)
            if not isinstance(node, dict):
                node = next((v for v in data.values() if isinstance(v, dict)), {})
            rows = node.get("qfqday") or node.get("day") or node.get("hfqday") or []
            return rows if isinstance(rows, list) else []
        except Exception:  # noqa: BLE001 - 单只失败不应影响整体
            if attempt == 0:
                time.sleep(0.15)
    return []


def _rows_to_frame(rows: list) -> pd.DataFrame:
    """腾讯原始行 → date/open/close/high/low/volume/turnover/amount。"""
    if not rows:
        return pd.DataFrame()
    raw = pd.DataFrame(rows)
    if raw.shape[1] < 9:
        return pd.DataFrame()
    try:
        out = pd.DataFrame(
            {
                "date": pd.to_datetime(raw.iloc[:, 0], errors="coerce"),
                "open": pd.to_numeric(raw.iloc[:, 1], errors="coerce"),
                "close": pd.to_numeric(raw.iloc[:, 2], errors="coerce"),
                "high": pd.to_numeric(raw.iloc[:, 3], errors="coerce"),
                "low": pd.to_numeric(raw.iloc[:, 4], errors="coerce"),
                "volume": pd.to_numeric(raw.iloc[:, 5], errors="coerce"),
                "turnover": pd.to_numeric(raw.iloc[:, 7], errors="coerce") / 100.0,
                "amount": pd.to_numeric(raw.iloc[:, 8], errors="coerce") * 10000.0,
            }
        )
    except (IndexError, ValueError):
        return pd.DataFrame()
    out = out.dropna(subset=["date", "close"]).drop_duplicates("date").sort_values("date")
    return out.reset_index(drop=True)


@lru_cache(maxsize=2048)
def _fetch_kline(code: str, trade_date: str) -> pd.DataFrame:
    """截至复盘日的腾讯前复权日线（保留最近 _KLINE_KEEP 根），进程内按代码缓存。"""
    code = str(code).zfill(6)
    ref_year = int(str(trade_date)[:4])
    symbol = _tx_symbol(code)
    frames: list[pd.DataFrame] = []
    year = ref_year
    end_ts = pd.Timestamp(trade_date)
    while year >= 2000:
        frame = _rows_to_frame(_request_kline_rows(symbol, year))
        if not frame.empty:
            frames.append(frame)
        merged = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
        enough = not merged.empty and len(merged[merged["date"] <= end_ts]) >= 60
        if enough or year <= ref_year - 2:
            break
        year -= 1
    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames, ignore_index=True).drop_duplicates("date").sort_values("date")
    out = out[out["date"] <= end_ts]
    return out.tail(_KLINE_KEEP).reset_index(drop=True)


def _seal_minutes(text) -> float | None:
    """解析首次封板时间为「当日分钟数」；支持 HH:MM:SS 与 HHMMSS 两种格式。"""
    raw = str(text or "").strip()
    if not raw:
        return None
    parts = raw.split(":")
    try:
        if len(parts) >= 2:
            hour, minute = int(parts[0]), int(parts[1])
        elif len(raw) >= 4:
            hour, minute = int(raw[:2]), int(raw[2:4])
        else:
            return None
    except (TypeError, ValueError):
        return None
    return hour * 60 + minute


# ---------------------------------------------------------------------------
# 候选池
# ---------------------------------------------------------------------------

def _limit_up_events(trade_date: str, window: int) -> pd.DataFrame:
    """复盘日之前、足够覆盖 window 个交易日窗口的本地涨停记录（含连板与题材）。"""
    start = (
        datetime.strptime(trade_date, "%Y-%m-%d") - timedelta(days=window * 2 + 8)
    ).strftime("%Y-%m-%d")
    sql = """
        SELECT l.trade_date, l.code, l.name, l.price, l.pct, l.seal_amount, l.amount,
               l.turnover, l.first_seal_time, l.break_count, l.is_yizi, l.limit_type,
               l.concept_tags, l.industry, l.seal_ratio,
               COALESCE(t.lianban, 1) AS lianban,
               COALESCE(NULLIF(t.main_theme, ''), l.industry) AS main_theme
        FROM limit_up l
        LEFT JOIN board_tier t ON t.trade_date = l.trade_date AND t.code = l.code
        WHERE l.trade_date < ? AND l.trade_date >= ?
        ORDER BY l.trade_date
    """
    return db.query(sql, (trade_date, start))


def _prefilter(
    events: pd.DataFrame,
    today_zt: set[str],
    *,
    exclude_yizi: bool,
    only_first: bool,
) -> pd.DataFrame:
    """基础过滤：排除当日已涨停、ST/退市、北交所、一字板（可选）、连板（可选）。"""
    if events.empty:
        return events
    ev = events.copy()
    ev["code"] = ev["code"].astype(str).str.zfill(6)
    ev = ev[~ev["code"].isin(today_zt)]
    names = ev["name"].astype(str).str.upper()
    ev = ev[~names.str.contains("ST", regex=False) & ~names.str.contains("退", regex=False)]
    ev = ev[~ev["code"].str.startswith(("4", "8", "92"))]
    if exclude_yizi:
        ev = ev[pd.to_numeric(ev["is_yizi"], errors="coerce").fillna(0).astype(int) != 1]
    if only_first:
        ev = ev[pd.to_numeric(ev["lianban"], errors="coerce").fillna(1).astype(int) == 1]
    ev = ev.sort_values("trade_date").drop_duplicates("code", keep="last")
    return ev.reset_index(drop=True)


# ---------------------------------------------------------------------------
# 评分：满分 100 = 涨停质量 25 + 回调形态 25 + 量能 20 + 支撑均线 20 + 止跌信号 10
# ---------------------------------------------------------------------------

def _zt_quality_score(lianban: int, seal_ratio: float, first_seal, break_count: int) -> float:
    """涨停质量 25 分：连板地位 10 + 封单强度 10 + 封板质量 5。"""
    if lianban <= 1:
        pos = 7.0
    elif lianban == 2:
        pos = 10.0
    elif lianban == 3:
        pos = 8.0
    else:
        pos = 5.0
    pct = max(float(seal_ratio or 0.0), 0.0) * 100.0
    if pct >= 10.0:
        seal = 10.0
    elif pct >= 2.0:
        seal = 2.0 + (pct - 2.0) / 8.0 * 8.0
    else:
        seal = pct
    minutes = _seal_minutes(first_seal)
    if minutes is None:
        time_part = 2.0
    elif minutes <= 10 * 60 + 30:
        time_part = 3.5
    elif minutes <= 13 * 60:
        time_part = 2.5
    elif minutes <= 14 * 60:
        time_part = 1.5
    else:
        time_part = 0.5
    brk = int(break_count or 0)
    break_part = 1.5 if brk == 0 else (0.8 if brk <= 2 else 0.0)
    return round(min(pos + seal + time_part + break_part, 25.0), 2)


def _shape_score(drawdown: float, gap: int) -> float:
    """回调形态 25 分：回撤幅度 15 + 回调天数 10。"""
    if 5.0 <= drawdown <= 12.0:
        dd = 15.0
    elif 12.0 < drawdown <= 18.0:
        dd = 12.0
    elif 3.0 <= drawdown < 5.0:
        dd = 11.0
    elif 18.0 < drawdown <= 25.0:
        dd = 7.0
    elif drawdown < 3.0:
        dd = 6.0
    else:
        dd = 3.0
    if 3 <= gap <= 6:
        g = 10.0
    elif gap in (2, 7, 8):
        g = 7.5
    elif gap in (9, 10):
        g = 5.0
    else:
        g = 3.0
    return round(dd + g, 2)


def _volume_score(vol_ratio: float, today_vol_ratio: float) -> float:
    """量能 20 分：回调期缩量 12 + 今日量能 8。"""
    if vol_ratio <= 0.5:
        core = 12.0
    elif vol_ratio <= 0.7:
        core = 12.0 - (vol_ratio - 0.5) / 0.2 * 1.5
    elif vol_ratio <= 1.0:
        core = 10.5 - (vol_ratio - 0.7) / 0.3 * 4.5
    elif vol_ratio <= 1.5:
        core = 6.0 - (vol_ratio - 1.0) / 0.5 * 4.0
    else:
        core = 0.0
    if today_vol_ratio <= 0.6:
        today = 8.0
    elif today_vol_ratio <= 1.0:
        today = 8.0 - (today_vol_ratio - 0.6) / 0.4 * 2.0
    elif today_vol_ratio <= 1.5:
        today = 6.0 - (today_vol_ratio - 1.0) / 0.5 * 3.0
    elif today_vol_ratio <= 2.5:
        today = 3.0
    else:
        today = 1.0
    return round(max(core, 0.0) + today, 2)


def _support_score(
    support_ratio: float,
    dist_ma10: float,
    dist_ma20: float,
    ma10_above_ma20: bool,
    close_above_ma20: bool,
) -> float:
    """支撑均线 20 分：守涨停日收盘 8 + 相对 MA10 位置 7 + 均线排列 5。"""
    if 0.97 <= support_ratio <= 1.02:
        sup = 8.0
    elif 1.02 < support_ratio <= 1.10:
        sup = 7.0
    elif 1.10 < support_ratio <= 1.20:
        sup = 4.0
    elif support_ratio > 1.20:
        sup = 1.5
    elif 0.90 <= support_ratio < 0.97:
        sup = 4.0
    else:
        sup = 0.5
    if -2.0 <= dist_ma10 <= 2.5:
        ma = 7.0
    elif 2.5 < dist_ma10 <= 6.0:
        ma = 5.5
    elif dist_ma10 < -2.0 and dist_ma20 >= -3.0:
        ma = 4.5
    elif dist_ma10 > 6.0:
        ma = 3.0
    else:
        ma = 1.0
    trend = (3.0 if ma10_above_ma20 else 1.0) + (2.0 if close_above_ma20 else 0.0)
    return round(sup + ma + trend, 2)


def _timing_score(
    pct_today: float,
    is_yang: bool,
    lower_shadow: float,
    close_above_ma5: bool,
    today_vol_ratio: float,
) -> float:
    """止跌信号 10 分：今日涨跌与阳线 + 下影线 + 站回 MA5 + 温和放量。"""
    s = 0.0
    if 0 < pct_today <= 4.0:
        s += 4.0
    elif 4.0 < pct_today <= 7.0:
        s += 2.5
    elif -1.5 <= pct_today <= 0:
        s += 2.0
    elif -3.5 <= pct_today < -1.5:
        s += 0.5
    if is_yang:
        s += 2.0
    if lower_shadow >= 0.35:
        s += 2.0
    elif lower_shadow >= 0.15:
        s += 1.0
    if close_above_ma5:
        s += 1.5
    if pct_today > 0 and today_vol_ratio <= 1.3:
        s += 0.5
    return round(min(s, 10.0), 2)


# ---------------------------------------------------------------------------
# 单只股票评估
# ---------------------------------------------------------------------------

def _evaluate_one(
    code: str,
    event: dict,
    kline: pd.DataFrame,
    calendar: list[pd.Timestamp],
    trade_idx: int,
    *,
    min_gap: int,
    max_gap: int,
    dd_min: float,
    dd_max: float,
) -> dict | None:
    """用单只 K 线与涨停事件计算回调形态指标与评分，不符合条件返回 None。"""
    if kline is None or kline.empty or len(kline) < 2:
        return None
    last = kline.iloc[-1]
    if last["date"] != calendar[trade_idx]:
        return None  # 停牌 / 复盘日无行情
    t0 = pd.Timestamp(str(event.get("trade_date")))
    try:
        t0_idx = calendar.index(t0)
    except ValueError:
        return None
    gap = int(trade_idx - t0_idx)
    if gap < min_gap or gap > max_gap:
        return None
    t0_rows = kline.loc[kline["date"] == t0]
    if t0_rows.empty:
        return None
    t0_row = t0_rows.iloc[0]
    after = kline[kline["date"] > t0]
    if after.empty:
        return None

    full = kline[kline["date"] >= t0]
    try:
        peak = float(pd.to_numeric(full["high"], errors="coerce").max())
        close_t = float(last["close"])
        open_t = float(last["open"])
        high_t = float(last["high"])
        low_t = float(last["low"])
        prev_close = float(kline.iloc[-2]["close"])
        zt_close = float(t0_row["close"])
        zt_vol = float(t0_row["volume"])
        today_vol = float(last["volume"])
        ma5 = float(pd.to_numeric(kline["close"], errors="coerce").tail(5).mean())
        ma10 = float(pd.to_numeric(kline["close"], errors="coerce").tail(10).mean())
        ma20 = float(pd.to_numeric(kline["close"], errors="coerce").tail(20).mean())
    except (TypeError, ValueError):
        return None
    if not np.isfinite([peak, close_t, open_t, high_t, low_t, prev_close, zt_close]).all():
        return None
    if peak <= 0 or prev_close <= 0 or zt_close <= 0:
        return None

    drawdown = (peak - close_t) / peak * 100.0
    if drawdown < dd_min or drawdown > dd_max:
        return None

    pct_today = (close_t / prev_close - 1.0) * 100.0
    after_vol = pd.to_numeric(after["volume"], errors="coerce")
    after_vol_mean = float(after_vol.mean())
    if zt_vol > 0 and np.isfinite(after_vol_mean):
        vol_ratio = after_vol_mean / zt_vol
    else:
        vol_ratio = 1.0
    base_rows = kline.iloc[-6:-1]
    base_vol = float(pd.to_numeric(base_rows["volume"], errors="coerce").mean()) if len(base_rows) >= 2 else zt_vol
    today_vol_ratio = (today_vol / base_vol) if base_vol > 0 else 1.0
    if not np.isfinite(today_vol_ratio):
        today_vol_ratio = 1.0

    dist_ma5 = (close_t / ma5 - 1.0) * 100.0 if ma5 > 0 else 0.0
    dist_ma10 = (close_t / ma10 - 1.0) * 100.0 if ma10 > 0 else 0.0
    dist_ma20 = (close_t / ma20 - 1.0) * 100.0 if ma20 > 0 else 0.0
    support_ratio = close_t / zt_close
    intrabar = high_t - low_t
    lower_shadow = ((min(open_t, close_t) - low_t) / intrabar) if intrabar > 0 else 0.0
    is_yang = bool(close_t > open_t)

    lianban = int(pd.to_numeric(pd.Series([event.get("lianban")]), errors="coerce").fillna(1).iloc[0])
    break_count = int(pd.to_numeric(pd.Series([event.get("break_count")]), errors="coerce").fillna(0).iloc[0])
    seal_ratio = float(pd.to_numeric(pd.Series([event.get("seal_ratio")]), errors="coerce").fillna(0.0).iloc[0])

    q_score = _zt_quality_score(lianban, seal_ratio, event.get("first_seal_time"), break_count)
    shape_score = _shape_score(drawdown, gap)
    vol_score = _volume_score(vol_ratio, today_vol_ratio)
    sup_score = _support_score(support_ratio, dist_ma10, dist_ma20, ma10 >= ma20, close_t >= ma20)
    timing_score = _timing_score(pct_today, is_yang, lower_shadow, close_t >= ma5, today_vol_ratio)
    total = round(q_score + shape_score + vol_score + sup_score + timing_score, 1)

    rec: dict = {
        "code": code,
        "name": str(event.get("name") or code),
        "评分": total,
        "主线题材": str(event.get("main_theme") or event.get("industry") or "—"),
        "涨停日": str(event.get("trade_date") or ""),
        "板数": lianban,
        "涨停类型": str(event.get("limit_type") or "—"),
        "回调天数": gap,
        "最高回撤(%)": round(drawdown, 2),
        "涨停日收盘": round(zt_close, 2),
        "现价": round(close_t, 2),
        "涨停后高点": round(peak, 2),
        "今日涨跌(%)": round(pct_today, 2),
        "回调缩量比": round(vol_ratio, 2),
        "今日量比5日": round(today_vol_ratio, 2),
        "MA5": round(ma5, 2),
        "MA10": round(ma10, 2),
        "MA20": round(ma20, 2),
        "距MA5(%)": round(dist_ma5, 2),
        "距MA10(%)": round(dist_ma10, 2),
        "距MA20(%)": round(dist_ma20, 2),
        "涨停日封单比(%)": round(seal_ratio * 100.0, 2),
        "涨停质量分": q_score,
        "回调形态分": shape_score,
        "量能分": vol_score,
        "支撑均线分": sup_score,
        "止跌分": timing_score,
        # 以下私有字段仅用于生成标签 / 理由 / 风险，输出前剔除
        "_is_yang": is_yang,
        "_lower_shadow": lower_shadow,
        "_support_ratio": support_ratio,
    }
    rec["标签"] = _make_tags(rec)
    rec["选股理由"] = _reason_text(rec)
    rec["风险提示"] = _risk_text(rec)
    return rec


def _make_tags(rec: dict) -> str:
    lianban = int(rec["板数"])
    tags = [("首板" if lianban <= 1 else f"{lianban}板") + "回调"]
    tags.append(f"回撤{rec['最高回撤(%)']:.1f}%")
    vr = rec["回调缩量比"]
    if vr <= 0.7:
        tags.append("缩量")
    elif vr <= 1.0:
        tags.append("量能温和")
    else:
        tags.append("回调放量")
    d10 = rec["距MA10(%)"]
    if -2.0 <= d10 <= 2.5:
        tags.append("回踩MA10")
    elif d10 > 2.5:
        tags.append("站上MA10")
    else:
        tags.append("破MA10")
    if rec["_is_yang"] and rec["今日涨跌(%)"] > 0:
        tags.append("止跌阳线")
    if rec["_lower_shadow"] >= 0.35:
        tags.append("长下影")
    if rec["_support_ratio"] >= 0.97:
        tags.append("守涨停价")
    return " · ".join(tags[:6])


def _reason_text(rec: dict) -> str:
    lianban = int(rec["板数"])
    pos = "首板" if lianban <= 1 else f"{lianban}板"
    vr = rec["回调缩量比"]
    if vr <= 0.7:
        vol_desc = f"回调期均量为涨停日的 {vr:.2f} 倍（明显缩量）"
    elif vr <= 1.0:
        vol_desc = f"回调期均量为涨停日的 {vr:.2f} 倍（量能温和）"
    else:
        vol_desc = f"回调期均量为涨停日的 {vr:.2f} 倍（尚未缩量）"
    d10 = rec["距MA10(%)"]
    if -2.0 <= d10 <= 2.5:
        ma_desc = f"回踩 MA10（{rec['MA10']:.2f} 元）附近"
    elif d10 > 2.5:
        ma_desc = f"站稳 MA10（{rec['MA10']:.2f} 元）上方 {d10:.1f}%"
    else:
        ma_desc = f"跌破 MA10（{rec['MA10']:.2f} 元）{abs(d10):.1f}%"
    sup = rec["_support_ratio"]
    sup_desc = "守住" if sup >= 0.97 else "略破"
    yang_desc = "收阳" if rec["_is_yang"] else "收阴"
    return (
        f"{rec['涨停日'][5:]} {pos}（{rec['涨停类型']}，封单占成交 {rec['涨停日封单比(%)']:.1f}%）后回调 "
        f"{rec['回调天数']} 个交易日，自涨停后高点 {rec['涨停后高点']:.2f} 元回落 "
        f"{rec['最高回撤(%)']:.1f}% 至 {rec['现价']:.2f} 元；{vol_desc}；{ma_desc}，"
        f"{sup_desc}涨停日收盘价 {rec['涨停日收盘']:.2f} 元（现价为其 {sup * 100:.0f}%）；"
        f"今日 {rec['今日涨跌(%)']:+.2f}%、{yang_desc}，量能为前 5 日均量的 {rec['今日量比5日']:.2f} 倍。"
    )


def _risk_text(rec: dict) -> str:
    items: list[str] = []
    if rec["距MA20(%)"] < 0:
        items.append(f"已跌破 MA20（{rec['MA20']:.2f} 元），趋势转弱需谨慎")
    else:
        items.append(
            f"止损参考 MA20（{rec['MA20']:.2f} 元）与涨停日收盘价（{rec['涨停日收盘']:.2f} 元），有效跌破应离场"
        )
    if rec["最高回撤(%)"] > 18.0:
        items.append("回撤偏深，警惕涨停失败后的下跌中继")
    if rec["回调缩量比"] > 1.2:
        items.append("回调放量，抛压尚未充分释放")
    if int(rec["板数"]) >= 3:
        items.append("高位连板股波动大，回避追高")
    if rec["今日涨跌(%)"] < -3.0:
        items.append("今日仍大跌，止跌信号尚未确认")
    items.append("市场情绪转弱或题材退潮时回调形态易失效")
    return "；".join(items[:4]) + "。"


# ---------------------------------------------------------------------------
# 对外入口
# ---------------------------------------------------------------------------

def screen_pullback(
    trade_date: str,
    *,
    window: int = 10,
    min_gap: int = 2,
    drawdown_range: tuple[float, float] = (4.0, 25.0),
    max_picks: int = 15,
    exclude_yizi: bool = True,
    only_first: bool = False,
) -> dict:
    """涨停回调选股。

    返回 dict：
    - env：市场环境（复用自动选股的市场温度口径）
    - picks：按评分倒序的候选 DataFrame（列见 PICK_COLUMNS，最多 max_picks 行）
    - universe：窗口内曾涨停且通过基础过滤的候选数
    - fetched：成功取到截至复盘日 K 线的候选数
    - matched：满足回调天数与回撤区间的候选数
    - errors：数据告警列表
    """
    trade_date = str(trade_date)
    errors: list[str] = []
    try:
        from data_pipeline.selector import _market_env

        env = _market_env(trade_date)
    except Exception:  # noqa: BLE001 - 情绪缺失不应阻断选股
        env = {"trade_date": trade_date, "score": None, "phase": "—",
               "zt_count": 0, "max_lianban": 0, "promotion_rate": None}

    def _result(picks: pd.DataFrame, universe: int, fetched: int, matched: int) -> dict:
        return {"env": env, "picks": picks, "universe": int(universe),
                "fetched": int(fetched), "matched": int(matched), "errors": errors}

    empty = pd.DataFrame()
    window = max(int(window), 1)
    min_gap = max(int(min_gap), 1)
    dd_lo, dd_hi = sorted((float(drawdown_range[0]), float(drawdown_range[1])))
    if min_gap > window:
        errors.append(f"最少回调天数 {min_gap} 大于回调天数上限 {window}，已按上限计算")
        min_gap = window

    events = _limit_up_events(trade_date, window)
    if events.empty:
        errors.append("复盘日之前暂无本地涨停记录，无法识别涨停基因")
        return _result(empty, 0, 0, 0)

    today = db.query("SELECT code FROM limit_up WHERE trade_date = ?", (trade_date,))
    today_zt = {str(c).zfill(6) for c in today["code"].tolist()} if not today.empty else set()

    cand = _prefilter(events, today_zt, exclude_yizi=exclude_yizi, only_first=only_first)
    universe = len(cand)
    if universe == 0:
        errors.append("窗口内涨停股均已涨停/被过滤，暂无回调候选")
        return _result(empty, 0, 0, 0)

    codes = cand["code"].tolist()

    def _load(code: str):
        frame = _fetch_kline(code, trade_date)
        return code, frame if frame is not None else pd.DataFrame()

    workers = min(_MAX_WORKERS, max(4, len(codes)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        frames = dict(pool.map(_load, codes))

    usable = {c: f for c, f in frames.items() if not f.empty}
    fetched = len(usable)
    failed = universe - fetched
    if failed:
        errors.append(f"K 线获取失败或数据不足 {failed} 只（停牌/新股/接口超时等）")
    if not usable:
        errors.append("未能获取候选股 K 线，请检查网络后重试")
        return _result(empty, universe, 0, 0)

    calendar = sorted({ts for frame in usable.values() for ts in frame["date"]})
    trade_ts = pd.Timestamp(trade_date)
    eligible = [ts for ts in calendar if ts <= trade_ts]
    if not eligible:
        errors.append("候选股 K 线均早于复盘日，无法计算")
        return _result(empty, universe, fetched, 0)
    trade_idx = calendar.index(eligible[-1])
    if eligible[-1].normalize() != trade_ts.normalize():
        errors.append(f"复盘日 {trade_date} 无行情记录，按最近交易日 {eligible[-1]:%Y-%m-%d} 计算")

    events_map = cand.set_index("code").to_dict("index")
    rows: list[dict] = []
    for code, frame in usable.items():
        try:
            rec = _evaluate_one(
                code, events_map[code], frame, calendar, trade_idx,
                min_gap=min_gap, max_gap=window, dd_min=dd_lo, dd_max=dd_hi,
            )
        except Exception:  # noqa: BLE001 - 单只指标异常不应阻断整页
            rec = None
        if rec is not None:
            rows.append(rec)

    if not rows:
        return _result(empty, universe, fetched, 0)

    clean = [{k: v for k, v in rec.items() if not k.startswith("_")} for rec in rows]
    picks = pd.DataFrame(clean).sort_values(
        ["评分", "回调缩量比", "今日涨跌(%)"], ascending=[False, True, False]
    )
    picks = picks.head(max(int(max_picks), 1)).reset_index(drop=True)
    ordered = [col for col in PICK_COLUMNS if col in picks.columns]
    picks = picks[ordered + [c for c in picks.columns if c not in ordered]]
    return _result(picks, universe, fetched, len(rows))
