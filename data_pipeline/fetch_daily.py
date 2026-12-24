"""AkShare 公开接口数据拉取与首次初始化。

负责：交易日历、全市场日终快照、涨停/昨日涨停/炸板池、个股历史 OHLC、
概念板块列表/成分/历史行情、上市日期。所有外部调用均有 try-except + 重试，
单个接口失败不会中断整体初始化。
"""
from __future__ import annotations

import os
import socket
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache
from datetime import date, datetime, timedelta
from typing import Callable, Iterable

import akshare as ak
import numpy as np
import pandas as pd

from data_pipeline import db

socket.setdefaulttimeout(25)

Progress = Callable[[str], None]

# AkShare 1.20.45+ 对部分接口做了重命名，这里做双向兼容。
AK_ALIASES: dict[str, tuple[str, ...]] = {
    "tool_trade_date_hist_sina": ("calendar_trade_date_hist_sina", "tool_trade_date_hist_sina"),
    "stock_zh_a_hist": ("stock_zh_a_hist_em", "stock_zh_a_hist"),
}


def ak_func(name: str) -> Callable:
    """按优先级返回当前 AkShare 版本中可用的接口函数。"""
    for candidate in AK_ALIASES.get(name, (name,)):
        func = getattr(ak, candidate, None)
        if func is not None:
            return func
    raise AttributeError(f"当前 AkShare 版本不支持接口: {name}")


# --------------------------------------------------------------------------- #
# 通用工具
# --------------------------------------------------------------------------- #
def safe_call(func: Callable, *args, tries: int = 3, wait: float = 1.2, **kwargs):
    """带重试的接口调用；返回 DataFrame / 原始值，全失败时返回 None。"""
    last_error: Exception | None = None
    for attempt in range(tries):
        try:
            result = func(*args, **kwargs)
            if isinstance(result, pd.DataFrame) and result.empty and attempt < tries - 1:
                raise ValueError("接口返回空数据")
            return result
        except Exception as exc:  # noqa: BLE001 - AkShare 异常类型不稳定
            last_error = exc
            if attempt < tries - 1:
                message = str(exc)
                if "rate limit" in message.lower() or "限流" in message:
                    # 限流通常几分钟内不会恢复，长退避只会让页面假死；快速失败并走备用源。
                    time.sleep(2 * (attempt + 1))
                else:
                    time.sleep(wait * (attempt + 1))
    if last_error is not None:
        print(f"[fetch_daily] {getattr(func, '__name__', func)} 调用失败: {last_error}")
    return None


def _s(frame: pd.DataFrame, names: Iterable[str], default: str = "") -> pd.Series:
    for name in names:
        if name in frame.columns:
            return frame[name].fillna(default).astype(str)
    return pd.Series([default] * len(frame), index=frame.index)


def _num(frame: pd.DataFrame, names: Iterable[str], default: float = np.nan) -> pd.Series:
    for name in names:
        if name in frame.columns:
            return pd.to_numeric(frame[name], errors="coerce").fillna(default)
    return pd.Series([default] * len(frame), index=frame.index, dtype=float)


def _code(frame: pd.DataFrame, names: Iterable[str] = ("代码", "证券代码", "股票代码")) -> pd.Series:
    raw = _s(frame, names)
    return raw.str.extract(r"(\d{6})", expand=False).fillna("000000").str.zfill(6)


def _emit(progress: Progress | None, message: str) -> None:
    if progress is not None:
        progress(message)


# --------------------------------------------------------------------------- #
# 交易日历
# --------------------------------------------------------------------------- #
def get_recent_trade_dates(n: int = 5, end: str | None = None) -> list[str]:
    """最近 n 个交易日（YYYY-MM-DD，升序）。"""
    today = pd.to_datetime(end).date() if end else date.today()
    # 优先使用库内已有交易日，避免调用会加载 py_mini_racer 的新浪交易日历接口。
    dates = sorted(d for d in db.get_available_dates() if d <= today.strftime("%Y-%m-%d"))
    if len(dates) >= n:
        return dates[-n:]
    cur = today
    while len(dates) < n + 5:
        if cur.weekday() < 5:
            d = cur.strftime("%Y-%m-%d")
            if d not in dates:
                dates.append(d)
        cur -= timedelta(days=1)
    return sorted(dates)[-n:]


# --------------------------------------------------------------------------- #
# 行情 / 涨停池
# --------------------------------------------------------------------------- #
def _spot_snapshot_tx() -> pd.DataFrame:
    """腾讯全市场快照兜底（东财 push2 限流时使用）。"""
    raw = safe_call(ak.stock_zh_a_spot_tx, tries=2)
    if raw is None or raw.empty or "zdf" not in raw.columns:
        return pd.DataFrame()
    code = raw["code"].astype(str).str.extract(r"(\d{6})", expand=False)
    close = pd.to_numeric(raw.get("zxj"), errors="coerce")
    pct = pd.to_numeric(raw["zdf"], errors="coerce")
    out = pd.DataFrame({
        "code": code,
        "name": raw["name"].astype(str) if "name" in raw.columns else "",
        "close": close,
        "pct": pct,
        "open": np.nan,
        "high": np.nan,
        "low": np.nan,
        "prev_close": close / (1 + pct / 100),
        "amount": pd.to_numeric(raw.get("turnover"), errors="coerce") * 1e4,
        "turnover": pd.to_numeric(raw.get("hsl"), errors="coerce"),
        "amplitude": pd.to_numeric(raw.get("zf"), errors="coerce"),
    })
    return out[out["code"].notna() & (out["code"] != "000000")].drop_duplicates("code", keep="last")


def fetch_spot_snapshot() -> pd.DataFrame:
    """全市场 A 股日终快照（东财优先，限流时退回腾讯快照）。"""
    df = safe_call(ak.stock_zh_a_spot_em, tries=2)
    if df is None or df.empty:
        return _spot_snapshot_tx()
    out = pd.DataFrame(
        {
            "code": _code(df),
            "name": _s(df, ("名称", "股票简称")),
            "close": _num(df, ("最新价", "收盘价")),
            "pct": _num(df, ("涨跌幅",)),
            "open": _num(df, ("今开", "开盘价")),
            "high": _num(df, ("最高", "最高价")),
            "low": _num(df, ("最低", "最低价")),
            "prev_close": _num(df, ("昨收", "昨日收盘价")),
            "amount": _num(df, ("成交额",)),
            "turnover": _num(df, ("换手率",)),
            "amplitude": _num(df, ("振幅",)),
        }
    )
    return out[out["code"] != "000000"].drop_duplicates("code", keep="last")


def fetch_zt_pool(trade_date: str) -> pd.DataFrame:
    df = safe_call(ak.stock_zt_pool_em, date=db.to_ak_date(trade_date))
    if df is None or df.empty:
        return pd.DataFrame()
    out = pd.DataFrame(
        {
            "trade_date": trade_date,
            "code": _code(df),
            "name": _s(df, ("名称", "股票简称")),
            "pct": _num(df, ("涨跌幅",)),
            "price": _num(df, ("最新价", "收盘价")),
            "amount": _num(df, ("成交额",)),
            "float_mv": _num(df, ("流通市值",)),
            "total_mv": _num(df, ("总市值",)),
            "turnover": _num(df, ("换手率",)),
            "seal_amount": _num(df, ("封板资金", "封单资金", "封单金额")),
            "first_seal_time": _s(df, ("首次封板时间", "首次涨停时间")),
            "last_seal_time": _s(df, ("最后封板时间", "最后涨停时间")),
            "break_count": _num(df, ("炸板次数",), 0).astype(int),
            "limit_desc": _s(df, ("涨停统计", "连板统计")),
            "lianban": _num(df, ("连板数", "连续涨停天数"), 1).astype(int),
            "industry": _s(df, ("所属行业", "行业")),
        }
    )
    return out[out["code"] != "000000"].drop_duplicates("code", keep="last")


def fetch_prev_zt_pool(trade_date: str) -> pd.DataFrame:
    df = safe_call(ak.stock_zt_pool_previous_em, date=db.to_ak_date(trade_date))
    if df is None or df.empty:
        return pd.DataFrame()
    out = pd.DataFrame(
        {
            "trade_date": trade_date,
            "code": _code(df),
            "name": _s(df, ("名称", "股票简称")),
            "pct": _num(df, ("涨跌幅",)),
            "price": _num(df, ("最新价", "收盘价")),
            "amount": _num(df, ("成交额",)),
            "turnover": _num(df, ("换手率",)),
            "float_mv": _num(df, ("流通市值",)),
            "total_mv": _num(df, ("总市值",)),
            "limit_desc": _s(df, ("涨停统计",)),
        }
    )
    return out[out["code"] != "000000"].drop_duplicates("code", keep="last")


def fetch_zb_pool(trade_date: str) -> pd.DataFrame:
    df = safe_call(ak.stock_zt_pool_zbgc_em, date=db.to_ak_date(trade_date))
    if df is None or df.empty:
        return pd.DataFrame()
    out = pd.DataFrame(
        {
            "trade_date": trade_date,
            "code": _code(df),
            "name": _s(df, ("名称", "股票简称")),
            "pct": _num(df, ("涨跌幅",)),
            "price": _num(df, ("最新价", "收盘价")),
            "amount": _num(df, ("成交额",)),
            "turnover": _num(df, ("换手率",)),
            "float_mv": _num(df, ("流通市值",)),
            "total_mv": _num(df, ("总市值",)),
            "break_count": _num(df, ("炸板次数",), 0).astype(int),
            "first_seal_time": _s(df, ("首次封板时间", "首次涨停时间")),
            "limit_desc": _s(df, ("涨停统计",)),
        }
    )
    return out[out["code"] != "000000"].drop_duplicates("code", keep="last")


def fetch_stock_history(codes: Iterable[str], trade_date: str, max_workers: int = 6) -> pd.DataFrame:
    """按需拉取指定代码在指定交易日的日线 OHLC（已入库的自动跳过）。"""
    targets = sorted({str(c).zfill(6) for c in codes if str(c).strip()})
    if not targets:
        return pd.DataFrame()
    existing = db.query(
        "SELECT code, name FROM daily_quote WHERE trade_date = ?", (trade_date,)
    )
    name_map = (
        {
            str(c).zfill(6): str(n)
            for c, n in zip(existing["code"], existing["name"])
            if str(n or "").strip()
        }
        if not existing.empty
        else {}
    )
    # 腾讯快照兜底写入的行 open/high/low 为空，不能算作已补齐 OHLC，否则永远不再回填
    priced = db.query(
        "SELECT DISTINCT code FROM daily_quote WHERE trade_date = ? AND open IS NOT NULL",
        (trade_date,),
    )
    done = {str(c).zfill(6) for c in priced["code"].tolist()} if not priced.empty else set()
    todo = [c for c in targets if c not in done]
    if not todo:
        return pd.DataFrame()

    ak_date = db.to_ak_date(trade_date)

    tx_first = os.getenv("FUPAN_HIST_SOURCE", "tx").lower() == "tx"

    def one(code: str) -> pd.DataFrame:
        df = pd.DataFrame()
        if not tx_first:
            df = safe_call(
                ak_func("stock_zh_a_hist"),
                symbol=code,
                period="daily",
                start_date=ak_date,
                end_date=ak_date,
                adjust="qfq",
                tries=2,
            )
        if df is None or df.empty:
            # 腾讯行情备用源（不依赖东方财富 push2，也不触发 py_mini_racer）。
            market = "sh" if code.startswith(("6", "9")) else ("sz" if code.startswith(("0", "3")) else "bj")
            start_tx = (datetime.strptime(ak_date, "%Y%m%d") - timedelta(days=12)).strftime("%Y%m%d")
            df = safe_call(
                ak.stock_zh_a_hist_tx,
                symbol=f"{market}{code}", start_date=start_tx, end_date=ak_date,
                adjust="qfq", tries=2,
            )
            if df is not None and not df.empty:
                dates = df["date"].astype(str).str.replace("-", "", regex=False)
                hit = df.index[dates == ak_date]
                if len(hit) == 0:
                    return pd.DataFrame()
                pos = int(df.index.get_loc(hit[-1]))
                prev = df.iloc[pos - 1] if pos > 0 else None
                close = float(_num(df.iloc[[pos]], ("close",), np.nan).iloc[0])
                prev_close = float(_num(df.iloc[[pos - 1]], ("close",), np.nan).iloc[0]) if prev is not None else np.nan
                pct = (close / prev_close - 1) * 100 if np.isfinite(prev_close) and prev_close > 0 else np.nan
                open_ = float(_num(df.iloc[[pos]], ("open",), np.nan).iloc[0])
                turnover_raw = _num(df.iloc[[pos]], ("turnover",), np.nan).iloc[0]
                amplitude = (float(_num(df.iloc[[pos]], ("high",), np.nan).iloc[0])
                             - float(_num(df.iloc[[pos]], ("low",), np.nan).iloc[0])) / prev_close * 100 \
                    if np.isfinite(prev_close) and prev_close > 0 else np.nan
                return pd.DataFrame([{
                    "trade_date": trade_date, "code": code, "name": name_map.get(code, ""),
                    "open": open_,
                    "high": float(_num(df.iloc[[pos]], ("high",), np.nan).iloc[0]),
                    "low": float(_num(df.iloc[[pos]], ("low",), np.nan).iloc[0]),
                    "close": close, "prev_close": prev_close, "pct": pct,
                    "amount": float(_num(df.iloc[[pos]], ("amount",), np.nan).iloc[0]),
                    "turnover": float(turnover_raw * 100) if np.isfinite(turnover_raw) else np.nan,
                    "amplitude": amplitude,
                    "gap_pct": (open_ / prev_close - 1) * 100
                    if np.isfinite(open_) and np.isfinite(prev_close) and prev_close > 0 else np.nan,
                }])
        if df is None or df.empty:
            return pd.DataFrame()
        row = df.iloc[-1]
        pct = float(_num(df.iloc[[-1]], ("涨跌幅",), np.nan).iloc[0])
        close = float(_num(df.iloc[[-1]], ("收盘价",), np.nan).iloc[0])
        prev_close = close / (1 + pct / 100) if np.isfinite(pct) and pct > -99 else np.nan
        return pd.DataFrame(
            [
                {
                    "trade_date": trade_date,
                    "code": code,
                    "name": str(row.get("名称", "") or "") or name_map.get(code, ""),
                    "open": float(_num(df.iloc[[-1]], ("开盘价",), np.nan).iloc[0]),
                    "high": float(_num(df.iloc[[-1]], ("最高价",), np.nan).iloc[0]),
                    "low": float(_num(df.iloc[[-1]], ("最低价",), np.nan).iloc[0]),
                    "close": close,
                    "prev_close": prev_close,
                    "pct": pct,
                    "amount": float(_num(df.iloc[[-1]], ("成交额",), np.nan).iloc[0]),
                    "turnover": float(_num(df.iloc[[-1]], ("换手率",), np.nan).iloc[0]),
                    "amplitude": float(_num(df.iloc[[-1]], ("振幅",), np.nan).iloc[0]),
                }
            ]
        )

    frames: list[pd.DataFrame] = []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(one, c): c for c in todo}
        for future in as_completed(futures):
            try:
                part = future.result()
                if not part.empty:
                    frames.append(part)
            except Exception as exc:  # noqa: BLE001
                print(f"[fetch_daily] 历史行情 {futures[future]} 失败: {exc}")
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


# --------------------------------------------------------------------------- #
# 概念板块
# --------------------------------------------------------------------------- #
def fetch_concept_boards() -> pd.DataFrame:
    df = safe_call(ak.stock_board_concept_name_em)
    if df is None or df.empty:
        return pd.DataFrame()
    out = pd.DataFrame(
        {
            "board_code": _s(df, ("板块代码", "概念代码")),
            "board_name": _s(df, ("板块名称", "概念名称")),
            "pct": _num(df, ("涨跌幅",)),
            "amount": _num(df, ("成交额", "板块成交额")),
            "turnover": _num(df, ("换手率",)),
            "up_count": _num(df, ("上涨家数",), 0).astype(int),
            "down_count": _num(df, ("下跌家数",), 0).astype(int),
            "leader": _s(df, ("领涨股票", "领涨股")),
            "leader_pct": _num(df, ("领涨股票-涨跌幅", "领涨股涨跌幅")),
        }
    )
    return out[out["board_name"].str.len() > 0].drop_duplicates("board_name", keep="last")


def fetch_concept_members(
    board_names: Iterable[str],
    max_workers: int = 6,
    ttl_days: int = 7,
    limit: int | None = None,
    progress: Progress | None = None,
) -> int:
    """批量拉取板块成分，7 天内已刷新的板块跳过；返回本次刷新板块数。"""
    names = [str(n) for n in board_names if str(n).strip()]
    if limit is not None and limit > 0:
        names = names[:limit]
    if not names:
        return 0

    fresh = db.query("SELECT board_name, MAX(updated_at) AS ts FROM concept_member GROUP BY board_name")
    fresh_map = {}
    if not fresh.empty:
        for row in fresh.itertuples():
            try:
                fresh_map[str(row.board_name)] = datetime.fromisoformat(str(row.ts))
            except Exception:
                pass
    cutoff = datetime.now() - timedelta(days=ttl_days)
    todo = [n for n in names if fresh_map.get(n, cutoff - timedelta(days=1)) < cutoff]
    if not todo:
        return 0

    today = datetime.now().isoformat(timespec="seconds")
    frames: list[pd.DataFrame] = []

    def one(board: str) -> pd.DataFrame:
        df = safe_call(ak.stock_board_concept_cons_em, symbol=board, tries=2)
        if df is None or df.empty:
            return pd.DataFrame()
        out = pd.DataFrame(
            {
                "board_name": board,
                "code": _code(df),
                "name": _s(df, ("名称", "股票简称")),
                "updated_at": today,
            }
        )
        return out[out["code"] != "000000"].drop_duplicates("code", keep="last")

    done = 0
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(one, b): b for b in todo}
        for future in as_completed(futures):
            board = futures[future]
            try:
                part = future.result()
                if not part.empty:
                    frames.append(part)
                done += 1
                if progress is not None and done % 25 == 0:
                    _emit(progress, f"已刷新 {done}/{len(todo)} 个概念板块成分")
            except Exception as exc:  # noqa: BLE001
                print(f"[fetch_daily] 板块成分 {board} 失败: {exc}")
    if frames:
        db.save_df("concept_member", pd.concat(frames, ignore_index=True))
    return done


def fetch_concept_board_history(
    board_names: Iterable[str],
    trade_dates: Iterable[str],
    max_workers: int = 6,
) -> int:
    """拉取指定板块在给定日期区间内的日线行情，返回写入行数。"""
    names = [str(n) for n in board_names if str(n).strip()]
    dates = sorted(str(d) for d in trade_dates)
    if not names or not dates:
        return 0
    start, end = db.to_ak_date(dates[0]), db.to_ak_date(dates[-1])
    target = set(dates)
    frames: list[pd.DataFrame] = []

    def one(board: str) -> pd.DataFrame:
        df = safe_call(
            ak.stock_board_concept_hist_em,
            symbol=board,
            period="daily",
            start_date=start,
            end_date=end,
            adjust="",
            tries=2,
        )
        if df is None or df.empty:
            return pd.DataFrame()
        tmp = df.copy()
        tmp["trade_date"] = tmp["日期"].map(db.from_ak_date) if "日期" in tmp.columns else None
        tmp = tmp[tmp["trade_date"].isin(target)]
        if tmp.empty:
            return pd.DataFrame()
        return pd.DataFrame(
            {
                "trade_date": tmp["trade_date"],
                "board_name": board,
                "open": _num(tmp, ("开盘价", "开盘")),
                "close": _num(tmp, ("收盘价", "收盘")),
                "high": _num(tmp, ("最高价", "最高")),
                "low": _num(tmp, ("最低价", "最低")),
                "amount": _num(tmp, ("成交额",)),
                "pct": _num(tmp, ("涨跌幅",)),
                "turnover": _num(tmp, ("换手率",)),
            }
        )

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(one, b): b for b in names}
        for future in as_completed(futures):
            try:
                part = future.result()
                if not part.empty:
                    frames.append(part)
            except Exception as exc:  # noqa: BLE001
                print(f"[fetch_daily] 板块历史 {futures[future]} 失败: {exc}")
    if not frames:
        return 0
    return db.save_df("concept_board_daily", pd.concat(frames, ignore_index=True), replace_partition=False)


# --------------------------------------------------------------------------- #
# 上市日期
# --------------------------------------------------------------------------- #
def _parse_listing_frame(df: pd.DataFrame | None) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    date_col = None
    for name in ("上市日期", "上市时间", "上市日"):
        if name in df.columns:
            date_col = name
            break
    if date_col is None:
        return pd.DataFrame()
    out = pd.DataFrame(
        {
            "code": _code(df),
            "name": _s(df, ("证券简称", "名称", "股票简称")),
            "list_date": df[date_col].map(db.from_ak_date),
        }
    )
    return out[(out["code"] != "000000") & out["list_date"].notna()].drop_duplicates("code", keep="last")


def fetch_listing_dates(codes: Iterable[str] | None = None, max_workers: int = 6) -> int:
    """拉取上市日期；先用交易所批次接口，缺失的个股用个股信息接口兜底。"""
    frames: list[pd.DataFrame] = []
    calls = [
        lambda: ak.stock_info_sz_name_code(symbol="A股列表"),
        lambda: ak.stock_info_sh_name_code(symbol="主板A股"),
        lambda: ak.stock_info_sh_name_code(symbol="科创板"),
        lambda: ak.stock_info_bj_name_code(),
    ]
    for call in calls:
        part = _parse_listing_frame(safe_call(call, tries=2))
        if not part.empty:
            frames.append(part)
    if frames:
        db.save_df("listing_date", pd.concat(frames, ignore_index=True), replace_partition=False)

    if codes is None:
        return int(db.query("SELECT COUNT(*) AS n FROM listing_date").iloc[0]["n"])

    have = set(db.query("SELECT code FROM listing_date")["code"].tolist())
    missing = sorted({str(c).zfill(6) for c in codes} - have)
    if not missing:
        return len(have)

    def one(code: str) -> pd.DataFrame:
        df = safe_call(ak.stock_individual_info_em, symbol=code, tries=2)
        if df is None or df.empty:
            return pd.DataFrame()
        item_col = "item" if "item" in df.columns else df.columns[0]
        val_col = "value" if "value" in df.columns else df.columns[-1]
        hit = df[df[item_col].astype(str).str.contains("上市", na=False)]
        if hit.empty:
            return pd.DataFrame()
        raw = hit.iloc[0][val_col]
        parsed = db.from_ak_date(raw)
        if parsed is None:
            return pd.DataFrame()
        return pd.DataFrame([{"code": code, "name": "", "list_date": parsed}])

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(one, c): c for c in missing}
        for future in as_completed(futures):
            try:
                part = future.result()
                if not part.empty:
                    db.save_df("listing_date", part, replace_partition=False)
            except Exception as exc:  # noqa: BLE001
                print(f"[fetch_daily] 上市日期 {futures[future]} 失败: {exc}")
    return int(db.query("SELECT COUNT(*) AS n FROM listing_date").iloc[0]["n"])


# --------------------------------------------------------------------------- #
# 初始化编排
# --------------------------------------------------------------------------- #
def _summary() -> dict:
    dates = db.get_available_dates()
    return {
        "initialized_at": db.get_meta("initialized_at"),
        "latest_date": dates[0] if dates else None,
        "dates": dates[:10],
        "zt_count": int(db.query("SELECT COUNT(*) AS n FROM zt_pool").iloc[0]["n"]),
        "concept_count": int(db.query("SELECT COUNT(*) AS n FROM concept_member").iloc[0]["n"]),
    }


def _board_zt_counts(dates: list[str]) -> pd.Series:
    if not dates:
        return pd.Series(dtype=int)
    placeholders = ",".join("?" for _ in dates)
    zt = db.query(
        f"SELECT DISTINCT code FROM zt_pool WHERE trade_date IN ({placeholders})",
        tuple(dates),
    )
    if zt.empty:
        return pd.Series(dtype=int)
    codes = tuple(zt["code"].tolist())
    code_ph = ",".join("?" for _ in codes)
    members = db.query(
        f"SELECT board_name, code FROM concept_member WHERE code IN ({code_ph})", codes
    )
    if members.empty:
        return pd.Series(dtype=int)
    return members["board_name"].value_counts()


def initialize(
    days: int | None = None,
    force: bool = False,
    max_concepts: int | None = None,
    progress: Progress | None = None,
) -> dict:
    """首次运行自动建库并拉取最近 N 个交易日数据。

    days / max_concepts 未传时从环境变量 FUPAN_INIT_DAYS / FUPAN_MAX_CONCEPTS 读取。
    """
    db.init_db()
    days = int(days or os.getenv("FUPAN_INIT_DAYS", "5") or 5)
    if max_concepts is None:
        env_max = os.getenv("FUPAN_MAX_CONCEPTS", "").strip()
        max_concepts = int(env_max) if env_max.isdigit() else None

    if not force and db.get_meta("initialized_at") and db.get_available_dates():
        return _summary()

    errors: list[str] = []
    _emit(progress, "正在获取交易日历…")
    candidates = get_recent_trade_dates(days + 5)

    _emit(progress, "正在获取上市日期与概念板块列表…")
    try:
        fetch_listing_dates()
    except Exception as exc:  # noqa: BLE001
        errors.append(f"上市日期: {exc}")
    concept_df = fetch_concept_boards()
    board_names = concept_df["board_name"].tolist() if not concept_df.empty else []
    effective_dates = candidates[-days:] if candidates else []

    _emit(progress, "正在刷新概念板块成分（仅首次或 7 天过期）…")
    try:
        fetch_concept_members(board_names, limit=max_concepts, progress=progress)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"概念成分: {exc}")

    available: list[str] = []
    for trade_date in effective_dates:
        _emit(progress, f"正在拉取 {trade_date} 涨停池数据…")
        zt = fetch_zt_pool(trade_date)
        if zt.empty:
            continue
        available.append(trade_date)
        db.save_df("zt_pool", zt, trade_date=trade_date)
        prev = fetch_prev_zt_pool(trade_date)
        if not prev.empty:
            db.save_df("prev_zt_pool", prev, trade_date=trade_date)
        zb = fetch_zb_pool(trade_date)
        if not zb.empty:
            db.save_df("zb_pool", zb, trade_date=trade_date)

    if not available:
        available = effective_dates[-1:]

    latest = available[-1]
    if not concept_df.empty:
        snapshot = concept_df.copy()
        snapshot.insert(0, "trade_date", latest)
        db.save_df("concept_board", snapshot, trade_date=latest)

    _emit(progress, "正在获取全市场日终快照…")
    spot = fetch_spot_snapshot()
    if not spot.empty:
        spot.insert(0, "trade_date", latest)
        db.save_df("daily_quote", spot, trade_date=latest)

    # 历史 OHLC 需要逐股请求东方财富，容易触发限流；可用环境变量关闭，
    # 关闭后一字/T 字板由封板时间和换手率兜底推断。
    fetch_hist_ohlc = os.getenv("FUPAN_FETCH_HIST_OHLC", "1") != "0"
    if fetch_hist_ohlc:
        _emit(progress, "正在补齐涨停股历史 OHLC…")
        for trade_date in available:
            zt_codes = db.query(
                "SELECT code FROM zt_pool WHERE trade_date = ?", (trade_date,)
            )["code"].tolist()
            try:
                hist = fetch_stock_history(zt_codes, trade_date)
                if not hist.empty:
                    db.save_df("daily_quote", hist, trade_date=trade_date, replace_partition=False)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{trade_date} 个股历史: {exc}")

            if trade_date == latest and spot.empty:
                fallback = fetch_stock_history(zt_codes, trade_date)
                if not fallback.empty:
                    db.save_df("daily_quote", fallback, trade_date=trade_date, replace_partition=False)
    else:
        _emit(progress, "已跳过历史 OHLC 逐股拉取（FUPAN_FETCH_HIST_OHLC=0）")

    _emit(progress, "正在补齐龙虎榜与资金流…")
    for trade_date in available:
        try:
            from data_pipeline.lhb import fetch_lhb

            fetch_lhb(trade_date)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{trade_date} 龙虎榜: {exc}")
    try:
        from data_pipeline.fund_flow import fetch_fund_flow

        fetch_fund_flow(latest)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"{latest} 资金流: {exc}")

    _emit(progress, "正在获取概念板块历史行情…")
    counts = _board_zt_counts(available)
    hot_boards = counts.head(120).index.tolist() if not counts.empty else []
    try:
        fetch_concept_board_history(hot_boards, available)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"板块历史: {exc}")

    _emit(progress, "正在计算涨停池 / 题材热度 / 连板梯队…")
    from data_pipeline.board_tier import compute_board_tier
    from data_pipeline.limit_up import compute_limit_up
    from data_pipeline.sector_heat import compute_sector_heat

    for trade_date in available:
        try:
            db.clear_computed(trade_date)
            compute_limit_up(trade_date)
            if _refresh_ths_concepts(trade_date, errors) and trade_date == latest:
                compute_limit_up(trade_date)
                db.set_meta("ths_concepts_tried", trade_date)
            compute_sector_heat(trade_date)
            compute_board_tier(trade_date)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{trade_date} 指标计算: {exc}")

    db.set_meta("initialized_at", db.now_str())
    db.set_meta("last_trade_date", latest)
    if errors:
        db.set_meta("last_init_errors", " | ".join(errors[:20]))
    else:
        db.set_meta("last_init_errors", "")
    _emit(progress, "初始化完成")
    summary = _summary()
    summary["dates"] = list(reversed(available))
    summary["errors"] = errors
    return summary


# --------------------------------------------------------------------------- #
# 自动增量刷新
# --------------------------------------------------------------------------- #
@lru_cache(maxsize=1)
def latest_market_date() -> str | None:
    """获取最近一个已收盘交易日；多数据源依次兜底，进程内只联网一次。

    顺序：本地已有当日数据(免联网) → 涨停池探测(快、稳定) → 腾讯指数日线 → 市场活跃度接口。
    避开东方财富指数日线接口（易被远端断连）。
    """
    today = datetime.now().strftime("%Y-%m-%d")
    local_dates = db.get_available_dates()
    if local_dates and local_dates[0] >= today:
        return today

    # 首选：涨停池按日探测，从今天往前找最近有数据的工作日（约 1s）
    cur = datetime.now().date()
    for _ in range(8):
        if cur.weekday() < 5:
            pool = safe_call(ak.stock_zt_pool_em, date=cur.strftime("%Y%m%d"), tries=1)
            if pool is not None and not pool.empty:
                return cur.strftime("%Y-%m-%d")
        cur -= timedelta(days=1)

    # 备用 1：腾讯上证指数日线（不同厂商，避开单一源头被封）
    index = safe_call(ak.stock_zh_index_daily_tx, symbol="sh000001", tries=1)
    if index is not None and not index.empty and "date" in index.columns:
        dates = pd.to_datetime(index["date"], errors="coerce").dropna()
        if not dates.empty:
            return dates.max().strftime("%Y-%m-%d")

    # 备用 2：市场活跃度接口
    df = safe_call(ak.stock_market_activity_legu, tries=1)
    if df is None or df.empty:
        return None
    kv = dict(zip(df["item"].astype(str), df["value"]))
    return db.from_ak_date(kv.get("统计日期"))


def _weekday_window(end: str, days: int) -> list[str]:
    end_date = datetime.strptime(end, "%Y-%m-%d").date()
    out: list[str] = []
    cur = end_date
    while len(out) < days:
        if cur.weekday() < 5:
            out.append(cur.strftime("%Y-%m-%d"))
        cur -= timedelta(days=1)
    return sorted(out)


def _refresh_ths_concepts(trade_date: str, errors: list[str]) -> int:
    """用同花顺概念替换东方财富概念（东财接口限流时避免题材退化为行业）。"""
    from data_pipeline.ths_concept import build_ths_concepts

    try:
        info = build_ths_concepts(trade_date)
        return int(info.get("boards", 0))
    except Exception as exc:  # noqa: BLE001 - 概念抓取失败不阻断主流程
        errors.append(f"{trade_date} 同花顺概念: {exc}")
        return 0


def _ensure_latest_concepts(latest: str, errors: list[str]) -> None:
    """最新交易日缺少同花顺概念数据时补抓（旧数据或东财限流遗留的行业兜底）。

    每个交易日只尝试一次，避免定时刷新反复抓取；如需重抓可删除 concept_board 分区。
    """
    if not db.read_table("concept_board", latest).empty:
        return
    if db.get_meta("ths_concepts_tried") == latest:
        return
    if not _refresh_ths_concepts(latest, errors):
        return
    db.set_meta("ths_concepts_tried", latest)
    try:
        from data_pipeline.limit_up import compute_limit_up
        from data_pipeline.sector_heat import compute_sector_heat
        from data_pipeline.board_tier import compute_board_tier

        compute_limit_up(latest)
        compute_sector_heat(latest)
        compute_board_tier(latest)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"{latest} 概念重算: {exc}")


def refresh_latest(days: int | None = None, force: bool = False, progress: Progress | None = None) -> dict:
    """把数据库增量刷新到市场最新交易日；只拉取库里缺失的日期。"""
    db.init_db()
    days = int(days or os.getenv("FUPAN_INIT_DAYS", "5") or 5)
    latest = latest_market_date()
    if latest is None:
        return {"updated": False, "latest": db.get_latest_date(), "dates": db.get_available_dates(),
                "errors": ["无法获取最新交易日"]}

    existing = set(db.get_available_dates())
    candidates = _weekday_window(latest, days)
    new_dates = [d for d in candidates if d <= latest and (force or d not in existing)]
    if not new_dates:
        db.set_meta("last_trade_date", latest)
        errors: list[str] = []
        _ensure_latest_concepts(latest, errors)
        return {"updated": False, "latest": latest, "dates": db.get_available_dates(),
                "errors": errors}

    from data_pipeline.board_tier import compute_board_tier
    from data_pipeline.limit_up import compute_limit_up
    from data_pipeline.sector_heat import compute_sector_heat

    errors: list[str] = []
    written: list[str] = []
    for trade_date in new_dates:
        _emit(progress, f"正在刷新 {trade_date} 的涨停与梯队数据…")
        zt = fetch_zt_pool(trade_date)
        if zt.empty:
            # 仅对最新交易日告警；更早的周末/节假日空数据属正常
            if trade_date == latest:
                errors.append(f"{trade_date} 涨停池为空（数据源限流或当日数据未发布）")
            continue
        db.save_df("zt_pool", zt, trade_date=trade_date)
        prev = fetch_prev_zt_pool(trade_date)
        if not prev.empty:
            db.save_df("prev_zt_pool", prev, trade_date=trade_date)
        zb = fetch_zb_pool(trade_date)
        if not zb.empty:
            db.save_df("zb_pool", zb, trade_date=trade_date)

        zt_codes = zt["code"].tolist()
        if trade_date == latest:
            try:
                spot = fetch_spot_snapshot()
                if not spot.empty:
                    spot.insert(0, "trade_date", trade_date)
                    db.save_df("daily_quote", spot, trade_date=trade_date, replace_partition=False)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{trade_date} 全市场快照: {exc}")
        try:
            hist = fetch_stock_history(zt_codes, trade_date, max_workers=8)
            if not hist.empty:
                db.save_df("daily_quote", hist, trade_date=trade_date, replace_partition=False)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{trade_date} 行情补齐: {exc}")
        try:
            from data_pipeline.lhb import fetch_lhb

            fetch_lhb(trade_date)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{trade_date} 龙虎榜: {exc}")
        if trade_date == latest:
            try:
                from data_pipeline.fund_flow import fetch_fund_flow

                fetch_fund_flow(trade_date)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{trade_date} 资金流: {exc}")

        db.clear_computed(trade_date)
        try:
            compute_limit_up(trade_date)
            if _refresh_ths_concepts(trade_date, errors) and trade_date == latest:
                compute_limit_up(trade_date)
                db.set_meta("ths_concepts_tried", trade_date)
            compute_sector_heat(trade_date)
            compute_board_tier(trade_date)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{trade_date} 指标计算: {exc}")
        written.append(trade_date)

    db.set_meta("last_init_errors", " | ".join(errors[:20]) if errors else "")
    if not written:
        # 一个交易日都没落库时不能说"已更新"，否则页面会静默停在旧日期
        return {"updated": False, "latest": db.get_latest_date(), "dates": db.get_available_dates(),
                "errors": errors or [f"未能拉取 {latest} 的行情数据"]}

    db.set_meta("last_trade_date", latest)
    db.set_meta("initialized_at", db.now_str())
    db.set_meta("last_refreshed_at", db.now_str())
    _emit(progress, f"已刷新到最新交易日 {latest}")
    summary = _summary()
    summary.update({"updated": True, "latest": latest, "new_dates": written, "errors": errors})
    return summary
