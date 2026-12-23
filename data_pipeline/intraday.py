"""分时与多股对比：新浪分钟线、分时均价与多股日线归一化/相关性。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import akshare as ak
import numpy as np
import pandas as pd

from data_pipeline.fetch_daily import safe_call
from data_pipeline.stock_kline import load_kline, market_prefix, resolve_name

PALETTE = ["#ff4d4f", "#36d1dc", "#ffb020", "#a855f7", "#16b979", "#4aa3df"]


def normalize_code(value: object) -> str:
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    return digits.zfill(6)[-6:] if digits else ""


@lru_cache(maxsize=64)
def _minute_raw(code: str) -> pd.DataFrame:
    """新浪 1 分钟线，缓存近 9 个交易日（不复权，与分时价格口径一致）。"""
    code = normalize_code(code)
    if len(code) != 6:
        return pd.DataFrame()
    symbol = f"{market_prefix(code)}{code}"
    df = safe_call(
        ak.stock_zh_a_hist_min_sina,
        symbol=symbol, period="1", adjust="", tries=2,
    )
    if df is None or df.empty:
        return pd.DataFrame()
    out = df.copy()
    out["time"] = pd.to_datetime(out.get("day"), errors="coerce")
    for col in ("open", "high", "low", "close", "volume", "amount"):
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce")
    out = out.dropna(subset=["time", "close"]).sort_values("time")
    out["trade_date"] = out["time"].dt.strftime("%Y-%m-%d")
    out["minute"] = out["time"].dt.strftime("%H:%M")
    return out.reset_index(drop=True)


def available_intraday_dates(code: str) -> list[str]:
    raw = _minute_raw(code)
    if raw.empty:
        return []
    return sorted(raw["trade_date"].dropna().unique().tolist())


def load_intraday_minute(code: str, trade_date: str | None = None) -> pd.DataFrame:
    """单只股票某交易日分时；目标日不在新浪窗口内时退化为最新可用交易日。"""
    code = normalize_code(code)
    raw = _minute_raw(code)
    if raw.empty:
        return pd.DataFrame()
    dates = sorted(raw["trade_date"].dropna().unique().tolist())
    day = trade_date if trade_date in dates else dates[-1]
    df = raw[raw["trade_date"] == day].copy()
    if df.empty:
        return pd.DataFrame()
    vol = df["volume"].astype(float)
    amt = df["amount"].astype(float)
    cvol = vol.cumsum()
    df["avg_price"] = np.where(cvol > 0, amt.cumsum() / cvol.replace(0, np.nan), df["close"])
    prev_dates = [d for d in dates if d < day]
    prev_close = np.nan
    if prev_dates:
        prev = raw[raw["trade_date"] == prev_dates[-1]]
        if not prev.empty:
            prev_close = float(pd.to_numeric(prev["close"], errors="coerce").iloc[-1])
    if np.isfinite(prev_close) and prev_close > 0:
        base = prev_close
    else:
        base = float(df["open"].iloc[0]) if np.isfinite(df["open"].iloc[0]) else float(df["close"].iloc[0])
    if base and np.isfinite(base):
        df["pct"] = (df["close"] / base - 1) * 100
        df["avg_pct"] = (df["avg_price"] / base - 1) * 100
    else:
        df["pct"] = np.nan
        df["avg_pct"] = np.nan
    return df.reset_index(drop=True)


def _resolve_codes(codes: list[str]) -> list[tuple[str, str]]:
    targets: list[tuple[str, str]] = []
    for raw in codes:
        code = normalize_code(raw)
        if len(code) != 6 or code in {t[0] for t in targets}:
            continue
        targets.append((code, resolve_name(code)))
        if len(targets) >= 5:
            break
    return targets


def load_intraday_compare(codes: list[str], trade_date: str | None = None
                          ) -> tuple[pd.DataFrame, str, list[str]]:
    """多股分时涨跌幅宽表（分钟 × 标的），返回实际日期与缺失代码。"""
    targets = _resolve_codes(codes)
    if not targets:
        return pd.DataFrame(), "", []

    def _fetch(item: tuple[str, str]) -> tuple[str, str, pd.DataFrame]:
        return item[0], item[1], load_intraday_minute(item[0], trade_date)

    with ThreadPoolExecutor(max_workers=min(5, len(targets))) as pool:
        results = list(pool.map(_fetch, targets))
    columns = {}
    missing, used_dates = [], []
    for code, name, df in results:
        if df.empty:
            missing.append(code)
            continue
        used_dates.append(str(df["trade_date"].iloc[0]))
        columns[f"{name}({code})"] = df.set_index("minute")["pct"]
    if not columns:
        return pd.DataFrame(), "", [c for c, _ in targets]
    wide = pd.DataFrame(columns).sort_index()
    actual = max(set(used_dates), key=used_dates.count) if used_dates else ""
    return wide, actual, missing


def compare_daily(codes: list[str], days: int = 90
                  ) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """多股日线对比：归一化涨跌幅走势、区间统计与日收益相关性矩阵。"""
    targets = _resolve_codes(codes)
    if not targets:
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame()

    def _fetch(item: tuple[str, str]) -> tuple[str, str, pd.DataFrame]:
        code, name = item
        try:
            df = load_kline(code, days=max(40, int(days)))
        except Exception:  # noqa: BLE001 - 单只行情失败不影响整体
            df = pd.DataFrame()
        return code, name, df

    with ThreadPoolExecutor(max_workers=min(5, len(targets))) as pool:
        results = list(pool.map(_fetch, targets))

    series: dict[str, pd.Series] = {}
    for code, name, df in results:
        if df is None or df.empty:
            continue
        d = df.copy()
        d["date"] = pd.to_datetime(d["date"], errors="coerce")
        d = d.dropna(subset=["date", "close"]).sort_values("date")
        closes = pd.to_numeric(d["close"], errors="coerce")
        label = f"{name}({code})"
        series[label] = pd.Series(closes.values, index=d["date"].dt.strftime("%Y-%m-%d"))
    if not series:
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame()

    close_df = pd.DataFrame(series).sort_index()
    first_valid = close_df.apply(lambda col: col.first_valid_index())
    common_start = first_valid.dropna().max() if first_valid.notna().any() else close_df.index[0]
    aligned = close_df.ffill().loc[close_df.index >= common_start].dropna(how="all")
    if aligned.empty:
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame()
    norm_df = aligned.divide(aligned.iloc[0]).sub(1).mul(100)

    stats_rows = []
    for col in aligned.columns:
        s = aligned[col].astype(float)
        if s.isna().all():
            continue
        ret = s.pct_change()
        peak = s.cummax()
        stats_rows.append({
            "标的": col,
            "区间涨跌(%)": round((s.iloc[-1] / s.iloc[0] - 1) * 100, 2),
            "最大回撤(%)": round(float(((s - peak) / peak).min()) * 100, 2),
            "日波动率(%)": round(float(ret.std()) * 100, 2),
            "红盘天数占比(%)": round(float((ret > 0).mean()) * 100, 1),
            "最新价": round(float(s.iloc[-1]), 2),
        })
    corr = aligned.pct_change().corr().round(2)
    return norm_df, pd.DataFrame(stats_rows), corr
