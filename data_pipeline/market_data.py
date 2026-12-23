"""数据地基：指数日线、市场宽度、个股日线缓存与数据质量校验。

按需拉取，尽量复用腾讯接口；任何单项失败都只记录告警，不影响其他数据。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from typing import Iterable

import akshare as ak
import numpy as np
import pandas as pd

from data_pipeline import db
from data_pipeline.fetch_daily import safe_call
from data_pipeline.stock_kline import load_kline

INDEX_SYMBOLS = {
    "sh000001": "上证指数",
    "sz399001": "深证成指",
    "sz399006": "创业板指",
}
CORE_TABLES = ["zt_pool", "limit_up", "board_tier", "sector_heat",
               "market_sentiment", "index_daily", "market_breadth", "stock_daily",
               "lhb_daily", "fund_flow_daily", "concept_fund_flow_daily"]


def fetch_index_daily(days: int = 500,
                      symbols: Iterable[str] = INDEX_SYMBOLS) -> pd.DataFrame:
    """拉取并落库主要指数日线（腾讯源），附带 MA20/MA60。"""
    end = datetime.now()
    start = end - timedelta(days=days)
    frames = []
    for symbol in symbols:
        raw = safe_call(
            ak.index_zh_daily_tx, symbol=symbol,
            start_date=start.strftime("%Y%m%d"), end_date=end.strftime("%Y%m%d"),
            tries=2,
        )
        if raw is None or raw.empty:
            continue
        df = raw.copy()
        df["date"] = pd.to_datetime(df["date"], errors="coerce")
        df = df.dropna(subset=["date"]).sort_values("date")
        df["symbol"] = symbol
        df = df.rename(columns={"date": "trade_date", "amount": "amount"})
        df["trade_date"] = df["trade_date"].dt.strftime("%Y-%m-%d")
        for col in ("open", "high", "low", "close", "volume", "amount"):
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")
        df["pct"] = df["close"].pct_change() * 100
        df["ma20"] = df["close"].rolling(20, min_periods=1).mean()
        df["ma60"] = df["close"].rolling(60, min_periods=1).mean()
        cols = ["trade_date", "symbol", "open", "high", "low", "close",
                "pct", "amount", "ma20", "ma60"]
        frames.append(df[[c for c in cols if c in df.columns]])
    out = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    if not out.empty:
        db.save_df("index_daily", out.drop_duplicates(["trade_date", "symbol"]))
    return db.read_table("index_daily")


def fetch_market_breadth(trade_date: str | None = None) -> dict:
    """用腾讯全市场快照统计涨跌家数与涨跌停家数（当日快照）。"""
    trade_date = trade_date or datetime.now().strftime("%Y-%m-%d")
    raw = safe_call(ak.stock_zh_a_spot_tx, tries=2)
    if raw is None or raw.empty or "zdf" not in raw.columns:
        return {}
    pct = pd.to_numeric(raw["zdf"], errors="coerce").dropna()
    row = {
        "trade_date": trade_date,
        "up_count": int((pct > 0).sum()),
        "down_count": int((pct < 0).sum()),
        "flat_count": int((pct == 0).sum()),
        "limit_up_count": int((pct >= 9.8).sum()),
        "limit_down_count": int((pct <= -9.8).sum()),
        "amount_total": 0.0,
        "source": "腾讯全市场快照",
    }
    if "cje" in raw.columns:
        row["amount_total"] = float(pd.to_numeric(raw["cje"], errors="coerce").fillna(0).sum())
    db.save_df("market_breadth", pd.DataFrame([row]), trade_date=trade_date)
    return row


def ensure_stock_daily(codes: Iterable[str], start_date: str, end_date: str) -> int:
    """按需补齐个股日线缓存；已完整的代码直接跳过。"""
    targets = sorted({str(c).zfill(6) for c in codes if str(c).strip()})
    if not targets:
        return 0
    written = 0
    for code in targets:
        have = db.query(
            "SELECT COUNT(*) AS n FROM stock_daily WHERE code=? AND trade_date BETWEEN ? AND ? AND adj='qfq'",
            (code, start_date, end_date),
        )
        if not have.empty and int(have.iloc[0]["n"]) >= 5:
            continue
        kline = load_kline(code, days=400)
        if kline.empty:
            continue
        part = kline[(kline["date"] >= pd.Timestamp(start_date)) &
                     (kline["date"] <= pd.Timestamp(end_date))].copy()
        if part.empty:
            continue
        part["trade_date"] = part["date"].dt.strftime("%Y-%m-%d")
        part["code"] = code
        part["adj"] = "qfq"
        part["prev_close"] = part["close"].shift(1)
        part["pct"] = part["close"].pct_change() * 100
        cols = ["trade_date", "code", "name", "open", "high", "low", "close",
                "prev_close", "pct", "volume", "amount", "turnover", "adj"]
        db.save_df("stock_daily", part[[c for c in cols if c in part.columns]])
        written += len(part)
    return written


def ensure_stock_daily_parallel(codes: Iterable[str], start_date: str, end_date: str,
                                max_workers: int = 8) -> int:
    """并发补齐个股日线缓存，适合回测前批量准备数据。"""
    targets = sorted({str(c).zfill(6) for c in codes if str(c).strip()})
    if not targets:
        return 0
    have = db.query(
        "SELECT code, COUNT(*) AS n FROM stock_daily "
        "WHERE trade_date BETWEEN ? AND ? AND adj='qfq' GROUP BY code",
        (start_date, end_date),
    )
    done = set(have.loc[have["n"] >= 5, "code"].astype(str)) if not have.empty else set()
    todo = [c for c in targets if c not in done]
    written = 0
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(ensure_stock_daily, [c], start_date, end_date): c for c in todo}
        for future in as_completed(futures):
            try:
                written += int(future.result() or 0)
            except Exception:  # noqa: BLE001 - 单只失败不影响整体
                continue
    return written


def load_stock_daily(code: str, start_date: str, end_date: str,
                     ensure: bool = True) -> pd.DataFrame:
    """读取个股日线；缺数据时按需补齐一次。"""
    code = str(code).zfill(6)
    sql = ("SELECT * FROM stock_daily WHERE code=? AND trade_date BETWEEN ? AND ? "
           "AND adj='qfq' ORDER BY trade_date")
    df = db.query(sql, (code, start_date, end_date))
    if ensure and len(df) < 5:
        ensure_stock_daily([code], start_date, end_date)
        df = db.query(sql, (code, start_date, end_date))
    return df


def validate_data() -> tuple[pd.DataFrame, list[str]]:
    """返回各表概况与数据质量问题列表。"""
    rows, issues = [], []
    for table in CORE_TABLES:
        try:
            df = db.read_table(table)
        except Exception as exc:  # noqa: BLE001
            issues.append(f"{table} 读取失败：{exc}")
            continue
        dates = sorted(df["trade_date"].dropna().astype(str).unique().tolist()) if "trade_date" in df else []
        nulls = int(df.isna().sum().sum()) if not df.empty else 0
        rows.append({
            "表": table, "行数": len(df), "交易日数": len(dates),
            "起始": dates[0] if dates else "—", "截至": dates[-1] if dates else "—",
            "空值数": nulls,
        })
        if df.empty:
            issues.append(f"{table} 暂无数据")
    dates = db.get_available_dates()
    if len(dates) < 5:
        issues.append(f"复盘交易日只有 {len(dates)} 天，回测统计意义有限")
    heat = db.read_table("concept_board")
    if heat.empty:
        issues.append("概念板块接口未落库，题材名称目前为行业兜底")
    return pd.DataFrame(rows), issues


def refresh_market_data() -> dict:
    """一次性补齐指数、市场宽度与情绪指标；返回执行结果。"""
    result: dict = {"errors": []}
    try:
        result["index_rows"] = len(fetch_index_daily())
    except Exception as exc:  # noqa: BLE001
        result["errors"].append(f"指数日线：{exc}")
    try:
        result["breadth"] = fetch_market_breadth()
    except Exception as exc:  # noqa: BLE001
        result["errors"].append(f"市场宽度：{exc}")
    try:
        from data_pipeline.sentiment import compute_all_sentiment

        result["sentiment_rows"] = len(compute_all_sentiment(force=True))
    except Exception as exc:  # noqa: BLE001
        result["errors"].append(f"情绪指标：{exc}")
    return result
