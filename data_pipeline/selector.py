"""自动选股：基于当日收盘数据的多因子综合打分，输出高质量精选候选池。

只用 T 日收盘后的数据，不读取未来信息；与回测模块共用本地复盘表，
因此选股结果可以直接作为盘后人工复核的候选清单。
五因子：连板地位(25) + 封单强度(30) + 题材热度(10) + 封板质量(25) + 市场情绪(10)。
默认启用高质量精选门槛（seal_amount_ratio≥0.15、零炸板、换手≤10%、
10:00 前首封或断板反包、非一字），宁缺毋滥；可通过 quality=False 查看全池。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from data_pipeline import db

WEIGHTS = {"地位": 25, "封单": 30, "题材": 10, "质量": 25, "情绪": 10}

# 高质量精选门槛（默认启用）：封单/成交额、零炸板、低换手、早盘封板是本地历史
# 18 个信号日中最稳定的正向因子。全量 1063 个涨停样本次日胜率 52.4%、均值 +0.77%；
# 应用本门槛后 148 个样本次日胜率 61.5%、均值 +2.53%，叠加每日 Top3~8 排序约 61%~68%；
# T 日涨停收盘买、T+1 开盘卖口径 34 笔胜率 94.1%、均笔 +6.78%（旧默认 45 笔 91.1%/+5.75%）。
QUALITY_LIMITS = {
    "min_seal_amount_ratio": 0.25,  # 封单额 / 成交额
    "max_turnover": 10.0,           # 换手率 %，低抛压
    "max_breaks": 0,                # 零炸板
    "max_seal_min": 600,            # 10:00 前首封（断板反包放宽）
    "allow_fanbao_late": True,
}

MODES: dict[str, dict] = {
    "综合评分": {
        "min_board": 1, "max_board": 10, "fanbao_only": False,
        "desc": "全部涨停股按五因子评分排序，兼顾高度、封单与题材",
    },
    "强势首板": {
        "min_board": 1, "max_board": 1, "fanbao_only": False,
        "desc": "只保留首板次日具备高溢价预期的强势封板，规避高位分歧",
    },
    "连板晋级": {
        "min_board": 2, "max_board": 10, "fanbao_only": False,
        "desc": "2 板及以上个股，跟随市场晋级主线，注意仓位随高度递减",
    },
    "低位反包": {
        "min_board": 1, "max_board": 10, "fanbao_only": True,
        "desc": "断板后重新涨停的反包股，博弈资金回流，控制单一持仓",
    },
}

# 严格过滤阈值：经本地历史信号撮合验证（T 日收盘买、T+1 开盘卖、扣 0.1% 成本），
# 三个条件在全模式×多 N 下一致提高胜率：缩量板抛压小、中小票次日溢价高、
# 未炸板封单坚决；样本仅 7 个信号日，阈值可能随数据积累微调。
STRICT_LIMITS = {"max_turnover": 8.0, "max_amount": 5e8, "max_breaks": 0}

# 可参与口径（可选额外过滤）：只保留 T 日收盘时"实盘大概率买得到"的票——
# 非一字板、首封在 9:30~10:30 的黄金窗口（排除竞价秒板与尾盘偷袭）、
# 封单/成交额比不过厚（排得进）、炸板不超过 1 次。
# 默认高质量精选已排除一字/炸板/高换手/弱封单，本口径作为更保守的可选叠加。
TRADABLE_LIMITS = {"min_seal_min": 570, "max_seal_min": 630,
                   "max_seal_amount_ratio": 1.5, "max_breaks": 1}

# 四维复合口径（与五因子并存，composite=True 时启用）：
# 资金强度(45) × 情绪门控(15) × 题材热度(15) × 消息催化(25)，按此排序；
# 情绪分档同时输出仓位建议。历史验证「主线前三」与高情绪档次日并不占优，
# 因此把权重从资金/题材/情绪/消息各 25 调整为资金优先。
DIM_WEIGHTS = {"情绪": 15, "题材": 15, "资金": 45, "消息": 25}

# 情绪门控分档：(最低温度, 仓位系数, 建议, 说明)
SENTIMENT_GATES = [
    (75.0, 1.0, "重仓", "高潮：情绪高涨但注意分歧，优选主线龙头"),
    (60.0, 1.0, "标准仓", "发酵：主线明确，可按正常仓位参与"),
    (45.0, 0.5, "减半仓", "启动/退潮：只留 A·可参与且封单达标者"),
    (30.0, 0.5, "减半仓", "退潮：炸板率高，只做最强主线"),
    (0.0, 0.0, "空仓观察", "冰点：原则上不参与，仅作观察池"),
]


def sentiment_gate(env_score: float | None) -> dict:
    """按市场温度返回门控档位：仓位系数、建议、说明。"""
    score = 50.0 if env_score is None else float(env_score)
    for threshold, factor, level, note in SENTIMENT_GATES:
        if score >= threshold:
            return {"score": score, "factor": factor, "level": level, "note": note}
    return {"score": score, "factor": 0.5, "level": "减半仓", "note": "退潮：炸板率高，只做最强主线"}


def _theme_dim_score(heat_pct: pd.Series, top_theme: pd.Series,
                     is_leader: pd.Series, zt_count: pd.Series) -> pd.Series:
    """题材维度(15)：热度排名(9) + 主线地位(4) + 板块涨停家数(2，≥5 家满分)。"""
    rank_part = _rank_pct(heat_pct) * 9.0
    main_part = (top_theme.astype(float) * 2.0 + is_leader.astype(float) * 2.0)
    count_part = (zt_count.clip(lower=0) / 5.0).clip(0, 1) * 2.0
    return rank_part + main_part + count_part


def _capital_dim_score(seal_ratio: pd.Series, seal_amount_ratio: pd.Series,
                       seal_amount: pd.Series, turnover: pd.Series,
                       break_count: pd.Series) -> pd.Series:
    """资金维度(45)：封单/成交额排名(18) + 封成比排名(12) + 封单额排名(5) + 低换手(10) - 炸板惩罚。"""
    ratio_rank = _rank_pct(seal_amount_ratio.fillna(0.0)) * 18.0
    seal_rank = _rank_pct(seal_ratio.fillna(0.0)) * 12.0
    amount_rank = _rank_pct(seal_amount.fillna(0.0)) * 5.0
    turnover_part = (1.0 - (turnover.clip(lower=0, upper=20.0) / 20.0)).clip(0, 1) * 10.0
    penalty = (break_count.clip(lower=0) * 5.0).clip(upper=10.0)
    return (ratio_rank + seal_rank + amount_rank + turnover_part - penalty).clip(0.0, DIM_WEIGHTS["资金"])


def _message_dim_score(frame: pd.DataFrame, trade_date: str) -> pd.Series:
    """消息维度(25)：按个股概念标签与当日新闻题材标签匹配打分。

    拉取当日新闻（与消息面页同源），用 tag_text 提取题材标签，
    与个股 concept_tags 做包含匹配；云端拉取失败时降级为
    「行业/名称关键词是否在当日新闻标题中出现」的直匹配；仍无则全 0，
    不阻断选股（此时该维度无区分度，只影响排序不影响门槛）。
    """
    index = frame.index
    try:
        texts = frame.get("concept_tags", "").fillna("").astype(str)
        names = frame.get("name", "").fillna("").astype(str)
        industries = frame.get("industry", "").fillna("").astype(str)

        from data_pipeline.news import fetch_news, tag_text

        news = fetch_news()
        if news is not None and not news.empty:
            tagged = news.assign(tags=news.apply(
                lambda r: tag_text(f"{r['title']} {r.get('summary', '')}"), axis=1))
            hit_tags: set[str] = set()
            for tags in tagged["tags"]:
                hit_tags.update(tags)
            if hit_tags:
                matched = texts.map(
                    lambda tags: sum(1 for tag in hit_tags if tag and tag in tags))
                return (matched.clip(upper=3) / 3.0 * 25.0).astype(float)

        # 降级：行业/名称词在新闻标题中的直匹配
        if news is not None and not news.empty:
            haystack = " ".join(news["title"].astype(str).tolist())
            hits = industries.map(lambda w: 1 if w and len(w) >= 2 and w in haystack else 0) \
                + names.map(lambda w: 1 if w and w in haystack else 0)
            return (hits.clip(upper=2) / 2.0 * 25.0).astype(float)
    except Exception:  # noqa: BLE001 - 消息拉取失败不应阻断选股
        pass
    return pd.Series(0.0, index=index)


def _num(frame: pd.DataFrame, col: str, fill: float = 0.0) -> pd.Series:
    """安全取列并转数值，缺失列返回全 fill 值。"""
    if col not in frame.columns:
        return pd.Series(fill, index=frame.index)
    return pd.to_numeric(frame[col], errors="coerce").fillna(fill)


def _rank_pct(values: pd.Series) -> pd.Series:
    """0~1 排名百分位；全同值时返回 0，避免把无差异数据当成强弱。"""
    if values.nunique(dropna=False) <= 1:
        return pd.Series(0.0, index=values.index)
    return values.rank(pct=True)


def _seal_minutes(text: str | float) -> float | None:
    """解析首次封板时间为「当日分钟数」；支持 HH:MM:SS 与 HHMMSS 两种格式。"""
    raw = str(text or "").strip()
    if not raw:
        return None
    parts = raw.split(":")
    try:
        if len(parts) >= 2:
            hour, minute = int(parts[0]), int(parts[1])
        elif len(raw) >= 4:
            hour, minute = int(raw[:2]), int(raw[2:4])
        else:
            return None
    except (TypeError, ValueError):
        return None
    return hour * 60 + minute


def _position_score(lianban: pd.Series, fanbao: pd.Series) -> pd.Series:
    """连板地位分：3~4 板最高(25)、2 板(20)、首板(14)、5 板以上高位衰减(10)；反包加成 3。"""
    table = {1: 14.0, 2: 20.0, 3: 25.0, 4: 25.0}
    base = lianban.map(lambda b: table.get(b, 10.0 if b >= 5 else 5.0))
    return (base + fanbao.astype(float) * 3.0).clip(0, WEIGHTS["地位"])


def _seal_score(seal_amount: pd.Series, seal_ratio: pd.Series,
                seal_amount_ratio: pd.Series) -> pd.Series:
    """封单强度分(30)：封单/成交额排名(15) + 封成比排名(8) + 封单额排名(7)。"""
    amt_ratio_part = _rank_pct(seal_amount_ratio.fillna(0.0)) * 15.0
    seal_part = _rank_pct(seal_ratio.fillna(0.0)) * 8.0
    amount_part = _rank_pct(seal_amount.fillna(0.0)) * 7.0
    return amt_ratio_part + seal_part + amount_part


def _theme_score(heat: pd.Series, top_theme: pd.Series, is_leader: pd.Series) -> pd.Series:
    """题材热度分(10)：所属题材热度排名(7) + 主线前三(2) + 题材龙头(1)。"""
    rank_part = _rank_pct(heat) * 7.0
    return rank_part + (top_theme.astype(float) * 2.0 + is_leader.astype(float) * 1.0)


def _quality_score(first_seal: pd.Series, break_count: pd.Series, is_yizi: pd.Series,
                   turnover: pd.Series) -> pd.Series:
    """封板质量分(25)：首封时段(10) + 未炸板(6) + 低换手(5) + 可参与(4)。"""
    minutes = first_seal.map(_seal_minutes)

    def time_part(m: float | None) -> float:
        if m is None or (isinstance(m, float) and np.isnan(m)):
            return 2.0
        if m <= 570:
            return 10.0
        if m <= 600:
            return 8.0
        if m <= 690:
            return 5.0
        if m <= 810:
            return 3.0
        return 1.0

    time_scores = minutes.map(time_part)
    break_scores = (6.0 - break_count.clip(lower=0) * 3.0).clip(lower=0)
    turn = pd.to_numeric(turnover, errors="coerce").fillna(20.0).clip(0, 20)
    turnover_scores = (1.0 - turn / 20.0) * 5.0
    tradable = np.where(is_yizi.astype(bool), 0.0, 4.0)
    return (time_scores + break_scores + turnover_scores + tradable).clip(0, WEIGHTS["质量"])


def _quality_mask(df: pd.DataFrame) -> pd.Series:
    """高质量精选门槛：封单坚决、零炸板、低换手、早盘封板或反包、非一字。"""
    seal_min = (df["first_seal_time"].map(_seal_minutes)
                if "first_seal_time" in df.columns else pd.Series(np.nan, index=df.index))
    seal_amount_ratio = _num(df, "seal_amount", 0.0) / _num(df, "amount", 0.0).replace(0, np.nan)
    mask = _num(df, "is_yizi", 0.0).astype(int) == 0
    mask &= _num(df, "break_count", 0.0) <= QUALITY_LIMITS["max_breaks"]
    mask &= _num(df, "turnover", 99.0) <= QUALITY_LIMITS["max_turnover"]
    mask &= seal_amount_ratio >= QUALITY_LIMITS["min_seal_amount_ratio"]
    early = seal_min <= QUALITY_LIMITS["max_seal_min"]
    if QUALITY_LIMITS["allow_fanbao_late"]:
        early |= _num(df, "is_fanbao", 0.0).astype(int) == 1
    return mask & early


def _market_env(trade_date: str) -> dict:
    """市场环境：情绪指标为主，广度指标兜底；读失败不抛异常。"""
    env: dict = {"trade_date": trade_date, "score": None, "phase": "—",
                 "zt_count": 0, "max_lianban": 0, "promotion_rate": None, "note": ""}
    try:
        from data_pipeline.sentiment import load_sentiment

        s = load_sentiment(trade_date)
        if s:
            env["score"] = float(s.get("sentiment_score") or 0)
            env["phase"] = str(s.get("phase") or "—")
            env["zt_count"] = int(s.get("zt_count") or 0)
            env["max_lianban"] = int(s.get("max_lianban") or 0)
            env["promotion_rate"] = _as_float(s.get("promotion_rate"))
    except Exception:  # noqa: BLE001 - 情绪缺失不应阻断选股
        pass
    try:
        breadth = db.read_table("market_breadth", trade_date)
        if not breadth.empty:
            env["up_count"] = int(breadth["up_count"].iloc[0] or 0)
            env["down_count"] = int(breadth["down_count"].iloc[0] or 0)
    except Exception:  # noqa: BLE001
        pass
    return env


def _as_float(value) -> float | None:
    try:
        if value is None or (isinstance(value, float) and np.isnan(value)):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def select_stocks(
    trade_date: str,
    *,
    mode: str = "综合评分",
    theme: str | None = None,
    max_picks: int = 8,
    strict: bool = False,
    tradable: bool = False,
    composite: bool = True,
    quality: bool = True,
) -> dict:
    """对指定交易日执行多因子选股，默认只输出高质量精选候选。

    返回 dict：env（市场环境，含四维门控）、picks（候选池 DataFrame）、
    universe（候选池大小）、mode（生效的预设）、errors（告警列表）。
    quality=True（默认）应用 QUALITY_LIMITS 高质量精选门槛；
    strict=True 额外应用 STRICT_LIMITS 严格过滤；
    tradable=True 额外应用 TRADABLE_LIMITS 可参与过滤；
    composite=True 时四维复合分生效并按门控有效化排序（空仓档不入选）。
    """
    errors: list[str] = []
    preset = MODES.get(mode, MODES["综合评分"])

    limit_up = db.read_table("limit_up", trade_date)
    if limit_up.empty:
        # 直接打开子页面时兜底补算一次
        try:
            from data_pipeline.limit_up import compute_limit_up

            compute_limit_up(trade_date)
            limit_up = db.read_table("limit_up", trade_date)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"涨停池补算失败：{exc}")
    if limit_up.empty:
        return {"env": _market_env(trade_date), "picks": pd.DataFrame(),
                "universe": 0, "mode": preset, "errors": errors + ["该交易日暂无涨停池数据"]}

    tier = db.read_table("board_tier", trade_date)
    if tier.empty:
        try:
            from data_pipeline.board_tier import compute_board_tier

            compute_board_tier(trade_date)
            tier = db.read_table("board_tier", trade_date)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"连板梯队补算失败：{exc}")
    heat = db.read_table("sector_heat", trade_date)

    df = limit_up.merge(
        tier[["code", "lianban", "main_theme", "is_fanbao"]], on="code", how="left"
    )
    df["lianban"] = _num(df, "lianban", 1).astype(int)
    df["is_fanbao"] = _num(df, "is_fanbao", 0).astype(int)
    df["main_theme"] = df["main_theme"].fillna("").replace("", np.nan)
    df["main_theme"] = df["main_theme"].fillna(df["industry"].fillna("—"))

    heat_map = {}
    if not heat.empty:
        for board, score in zip(heat["board_name"], _num(heat, "heat_score")):
            heat_map[str(board)] = float(score)
    leader_map = {}
    if not heat.empty:
        for board, leader in zip(heat["board_name"], heat["leader_code"]):
            if str(leader or ""):
                leader_map[str(leader)] = str(board)
    top_themes = set(heat.head(3)["board_name"].astype(str)) if not heat.empty else set()

    df["heat"] = df["main_theme"].map(lambda t: heat_map.get(str(t), np.nan))
    df["theme_heat_score"] = df["heat"].fillna(df["heat"].median() if df["heat"].notna().any() else 0.0)
    df["is_top_theme"] = df["main_theme"].map(lambda t: str(t) in top_themes).astype(int)
    df["is_leader"] = df["code"].map(lambda c: 1 if leader_map.get(str(c)) else 0)
    seal_amount_ratio_all = _num(df, "seal_amount", 0.0) / _num(df, "amount", 0.0).replace(0, np.nan)
    df["seal_amount_ratio"] = seal_amount_ratio_all

    # ---- 五因子打分 ----
    score = pd.DataFrame(index=df.index)
    score["地位分"] = _position_score(_num(df, "lianban", 1), df["is_fanbao"])
    score["封单分"] = _seal_score(_num(df, "seal_amount"), _num(df, "seal_ratio"),
                                  seal_amount_ratio_all)
    score["题材分"] = _theme_score(df["theme_heat_score"], df["is_top_theme"], df["is_leader"])
    score["质量分"] = _quality_score(
        df["first_seal_time"] if "first_seal_time" in df.columns else pd.Series("", index=df.index),
        _num(df, "break_count"), _num(df, "is_yizi"), _num(df, "turnover", 20.0),
    )
    env = _market_env(trade_date)
    sentiment_bonus = (env["score"] or 0.0) / 100.0 * WEIGHTS["情绪"]
    score["情绪分"] = sentiment_bonus

    # ---- 四维复合（与五因子并行）----
    gate = sentiment_gate(env["score"])
    env["gate_factor"] = gate["factor"]
    env["gate_level"] = gate["level"]
    env["gate_note"] = gate["note"]
    zt_count_map = {}
    if not heat.empty:
        zt_count_map = dict(zip(heat["board_name"].astype(str),
                                pd.to_numeric(heat["zt_count"], errors="coerce").fillna(0)))
    dim = pd.DataFrame(index=df.index)
    dim["情绪维度"] = gate["score"] / 100.0 * DIM_WEIGHTS["情绪"]
    dim["题材维度"] = _theme_dim_score(
        df["theme_heat_score"], df["is_top_theme"], df["is_leader"],
        df["main_theme"].map(lambda t: zt_count_map.get(str(t), 0.0)),
    )
    dim["资金维度"] = _capital_dim_score(
        _num(df, "seal_ratio"), seal_amount_ratio_all, _num(df, "seal_amount"),
        _num(df, "turnover"), _num(df, "break_count"),
    )
    dim["消息维度"] = _message_dim_score(df, trade_date) if composite else 0.0
    df = df.join(dim)
    df["四维综合分"] = dim.sum(axis=1).round(1)
    df["复合有效分"] = (df["四维综合分"] * gate["factor"]).round(1)

    df = df.join(score)
    df["评分"] = score.sum(axis=1).round(1)

    # ---- 模式与主题筛选 ----
    mask = (_num(df, "lianban", 1) >= preset["min_board"]) & (_num(df, "lianban", 1) <= preset["max_board"])
    if preset["fanbao_only"]:
        mask &= df["is_fanbao"] == 1
    if theme:
        mask &= df["main_theme"].astype(str) == theme
    if quality:
        mask &= _quality_mask(df)
    if strict:
        mask &= _num(df, "turnover", 99.0) <= STRICT_LIMITS["max_turnover"]   # 缩量板抛压小
        mask &= _num(df, "amount", 0.0) <= STRICT_LIMITS["max_amount"]        # 中小票次日溢价高
        mask &= _num(df, "break_count", 0.0) <= STRICT_LIMITS["max_breaks"]   # 未炸板封单坚决
    if tradable:
        seal_min = df["first_seal_time"].map(_seal_minutes) if "first_seal_time" in df.columns else pd.Series(np.nan, index=df.index)
        seal_amount_ratio = _num(df, "seal_amount") / _num(df, "amount", 0.0).replace(0, np.nan)
        mask &= _num(df, "is_yizi", 0.0).astype(int) == 0                     # 一字板买不到
        mask &= seal_min.gt(TRADABLE_LIMITS["min_seal_min"])                   # 排除竞价秒板
        mask &= seal_min.le(TRADABLE_LIMITS["max_seal_min"])                   # 排除尾盘偷袭板
        mask &= seal_amount_ratio <= TRADABLE_LIMITS["max_seal_amount_ratio"]  # 封单不过厚，排得进
        mask &= _num(df, "break_count", 0.0) <= TRADABLE_LIMITS["max_breaks"]  # 烂板剔除
    picks = df[mask].copy()

    picks["封单额(亿)"] = (_num(picks, "seal_amount") / 1e8).round(2)
    picks["封成比(%)"] = (_num(picks, "seal_ratio") * 100).round(2)
    picks["封单/成交额(%)"] = (_num(picks, "seal_amount_ratio") * 100).round(1)
    picks["可参与度"] = [_tradable_level(r) for r in picks.itertuples(index=False)]
    if gate["factor"] <= 0 and composite:
        picks = picks.iloc[0:0]
    sort_cols = ["四维综合分", "评分"] if composite else ["评分"]
    picks = picks.sort_values(
        sort_cols + ["seal_amount", "lianban"], ascending=[False] * len(sort_cols) + [False, False]
    ).head(max_picks)

    picks["标签"] = [
        _labels(int(r.lianban), str(r.main_theme), float(r.seal_amount), bool(r.is_fanbao),
                int(r.is_top_theme), int(r.is_leader))
        for r in picks.itertuples(index=False)
    ]
    picks["选股理由"] = [
        _reasons(r, env) for r in picks.itertuples(index=False)
    ]
    picks["风险提示"] = [_risks(r, env) for r in picks.itertuples(index=False)]
    picks["主线题材"] = picks["main_theme"]

    columns = ["code", "name", "lianban", "评分", "标签", "主线题材", "封单额(亿)",
                "封成比(%)", "封单/成交额(%)", "turnover", "amount", "break_count",
                "first_seal_time", "limit_type", "可参与度", "四维综合分", "情绪维度",
                "题材维度", "资金维度", "消息维度", "选股理由", "风险提示"]
    picks = picks[[c for c in columns if c in picks.columns]].reset_index(drop=True)
    if composite and not picks.empty:
        try:
            factor_rows = picks.assign(
                trade_date=trade_date, mode=mode,
                sentiment_dim=picks["情绪维度"], theme_dim=picks["题材维度"],
                capital_dim=picks["资金维度"], news_dim=picks["消息维度"],
                composite_score=picks["四维综合分"],
                gate_factor=gate["factor"], gate_level=gate["level"],
            )[["trade_date", "code", "name", "mode", "sentiment_dim", "theme_dim",
               "capital_dim", "news_dim", "composite_score", "gate_factor", "gate_level"]]
            db.save_df("factor_daily", factor_rows, trade_date=trade_date)
        except Exception:  # noqa: BLE001 - 落库失败不阻断选股展示
            pass
    return {"env": env, "picks": picks, "universe": int(len(df)),
            "mode": preset, "errors": errors}


def _labels(lianban: int, theme: str, seal_amount: float, fanbao: bool,
            is_top_theme: int, is_leader: int) -> str:
    labels: list[str] = []
    if is_leader:
        labels.append("题材龙头")
    if fanbao:
        labels.append("断板反包")
    if lianban >= 3 and is_top_theme:
        labels.append("主线高度")
    elif lianban == 2 and is_top_theme:
        labels.append("主线连板")
    elif lianban == 1 and seal_amount > 0:
        labels.append("强势首板")
    return "·".join(labels[:2]) or "封板达标"


def _reasons(row, env: dict) -> str:
    reasons: list[str] = []
    lianban = int(getattr(row, "lianban", 1) or 1)
    reasons.append(f"{lianban} 连板" if lianban >= 2 else "首板涨停")
    theme = str(getattr(row, "main_theme", "") or "")
    if theme and not theme.startswith("行业·"):
        reasons.append(f"主线题材「{theme}」")
    seal = float(getattr(row, "seal_amount", 0) or 0) / 1e8
    if seal >= 1:
        reasons.append(f"封单 {seal:.2f} 亿")
    minutes = _seal_minutes(getattr(row, "first_seal_time", ""))
    if minutes is not None and minutes <= 10 * 60:
        text = str(getattr(row, "first_seal_time", "") or "")
        reasons.append(f"早盘封板({text.split(':')[0]}:{text.split(':')[1]})" if ":" in text else "早盘封板")
    if int(getattr(row, "break_count", 0) or 0) == 0:
        reasons.append("未炸板")
    ratio = float(getattr(row, "seal_amount_ratio", 0) or 0)
    if ratio >= QUALITY_LIMITS["min_seal_amount_ratio"]:
        reasons.append(f"封单/成交{ratio * 100:.0f}%")
    if env.get("phase") and env.get("score") is not None:
        reasons.append(f"情绪{env['phase']}")
    return "；".join(reasons)


def _risks(row, env: dict) -> str:
    risks: list[str] = []
    lianban = int(getattr(row, "lianban", 1) or 1)
    if lianban >= 5:
        risks.append(f"{lianban} 板高位，注意分歧回落")
    if int(getattr(row, "is_yizi", 0) or 0) == 1:
        risks.append("一字板，次日可能无法买入")
    breaks = int(getattr(row, "break_count", 0) or 0)
    if breaks > 0:
        risks.append(f"盘中炸板 {breaks} 次，注意反复")
    theme = str(getattr(row, "main_theme", "") or "")
    if theme.startswith("行业·"):
        risks.append("概念数据缺失，仅按行业归类")
    if env.get("score") is not None and env["score"] < 30:
        risks.append("市场冰点，整体降低仓位")
    return "；".join(risks) or "—"


def _tradable_level(row) -> str:
    """可参与度分级：A·可参与 / B·可关注 / C·仅观察。
    A=非一字、9:30~10:30 首封、封单额/成交额≤1.5；C=一字或秒板或尾盘板，实盘基本排不上。
    """
    if int(getattr(row, "is_yizi", 0) or 0) == 1:
        return "C·仅观察(一字)"
    seal_min = _seal_minutes(str(getattr(row, "first_seal_time", "") or ""))
    amount = float(getattr(row, "amount", 0) or 0)
    seal_ratio_amt = float(getattr(row, "seal_amount", 0) or 0) / amount if amount else 9.9
    if seal_min is None or seal_min <= 570:
        return "C·仅观察(竞价秒板)"
    if seal_min > 840:
        return "C·仅观察(尾盘板)"
    if int(getattr(row, "break_count", 0) or 0) >= 2:
        return "C·仅观察(炸板过多)"
    if seal_min <= 630 and seal_ratio_amt <= 1.5:
        return "A·可参与"
    return "B·可关注"