"""策略回测：用本地复盘数据产生信号、用日线缓存成交，严格避免未来函数。

信号只用 T 日收盘后的数据，买入按 T 日收盘涨停价近似，卖出按 T+1 开盘价，
计入双边交易成本约 0.1%。结果按策略与参数缓存到 backtest_result 表。
"""
from __future__ import annotations

import json
from datetime import datetime

import numpy as np
import pandas as pd

from data_pipeline import db
from data_pipeline.market_data import ensure_stock_daily_parallel

COST_RATE = 0.001

STRATEGIES = {
    "首板打板": {
        "description": "T 日首板涨停股，按封单额排序，收盘价买入、T+1 开盘卖出",
        "min_board": 1, "max_board": 1,
    },
    "连板接力": {
        "description": "T 日 2 板及以上个股，按封单额排序，收盘价买入、T+1 开盘卖出",
        "min_board": 2, "max_board": 99,
    },
    "强势梯队": {
        "description": "T 日 2~4 板个股（避开过高位），收盘价买入、T+1 开盘卖出",
        "min_board": 2, "max_board": 4,
    },
}


def generate_signals(trade_date: str, strategy: str, max_stocks: int = 20) -> pd.DataFrame:
    """按当日收盘后的涨停/连板数据产生候选股，不读取未来数据。"""
    rule = STRATEGIES.get(strategy)
    if rule is None:
        return pd.DataFrame()
    tier = db.read_table("board_tier", trade_date)
    if tier.empty:
        return pd.DataFrame()
    limit_up = db.read_table("limit_up", trade_date)
    if not limit_up.empty:
        tier = tier.merge(
            limit_up[["code", "seal_amount"]].drop_duplicates("code"), on="code", how="left"
        )
    else:
        tier["seal_amount"] = np.nan
    boards = pd.to_numeric(tier["lianban"], errors="coerce").fillna(1)
    picked = tier[(boards >= rule["min_board"]) & (boards <= rule["max_board"])].copy()
    picked["seal_amount"] = pd.to_numeric(picked["seal_amount"], errors="coerce").fillna(0)
    picked = picked.sort_values("seal_amount", ascending=False).head(max_stocks)
    return picked[["code", "name", "lianban"]].reset_index(drop=True)


def _metrics(trades: pd.DataFrame, equity: pd.DataFrame) -> dict:
    if trades.empty:
        return {"total_return": np.nan, "win_rate": np.nan, "profit_factor": np.nan,
                "max_drawdown": np.nan, "trade_count": 0, "avg_return": np.nan}
    rets = trades["return"].astype(float)
    gains = float(rets[rets > 0].sum())
    losses = abs(float(rets[rets < 0].sum()))
    curve = equity["equity"].astype(float) if "equity" in equity else pd.Series([1.0])
    peak = curve.cummax()
    drawdown = float(((curve - peak) / peak).min()) if len(curve) else 0.0
    return {
        "total_return": float(curve.iloc[-1] - 1) if len(curve) else np.nan,
        "win_rate": float((rets > 0).mean()),
        "profit_factor": gains / losses if losses > 0 else np.inf,
        "max_drawdown": drawdown,
        "trade_count": int(len(trades)),
        "avg_return": float(rets.mean()),
    }


def run_backtest(strategy: str = "首板打板", start: str | None = None,
                 end: str | None = None, max_stocks: int = 20,
                 progress=None) -> dict:
    """执行回测并落库缓存；返回指标、交易明细与资金曲线。"""
    if strategy not in STRATEGIES:
        return {"error": f"未知策略：{strategy}"}
    all_dates = sorted(db.get_available_dates())
    if start:
        all_dates = [d for d in all_dates if d >= start]
    if end:
        all_dates = [d for d in all_dates if d <= end]
    if len(all_dates) < 2:
        return {"error": "可用交易日不足 2 天，无法回测"}

    signal_dates = all_dates[:-1]
    signals: list[dict] = []
    for i, date in enumerate(signal_dates):
        for row in generate_signals(date, strategy, max_stocks).itertuples(index=False):
            signals.append({
                "signal_date": date,
                "sell_date": all_dates[i + 1],
                "code": str(row.code).zfill(6),
                "name": str(row.name),
                "lianban": int(row.lianban),
            })
    if not signals:
        return {"error": "该策略在所选区间内没有产生信号"}

    if progress:
        progress(0.1, f"共 {len(signals)} 个信号，正在准备日线数据…")
    codes = sorted({s["code"] for s in signals})
    ensure_stock_daily_parallel(codes, all_dates[0], all_dates[-1])

    trades = []
    for idx, sig in enumerate(signals):
        if progress and idx % 20 == 0:
            progress(0.1 + 0.8 * idx / len(signals), f"撮合 {idx}/{len(signals)}…")
        bars = db.query(
            "SELECT trade_date, open, close FROM stock_daily "
            "WHERE code=? AND trade_date IN (?, ?) AND adj='qfq'",
            (sig["code"], sig["signal_date"], sig["sell_date"]),
        )
        if bars.empty:
            continue
        buy_bar = bars[bars["trade_date"] == sig["signal_date"]]
        sell_bar = bars[bars["trade_date"] == sig["sell_date"]]
        if buy_bar.empty or sell_bar.empty:
            continue
        buy = float(pd.to_numeric(buy_bar.iloc[0]["close"], errors="coerce"))
        sell = float(pd.to_numeric(sell_bar.iloc[0]["open"], errors="coerce"))
        if not np.isfinite(buy) or not np.isfinite(sell) or buy <= 0:
            continue
        ret = (sell / buy - 1) - COST_RATE
        trades.append({**sig, "buy_price": round(buy, 3), "sell_price": round(sell, 3),
                       "return": round(ret, 6)})

    if not trades:
        return {"error": "日线数据不足，无法撮合任何交易（可先运行数据同步）"}
    trade_df = pd.DataFrame(trades)

    # 按卖出日计算每日等权组合收益，再构成资金曲线
    daily = trade_df.groupby("sell_date")["return"].mean().sort_index()
    index = db.query(
        "SELECT trade_date, pct FROM index_daily WHERE symbol='sh000001' "
        "AND trade_date BETWEEN ? AND ? ORDER BY trade_date",
        (all_dates[0], all_dates[-1]),
    )
    bench = {}
    if not index.empty:
        bench = dict(zip(index["trade_date"], pd.to_numeric(index["pct"], errors="coerce") / 100))
    curve_rows = []
    equity = 1.0
    for date in all_dates:
        ret = float(daily.get(date, 0.0))
        equity *= (1 + ret)
        curve_rows.append({
            "trade_date": date,
            "strategy_return": ret,
            "bench_return": float(bench.get(date, 0.0)),
            "equity": round(equity, 6),
            "trade_count": int((trade_df["sell_date"] == date).sum()),
        })
    equity_df = pd.DataFrame(curve_rows)
    metrics = _metrics(trade_df, equity_df)

    key = f"{start or 'all'}_{end or 'all'}_{max_stocks}"
    payload = json.dumps({
        "trades": trade_df.to_dict("records"),
        "equity": equity_df.to_dict("records"),
        "params": {"strategy": strategy, "start": start, "end": end,
                   "max_stocks": max_stocks, "cost_rate": COST_RATE},
    }, ensure_ascii=False, default=str)
    db.save_df("backtest_result", pd.DataFrame([{
        "trade_date": key, "strategy": strategy,
        "total_return": metrics["total_return"], "win_rate": metrics["win_rate"],
        "profit_factor": metrics["profit_factor"], "max_drawdown": metrics["max_drawdown"],
        "trade_count": metrics["trade_count"], "payload": payload,
    }]))
    if progress:
        progress(1.0, "回测完成")
    return {"metrics": metrics, "trades": trade_df, "equity": equity_df,
            "strategy": strategy, "params": {"start": start, "end": end, "max_stocks": max_stocks}}


def load_cached_backtest(strategy: str, start: str | None = None,
                         end: str | None = None, max_stocks: int = 20) -> dict:
    key = f"{start or 'all'}_{end or 'all'}_{max_stocks}"
    df = db.read_table("backtest_result")
    if df.empty:
        return {}
    hit = df[(df["strategy"] == strategy) & (df["trade_date"] == key)]
    if hit.empty or not hit.iloc[0].get("payload"):
        return {}
    try:
        payload = json.loads(hit.iloc[0]["payload"])
        return {
            "metrics": {
                "total_return": float(hit.iloc[0]["total_return"]),
                "win_rate": float(hit.iloc[0]["win_rate"]),
                "profit_factor": float(hit.iloc[0]["profit_factor"]),
                "max_drawdown": float(hit.iloc[0]["max_drawdown"]),
                "trade_count": int(hit.iloc[0]["trade_count"]),
                "avg_return": float(pd.DataFrame(payload["trades"])["return"].mean()),
            },
            "trades": pd.DataFrame(payload["trades"]),
            "equity": pd.DataFrame(payload["equity"]),
            "strategy": strategy,
            "params": payload.get("params", {}),
            "cached": True,
        }
    except Exception:  # noqa: BLE001
        return {}
