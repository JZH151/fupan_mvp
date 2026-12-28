"""选股信号历史表现评估：与回测相同的成交口径，用于选股器迭代验证。

口径：T 日收盘（涨停池收盘价）买入 → T+1 开盘价卖出，扣 COST_RATE 成本。
买入价取涨停池收盘价（覆盖全部入选股），卖出价取次日日线开盘价
（先 daily_quote，再 stock_daily 兜底）。
filters 支持：max_lianban / max_breaks / max_turnover / exclude_limit_type。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from data_pipeline import db
from data_pipeline.selector import MODES, select_stocks

COST_RATE = 0.001


def _open_map() -> dict[str, dict[str, float]]:
    """每个交易日的 代码→开盘价 映射；先取 daily_quote，再用 stock_daily 兜底。"""
    result: dict[str, dict[str, float]] = {}
    for day in sorted(db.get_available_dates()):
        opens: dict[str, float] = {}
        for table in ("daily_quote", "stock_daily"):
            frame = db.read_table(table, day)
            if frame.empty or "open" not in frame.columns:
                continue
            if table == "stock_daily" and "adj" in frame.columns:
                frame = frame.drop_duplicates("code")
            values = pd.to_numeric(frame["open"], errors="coerce")
            for code, value in zip(frame["code"].astype(str), values):
                if code not in opens and np.isfinite(value):
                    opens[code] = float(value)
        result[day] = opens
    return result


def evaluate(mode: str = "综合评分", max_picks: int = 8,
             filters: dict | None = None, strict: bool = False,
             exclude_yizi: bool = False, tradable: bool = False,
             composite: bool = True, quality: bool = True) -> dict:
    """对选股器信号逐笔撮合交易，返回指标与明细；数据不足时返回空指标。"""
    dates = sorted(db.get_available_dates())
    opens = _open_map()
    trades: list[dict] = []

    for signal_date in dates[:-1]:
        picks = select_stocks(signal_date, mode=mode, max_picks=max_picks,
                                strict=strict, tradable=tradable,
                                composite=composite, quality=quality)["picks"]
        if exclude_yizi and not picks.empty and "limit_type" in picks.columns:
            picks = picks[picks["limit_type"] != "一字板"]
        if picks.empty:
            continue
        limit_up = db.read_table("limit_up", signal_date)
        picks = picks.merge(
            limit_up[["code", "turnover", "break_count", "amount", "is_yizi"]],
            on="code", how="left", suffixes=("", "_drop"),
        )
        if filters:
            if "max_lianban" in filters:
                picks = picks[picks["lianban"] <= filters["max_lianban"]]
            if "max_breaks" in filters:
                picks = picks[pd.to_numeric(picks["break_count"], errors="coerce").fillna(0)
                              <= filters["max_breaks"]]
            if "max_turnover" in filters:
                picks = picks[pd.to_numeric(picks["turnover"], errors="coerce")
                              <= filters["max_turnover"]]
            if "max_amount" in filters:
                picks = picks[pd.to_numeric(picks["amount"], errors="coerce")
                              <= filters["max_amount"]]
        if picks.empty:
            continue

        sell_date = dates[dates.index(signal_date) + 1]
        price_map = dict(zip(limit_up["code"].astype(str),
                             pd.to_numeric(limit_up["price"], errors="coerce")))
        for row in picks.itertuples(index=False):
            code = str(row.code)
            buy = price_map.get(code, np.nan)
            sell = opens.get(sell_date, {}).get(code, np.nan)
            if not (np.isfinite(buy) and np.isfinite(sell)) or buy <= 0:
                continue
            trades.append({
                "signal_date": signal_date, "sell_date": sell_date,
                "code": code, "name": str(row.name),
                "lianban": int(row.lianban), "buy_price": float(buy),
                "sell_price": float(sell),
                "return": float(sell) / float(buy) - 1 - COST_RATE,
            })

    return _summarize(trades, mode, max_picks, filters)


def _summarize(trades: list[dict], mode: str, max_picks: int,
               filters: dict | None, strict: bool = False) -> dict:
    if not trades:
        return {"metrics": None, "trades": pd.DataFrame(),
                "mode": mode, "max_picks": max_picks, "filters": filters}
    df = pd.DataFrame(trades)
    gains = df.loc[df["return"] > 0, "return"]
    losses = df.loc[df["return"] <= 0, "return"]
    profit_factor = gains.sum() / (-losses.sum()) if losses.sum() < 0 else float("inf")
    equity = (1 + df.groupby("sell_date")["return"].mean()).prod() - 1
    metrics = {
        "trade_count": int(len(df)),
        "signal_days": int(df["signal_date"].nunique()),
        "win_rate": float((df["return"] > 0).mean()),
        "avg_return": float(df["return"].mean()),
        "profit_factor": float(profit_factor),
        "cum_return": float(equity),
    }
    return {"metrics": metrics, "trades": df,
            "mode": mode, "max_picks": max_picks, "filters": filters}


def compare(cases: list[dict]) -> pd.DataFrame:
    """批量评估并汇总成对比表；cases 为 evaluate 的关键字参数列表。"""
    rows = []
    for case in cases:
        result = evaluate(**case)
        m = result["metrics"]
        filters = case.get("filters") or {}
        rows.append({
            "mode": case.get("mode", "综合评分"),
            "N": case.get("max_picks", 10),
            "filters": "/".join(f"{k}={v}" for k, v in filters.items()) or "宽松",
            "trades": m["trade_count"] if m else 0,
            "days": m["signal_days"] if m else 0,
            "胜率": m["win_rate"] if m else None,
            "均笔%": m["avg_return"] if m else None,
            "盈亏比": m["profit_factor"] if m else None,
            "累计%": m["cum_return"] if m else None,
        })
    return pd.DataFrame(rows)