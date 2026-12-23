"""龙虎榜数据：东方财富龙虎榜明细 + 机构买卖统计，按交易日落库。"""
from __future__ import annotations

import akshare as ak
import pandas as pd

from data_pipeline import db
from data_pipeline.db import now_str


def _num(value) -> float:
    return pd.to_numeric(pd.Series([value]), errors="coerce").iloc[0]


def fetch_lhb(trade_date: str) -> pd.DataFrame:
    """抓取指定交易日的龙虎榜明细与机构席位统计并落库。"""
    ak_date = db.to_ak_date(trade_date)
    try:
        detail = ak.stock_lhb_detail_em(start_date=ak_date, end_date=ak_date)
    except Exception:  # noqa: BLE001 - 接口限流时保留旧数据
        return pd.DataFrame()
    if detail is None or detail.empty:
        return pd.DataFrame()
    detail = detail.copy()
    detail["code"] = detail["代码"].astype(str).str.zfill(6)

    inst = pd.DataFrame()
    try:
        inst = ak.stock_lhb_jgmmtj_em(start_date=ak_date, end_date=ak_date)
    except Exception:  # noqa: BLE001 - 机构统计缺失不影响明细
        pass
    inst_map = {}
    if inst is not None and not inst.empty:
        inst = inst.copy()
        inst["code"] = inst["代码"].astype(str).str.zfill(6)
        inst = inst.drop_duplicates("code", keep="first")
        inst_map = inst.set_index("code").to_dict("index")

    rows: list[dict] = []
    for rec in detail.itertuples(index=False):
        code = str(rec.code).zfill(6)
        i = inst_map.get(code, {})
        rows.append({
            "trade_date": trade_date,
            "code": code,
            "name": str(getattr(rec, "名称", "") or ""),
            "close": _num(getattr(rec, "收盘价", None)),
            "pct": _num(getattr(rec, "涨跌幅", None)),
            "net_buy": _num(getattr(rec, "龙虎榜净买额", None)),
            "buy_amount": _num(getattr(rec, "龙虎榜买入额", None)),
            "sell_amount": _num(getattr(rec, "龙虎榜卖出额", None)),
            "amount": _num(getattr(rec, "市场总成交额", None)),
            "net_ratio": _num(getattr(rec, "净买额占总成交比", None)),
            "turnover": _num(getattr(rec, "换手率", None)),
            "inst_net_buy": _num(i.get("机构买入净额")),
            "inst_buy_count": _num(i.get("买方机构数")),
            "inst_sell_count": _num(i.get("卖方机构数")),
            "reason": str(getattr(rec, "上榜原因", "") or ""),
            "post_1d": _num(getattr(rec, "上榜后1日", None)),
            "post_5d": _num(getattr(rec, "上榜后5日", None)),
            "updated_at": now_str(),
        })
    out = pd.DataFrame(rows).drop_duplicates("code", keep="last")
    if not out.empty:
        db.save_df("lhb_daily", out, trade_date=trade_date)
    return out


def load_lhb(trade_date: str, ensure: bool = True) -> pd.DataFrame:
    """读取龙虎榜；本地缺失时按需抓取。"""
    df = db.read_table("lhb_daily", trade_date)
    if ensure and df.empty:
        df = fetch_lhb(trade_date)
    return df
