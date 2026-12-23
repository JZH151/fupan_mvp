"""市场情绪周期引擎：把涨停、连板、晋级与炸板数据量化成温度分与周期阶段。

所有指标均来自本地已落库的复盘数据，不联网；可在任意历史交易日重算。
"""
from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd

from data_pipeline import db
from data_pipeline.board_tier import load_board_tier, load_promotion
from data_pipeline.limit_up import load_limit_up

PHASES = ["冰点", "退潮", "启动", "发酵", "高潮"]
PHASE_COLORS = {
    "冰点": "#36d1dc", "退潮": "#16b979", "启动": "#2f6fed",
    "发酵": "#ffb020", "高潮": "#ff4d4f",
}


def _safe_rate(numerator: float, denominator: float) -> float | None:
    if not denominator or not np.isfinite(denominator):
        return None
    return float(numerator) / float(denominator)


def _rate_component(rate: float | None, full: float) -> tuple[float, float]:
    """把比率映射到 0~1，缺失时返回 (None, 0) 不参与归一化。"""
    if rate is None or not np.isfinite(rate):
        return None, 0.0
    return min(1.0, max(0.0, float(rate) / full)), 0.0


def compute_sentiment(trade_date: str) -> dict:
    """计算并落库指定日期的市场温度，返回指标字典。"""
    limit_up = load_limit_up(trade_date, ensure=False)
    if limit_up.empty:
        zt = db.read_table("zt_pool", trade_date)
        if not zt.empty:
            limit_up = pd.DataFrame({"code": zt["code"], "break_count": zt.get("break_count", 0)})
    tier = load_board_tier(trade_date, ensure=False)
    promo = load_promotion(trade_date)

    zt_count = int(len(limit_up)) if not limit_up.empty else 0
    max_lianban = int(pd.to_numeric(tier["lianban"], errors="coerce").max()) if not tier.empty else 0
    break_rate = None
    if not limit_up.empty and "break_count" in limit_up.columns:
        breaks = pd.to_numeric(limit_up["break_count"], errors="coerce").fillna(0)
        break_rate = _safe_rate(int((breaks > 0).sum()), len(breaks))

    promo_rate = None
    if not promo.empty:
        row = promo[pd.to_numeric(promo["from_board"], errors="coerce") == 1]
        if not row.empty:
            promo_rate = _safe_rate(
                pd.to_numeric(row["count_to"], errors="coerce").fillna(0).sum(),
                pd.to_numeric(row["count_from"], errors="coerce").fillna(0).sum(),
            )

    # 昨日涨停股今日仍涨停比例（晋级/连板延续口径）
    continuity_rate = None
    prev = db.read_table("prev_zt_pool", trade_date)
    today = db.read_table("zt_pool", trade_date)
    if not prev.empty and not today.empty:
        prev_codes = set(prev["code"].astype(str))
        today_codes = set(today["code"].astype(str))
        continuity_rate = _safe_rate(len(prev_codes & today_codes), len(prev_codes))

    # 真实赚钱效应：昨日涨停股今日平均涨跌幅（溢价），来自东方财富昨日涨停池当日表现
    premium_rate = None
    if not prev.empty and "pct" in prev.columns:
        avg_pct = pd.to_numeric(prev["pct"], errors="coerce").dropna()
        if not avg_pct.empty:
            premium_rate = float(avg_pct.mean()) / 100.0
    breadth = db.read_table("market_breadth", trade_date)
    if not breadth.empty and "limit_down_count" in breadth.columns:
        dt_value = pd.to_numeric(breadth.iloc[0]["limit_down_count"], errors="coerce")
        dt_count = int(dt_value) if pd.notna(dt_value) else 0
    else:
        dt_count = None

    pieces: list[tuple[float, float]] = []
    missing: list[str] = []
    if zt_count:
        pieces.append((min(1.0, zt_count / 100.0), 25))
    else:
        missing.append("涨停家数")
    if max_lianban:
        pieces.append((min(1.0, max_lianban / 7.0), 20))
    else:
        missing.append("连板高度")
    if promo_rate is not None:
        pieces.append((min(1.0, promo_rate / 0.4), 20))
    else:
        missing.append("晋级率")
    if premium_rate is not None:
        # 昨涨停平均溢价 -5% 记 0 分，+5% 记满分
        pieces.append((min(1.0, max(0.0, (premium_rate + 0.05) / 0.10)), 20))
    else:
        missing.append("赚钱效应（真实溢价）")
    if break_rate is not None:
        pieces.append((1.0 - min(1.0, break_rate), 15))
    else:
        missing.append("炸板率")

    total_weight = sum(w for _, w in pieces)
    score = round(sum(v * w for v, w in pieces) / total_weight * 100, 1) if total_weight else 0.0

    history = db.read_table("market_sentiment")
    prior_scores = []
    if not history.empty and "trade_date" in history.columns:
        prior_scores = pd.to_numeric(
            history.loc[history["trade_date"] < trade_date, "sentiment_score"], errors="coerce"
        ).dropna().tolist()
    prev_score = prior_scores[-1] if prior_scores else None
    delta = score - float(prev_score) if prev_score is not None else None

    if score >= 75:
        phase = "高潮"
    elif score >= 60:
        phase = "发酵" if delta is None or delta >= 0 else "退潮"
    elif score >= 45:
        phase = "启动" if delta is None or delta >= 0 else "退潮"
    elif score >= 30:
        phase = "退潮"
    else:
        phase = "冰点"

    note_parts = []
    if missing:
        note_parts.append("缺失：" + "、".join(missing))
    if delta is not None:
        note_parts.append(f"较上一交易日 {delta:+.1f} 分")
    row = {
        "trade_date": trade_date,
        "zt_count": zt_count,
        "dt_count": dt_count,
        "max_lianban": max_lianban,
        "promotion_rate": round(promo_rate, 4) if promo_rate is not None else None,
        "continuity_rate": round(continuity_rate, 4) if continuity_rate is not None else None,
        "break_rate": round(break_rate, 4) if break_rate is not None else None,
        "premium_rate": round(premium_rate, 4) if premium_rate is not None else None,
        "sentiment_score": score,
        "phase": phase,
        "note": "；".join(note_parts),
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    db.save_df("market_sentiment", pd.DataFrame([row]), trade_date=trade_date)
    return row


def load_sentiment(trade_date: str, ensure: bool = True) -> dict:
    df = db.read_table("market_sentiment", trade_date)
    if ensure and df.empty:
        return compute_sentiment(trade_date)
    if df.empty:
        return {}
    return df.iloc[0].to_dict()


SENTIMENT_VERSION = "2"  # 2: 赚钱效应改为昨涨停真实溢价口径


def compute_all_sentiment(force: bool = False) -> pd.DataFrame:
    """为库内全部交易日补算情绪指标；口径升级时自动重算旧库数据。"""
    dates = sorted(db.get_available_dates())
    existing = set(db.read_table("market_sentiment")["trade_date"].tolist()) if not db.read_table("market_sentiment").empty else set()
    need_upgrade = db.get_meta("sentiment_version") != SENTIMENT_VERSION
    for date in dates:
        if force or need_upgrade or date not in existing:
            compute_sentiment(date)
    if need_upgrade:
        db.set_meta("sentiment_version", SENTIMENT_VERSION)
    return db.read_table("market_sentiment").sort_values("trade_date")


def sentiment_history() -> pd.DataFrame:
    df = db.read_table("market_sentiment")
    if df.empty:
        return df
    return df.sort_values("trade_date")
