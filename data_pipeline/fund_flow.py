"""同花顺资金流：个股主力净额与概念板块资金净额（即时数据，仅最新交易日落库）。"""
from __future__ import annotations

import akshare as ak
import numpy as np
import pandas as pd

from data_pipeline import db
from data_pipeline.db import now_str


def _parse_amount(value) -> float:
    """把 '8.25亿' / '6451.70万' / 136.55 统一换算为元。"""
    if value is None or value == "":
        return np.nan
    s = str(value).strip().replace(",", "")
    if s in ("--", "-", "nan", "None", "NaN"):
        return np.nan
    mult = 1.0
    if s.endswith("亿"):
        mult, s = 1e8, s[:-1]
    elif s.endswith("万"):
        mult, s = 1e4, s[:-1]
    try:
        return float(s) * mult
    except ValueError:
        return np.nan


def _parse_pct(value) -> float:
    try:
        return float(str(value).replace("%", "").strip())
    except ValueError:
        return np.nan


def fetch_fund_flow(trade_date: str) -> dict[str, int]:
    """抓取同花顺即时资金流并落库；历史日期没有即时资金流，直接跳过。"""
    if trade_date != (db.get_latest_date() or trade_date):
        return {"stocks": 0, "concepts": 0}
    now = now_str()
    stock_count = 0
    concept_count = 0
    try:
        stock = ak.stock_fund_flow_individual_ths(symbol="即时")
    except Exception:  # noqa: BLE001 - 限流时不影响其他数据
        stock = pd.DataFrame()
    if stock is not None and not stock.empty and "股票代码" in stock.columns:
        out = pd.DataFrame({
            "trade_date": trade_date,
            "code": stock["股票代码"].astype(str).str.zfill(6),
            "name": stock["股票简称"].astype(str) if "股票简称" in stock.columns else "",
            "pct": stock["涨跌幅"].map(_parse_pct) if "涨跌幅" in stock.columns else np.nan,
            "turnover": stock["换手率"].map(_parse_pct) if "换手率" in stock.columns else np.nan,
            "inflow": stock["流入资金"].map(_parse_amount) if "流入资金" in stock.columns else np.nan,
            "outflow": stock["流出资金"].map(_parse_amount) if "流出资金" in stock.columns else np.nan,
            "net_amount": stock["净额"].map(_parse_amount) if "净额" in stock.columns else np.nan,
            "amount": stock["成交额"].map(_parse_amount) if "成交额" in stock.columns else np.nan,
            "source": "同花顺",
            "updated_at": now,
        })
        out = out[out["code"].str.len() == 6].drop_duplicates("code", keep="last")
        if not out.empty:
            db.save_df("fund_flow_daily", out, trade_date=trade_date)
            stock_count = len(out)

    try:
        concept = ak.stock_fund_flow_concept_ths(symbol="即时")
    except Exception:  # noqa: BLE001
        concept = pd.DataFrame()
    if concept is not None and not concept.empty and "行业" in concept.columns:
        out = pd.DataFrame({
            "trade_date": trade_date,
            "board_name": concept["行业"].astype(str),
            "pct": pd.to_numeric(concept.get("行业-涨跌幅"), errors="coerce"),
            "inflow": pd.to_numeric(concept.get("流入资金"), errors="coerce") * 1e8,
            "outflow": pd.to_numeric(concept.get("流出资金"), errors="coerce") * 1e8,
            "net_amount": pd.to_numeric(concept.get("净额"), errors="coerce") * 1e8,
            "leader": concept["领涨股"].astype(str) if "领涨股" in concept.columns else "",
            "updated_at": now,
        })
        out = out[out["board_name"].str.len() > 0].drop_duplicates("board_name", keep="last")
        if not out.empty:
            db.save_df("concept_fund_flow_daily", out, trade_date=trade_date)
            concept_count = len(out)
    return {"stocks": stock_count, "concepts": concept_count}


def load_fund_flow(trade_date: str, ensure: bool = True) -> tuple[pd.DataFrame, pd.DataFrame]:
    """读取个股与概念资金流；最新交易日本地缺失时按需抓取。"""
    stock = db.read_table("fund_flow_daily", trade_date)
    concept = db.read_table("concept_fund_flow_daily", trade_date)
    if ensure and (stock.empty or concept.empty) and trade_date == (db.get_latest_date() or trade_date):
        fetch_fund_flow(trade_date)
        stock = db.read_table("fund_flow_daily", trade_date)
        concept = db.read_table("concept_fund_flow_daily", trade_date)
    return stock, concept
