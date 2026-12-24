"""涨停池计算：基于 AkShare 涨停股池，补充封单/炸板/一字板/概念标签并过滤 ST、退市、新股。"""
from __future__ import annotations

import numpy as np
import pandas as pd

from data_pipeline import db

BAD_NAME_KEYS = ("ST", "st", "退", "PT", "pt")


def safe_float(value: object, default: float = np.nan) -> float:
    """行情/数据库字段安全转浮点：None、空串、"—"、NaN、inf 统一返回 default。

    行情兜底源（腾讯快照）会把缺失的开高低写成 NULL，整列读出后是 object 类型的
    None，直接 float() 会抛 TypeError/ValueError。
    """
    if value is None:
        return default
    try:
        if pd.isna(value):
            return default
    except (TypeError, ValueError):
        pass
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return num if np.isfinite(num) else default


def safe_int(value: object, default: int = 0) -> int:
    """安全转整数；缺失或非数值时返回 default。"""
    num = safe_float(value, np.nan)
    return int(num) if np.isfinite(num) else default


def _limit_price(prev_close: float, code: str) -> float:
    if not np.isfinite(prev_close) or prev_close <= 0:
        return np.nan
    if code.startswith(("30", "68")):
        ratio = 0.20
    elif code.startswith(("4", "8", "9")):
        ratio = 0.30
    else:
        ratio = 0.10
    return round(prev_close * (1 + ratio), 2)


def _is_new_stock(code: str, list_date: str | None, trade_date: str, recent_dates: list[str]) -> bool:
    """上市不足 5 个交易日视为新股。上市日期缺失时不做误杀。"""
    if not list_date:
        return False
    if list_date >= trade_date:
        return True
    if list_date not in recent_dates:
        return False
    idx = recent_dates.index(list_date)
    return (len(recent_dates) - 1 - idx) < 5


def _board_tags(members: pd.DataFrame, board_rank: dict[str, float]) -> dict[str, list[str]]:
    if members.empty:
        return {}
    tmp = members.copy()
    tmp["_rank"] = tmp["board_name"].map(board_rank).fillna(-1e9)
    tmp = tmp.sort_values(["code", "_rank"], ascending=[True, False])
    result: dict[str, list[str]] = {}
    for code, group in tmp.groupby("code", sort=False):
        result[str(code)] = group["board_name"].dropna().astype(str).head(3).tolist()
    return result


def compute_limit_up(trade_date: str) -> pd.DataFrame:
    """计算并落库当日涨停池，返回结果 DataFrame。"""
    db.delete_partition("limit_up", trade_date)
    zt = db.read_table("zt_pool", trade_date)
    if zt.empty:
        return pd.DataFrame()

    quote = db.read_table("daily_quote", trade_date).drop_duplicates("code", keep="last")
    quote_idx = quote.set_index("code") if not quote.empty else pd.DataFrame()
    zb = db.read_table("zb_pool", trade_date)
    zb_counts = dict(zip(zb["code"], zb["break_count"])) if not zb.empty else {}
    listing = db.read_table("listing_date").drop_duplicates("code", keep="last")
    list_map = dict(zip(listing["code"], listing["list_date"])) if not listing.empty else {}

    members = db.read_table("concept_member")
    board_snapshot = db.read_table("concept_board", trade_date)
    if board_snapshot.empty:
        board_snapshot = db.read_table("concept_board")
    board_rank = (
        dict(zip(board_snapshot["board_name"], board_snapshot["pct"].fillna(-99)))
        if not board_snapshot.empty
        else {}
    )
    tags_map = _board_tags(members, board_rank)
    recent_dates = sorted(db.get_available_dates())

    rows: list[dict] = []
    for rec in zt.itertuples(index=False):
        code = str(rec.code).zfill(6)
        name = str(getattr(rec, "name", "") or "")
        if any(k in name for k in BAD_NAME_KEYS):
            continue
        if _is_new_stock(code, list_map.get(code), trade_date, recent_dates):
            continue

        q = quote_idx.loc[code] if not quote_idx.empty and code in quote_idx.index else None
        pct = safe_float(getattr(rec, "pct", np.nan))
        price = safe_float(getattr(rec, "price", np.nan))
        amount = safe_float(getattr(rec, "amount", np.nan))
        turnover = safe_float(getattr(rec, "turnover", np.nan))
        seal_amount = safe_float(getattr(rec, "seal_amount", 0), 0.0)
        first_seal = str(getattr(rec, "first_seal_time", "") or "")
        last_seal = str(getattr(rec, "last_seal_time", "") or "")
        break_count = safe_int(getattr(rec, "break_count", 0), 0)
        if break_count == 0 and code in zb_counts:
            break_count = safe_int(zb_counts[code], 0)
        if q is not None:
            if not np.isfinite(pct):
                pct = safe_float(q.get("pct"))
            if not np.isfinite(price):
                price = safe_float(q.get("close"))
            if not np.isfinite(amount):
                amount = safe_float(q.get("amount"))
            if not np.isfinite(turnover):
                turnover = safe_float(q.get("turnover"))
            prev_close = safe_float(q.get("prev_close"))
            limit_price = _limit_price(prev_close, code)
        else:
            limit_price = np.nan

        open_p = safe_float(q.get("open")) if q is not None else np.nan
        high_p = safe_float(q.get("high")) if q is not None else np.nan
        low_p = safe_float(q.get("low")) if q is not None else np.nan
        close_p = safe_float(q.get("close"), price) if q is not None else price

        # 一字板：开=高=低=收；T 字板：开=收=涨停价但盘中打开。
        ohlc_valid = all(np.isfinite(x) for x in (open_p, high_p, low_p, close_p))
        tol = 0.005
        if ohlc_valid:
            is_yizi = bool(
                abs(open_p - high_p) <= tol
                and abs(high_p - low_p) <= tol
                and abs(low_p - close_p) <= tol
            )
            is_t = bool(
                not is_yizi
                and abs(open_p - close_p) <= tol
                and low_p < close_p - tol
            )
        else:
            early = bool(first_seal and first_seal[:5] <= "09:30")
            is_yizi = bool(early and break_count == 0 and np.isfinite(turnover) and turnover <= 2)
            is_t = bool(not is_yizi and break_count > 0 and early)

        if is_yizi:
            limit_type = "一字板"
        elif is_t:
            limit_type = "T字板"
        else:
            limit_type = "换手板"

        # OHLC 缺失时，用涨停价再校验一次涨跌幅，避免接口脏数据。
        if np.isfinite(limit_price) and np.isfinite(price) and abs(price - limit_price) > 0.05:
            if not np.isfinite(pct) or pct < 9.5:
                continue

        tags = list(tags_map.get(code, []))
        industry = str(getattr(rec, "industry", "") or "")
        # 概念成分尚未拉取时，用所属行业作为兜底题材标签。
        if not tags and industry and industry != "—":
            tags = [f"行业·{industry}"]
        rows.append(
            {
                "trade_date": trade_date,
                "code": code,
                "name": name,
                "price": price,
                "pct": pct,
                "seal_amount": seal_amount,
                "amount": amount,
                "turnover": turnover,
                "first_seal_time": first_seal,
                "last_seal_time": last_seal,
                "break_count": break_count,
                "is_yizi": int(is_yizi),
                "limit_type": limit_type,
                "concept_tags": ",".join(tags),
                "industry": industry,
                "seal_ratio": (seal_amount / amount) if np.isfinite(amount) and amount > 0 else np.nan,
            }
        )

    out = pd.DataFrame(rows)
    if not out.empty:
        out = out.sort_values(["seal_amount", "amount"], ascending=False).reset_index(drop=True)
        db.save_df("limit_up", out, trade_date=trade_date)
    return out


def load_limit_up(trade_date: str, ensure: bool = True) -> pd.DataFrame:
    df = db.read_table("limit_up", trade_date)
    if ensure and df.empty and not db.read_table("zt_pool", trade_date).empty:
        df = compute_limit_up(trade_date)
    return df


def get_concept_tags(code: str, trade_date: str) -> list[str]:
    df = load_limit_up(trade_date, ensure=False)
    if df.empty:
        return []
    hit = df[df["code"] == str(code).zfill(6)]
    if hit.empty:
        return []
    return [t for t in str(hit.iloc[0].get("concept_tags", "")).split(",") if t]
