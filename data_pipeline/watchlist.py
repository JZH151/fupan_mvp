"""自选股：分组、备注与行情快照（腾讯前复权日线 + 本地复盘表）。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from data_pipeline import db
from data_pipeline.stock_kline import load_kline, resolve_name

DEFAULT_GROUP = "默认"


def normalize_code(value: object) -> str:
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    return digits.zfill(6)[-6:] if digits else ""


def watchlist_codes() -> list[str]:
    df = db.query("SELECT code FROM watchlist ORDER BY added_at")
    return df["code"].astype(str).tolist() if not df.empty else []


def in_watchlist(code: object) -> bool:
    code = normalize_code(code)
    return bool(code) and code in set(watchlist_codes())


def add(code: object, name: str | None = None, group_name: str = DEFAULT_GROUP,
        note: str = "") -> bool:
    """加入自选；已在自选中返回 False，不覆盖原分组与备注。"""
    code = normalize_code(code)
    if len(code) != 6 or in_watchlist(code):
        return False
    db.save_df("watchlist", pd.DataFrame([{
        "code": code,
        "name": name or resolve_name(code),
        "group_name": group_name or DEFAULT_GROUP,
        "note": note,
        "added_at": db.now_str(),
        "added_date": db.get_latest_date() or "",
    }]))
    return True


def remove(codes: object) -> int:
    """移除一只或多只自选股，返回删除数量。"""
    if isinstance(codes, str):
        codes = [codes]
    targets = [normalize_code(c) for c in codes]
    targets = [c for c in targets if len(c) == 6]
    if not targets:
        return 0
    placeholders = ",".join("?" for _ in targets)
    with db.connection() as conn:
        cur = conn.execute(
            f"DELETE FROM watchlist WHERE code IN ({placeholders})", targets
        )
        conn.commit()
        return int(cur.rowcount or 0)


def update_item(code: object, group_name: str | None = None, note: str | None = None) -> None:
    """修改自选股的分组或备注。"""
    code = normalize_code(code)
    if len(code) != 6:
        return
    fields, params = [], []
    if group_name is not None:
        fields.append("group_name = ?")
        params.append(group_name or DEFAULT_GROUP)
    if note is not None:
        fields.append("note = ?")
        params.append(note)
    if not fields:
        return
    params.append(code)
    db.execute(f"UPDATE watchlist SET {', '.join(fields)} WHERE code = ?", tuple(params))


def _daily_snapshot(code: str, added_date: str, days: int = 120) -> dict:
    """单只自选股最新价格、当日涨跌与加入以来涨跌（腾讯前复权日线）。"""
    empty = {"最新价": np.nan, "当日涨跌幅(%)": np.nan, "加入以来(%)": np.nan}
    try:
        kline = load_kline(code, days=days)
    except Exception:  # noqa: BLE001 - 单只行情失败不影响整体
        return empty
    if kline is None or kline.empty:
        return empty
    closes = pd.to_numeric(kline["close"], errors="coerce")
    last = float(closes.iloc[-1])
    prev = float(closes.iloc[-2]) if len(closes) > 1 else last
    out = {
        "最新价": round(last, 2),
        "当日涨跌幅(%)": round((last / prev - 1) * 100, 2) if prev > 0 else np.nan,
        "加入以来(%)": np.nan,
    }
    dates = pd.to_datetime(kline["date"]).dt.strftime("%Y-%m-%d")
    base_idx = 0
    if added_date:
        hit = dates[dates >= added_date]
        if not hit.empty:
            base_idx = int(hit.index[0])
    base = float(closes.iloc[base_idx])
    if base > 0:
        out["加入以来(%)"] = round((last / base - 1) * 100, 2)
    return out


def load_watchlist(trade_date: str | None = None) -> pd.DataFrame:
    """读取自选股并补充当日涨停/连板/题材/资金/龙虎榜与区间表现。"""
    base = db.query("SELECT * FROM watchlist ORDER BY added_at DESC")
    if base.empty:
        return pd.DataFrame()
    base["code"] = base["code"].astype(str).str.zfill(6)
    trade_date = trade_date or db.get_latest_date() or ""

    if trade_date:
        tier = db.read_table("board_tier", trade_date)
        if not tier.empty:
            t = tier[["code", "lianban", "main_theme"]].drop_duplicates("code").copy()
            t["code"] = t["code"].astype(str).str.zfill(6)
            base = base.merge(t, on="code", how="left")
        limit_up = db.read_table("limit_up", trade_date)
        if not limit_up.empty:
            lu = limit_up[["code", "seal_amount"]].drop_duplicates("code").copy()
            lu["code"] = lu["code"].astype(str).str.zfill(6)
            lu["当日涨停"] = True
            base = base.merge(lu, on="code", how="left")
        flow = db.read_table("fund_flow_daily", trade_date)
        if not flow.empty:
            f = flow[["code", "net_amount"]].drop_duplicates("code").copy()
            f["code"] = f["code"].astype(str).str.zfill(6)
            base = base.merge(f, on="code", how="left")
        lhb = db.read_table("lhb_daily", trade_date)
        if not lhb.empty:
            l = lhb[["code", "net_buy"]].drop_duplicates("code").copy()
            l["code"] = l["code"].astype(str).str.zfill(6)
            base = base.merge(l, on="code", how="left")

    if "lianban" not in base.columns:
        base["lianban"] = np.nan
    if "main_theme" not in base.columns:
        base["main_theme"] = ""
    if "当日涨停" not in base.columns:
        base["当日涨停"] = False
    if "net_amount" not in base.columns:
        base["net_amount"] = np.nan
    if "net_buy" not in base.columns:
        base["net_buy"] = np.nan

    codes = base["code"].tolist()
    added_dates = base["added_date"].fillna("").astype(str).tolist()
    workers = max(1, min(6, len(codes)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        snaps = list(pool.map(
            lambda item: _daily_snapshot(item[0], item[1]),
            list(zip(codes, added_dates)),
        ))
    base = pd.concat([base.reset_index(drop=True), pd.DataFrame(snaps)], axis=1)

    out = pd.DataFrame({
        "代码": base["code"],
        "名称": base["name"].fillna(base["code"]),
        "分组": base["group_name"].fillna(DEFAULT_GROUP),
        "最新价": base["最新价"],
        "当日涨跌幅(%)": base["当日涨跌幅(%)"],
        "加入以来(%)": base["加入以来(%)"],
        "当日涨停": base["当日涨停"].fillna(False).astype(bool).map(lambda v: "涨停" if v else ""),
        "连板": pd.to_numeric(base["lianban"], errors="coerce"),
        "所属题材": base["main_theme"].fillna(""),
        "龙虎榜净买(亿)": (pd.to_numeric(base["net_buy"], errors="coerce") / 1e8).round(2),
        "主力净额(亿)": (pd.to_numeric(base["net_amount"], errors="coerce") / 1e8).round(2),
        "备注": base["note"].fillna(""),
        "加入日期": base["added_date"].fillna(""),
        "加入时间": base["added_at"].fillna(""),
    })
    return out
