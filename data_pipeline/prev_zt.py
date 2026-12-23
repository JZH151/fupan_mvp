"""昨涨停今日表现：真实溢价、晋级/断板、高开效应与盈亏分布。"""
from __future__ import annotations

import numpy as np
import pandas as pd

from data_pipeline import db
from data_pipeline.fetch_daily import fetch_stock_history


def ensure_prev_zt_quotes(trade_date: str, max_workers: int = 8) -> int:
    """按需补齐昨涨停股当日 OHLC（缺失开高低时用于计算高开溢价）。"""
    prev = db.read_table("prev_zt_pool", trade_date)
    if prev.empty:
        return 0
    codes = prev["code"].astype(str).str.zfill(6).tolist()
    have = db.query(
        "SELECT code FROM daily_quote WHERE trade_date=? AND open IS NOT NULL",
        (trade_date,),
    )
    done = set(have["code"].astype(str)) if not have.empty else set()
    todo = [c for c in codes if c not in done]
    if not todo:
        return 0
    hist = fetch_stock_history(todo, trade_date, max_workers=max_workers)
    if hist.empty:
        return 0
    db.save_df("daily_quote", hist, trade_date=trade_date, replace_partition=False)
    return len(hist)


def _bucket(pct: object) -> str:
    try:
        num = float(pct)
    except (TypeError, ValueError):
        return "无数据"
    if not np.isfinite(num):
        return "无数据"
    if num >= 9.8:
        return "晋级涨停"
    if num >= 5:
        return "强势"
    if num > 0:
        return "红盘"
    if num > -5:
        return "小幅回落"
    return "大面"


def load_prev_zt_performance(trade_date: str, ensure_quotes: bool = False) -> pd.DataFrame:
    """昨涨停股在 trade_date 的真实表现，关联涨停、OHLC、资金流与龙虎榜。"""
    prev = db.read_table("prev_zt_pool", trade_date)
    if prev.empty:
        return pd.DataFrame()
    df = prev.copy()
    df["code"] = df["code"].astype(str).str.zfill(6)
    if ensure_quotes:
        ensure_prev_zt_quotes(trade_date)

    zt = db.read_table("zt_pool", trade_date)
    if not zt.empty:
        z = zt[["code", "lianban", "first_seal_time", "last_seal_time", "seal_amount"]].copy()
        z["code"] = z["code"].astype(str).str.zfill(6)
        df = df.merge(z, on="code", how="left")
    else:
        df["lianban"] = np.nan
    df["今日涨停"] = df["lianban"].notna()

    quote = db.read_table("daily_quote", trade_date)
    if not quote.empty:
        cols = [c for c in ("code", "open", "high", "low", "prev_close", "gap_pct") if c in quote.columns]
        q = quote[cols].drop_duplicates("code")
        q["code"] = q["code"].astype(str).str.zfill(6)
        df = df.merge(q, on="code", how="left")
    if "gap_pct" not in df.columns:
        df["gap_pct"] = np.nan

    prev_close = pd.to_numeric(df["prev_close"], errors="coerce")
    open_ = pd.to_numeric(df["open"], errors="coerce")
    high_ = pd.to_numeric(df["high"], errors="coerce")
    df["高开溢价(%)"] = (
        pd.to_numeric(df["gap_pct"], errors="coerce")
        .fillna((open_ / prev_close - 1) * 100)
        .round(2)
    )
    df["日内最高(%)"] = ((high_ / prev_close - 1) * 100).round(2)
    df["今日涨跌幅(%)"] = pd.to_numeric(df["pct"], errors="coerce").round(2)
    df["表现"] = df["今日涨跌幅(%)"].map(_bucket)

    flow = db.read_table("fund_flow_daily", trade_date)
    if not flow.empty:
        f = flow[["code", "net_amount"]].drop_duplicates("code")
        f["code"] = f["code"].astype(str).str.zfill(6)
        df = df.merge(f.rename(columns={"net_amount": "主力净额(亿)"}), on="code", how="left")
        df["主力净额(亿)"] = (pd.to_numeric(df["主力净额(亿)"], errors="coerce") / 1e8).round(2)
    lhb = db.read_table("lhb_daily", trade_date)
    if not lhb.empty:
        l = lhb[["code", "net_buy", "inst_net_buy"]].drop_duplicates("code")
        l["code"] = l["code"].astype(str).str.zfill(6)
        l = l.rename(columns={"net_buy": "龙虎榜净买(亿)", "inst_net_buy": "机构净买(亿)"})
        for col in ("龙虎榜净买(亿)", "机构净买(亿)"):
            l[col] = (pd.to_numeric(l[col], errors="coerce") / 1e8).round(2)
        df = df.merge(l, on="code", how="left")
    return df


def summarize_performance(df: pd.DataFrame) -> dict:
    """汇总真实溢价、晋级率、红盘率、大面率与高开胜率。"""
    if df.empty:
        return {}
    pct = pd.to_numeric(df["今日涨跌幅(%)"], errors="coerce")
    valid = pct.dropna()
    gap = pd.to_numeric(df["高开溢价(%)"], errors="coerce")
    zt = df["今日涨停"].astype(bool)
    both = pd.DataFrame({"pct": pct, "gap": gap}).dropna()
    gap_up = both[both["gap"] > 0]
    return {
        "count": int(len(df)),
        "avg_pct": float(valid.mean()) if not valid.empty else None,
        "median_pct": float(valid.median()) if not valid.empty else None,
        "promotion_count": int(zt.sum()),
        "promotion_rate": float(zt.mean()),
        "red_rate": float((valid > 0).mean()) if not valid.empty else None,
        "big_loss_rate": float((valid <= -5).mean()) if not valid.empty else None,
        "gap_up_rate": float((gap.dropna() > 0).mean()) if not gap.dropna().empty else None,
        "avg_gap_pct": float(gap.dropna().mean()) if not gap.dropna().empty else None,
        "gap_win_rate": float((gap_up["pct"] > 0).mean()) if not gap_up.empty else None,
    }
