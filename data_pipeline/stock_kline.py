"""个股 K 线数据：腾讯前复权日线，按需拉取并缓存，不写入项目数据库。"""
from __future__ import annotations

from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

import akshare as ak
import pandas as pd

from data_pipeline.fetch_daily import safe_call

ROOT = Path(__file__).resolve().parents[1]
UNIVERSE = ROOT / "data" / "stock_universe.csv"


def market_prefix(code: str) -> str:
    code = str(code).zfill(6)
    if code.startswith(("6", "9")):
        return "sh"
    if code.startswith(("0", "3")):
        return "sz"
    return "bj"


@lru_cache(maxsize=1)
def stock_universe() -> pd.DataFrame:
    """本地股票清单，用于代码 ↔ 名称解析。"""
    if not UNIVERSE.exists():
        return pd.DataFrame(columns=["code", "name"])
    df = pd.read_csv(UNIVERSE, dtype={"code": str})
    df["code"] = df["code"].str.zfill(6)
    return df


def resolve_name(code: str) -> str:
    code = str(code).zfill(6)
    df = stock_universe()
    hit = df[df["code"] == code]
    if not hit.empty:
        return str(hit.iloc[0]["name"]).replace(" ", "")
    return code


def search_stocks(keyword: str, limit: int = 12) -> pd.DataFrame:
    """按代码或名称模糊搜索股票，返回 code/name 两列。"""
    kw = str(keyword or "").strip()
    df = stock_universe()
    if df.empty or not kw:
        return pd.DataFrame(columns=["code", "name"])
    hit = df[df["code"].str.contains(kw, regex=False) |
             df["name"].str.replace(" ", "", regex=False).str.contains(kw, regex=False)]
    return hit.head(limit).copy()


@lru_cache(maxsize=256)
def load_kline(code: str, days: int = 200) -> pd.DataFrame:
    """返回前复权日线：date/open/close/high/low/volume/turnover/amount。"""
    code = str(code).zfill(6)
    end = datetime.now()
    start = end - timedelta(days=days)
    df = safe_call(
        ak.stock_zh_a_hist_tx,
        symbol=f"{market_prefix(code)}{code}",
        start_date=start.strftime("%Y%m%d"),
        end_date=end.strftime("%Y%m%d"),
        adjust="qfq",
        tries=2,
    )
    if df is None or df.empty:
        return pd.DataFrame()
    out = df.copy()
    out["date"] = pd.to_datetime(out["date"], errors="coerce")
    for col in ("open", "close", "high", "low", "volume", "turnover", "amount"):
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce")
    return out.dropna(subset=["date", "close"]).sort_values("date").reset_index(drop=True)
