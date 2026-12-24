"""题材热度统计：按概念板块汇总涨停家数、涨幅中位数、成交额、龙头股与热度分。"""
from __future__ import annotations

import numpy as np
import pandas as pd

from data_pipeline import db
from data_pipeline.limit_up import load_limit_up, safe_float, safe_int


def heat_score(zt_count: int, median_pct: float) -> float:
    """涨停数权重 0.6 + 涨幅权重 0.4，每一项先归一化到 0-100。"""
    zt_score = min(100.0, max(0.0, float(zt_count) * 12.0))
    pct_score = min(100.0, max(0.0, float(median_pct) * 8.0)) if np.isfinite(median_pct) else 0.0
    return round(min(100.0, 0.6 * zt_score + 0.4 * pct_score), 2)


def compute_sector_heat(trade_date: str) -> pd.DataFrame:
    """计算并落库当日题材热度，返回结果 DataFrame。"""
    db.delete_partition("sector_heat", trade_date)

    limit_up = load_limit_up(trade_date, ensure=True)
    boards = db.read_table("concept_board", trade_date)
    if boards.empty:
        all_boards = db.read_table("concept_board")
        if not all_boards.empty:
            boards = all_boards[all_boards["trade_date"] == all_boards["trade_date"].max()].copy()
    has_concept_data = not boards.empty
    # 概念板块接口受限时，用涨停股所属行业构造兜底板块，保证热度页可用。
    if boards.empty and not limit_up.empty:
        industries = sorted(
            {x for x in limit_up["industry"].dropna().astype(str) if x and x != "—"}
        )
        boards = pd.DataFrame(
            [
                {"trade_date": trade_date, "board_name": f"行业·{ind}", "pct": np.nan,
                 "amount": np.nan, "leader": "", "leader_pct": np.nan}
                for ind in industries
            ]
        )
    if boards.empty:
        return pd.DataFrame()

    members = db.read_table("concept_member")
    board_daily = db.read_table("concept_board_daily", trade_date)
    quote = db.read_table("daily_quote", trade_date).drop_duplicates("code", keep="last")
    quote_idx = quote.set_index("code") if not quote.empty else pd.DataFrame()

    if not members.empty:
        member_map = {
            str(name): sorted({str(c).zfill(6) for c in group["code"]})
            for name, group in members.groupby("board_name", sort=False)
        }
    else:
        member_map = {}
        if not limit_up.empty:
            for row in limit_up.itertuples(index=False):
                for tag in str(getattr(row, "concept_tags", "") or "").split(","):
                    if tag:
                        member_map.setdefault(tag, []).append(str(row.code).zfill(6))
    daily_map = (
        {str(r.board_name): r for r in board_daily.itertuples(index=False)}
        if not board_daily.empty
        else {}
    )
    board_map = {
        str(r.board_name): r for r in boards.itertuples(index=False)
    }
    zt_codes = set(limit_up["code"].tolist()) if not limit_up.empty else set()
    zt_idx = limit_up.set_index("code") if not limit_up.empty else pd.DataFrame()

    rows: list[dict] = []
    for board_name, board_rec in board_map.items():
        codes = member_map.get(board_name, [])
        zt_in_board = [c for c in codes if c in zt_codes] if codes else []
        zt_count = len(zt_in_board)

        daily_rec = daily_map.get(board_name)
        pct_val = safe_float(getattr(daily_rec, "pct", np.nan)) if daily_rec is not None else np.nan
        amount_val = safe_float(getattr(daily_rec, "amount", np.nan)) if daily_rec is not None else np.nan

        if not np.isfinite(pct_val):
            pct_val = safe_float(getattr(board_rec, "pct", np.nan))
        # 成分缓存可能只含涨停股（同花顺源只抓涨停股所属概念），不能拿它冒充板块涨幅；
        # 仅在没有真实概念板块数据（行业兜底）时才用个股涨幅中位数近似。
        if not np.isfinite(pct_val) and not has_concept_data and not quote_idx.empty and codes:
            sampled = []
            for c in codes:
                if c not in quote_idx.index:
                    continue
                val = safe_float(quote_idx.loc[c].get("pct"))
                if np.isfinite(val):
                    sampled.append(val)
            if sampled:
                pct_val = float(np.median(sampled))

        if not np.isfinite(amount_val) and not has_concept_data and not quote_idx.empty and codes:
            sampled_amount = [
                safe_float(quote_idx.loc[c].get("amount"))
                for c in codes
                if c in quote_idx.index
            ]
            sampled_amount = [val for val in sampled_amount if np.isfinite(val)]
            if sampled_amount:
                amount_val = float(np.sum(sampled_amount))
        if not np.isfinite(amount_val):
            amount_val = safe_float(getattr(board_rec, "amount", 0), 0.0)

        leader_code = ""
        leader_name = ""
        leader_pct = np.nan
        if zt_in_board and not zt_idx.empty:
            candidates = zt_idx.loc[[c for c in zt_in_board if c in zt_idx.index]]
            if not candidates.empty:
                candidate_pcts = pd.to_numeric(candidates["pct"], errors="coerce")
                if candidate_pcts.notna().any():
                    best = candidate_pcts.idxmax()
                    leader_code = str(best)
                    leader_name = str(candidates.loc[best, "name"])
                    leader_pct = float(candidate_pcts.loc[best])
        elif not quote_idx.empty and codes:
            available = [c for c in codes if c in quote_idx.index]
            if available:
                sample = quote_idx.loc[available]
                sample_pcts = pd.to_numeric(sample["pct"], errors="coerce")
                if sample_pcts.notna().any():
                    best = sample_pcts.idxmax()
                    leader_code = str(best)
                    leader_name = str(sample.loc[best, "name"])
                    leader_pct = float(sample_pcts.loc[best])
        if not leader_name:
            leader_name = str(getattr(board_rec, "leader", "") or "")

        rows.append(
            {
                "trade_date": trade_date,
                "board_name": board_name,
                "zt_count": int(zt_count),
                "median_pct": round(float(pct_val), 2) if np.isfinite(pct_val) else np.nan,
                "total_amount": float(amount_val) if np.isfinite(amount_val) else 0.0,
                "leader_code": leader_code,
                "leader_name": leader_name,
                "leader_pct": round(float(leader_pct), 2) if np.isfinite(leader_pct) else np.nan,
                "heat_score": heat_score(zt_count, pct_val),
                "member_count": safe_int(getattr(board_rec, "member_count", 0), 0),
                "sub_themes": safe_int(getattr(board_rec, "sub_themes", 0), 0),
                "up_count": safe_int(getattr(board_rec, "up_count", 0), 0),
                "down_count": safe_int(getattr(board_rec, "down_count", 0), 0),
            }
        )

    out = pd.DataFrame(rows)
    if not out.empty:
        out = out.sort_values(["heat_score", "zt_count"], ascending=False).reset_index(drop=True)
        db.save_df("sector_heat", out, trade_date=trade_date)
    return out


def load_sector_heat(trade_date: str, ensure: bool = True) -> pd.DataFrame:
    df = db.read_table("sector_heat", trade_date)
    if ensure and df.empty and not db.read_table("limit_up", trade_date).empty:
        df = compute_sector_heat(trade_date)
    return df


def stocks_in_board(board_name: str, trade_date: str) -> pd.DataFrame:
    """返回某概念板块当日涨停股列表（用于页面联动）。"""
    limit_up = load_limit_up(trade_date, ensure=False)
    if limit_up.empty:
        return pd.DataFrame()
    members = db.read_table("concept_member")
    if members.empty:
        tags = limit_up["concept_tags"].fillna("").astype(str).str.contains(board_name)
        return limit_up[tags].copy()
    codes = set(members.loc[members["board_name"] == board_name, "code"].astype(str))
    return limit_up[limit_up["code"].isin(codes)].copy()
