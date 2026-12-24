"""连板梯队算法：跨日连板数、断板、反包、晋级率与主线题材识别。"""
from __future__ import annotations

from collections import Counter

import numpy as np
import pandas as pd

from data_pipeline import db
from data_pipeline.limit_up import load_limit_up, safe_float, safe_int
from data_pipeline.sector_heat import load_sector_heat


def _load_zt_map(trade_date: str) -> tuple[list[str], dict[str, dict[str, int]]]:
    df = db.query(
        "SELECT trade_date, code, lianban FROM zt_pool WHERE trade_date <= ? ORDER BY trade_date",
        (trade_date,),
    )
    dates = sorted({str(d) for d in df["trade_date"].dropna().tolist()})
    zt_map: dict[str, dict[str, int]] = {}
    if not df.empty:
        for row in df.itertuples(index=False):
            d = str(row.trade_date)
            zt_map.setdefault(d, {})[str(row.code).zfill(6)] = max(1, safe_int(getattr(row, "lianban", 1), 1))
    return dates, zt_map


def _lianban(code: str, target: str, dates: list[str], zt_map: dict[str, dict[str, int]]) -> int:
    if target not in dates:
        return 1 if code in zt_map.get(target, {}) else 0
    idx = dates.index(target)
    if code not in zt_map.get(target, {}):
        return 0
    count = 1
    i = idx - 1
    while i >= 0 and code in zt_map.get(dates[i], {}):
        count += 1
        i -= 1
    reported = int(zt_map[target].get(code, 1) or 1)
    return max(count, reported)


def _is_fanbao(code: str, target: str, dates: list[str], zt_map: dict[str, dict[str, int]]) -> bool:
    """近 5 个交易日内曾涨停 -> 回调（至少一日未涨停）-> 今日再涨停。"""
    if target not in dates:
        return False
    idx = dates.index(target)
    window = dates[max(0, idx - 5): idx]
    if not window:
        return False
    for past in window:
        if code not in zt_map.get(past, {}):
            continue
        later = dates[dates.index(past) + 1: idx]
        if any(code not in zt_map.get(d, {}) for d in later):
            return True
    return False


def _main_theme(tags: list[str], heat_rank: dict[str, float], industry: str) -> str:
    if not tags:
        return industry or "—"
    return max(tags, key=lambda t: heat_rank.get(t, -1))


def compute_board_tier(trade_date: str) -> pd.DataFrame:
    """计算并落库当日连板梯队，返回结果 DataFrame。"""
    db.delete_partition("board_tier", trade_date)
    db.delete_partition("tier_event", trade_date)
    db.delete_partition("promotion", trade_date)

    limit_up = load_limit_up(trade_date, ensure=True)
    if limit_up.empty:
        return pd.DataFrame()

    dates, zt_map = _load_zt_map(trade_date)
    heat = load_sector_heat(trade_date, ensure=False)
    heat_rank = (
        dict(zip(heat["board_name"], heat["heat_score"].fillna(-1)))
        if not heat.empty
        else {}
    )

    rows: list[dict] = []
    events: list[dict] = []
    today_counts: Counter = Counter()
    for rec in limit_up.itertuples(index=False):
        code = str(rec.code).zfill(6)
        lianban = max(1, _lianban(code, trade_date, dates, zt_map))
        fanbao = _is_fanbao(code, trade_date, dates, zt_map)
        tags = [t for t in str(getattr(rec, "concept_tags", "") or "").split(",") if t]
        theme = _main_theme(tags, heat_rank, str(getattr(rec, "industry", "") or ""))
        today_counts[lianban] += 1
        rows.append(
            {
                "trade_date": trade_date,
                "code": code,
                "name": str(getattr(rec, "name", "") or ""),
                "lianban": int(lianban),
                "limit_type": str(getattr(rec, "limit_type", "换手板") or "换手板"),
                "main_theme": theme,
                "seal_amount_ratio": safe_float(getattr(rec, "seal_ratio", np.nan)),
                "concept_tags": ",".join(tags),
                "pct": safe_float(getattr(rec, "pct", np.nan)),
                "is_fanbao": int(fanbao),
            }
        )
        if fanbao:
            events.append(
                {
                    "trade_date": trade_date,
                    "code": code,
                    "name": str(getattr(rec, "name", "") or ""),
                    "event": "反包",
                    "detail": f"{lianban}板 / {theme}",
                }
            )

    out = pd.DataFrame(rows)
    if not out.empty:
        out = out.sort_values(["lianban", "seal_amount_ratio"], ascending=[False, False]).reset_index(drop=True)
        db.save_df("board_tier", out, trade_date=trade_date)

    # 断板：昨日涨停今日未涨停
    prev = db.read_table("prev_zt_pool", trade_date)
    today_codes = set(limit_up["code"].astype(str))
    if not prev.empty:
        for rec in prev.itertuples(index=False):
            code = str(rec.code).zfill(6)
            if code in today_codes:
                continue
            prev_pct = safe_float(getattr(rec, "pct", np.nan))
            events.append(
                {
                    "trade_date": trade_date,
                    "code": code,
                    "name": str(getattr(rec, "name", "") or ""),
                    "event": "断板",
                    "detail": f"昨日涨停，今日 {prev_pct:.2f}%"
                    if np.isfinite(prev_pct)
                    else "昨日涨停，今日未涨停",
                }
            )

    if events:
        db.save_df("tier_event", pd.DataFrame(events), trade_date=trade_date)

    # 晋级率：昨日 N 板 -> 今日 N+1 板
    prev_index = dates.index(trade_date) - 1 if trade_date in dates else -1
    prev_date = dates[prev_index] if prev_index >= 0 else None
    prev_counts: Counter = Counter()
    if prev_date:
        for code, lianban in zt_map.get(prev_date, {}).items():
            prev_counts[max(1, _lianban(code, prev_date, dates, zt_map))] += 1
    promo_rows = []
    for n in sorted(set(prev_counts) | {k - 1 for k in today_counts if k > 1}):
        c_from = int(prev_counts.get(n, 0))
        c_to = int(today_counts.get(n + 1, 0))
        if c_from == 0 and c_to == 0:
            continue
        promo_rows.append(
            {
                "trade_date": trade_date,
                "from_board": int(n),
                "to_board": int(n + 1),
                "count_from": c_from,
                "count_to": c_to,
                "rate": round(c_to / c_from, 4) if c_from > 0 else np.nan,
            }
        )
    if promo_rows:
        db.save_df("promotion", pd.DataFrame(promo_rows), trade_date=trade_date)
    return out


def load_board_tier(trade_date: str, ensure: bool = True) -> pd.DataFrame:
    df = db.read_table("board_tier", trade_date)
    if ensure and df.empty and not db.read_table("limit_up", trade_date).empty:
        df = compute_board_tier(trade_date)
    return df


def load_promotion(trade_date: str) -> pd.DataFrame:
    return db.read_table("promotion", trade_date, order_by="from_board")


def load_events(trade_date: str, event: str | None = None) -> pd.DataFrame:
    df = db.read_table("tier_event", trade_date)
    if event and not df.empty:
        df = df[df["event"] == event]
    return df
