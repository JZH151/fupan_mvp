"""策略回测：用本地复盘数据产生信号、用日线缓存成交，严格避免未来函数。

信号只用 T 日收盘后的数据，买入按 T 日收盘涨停价近似，卖出按所选卖点规则
（次日开盘/收盘/最高、持有 2/3 日），计入双边交易成本与滑点。
另按封板强度估算打板成交概率，给出概率折算后的期望收益与滑点压力测试。
结果按策略与参数缓存到 backtest_result 表。
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from data_pipeline import db
from data_pipeline.market_data import ensure_stock_daily_parallel

COST_RATE = 0.001

STRATEGIES = {
    "首板打板": {
        "description": "T 日首板涨停股，按封单额排序，收盘价买入",
        "min_board": 1, "max_board": 1,
    },
    "连板接力": {
        "description": "T 日 2 板及以上个股，按封单额排序，收盘价买入",
        "min_board": 2, "max_board": 99,
    },
    "强势梯队": {
        "description": "T 日 2~4 板个股（避开过高位），收盘价买入",
        "min_board": 2, "max_board": 4,
    },
}

EXIT_RULES = {
    "次日开盘": {"offset": 1, "field": "open", "description": "T+1 开盘价卖出（默认）"},
    "次日收盘": {"offset": 1, "field": "close", "description": "T+1 收盘价卖出"},
    "次日最高": {"offset": 1, "field": "high", "description": "T+1 最高价卖出（乐观上限）"},
    "持有2日": {"offset": 2, "field": "close", "description": "T+2 收盘价卖出"},
    "持有3日": {"offset": 3, "field": "open", "description": "T+3 开盘价卖出"},
}


def estimate_fill_probability(is_yizi, break_count, seal_ratio, last_seal_time) -> float:
    """估算 T 日涨停价买入的排队成交概率（经验折扣，不是精确撮合）。

    一字板几乎买不到；开过板、封单弱、尾盘封板的涨停更容易成交。
    """
    try:
        if int(float(is_yizi or 0)) == 1:
            return 0.10
    except (TypeError, ValueError):
        pass
    try:
        breaks = int(float(break_count or 0))
    except (TypeError, ValueError):
        breaks = 0
    try:
        ratio = float(seal_ratio)
        if not np.isfinite(ratio):
            ratio = 0.0
    except (TypeError, ValueError):
        ratio = 0.0
    last = str(last_seal_time or "")
    prob = 0.40
    if breaks > 0:
        prob += 0.25
    if 0 < ratio < 0.03:
        prob += 0.15
    elif 0.03 <= ratio < 0.08:
        prob += 0.08
    if last and last >= "140000":
        prob += 0.10
    return round(min(0.95, prob), 2)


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
        cols = [c for c in ("code", "seal_amount", "is_yizi", "break_count",
                            "seal_ratio", "last_seal_time")
                if c in limit_up.columns]
        tier = tier.merge(limit_up[cols].drop_duplicates("code"), on="code", how="left")
    else:
        tier["seal_amount"] = np.nan
    boards = pd.to_numeric(tier["lianban"], errors="coerce").fillna(1)
    picked = tier[(boards >= rule["min_board"]) & (boards <= rule["max_board"])].copy()
    picked["seal_amount"] = pd.to_numeric(picked["seal_amount"], errors="coerce").fillna(0)
    picked = picked.sort_values("seal_amount", ascending=False).head(max_stocks)
    for col in ("is_yizi", "break_count", "seal_ratio"):
        if col not in picked.columns:
            picked[col] = np.nan
    if "last_seal_time" not in picked.columns:
        picked["last_seal_time"] = ""
    picked["fill_prob"] = [
        estimate_fill_probability(y, b, s, t)
        for y, b, s, t in zip(
            picked["is_yizi"], picked["break_count"],
            picked["seal_ratio"], picked["last_seal_time"],
        )
    ]
    return picked[["code", "name", "lianban", "fill_prob"]].reset_index(drop=True)


def _metrics(trades: pd.DataFrame, equity: pd.DataFrame) -> dict:
    if trades.empty:
        return {"total_return": np.nan, "expected_total_return": np.nan,
                "win_rate": np.nan, "profit_factor": np.nan,
                "max_drawdown": np.nan, "trade_count": 0,
                "avg_return": np.nan, "avg_fill_prob": np.nan,
                "avg_expected_return": np.nan}
    rets = trades["return"].astype(float)
    gains = float(rets[rets > 0].sum())
    losses = abs(float(rets[rets < 0].sum()))
    curve = equity["equity"].astype(float) if "equity" in equity else pd.Series([1.0])
    peak = curve.cummax()
    drawdown = float(((curve - peak) / peak).min()) if len(curve) else 0.0
    weighted = (trades["weighted_return"].astype(float)
                if "weighted_return" in trades else rets)
    curve_w = (equity["equity_weighted"].astype(float)
               if "equity_weighted" in equity else curve)
    prob = (trades["fill_prob"].astype(float)
            if "fill_prob" in trades else pd.Series(1.0, index=trades.index))
    return {
        "total_return": float(curve.iloc[-1] - 1) if len(curve) else np.nan,
        "expected_total_return": float(curve_w.iloc[-1] - 1) if len(curve_w) else np.nan,
        "win_rate": float((rets > 0).mean()),
        "profit_factor": gains / losses if losses > 0 else np.inf,
        "max_drawdown": drawdown,
        "trade_count": int(len(trades)),
        "avg_return": float(rets.mean()),
        "avg_fill_prob": float(prob.mean()),
        "avg_expected_return": float(weighted.mean()),
    }


def run_backtest(strategy: str = "首板打板", start: str | None = None,
                 end: str | None = None, max_stocks: int = 20,
                 exit_rule: str = "次日开盘", slippage: float = 0.0,
                 progress=None) -> dict:
    """执行回测并落库缓存；返回指标、交易明细与资金曲线。"""
    if strategy not in STRATEGIES:
        return {"error": f"未知策略：{strategy}"}
    if exit_rule not in EXIT_RULES:
        return {"error": f"未知卖点：{exit_rule}"}
    exit_cfg = EXIT_RULES[exit_rule]
    offset = int(exit_cfg["offset"])
    all_dates = sorted(db.get_available_dates())
    if start:
        all_dates = [d for d in all_dates if d >= start]
    if end:
        all_dates = [d for d in all_dates if d <= end]
    if len(all_dates) < 2:
        return {"error": "可用交易日不足 2 天，无法回测"}

    signals: list[dict] = []
    for i, date in enumerate(all_dates):
        sell_idx = i + offset
        if sell_idx >= len(all_dates):
            continue
        for row in generate_signals(date, strategy, max_stocks).itertuples(index=False):
            signals.append({
                "signal_date": date,
                "sell_date": all_dates[sell_idx],
                "fallback_date": all_dates[min(sell_idx + 1, len(all_dates) - 1)],
                "code": str(row.code).zfill(6),
                "name": str(row.name),
                "lianban": int(row.lianban),
                "fill_prob": float(getattr(row, "fill_prob", 1.0) or 0.0),
            })
    if not signals:
        return {"error": "该策略在所选区间内没有产生信号"}

    if progress:
        progress(0.1, f"共 {len(signals)} 个信号，正在准备日线数据…")
    codes = sorted({s["code"] for s in signals})
    ensure_stock_daily_parallel(codes, all_dates[0], all_dates[-1])

    exit_field = str(exit_cfg["field"])
    slippage = max(0.0, float(slippage or 0.0))
    trades = []
    for idx, sig in enumerate(signals):
        if progress and idx % 20 == 0:
            progress(0.1 + 0.8 * idx / len(signals), f"撮合 {idx}/{len(signals)}…")
        bars = db.query(
            "SELECT trade_date, open, high, low, close, pct FROM stock_daily "
            "WHERE code=? AND trade_date BETWEEN ? AND ? AND adj='qfq' "
            "ORDER BY trade_date",
            (sig["code"], sig["signal_date"], sig["fallback_date"]),
        )
        if bars.empty:
            continue
        buy_bar = bars[bars["trade_date"] == sig["signal_date"]]
        sell_bar = bars[bars["trade_date"] == sig["sell_date"]]
        if buy_bar.empty or sell_bar.empty:
            continue
        buy = float(pd.to_numeric(buy_bar.iloc[0]["close"], errors="coerce"))
        sell_series = sell_bar.iloc[0]
        sell = float(pd.to_numeric(sell_series[exit_field], errors="coerce"))
        exit_date = sig["sell_date"]
        exit_note = ""
        # 一字跌停无法按开盘价卖出，顺延到下一交易日收盘
        day_pct = float(pd.to_numeric(sell_series.get("pct"), errors="coerce"))
        one_word_down = (
            np.isfinite(day_pct) and day_pct <= -9.8
            and float(sell_series["high"]) == float(sell_series["low"])
        )
        if exit_field == "open" and one_word_down:
            fallback = bars[bars["trade_date"] == sig["fallback_date"]]
            if fallback.empty:
                continue
            sell = float(pd.to_numeric(fallback.iloc[0]["close"], errors="coerce"))
            exit_date = sig["fallback_date"]
            exit_note = "开盘一字跌停，顺延次日收盘"
        if not np.isfinite(buy) or not np.isfinite(sell) or buy <= 0:
            continue
        gross = sell / buy - 1 - COST_RATE
        ret = gross - slippage
        prob = max(0.0, min(1.0, float(sig.get("fill_prob", 1.0) or 0.0)))
        trades.append({
            **{k: sig[k] for k in ("signal_date", "code", "name", "lianban")},
            "sell_date": exit_date,
            "fill_prob": prob,
            "buy_price": round(buy, 3),
            "sell_price": round(sell, 3),
            "gross_return": round(gross, 6),
            "return": round(ret, 6),
            "weighted_return": round(ret * prob, 6),
            "exit_note": exit_note,
        })

    if not trades:
        return {"error": "日线数据不足，无法撮合任何交易（可先运行数据同步）"}
    trade_df = pd.DataFrame(trades)

    # 按卖出日计算每日等权组合收益，再构成资金曲线（全额成交与概率折算两条）
    daily = trade_df.groupby("sell_date")["return"].mean().sort_index()
    daily_w = trade_df.groupby("sell_date")["weighted_return"].mean().sort_index()
    index = db.query(
        "SELECT trade_date, pct FROM index_daily WHERE symbol='sh000001' "
        "AND trade_date BETWEEN ? AND ? ORDER BY trade_date",
        (all_dates[0], all_dates[-1]),
    )
    bench = {}
    if not index.empty:
        bench = dict(zip(index["trade_date"], pd.to_numeric(index["pct"], errors="coerce") / 100))
    curve_rows = []
    equity, equity_w = 1.0, 1.0
    for date in all_dates:
        ret = float(daily.get(date, 0.0))
        ret_w = float(daily_w.get(date, 0.0))
        equity *= (1 + ret)
        equity_w *= (1 + ret_w)
        curve_rows.append({
            "trade_date": date,
            "strategy_return": ret,
            "weighted_return": ret_w,
            "bench_return": float(bench.get(date, 0.0)),
            "equity": round(equity, 6),
            "equity_weighted": round(equity_w, 6),
            "trade_count": int((trade_df["sell_date"] == date).sum()),
        })
    equity_df = pd.DataFrame(curve_rows)
    metrics = _metrics(trade_df, equity_df)

    key = _cache_key(start, end, max_stocks, exit_rule, slippage)
    payload = json.dumps({
        "trades": trade_df.to_dict("records"),
        "equity": equity_df.to_dict("records"),
        "params": {"strategy": strategy, "start": start, "end": end,
                   "max_stocks": max_stocks, "exit_rule": exit_rule,
                   "slippage": slippage, "cost_rate": COST_RATE},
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
            "strategy": strategy, "exit_rule": exit_rule,
            "params": {"start": start, "end": end, "max_stocks": max_stocks,
                       "exit_rule": exit_rule, "slippage": slippage}}


def _cache_key(start: str | None, end: str | None, max_stocks: int,
               exit_rule: str, slippage: float) -> str:
    return (f"{start or 'all'}_{end or 'all'}_{max_stocks}_"
            f"{exit_rule}_{int(round(float(slippage or 0.0) * 1e4))}bp")


def load_cached_backtest(strategy: str, start: str | None = None,
                         end: str | None = None, max_stocks: int = 20,
                         exit_rule: str = "次日开盘", slippage: float = 0.0) -> dict:
    key = _cache_key(start, end, max_stocks, exit_rule, slippage)
    df = db.read_table("backtest_result")
    if df.empty:
        return {}
    hit = df[(df["strategy"] == strategy) & (df["trade_date"] == key)]
    if hit.empty or not hit.iloc[0].get("payload"):
        return {}
    try:
        payload = json.loads(hit.iloc[0]["payload"])
        trades_df = pd.DataFrame(payload["trades"])
        equity_df = pd.DataFrame(payload["equity"])
        if "fill_prob" not in trades_df.columns:
            trades_df["fill_prob"] = 1.0
        if "weighted_return" not in trades_df.columns:
            trades_df["weighted_return"] = trades_df["return"]
        metrics = {
            "total_return": float(hit.iloc[0]["total_return"]),
            "win_rate": float(hit.iloc[0]["win_rate"]),
            "profit_factor": float(hit.iloc[0]["profit_factor"]),
            "max_drawdown": float(hit.iloc[0]["max_drawdown"]),
            "trade_count": int(hit.iloc[0]["trade_count"]),
            "avg_return": float(trades_df["return"].mean()),
            "avg_fill_prob": float(trades_df["fill_prob"].mean()),
            "avg_expected_return": float(trades_df["weighted_return"].mean()),
        }
        if "equity_weighted" in equity_df.columns and not equity_df.empty:
            metrics["expected_total_return"] = float(
                equity_df["equity_weighted"].astype(float).iloc[-1] - 1
            )
        else:
            metrics["expected_total_return"] = np.nan
        return {
            "metrics": metrics,
            "trades": trades_df,
            "equity": equity_df,
            "strategy": strategy,
            "exit_rule": exit_rule,
            "params": payload.get("params", {}),
            "cached": True,
        }
    except Exception:  # noqa: BLE001
        return {}


def stress_test(trades: pd.DataFrame,
                slippage_grid: tuple[float, ...] = (0.0, 0.002, 0.005, 0.01)) -> pd.DataFrame:
    """基于单笔毛收益与成交概率，测算不同额外滑点下的组合表现（无需重跑撮合）。"""
    if trades is None or trades.empty:
        return pd.DataFrame()
    gross = (trades["gross_return"].astype(float)
             if "gross_return" in trades else trades["return"].astype(float))
    prob = (trades["fill_prob"].astype(float)
            if "fill_prob" in trades else pd.Series(1.0, index=trades.index))
    sell_dates = trades["sell_date"].astype(str)

    def _compound(rets: pd.Series) -> float:
        daily = rets.groupby(sell_dates).mean().sort_index()
        return float((1 + daily).prod() - 1)

    rows = []
    for extra in slippage_grid:
        net = gross - float(extra)
        weighted = net * prob
        rows.append({
            "额外滑点(%)": round(float(extra) * 100, 2),
            "累计收益(%)": round(_compound(net) * 100, 2),
            "概率折算累计(%)": round(_compound(weighted) * 100, 2),
            "胜率(%)": round(float((net > 0).mean()) * 100, 1),
            "平均单笔(%)": round(float(net.mean()) * 100, 2),
        })
    return pd.DataFrame(rows)
