"""题材生命周期与个股角色标签：基于本地涨停、连板与资金数据可解释推断。"""
from __future__ import annotations

from functools import lru_cache

import numpy as np
import pandas as pd

from data_pipeline import db

PHASE_COLORS = {
    "启动": "#2f6fed", "发酵": "#ffb020", "高潮": "#ff4d4f",
    "退潮": "#16b979", "沉寂": "#5f6d84",
}


@lru_cache(maxsize=32)
def theme_lifecycle(trade_date: str) -> dict[str, dict]:
    """按交易日计算每个题材的生命周期阶段、持续天数与强度变化。"""
    dates = sorted(d for d in db.get_history_dates(trade_date, limit=10) if d <= trade_date)
    if not dates:
        return {}
    heat_frames = {d: db.read_table("sector_heat", d) for d in dates}
    today = heat_frames[trade_date]
    if today.empty:
        return {}

    idx = dates.index(trade_date)
    latest = db.get_latest_date() or trade_date
    flow = db.read_table("concept_fund_flow_daily", latest) if latest == trade_date else pd.DataFrame()
    flow_map = {}
    if not flow.empty:
        flow_map = dict(zip(flow["board_name"].astype(str),
                            pd.to_numeric(flow["net_amount"], errors="coerce") / 1e8))

    # 题材成分映射，用于统计题材内最高连板
    members = db.read_table("concept_member")
    tier = db.read_table("board_tier", trade_date)
    tier_lb = {}
    if not tier.empty:
        tier_lb = dict(zip(tier["code"].astype(str).str.zfill(6),
                           pd.to_numeric(tier["lianban"], errors="coerce").fillna(1).astype(int)))
    board_lb: dict[str, int] = {}
    if not members.empty and tier_lb:
        part = members[members["code"].astype(str).str.zfill(6).isin(tier_lb)]
        if not part.empty:
            part = part.copy()
            part["lb"] = part["code"].astype(str).str.zfill(6).map(tier_lb)
            board_lb = part.groupby("board_name")["lb"].max().to_dict()

    out: dict[str, dict] = {}
    for rec in today.itertuples(index=False):
        board = str(rec.board_name)
        zt = int(pd.to_numeric(rec.zt_count, errors="coerce") or 0)
        heat = float(pd.to_numeric(rec.heat_score, errors="coerce") or 0)
        prev_heat = float(pd.to_numeric(heat_frames[dates[idx - 1]].set_index("board_name")
                                        .loc[board, "heat_score"], errors="coerce") or 0) \
            if idx > 0 and board in set(heat_frames[dates[idx - 1]].get("board_name", [])) else 0.0
        prev_zt = 0
        if idx > 0:
            prev_df = heat_frames[dates[idx - 1]]
            hit = prev_df[prev_df["board_name"].astype(str) == board]
            if not hit.empty:
                prev_zt = int(pd.to_numeric(hit.iloc[0].get("zt_count"), errors="coerce") or 0)
        window = [d for d in dates[max(0, idx - 3):idx + 1]]
        zt_hist = []
        for d in window:
            frame = heat_frames[d]
            hit = frame[frame["board_name"].astype(str) == board]
            zt_hist.append(int(pd.to_numeric(hit.iloc[0].get("zt_count"), errors="coerce") or 0) if not hit.empty else 0)
        avg3 = float(np.mean(zt_hist[-3:])) if zt_hist else 0.0

        # 连续有涨停的天数
        streak = 0
        for d in reversed(dates[:idx + 1]):
            frame = heat_frames[d]
            hit = frame[frame["board_name"].astype(str) == board]
            value = int(pd.to_numeric(hit.iloc[0].get("zt_count"), errors="coerce") or 0) if not hit.empty else 0
            if value > 0:
                streak += 1
            else:
                break

        delta_zt = zt - prev_zt
        delta_heat = heat - prev_heat
        max_lb = int(board_lb.get(board, 0))
        net_flow = float(flow_map.get(board, np.nan))

        sharp_drop = delta_zt <= -2 or (avg3 > 0 and zt < avg3 * 0.5)
        late_fade = streak >= 4 and zt <= 2 and max_lb <= 2 and delta_zt <= 0
        if zt <= 1:
            phase = "沉寂"
        elif sharp_drop or late_fade or delta_zt < 0:
            phase = "退潮"
        elif zt >= 6 and streak >= 2 and (delta_zt >= 0 or max_lb >= 4):
            phase = "高潮"
        elif streak <= 2 and delta_zt >= 2:
            phase = "启动"
        else:
            phase = "发酵"

        out[board] = {
            "阶段": phase,
            "阶段色": PHASE_COLORS.get(phase, "#6c4bd8"),
            "持续天数": streak,
            "涨停变化": delta_zt,
            "热度变化": round(delta_heat, 1),
            "最高连板": max_lb,
            "资金净额(亿)": round(net_flow, 2) if np.isfinite(net_flow) else np.nan,
        }
    return out


def stock_roles(
    trade_date: str,
    board_name: str,
    board_zt: pd.DataFrame,
    member_codes: set[str] | None = None,
    cycle: dict | None = None,
) -> dict[str, str]:
    """给单个题材内的涨停/炸板股打角色标签：龙头、中军、补涨、跟风、炸板。"""
    roles: dict[str, str] = {}
    if board_zt is None or board_zt.empty:
        return roles
    df = board_zt.copy()
    df["code"] = df["code"].astype(str).str.zfill(6)
    df["lb"] = pd.to_numeric(df["lianban"], errors="coerce").fillna(1).astype(int)
    df["amt"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0)
    df["seal"] = pd.to_numeric(df["seal_amount"], errors="coerce").fillna(0)
    df["seal_t"] = df["last_seal_time"].fillna("").astype(str)
    cycle = cycle or {}

    # 龙头：连板最高，其次封单最大
    top = df.sort_values(["lb", "seal", "amt"], ascending=False).iloc[0]
    leader = str(top["code"])
    if top["lb"] >= 2 or len(df) >= 3:
        roles[leader] = "龙头"
    else:
        roles[leader] = "首板前排"

    # 中军：非龙头中成交额最大且显著高于中位数
    others = df[df["code"] != leader].sort_values("amt", ascending=False)
    if not others.empty:
        med_amt = float(df["amt"].median())
        mid = others.iloc[0]
        if float(mid["amt"]) > 0 and float(mid["amt"]) >= max(med_amt * 1.5, 2e8):
            roles[str(mid["code"])] = "中军"

    # 补涨：题材已发酵且出现高度，取封板最晚的 1~2 只首板作为补涨
    streak = int(cycle.get("持续天数", 0) or 0)
    if streak >= 2 and top["lb"] >= 3:
        tail = df[(df["lb"] == 1) & (~df["code"].isin(roles))].sort_values(
            ["seal_t", "amt"], ascending=[False, True]
        ).head(2)
        for code in tail["code"].astype(str):
            roles[code] = "补涨"

    for rec in df.itertuples(index=False):
        roles.setdefault(str(rec.code), "跟风")

    # 炸板股：仅当属于该题材成分时标注
    if member_codes:
        zb = db.read_table("zb_pool", trade_date)
        if not zb.empty:
            for code in zb["code"].astype(str).str.zfill(6):
                if code in member_codes and code not in roles:
                    roles[code] = "炸板"
    return roles


ROLE_COLORS = {
    "龙头": "#ff4d4f", "中军": "#2f6fed", "补涨": "#ffb020",
    "跟风": "#a855f7", "首板前排": "#ff7a45", "炸板": "#16b979",
}
