"""复盘笔记：按交易日与主题保存 Markdown 文本、标签与检索。"""
from __future__ import annotations

import pandas as pd

from data_pipeline import db

TOPICS = ["复盘总结", "明日计划", "交易反思"]


def save_note(trade_date: str, topic: str, content: str, tags: str = "") -> bool:
    """保存笔记；内容为空时删除该主题笔记并返回 False。"""
    content = str(content or "").strip()
    if not content:
        delete_note(trade_date, topic)
        return False
    db.save_df("review_note", pd.DataFrame([{
        "trade_date": trade_date,
        "topic": topic,
        "content": content,
        "tags": str(tags or "").strip(),
        "updated_at": db.now_str(),
    }]))
    return True


def delete_note(trade_date: str, topic: str) -> None:
    db.execute(
        "DELETE FROM review_note WHERE trade_date = ? AND topic = ?",
        (trade_date, topic),
    )


def load_note(trade_date: str, topic: str) -> dict:
    df = db.query(
        "SELECT * FROM review_note WHERE trade_date = ? AND topic = ?",
        (trade_date, topic),
    )
    if df.empty:
        return {}
    rec = df.iloc[0]
    return {
        "trade_date": str(rec["trade_date"]),
        "topic": str(rec["topic"]),
        "content": str(rec["content"] or ""),
        "tags": str(rec["tags"] or ""),
        "updated_at": str(rec["updated_at"] or ""),
    }


def load_notes(trade_date: str | None = None, topic: str | None = None,
               keyword: str = "") -> pd.DataFrame:
    """检索笔记；keyword 同时匹配正文、标签与主题。"""
    sql = "SELECT * FROM review_note"
    clauses, params = [], []
    if trade_date:
        clauses.append("trade_date = ?")
        params.append(trade_date)
    if topic:
        clauses.append("topic = ?")
        params.append(topic)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY trade_date DESC, topic ASC"
    df = db.query(sql, tuple(params))
    if df.empty:
        return df
    kw = str(keyword or "").strip()
    if kw:
        mask = (
            df["content"].fillna("").astype(str).str.contains(kw, regex=False)
            | df["tags"].fillna("").astype(str).str.contains(kw, regex=False)
            | df["topic"].fillna("").astype(str).str.contains(kw, regex=False)
        )
        df = df[mask].reset_index(drop=True)
    return df


def note_dates() -> list[str]:
    df = db.query("SELECT DISTINCT trade_date FROM review_note ORDER BY trade_date DESC")
    return [str(d) for d in df["trade_date"].tolist()] if not df.empty else []


def recent_notes(limit: int = 5) -> pd.DataFrame:
    return db.query(
        "SELECT * FROM review_note ORDER BY updated_at DESC LIMIT ?",
        (int(limit),),
    )
