"""五层股票分析框架：宏观 / 资金 / 行业 / 公司 / 技术 + 市场情绪校验。

所有外部数据均来自 AkShare 公开接口；单个接口失败时该指标标记为“数据缺失”，
不影响其他层级与页面渲染。
"""
from __future__ import annotations

from datetime import date, timedelta

import akshare as ak
import numpy as np
import pandas as pd

from data_pipeline import db
from data_pipeline.fetch_daily import ak_func, safe_call


def _num(value, default: float = np.nan) -> float:
    try:
        v = float(value)
        return v if np.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def _item(name: str, detail: str, status: str = "ok") -> dict:
    return {"name": name, "detail": detail, "status": status}


def _layer(title: str, one_liner: str, color: str, items: list[dict], score: float, note: str = "") -> dict:
    return {
        "title": title, "one_liner": one_liner, "color": color,
        "items": items, "score": round(float(score), 1), "note": note,
    }


def _value_status(value: float, good: float, bad: float) -> str:
    if not np.isfinite(value):
        return "missing"
    return "ok" if value >= good else ("warn" if value >= bad else "bad")


# --------------------------------------------------------------------------- #
# 1. 宏观环境
# --------------------------------------------------------------------------- #
def macro_layer() -> dict:
    items: list[dict] = []
    score = 0.0
    ok_count = 0

    cpi = safe_call(ak.macro_china_cpi, tries=2)
    if cpi is not None and not cpi.empty and "全国-同比增长" in cpi.columns:
        v = _num(cpi.iloc[0]["全国-同比增长"])
        month = str(cpi.iloc[0].get("月份", ""))
        items.append(_item("通胀 CPI", f"{month} 同比 {v:.2f}%", _value_status(v, 0, -1)))
        score += 10 if 0 <= v <= 3 else (5 if -1 <= v < 0 else 0)
        ok_count += 1
    else:
        items.append(_item("通胀 CPI", "数据缺失", "missing"))

    ppi = safe_call(ak.macro_china_ppi, tries=2)
    if ppi is not None and not ppi.empty and "当月同比增长" in ppi.columns:
        v = _num(ppi.iloc[0]["当月同比增长"])
        items.append(_item("工业 PPI", f"同比 {v:.2f}%", _value_status(v, 0, -3)))
        score += 10 if v >= 0 else (5 if v >= -3 else 0)
        ok_count += 1
    else:
        items.append(_item("工业 PPI", "数据缺失", "missing"))

    money = safe_call(ak.macro_china_money_supply_em, tries=2)
    if money is not None and not money.empty:
        m2 = _num(money.iloc[0].get("货币和准货币(M2)-同比增长"))
        m1 = _num(money.iloc[0].get("货币(M1)-同比增长"))
        gap = m2 - m1 if np.isfinite(m2) and np.isfinite(m1) else np.nan
        items.append(_item("流动性 M2/M1", f"M2 {m2:.1f}% / M1 {m1:.1f}% / 剪刀差 {gap:.1f}pct",
                           _value_status(-gap, -2, -6)))
        score += 10 if np.isfinite(gap) and gap < 4 else 5
        ok_count += 1
    else:
        items.append(_item("流动性 M2/M1", "数据缺失", "missing"))

    hsgt = safe_call(ak.stock_hsgt_hist_em, symbol="北向资金", tries=2)
    if hsgt is not None and not hsgt.empty:
        valid = hsgt[hsgt["当日成交净买额"].notna()] if "当日成交净买额" in hsgt else pd.DataFrame()
        if not valid.empty:
            row = valid.iloc[-1]
            v = _num(row["当日成交净买额"])
            items.append(_item("北向资金", f"{row['日期']} 净买 {v / 1e4:.2f} 亿" if abs(v) > 1e4 else f"{row['日期']} 净买 {v:.2f} 亿",
                               _value_status(v, 0, -20)))
            score += 10 if v > 0 else 3
            ok_count += 1
        else:
            items.append(_item("北向资金", "近期无有效数据", "missing"))
    else:
        items.append(_item("北向资金", "数据缺失", "missing"))

    index = safe_call(
        ak.index_zh_daily_tx, symbol="sh000001",
        start_date=(date.today() - timedelta(days=180)).strftime("%Y%m%d"),
        end_date=date.today().strftime("%Y%m%d"), tries=2,
    )
    if index is not None and not index.empty and "close" in index.columns:
        close = pd.to_numeric(index["close"], errors="coerce").dropna()
        ma20 = close.rolling(20).mean().iloc[-1] if len(close) >= 20 else np.nan
        ma60 = close.rolling(60).mean().iloc[-1] if len(close) >= 60 else np.nan
        last = close.iloc[-1]
        above = np.isfinite(ma20) and last > ma20
        bull = np.isfinite(ma60) and last > ma20 > ma60
        items.append(_item("大盘趋势", f"上证 {last:.1f} / MA20 {ma20:.1f} / MA60 {ma60:.1f} · "
                                     f"{'站上 MA20' if above else '跌破 MA20'}",
                           "ok" if bull else ("warn" if above else "bad")))
        score += 10 if bull else (6 if above else 0)
        ok_count += 1
    else:
        items.append(_item("大盘趋势", "数据缺失", "missing"))

    return _layer("宏观环境", "市场有没有行情：看流动性、利率与大盘趋势", "#f5b82e",
                  items, score / max(4, ok_count) * 4 if ok_count else 0,
                  note=f"有效指标 {ok_count}/5" if ok_count else "宏观接口暂不可用")


# --------------------------------------------------------------------------- #
# 2. 资金流向
# --------------------------------------------------------------------------- #
def capital_layer(trade_date: str) -> dict:
    limit_up = db.read_table("limit_up", trade_date)
    items: list[dict] = []
    if limit_up.empty:
        return _layer("资金流向", "钱往哪里流：看封单资金与主线吸金", "#7ac74f",
                      [_item("当日资金", "无涨停池数据", "missing")], 0, "资金数据缺失")

    seal = pd.to_numeric(limit_up["seal_amount"], errors="coerce").fillna(0).sum()
    amount = pd.to_numeric(limit_up["amount"], errors="coerce").fillna(0).sum()
    items.append(_item("封单总量", f"涨停股封单合计 {seal / 1e8:.1f} 亿 / 成交 {amount / 1e8:.0f} 亿",
                       "ok" if seal > 3e9 else "warn"))

    theme_seal: dict[str, float] = {}
    for row in limit_up.itertuples(index=False):
        for tag in str(getattr(row, "concept_tags", "") or "").split(","):
            if tag:
                theme_seal[tag] = theme_seal.get(tag, 0) + _num(getattr(row, "seal_amount", 0), 0)
    top = sorted(theme_seal.items(), key=lambda x: x[1], reverse=True)[:3]
    detail = "、".join(f"{k} {v / 1e8:.1f}亿" for k, v in top) if top else "暂无题材标签"
    items.append(_item("主线吸金", detail, "ok" if top else "missing"))
    items.append(_item("涨停家数", f"{len(limit_up)} 家", "ok" if len(limit_up) >= 30 else "warn"))

    score = 10 if seal > 5e9 else (7 if seal > 2e9 else 3)
    score += 5 if top else 0
    return _layer("资金流向", "钱往哪里流：钱集中在哪里，哪里就容易涨", "#7ac74f", items, score)


# --------------------------------------------------------------------------- #
# 3. 行业赛道
# --------------------------------------------------------------------------- #
def industry_layer(trade_date: str) -> dict:
    heat = db.read_table("sector_heat", trade_date)
    if heat.empty:
        return _layer("行业赛道", "哪个赛道在涨：看板块热度与涨停家数", "#4aa3df",
                      [_item("板块热度", "无题材热度数据", "missing")], 0, "热度数据缺失")
    heat = heat.sort_values("heat_score", ascending=False).head(5)
    items = []
    for i, row in heat.iterrows():
        items.append(_item(
            f"TOP {i + 1} · {row['board_name']}",
            f"热度 {_num(row['heat_score']):.1f} / 涨停 {int(row['zt_count'] or 0)} 家 / 龙头 {row.get('leader_name', '')}",
            "ok" if i < 2 else "neutral",
        ))
    top_score = _num(heat.iloc[0]["heat_score"])
    return _layer("行业赛道", "钱集中在哪个池子：找中期景气与政策支持的方向", "#4aa3df",
                  items, min(10, top_score / 10))


# --------------------------------------------------------------------------- #
# 4. 公司质地
# --------------------------------------------------------------------------- #
def _suffix(code: str) -> str:
    if code.startswith(("6", "9")):
        return "SH"
    if code.startswith(("4", "8")):
        return "BJ"
    return "SZ"


def company_layer(code: str) -> dict:
    code = str(code).zfill(6)
    items: list[dict] = []
    info = safe_call(ak.stock_individual_info_em, symbol=code, tries=2)
    info_map: dict[str, str] = {}
    if info is not None and not info.empty:
        cols = info.columns.tolist()
        for row in info.itertuples(index=False):
            info_map[str(row[0])] = str(row[1])
    name = info_map.get("股票简称", code)

    pe = _num(info_map.get("市盈率-动态", info_map.get("市盈率", np.nan)))
    pb = _num(info_map.get("市净率"))
    mv = _num(info_map.get("总市值"))
    items.append(_item("估值水平", f"{name} PE {pe:.1f} / PB {pb:.2f} / 总市值 {mv / 1e8:.0f} 亿"
                       if np.isfinite(pe) else f"{name} 估值数据缺失",
                       "ok" if 0 < pe < 40 else "warn"))
    items.append(_item("主营业务", info_map.get("所属行业", "数据缺失"), "neutral"))

    fin = safe_call(ak.stock_financial_analysis_indicator_em,
                    symbol=f"{code}.{_suffix(code)}", indicator="按报告期", tries=2)
    score = 0.0
    if fin is not None and not fin.empty:
        row = fin.iloc[0]
        roe = _num(row.get("ROEJQ"))
        rev_growth = _num(row.get("TOTALOPERATEREVETZ"))
        profit_growth = _num(row.get("PARENTNETPROFITTZ"))
        debt = _num(row.get("ZCFZL"))
    else:
        # 东方财富限流时改用新浪财务指标（数据按日期升序）。
        fin = safe_call(ak.stock_financial_analysis_indicator,
                        symbol=code, start_year=str(date.today().year - 2), tries=2)
        if fin is not None and not fin.empty:
            row = fin.iloc[-1]
            roe = _num(row.get("加权净资产收益率(%)", row.get("净资产收益率(%)")))
            rev_growth = _num(row.get("主营业务收入增长率(%)"))
            profit_growth = _num(row.get("净利润增长率(%)"))
            debt = _num(row.get("资产负债率(%)"))
        else:
            roe = rev_growth = profit_growth = debt = np.nan

    if np.isfinite(roe):
        items.append(_item("赚钱能力", f"ROE(加权) {roe:.2f}%", _value_status(roe, 10, 5)))
        items.append(_item("成长性", f"营收同比 {rev_growth:.1f}% / 净利同比 {profit_growth:.1f}%",
                           _value_status(profit_growth, 15, 0)))
        items.append(_item("财务健康", f"资产负债率 {debt:.1f}%", "ok" if debt < 60 else "warn"))
        score = (10 if roe >= 12 else 5 if roe >= 6 else 0)
        score += (5 if profit_growth > 15 else 2 if profit_growth > 0 else 0)
    else:
        items.append(_item("财务指标", "财务接口暂不可用", "missing"))
    return _layer("公司质地", "买哪只股票：同一行业里选最能打、最稳的", "#a777e3", items, score)


# --------------------------------------------------------------------------- #
# 5. 技术确认
# --------------------------------------------------------------------------- #
def technical_layer(code: str) -> dict:
    code = str(code).zfill(6)
    end = date.today()
    start = end - timedelta(days=260)
    hist = safe_call(
        ak_func("stock_zh_a_hist"), symbol=code, period="daily",
        start_date=start.strftime("%Y%m%d"), end_date=end.strftime("%Y%m%d"),
        adjust="qfq", tries=2,
    )
    if hist is None or hist.empty or "收盘" not in hist.columns:
        market = "sh" if code.startswith(("6", "9")) else ("sz" if code.startswith(("0", "3")) else "bj")
        hist = safe_call(
            ak.stock_zh_a_hist_tx, symbol=f"{market}{code}",
            start_date=start.strftime("%Y%m%d"), end_date=end.strftime("%Y%m%d"),
            adjust="qfq", tries=2,
        )
        if hist is not None and not hist.empty and "close" in hist.columns:
            hist = hist.rename(columns={"close": "收盘", "volume": "成交量"})
    if hist is None or hist.empty or "收盘" not in hist.columns:
        return _layer("技术确认", "什么时候买卖：看趋势、均线、量价", "#ff6b6b",
                      [_item("K线数据", "历史行情接口暂不可用", "missing")], 0, "技术数据缺失")

    close = pd.to_numeric(hist["收盘"], errors="coerce").dropna()
    vol = pd.to_numeric(hist["成交量"], errors="coerce").fillna(0)
    ma5 = close.rolling(5).mean().iloc[-1] if len(close) >= 5 else np.nan
    ma20 = close.rolling(20).mean().iloc[-1] if len(close) >= 20 else np.nan
    ma60 = close.rolling(60).mean().iloc[-1] if len(close) >= 60 else np.nan
    last = close.iloc[-1]
    pct = (last / close.iloc[-2] - 1) * 100 if len(close) >= 2 else np.nan
    bull = np.isfinite(ma60) and last > ma5 > ma20 > ma60

    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    dif = ema12 - ema26
    dea = dif.ewm(span=9, adjust=False).mean()
    macd = (dif - dea) * 2
    macd_up = macd.iloc[-1] > macd.iloc[-2] if len(macd) >= 2 else False

    vma5 = vol.rolling(5).mean().iloc[-1] if len(vol) >= 5 else np.nan
    vratio = vol.iloc[-1] / vma5 if np.isfinite(vma5) and vma5 > 0 else np.nan
    vol_price_ok = np.isfinite(pct) and pct > 0 and np.isfinite(vratio) and vratio > 1.1

    deviation = False
    if len(close) >= 60:
        recent_high = close.iloc[-20:].max()
        prev_high = close.iloc[-60:-20].max()
        if recent_high >= prev_high and macd.iloc[-20:].max() < macd.iloc[-60:-20].max():
            deviation = True

    items = [
        _item("均线形态", f"收盘 {last:.2f} / MA5 {ma5:.2f} / MA20 {ma20:.2f} / MA60 {ma60:.2f}",
              "ok" if bull else "warn"),
        _item("多头排列", "是" if bull else "否", "ok" if bull else "bad"),
        _item("MACD", f"柱值 {macd.iloc[-1]:.3f} · {'放大' if macd_up else '缩小'}", "ok" if macd_up else "warn"),
        _item("量价配合", f"涨跌幅 {pct:.2f}% / 量比(5日) {vratio:.2f}", "ok" if vol_price_ok else "warn"),
        _item("背离情况", "顶背离风险" if deviation else "无明显背离", "bad" if deviation else "ok"),
    ]
    score = (10 if bull else 4) + (5 if macd_up else 1) + (5 if vol_price_ok else 1)
    return _layer("技术确认", "什么时候出手最安全：趋势向上、量能配合、无背离", "#ff6b6b", items, score)


# --------------------------------------------------------------------------- #
# 6. 市场情绪校验
# --------------------------------------------------------------------------- #
def sentiment_layer(trade_date: str) -> dict:
    items: list[dict] = []
    activity = safe_call(ak.stock_market_activity_legu, tries=2)
    if activity is not None and not activity.empty:
        kv = dict(zip(activity["item"].astype(str), activity["value"]))
        up = _num(kv.get("上涨"), 0)
        down = _num(kv.get("下跌"), 1)
        ratio = up / max(1, down)
        items.append(_item("涨跌家数比", f"上涨 {int(up)} / 下跌 {int(down)} · 比值 {ratio:.2f}",
                           "ok" if ratio > 1.2 else ("warn" if ratio > 0.8 else "bad")))
        items.append(_item("真实涨停", f"{int(_num(kv.get('真实涨停', 0)))} 家 / 跌停 {int(_num(kv.get('真实跌停', 0)))} 家",
                           "ok" if _num(kv.get("真实涨停", 0)) > 30 else "warn"))
    else:
        items.append(_item("涨跌家数比", "数据缺失", "missing"))

    tier = db.read_table("board_tier", trade_date)
    if not tier.empty:
        max_board = int(pd.to_numeric(tier["lianban"], errors="coerce").max())
        items.append(_item("连板高度", f"最高 {max_board} 板 / 2板以上 {int((pd.to_numeric(tier['lianban'], errors='coerce') >= 2).sum())} 家",
                           "ok" if max_board >= 4 else "warn"))
    heat = db.read_table("sector_heat", trade_date)
    if not heat.empty:
        active = int((pd.to_numeric(heat["zt_count"], errors="coerce").fillna(0) > 0).sum())
        items.append(_item("板块热度", f"{active} 个板块有涨停", "ok" if active >= 5 else "warn"))

    score = 10 if any(i["status"] == "ok" for i in items) else 3
    return _layer("市场情绪", "市场热度与风向：情绪好，容错率才高", "#36d1dc", items, score)


def all_layers(trade_date: str, code: str = "000001") -> list[dict]:
    return [
        macro_layer(),
        capital_layer(trade_date),
        industry_layer(trade_date),
        company_layer(code),
        technical_layer(code),
        sentiment_layer(trade_date),
    ]
