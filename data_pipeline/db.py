"""SQLite 读写封装：建库、建表、WAL 模式、按日期分区写入与读取。

所有表均以 trade_date（YYYY-MM-DD）作为日期分区字段（concept_member /
listing_date / meta 等维表除外）。写操作使用进程内锁 + SQLite busy_timeout，
配合 WAL 模式避免并发锁。
"""
from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np
import pandas as pd

BASE_DIR = Path(__file__).resolve().parents[1]
# 打包成桌面 APP 后，数据文件放在 exe 同级的 data 目录，避免随临时解压目录丢失。
DATA_DIR = Path(os.getenv("FUPAN_DATA_DIR", str(BASE_DIR / "data")))
DB_PATH = DATA_DIR / "fupan.db"

_WRITE_LOCK = threading.RLock()

SCHEMA: dict[str, str] = {
    "daily_quote": """
        CREATE TABLE IF NOT EXISTS daily_quote (
            trade_date TEXT NOT NULL,
            code       TEXT NOT NULL,
            name       TEXT,
            open       REAL,
            high       REAL,
            low        REAL,
            close      REAL,
            prev_close REAL,
            pct        REAL,
            amount     REAL,
            turnover   REAL,
            amplitude  REAL,
            gap_pct    REAL,
            PRIMARY KEY (trade_date, code)
        )""",
    "zt_pool": """
        CREATE TABLE IF NOT EXISTS zt_pool (
            trade_date       TEXT NOT NULL,
            code             TEXT NOT NULL,
            name             TEXT,
            pct              REAL,
            price            REAL,
            amount           REAL,
            float_mv         REAL,
            total_mv         REAL,
            turnover         REAL,
            seal_amount      REAL,
            first_seal_time  TEXT,
            last_seal_time   TEXT,
            break_count      INTEGER,
            limit_desc       TEXT,
            lianban          INTEGER,
            industry         TEXT,
            PRIMARY KEY (trade_date, code)
        )""",
    "prev_zt_pool": """
        CREATE TABLE IF NOT EXISTS prev_zt_pool (
            trade_date  TEXT NOT NULL,
            code        TEXT NOT NULL,
            name        TEXT,
            pct         REAL,
            price       REAL,
            amount      REAL,
            turnover    REAL,
            float_mv    REAL,
            total_mv    REAL,
            limit_desc  TEXT,
            PRIMARY KEY (trade_date, code)
        )""",
    "zb_pool": """
        CREATE TABLE IF NOT EXISTS zb_pool (
            trade_date      TEXT NOT NULL,
            code            TEXT NOT NULL,
            name            TEXT,
            pct             REAL,
            price           REAL,
            amount          REAL,
            turnover        REAL,
            float_mv        REAL,
            total_mv        REAL,
            break_count     INTEGER,
            first_seal_time TEXT,
            limit_desc      TEXT,
            PRIMARY KEY (trade_date, code)
        )""",
    "concept_board": """
        CREATE TABLE IF NOT EXISTS concept_board (
            trade_date  TEXT NOT NULL,
            board_code  TEXT,
            board_name  TEXT NOT NULL,
            pct         REAL,
            amount      REAL,
            turnover    REAL,
            up_count    INTEGER,
            down_count  INTEGER,
            leader      TEXT,
            leader_pct  REAL,
            member_count INTEGER,
            sub_themes  INTEGER,
            PRIMARY KEY (trade_date, board_name)
        )""",
    "concept_board_daily": """
        CREATE TABLE IF NOT EXISTS concept_board_daily (
            trade_date TEXT NOT NULL,
            board_name TEXT NOT NULL,
            open       REAL,
            close      REAL,
            high       REAL,
            low        REAL,
            amount     REAL,
            pct        REAL,
            turnover   REAL,
            PRIMARY KEY (trade_date, board_name)
        )""",
    "concept_member": """
        CREATE TABLE IF NOT EXISTS concept_member (
            board_name TEXT NOT NULL,
            code       TEXT NOT NULL,
            name       TEXT,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (board_name, code)
        )""",
    "concept_member_daily": """
        CREATE TABLE IF NOT EXISTS concept_member_daily (
            trade_date TEXT NOT NULL,
            board_name TEXT NOT NULL,
            code       TEXT NOT NULL,
            name       TEXT,
            rank       INTEGER,
            pct        REAL,
            amount     REAL,
            turnover   REAL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (trade_date, board_name, code)
        )""",
    "listing_date": """
        CREATE TABLE IF NOT EXISTS listing_date (
            code      TEXT PRIMARY KEY,
            name      TEXT,
            list_date TEXT
        )""",
    "limit_up": """
        CREATE TABLE IF NOT EXISTS limit_up (
            trade_date      TEXT NOT NULL,
            code            TEXT NOT NULL,
            name            TEXT,
            price           REAL,
            pct             REAL,
            seal_amount     REAL,
            amount          REAL,
            turnover        REAL,
            first_seal_time TEXT,
            last_seal_time  TEXT,
            break_count     INTEGER,
            is_yizi         INTEGER,
            limit_type      TEXT,
            concept_tags    TEXT,
            industry        TEXT,
            seal_ratio      REAL,
            PRIMARY KEY (trade_date, code)
        )""",
    "board_tier": """
        CREATE TABLE IF NOT EXISTS board_tier (
            trade_date       TEXT NOT NULL,
            code             TEXT NOT NULL,
            name             TEXT,
            lianban          INTEGER,
            limit_type       TEXT,
            main_theme       TEXT,
            seal_amount_ratio REAL,
            concept_tags     TEXT,
            pct              REAL,
            is_fanbao        INTEGER,
            PRIMARY KEY (trade_date, code)
        )""",
    "tier_event": """
        CREATE TABLE IF NOT EXISTS tier_event (
            trade_date TEXT NOT NULL,
            code       TEXT NOT NULL,
            name       TEXT,
            event      TEXT NOT NULL,
            detail     TEXT,
            PRIMARY KEY (trade_date, code, event)
        )""",
    "promotion": """
        CREATE TABLE IF NOT EXISTS promotion (
            trade_date TEXT NOT NULL,
            from_board INTEGER NOT NULL,
            to_board   INTEGER NOT NULL,
            count_from INTEGER,
            count_to   INTEGER,
            rate       REAL,
            PRIMARY KEY (trade_date, from_board)
        )""",
    "sector_heat": """
        CREATE TABLE IF NOT EXISTS sector_heat (
            trade_date   TEXT NOT NULL,
            board_name   TEXT NOT NULL,
            zt_count     INTEGER,
            median_pct   REAL,
            total_amount REAL,
            leader_code  TEXT,
            leader_name  TEXT,
            leader_pct   REAL,
            heat_score   REAL,
            member_count INTEGER,
            sub_themes   INTEGER,
            up_count     INTEGER,
            down_count   INTEGER,
            PRIMARY KEY (trade_date, board_name)
        )""",
    "market_sentiment": """
        CREATE TABLE IF NOT EXISTS market_sentiment (
            trade_date      TEXT NOT NULL PRIMARY KEY,
            zt_count        INTEGER,
            dt_count        INTEGER,
            max_lianban     INTEGER,
            promotion_rate  REAL,
            continuity_rate REAL,
            break_rate      REAL,
            premium_rate    REAL,
            sentiment_score REAL,
            phase           TEXT,
            note            TEXT,
            updated_at      TEXT
        )""",
    "index_daily": """
        CREATE TABLE IF NOT EXISTS index_daily (
            trade_date TEXT NOT NULL,
            symbol     TEXT NOT NULL,
            open       REAL,
            high       REAL,
            low        REAL,
            close      REAL,
            pct        REAL,
            amount     REAL,
            ma20       REAL,
            ma60       REAL,
            PRIMARY KEY (trade_date, symbol)
        )""",
    "market_breadth": """
        CREATE TABLE IF NOT EXISTS market_breadth (
            trade_date      TEXT NOT NULL PRIMARY KEY,
            up_count        INTEGER,
            down_count      INTEGER,
            flat_count      INTEGER,
            limit_up_count  INTEGER,
            limit_down_count INTEGER,
            amount_total    REAL,
            source          TEXT
        )""",
    "stock_daily": """
        CREATE TABLE IF NOT EXISTS stock_daily (
            trade_date TEXT NOT NULL,
            code       TEXT NOT NULL,
            name       TEXT,
            open       REAL,
            high       REAL,
            low        REAL,
            close      REAL,
            prev_close REAL,
            pct        REAL,
            volume     REAL,
            amount     REAL,
            turnover   REAL,
            adj        TEXT NOT NULL DEFAULT 'qfq',
            PRIMARY KEY (trade_date, code, adj)
        )""",
    "backtest_result": """
        CREATE TABLE IF NOT EXISTS backtest_result (
            trade_date TEXT NOT NULL,
            strategy   TEXT NOT NULL,
            total_return REAL,
            win_rate   REAL,
            profit_factor REAL,
            max_drawdown REAL,
            trade_count INTEGER,
            payload    TEXT,
            PRIMARY KEY (trade_date, strategy)
        )""",
    "factor_daily": """
        CREATE TABLE IF NOT EXISTS factor_daily (
            trade_date      TEXT NOT NULL,
            code            TEXT NOT NULL,
            name            TEXT,
            mode            TEXT NOT NULL DEFAULT '综合评分',
            sentiment_dim   REAL,
            theme_dim       REAL,
            capital_dim     REAL,
            news_dim        REAL,
            composite_score REAL,
            gate_factor     REAL,
            gate_level      TEXT,
            PRIMARY KEY (trade_date, code, mode)
        )""",
    "lhb_daily": """
        CREATE TABLE IF NOT EXISTS lhb_daily (
            trade_date       TEXT NOT NULL,
            code             TEXT NOT NULL,
            name             TEXT,
            close            REAL,
            pct              REAL,
            net_buy          REAL,
            buy_amount       REAL,
            sell_amount      REAL,
            amount           REAL,
            net_ratio        REAL,
            turnover         REAL,
            inst_net_buy     REAL,
            inst_buy_count   INTEGER,
            inst_sell_count  INTEGER,
            reason           TEXT,
            post_1d          REAL,
            post_5d          REAL,
            updated_at       TEXT,
            PRIMARY KEY (trade_date, code)
        )""",
    "fund_flow_daily": """
        CREATE TABLE IF NOT EXISTS fund_flow_daily (
            trade_date TEXT NOT NULL,
            code       TEXT NOT NULL,
            name       TEXT,
            pct        REAL,
            turnover   REAL,
            inflow     REAL,
            outflow    REAL,
            net_amount REAL,
            amount     REAL,
            source     TEXT,
            updated_at TEXT,
            PRIMARY KEY (trade_date, code)
        )""",
    "concept_fund_flow_daily": """
        CREATE TABLE IF NOT EXISTS concept_fund_flow_daily (
            trade_date TEXT NOT NULL,
            board_name TEXT NOT NULL,
            pct        REAL,
            inflow     REAL,
            outflow    REAL,
            net_amount REAL,
            leader     TEXT,
            updated_at TEXT,
            PRIMARY KEY (trade_date, board_name)
        )""",
    "watchlist": """
        CREATE TABLE IF NOT EXISTS watchlist (
            code       TEXT NOT NULL PRIMARY KEY,
            name       TEXT,
            group_name TEXT,
            note       TEXT,
            added_at   TEXT,
            added_date TEXT
        )""",
    "review_note": """
        CREATE TABLE IF NOT EXISTS review_note (
            trade_date TEXT NOT NULL,
            topic      TEXT NOT NULL,
            content    TEXT,
            tags       TEXT,
            updated_at TEXT,
            PRIMARY KEY (trade_date, topic)
        )""",
    "meta": """
        CREATE TABLE IF NOT EXISTS meta (
            key   TEXT PRIMARY KEY,
            value TEXT
        )""",
}

PK: dict[str, tuple[str, ...]] = {
    "daily_quote": ("trade_date", "code"),
    "zt_pool": ("trade_date", "code"),
    "prev_zt_pool": ("trade_date", "code"),
    "zb_pool": ("trade_date", "code"),
    "concept_board": ("trade_date", "board_name"),
    "concept_board_daily": ("trade_date", "board_name"),
    "concept_member": ("board_name", "code"),
    "concept_member_daily": ("trade_date", "board_name", "code"),
    "listing_date": ("code",),
    "limit_up": ("trade_date", "code"),
    "board_tier": ("trade_date", "code"),
    "tier_event": ("trade_date", "code", "event"),
    "promotion": ("trade_date", "from_board"),
    "sector_heat": ("trade_date", "board_name"),
    "market_sentiment": ("trade_date",),
    "index_daily": ("trade_date", "symbol"),
    "market_breadth": ("trade_date",),
    "stock_daily": ("trade_date", "code", "adj"),
    "backtest_result": ("trade_date", "strategy"),
    "factor_daily": ("trade_date", "code", "mode"),
    "lhb_daily": ("trade_date", "code"),
    "fund_flow_daily": ("trade_date", "code"),
    "concept_fund_flow_daily": ("trade_date", "board_name"),
    "watchlist": ("code",),
    "review_note": ("trade_date", "topic"),
    "meta": ("key",),
}

DATE_PARTITIONED = {
    "daily_quote", "zt_pool", "prev_zt_pool", "zb_pool", "concept_board",
    "concept_board_daily", "concept_member_daily", "limit_up", "board_tier", "tier_event",
    "promotion", "sector_heat", "market_sentiment", "index_daily",
    "market_breadth", "stock_daily", "backtest_result", "factor_daily",
    "lhb_daily", "fund_flow_daily", "concept_fund_flow_daily", "review_note",
}


# 旧库缺列时自动 ALTER TABLE 补齐：表名 -> [(列名, 类型)]
MIGRATIONS: dict[str, list[tuple[str, str]]] = {
    "daily_quote": [("gap_pct", "REAL")],
    "limit_up": [("last_seal_time", "TEXT")],
    "concept_board": [("member_count", "INTEGER"), ("sub_themes", "INTEGER")],
    "sector_heat": [
        ("member_count", "INTEGER"), ("sub_themes", "INTEGER"),
        ("up_count", "INTEGER"), ("down_count", "INTEGER"),
    ],
}


def _migrate_columns(conn: sqlite3.Connection) -> None:
    for table, columns in MIGRATIONS.items():
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        for name, col_type in columns:
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {col_type}")
                if table == "limit_up" and name == "last_seal_time":
                    # 旧库已有 rows 时从涨停池回填最后封板时间
                    conn.execute(
                        "UPDATE limit_up SET last_seal_time = ("
                        "SELECT zt_pool.last_seal_time FROM zt_pool "
                        "WHERE zt_pool.trade_date = limit_up.trade_date "
                        "AND zt_pool.code = limit_up.code) "
                        "WHERE last_seal_time IS NULL OR last_seal_time = ''"
                    )


_db_initialized = False


def get_connection() -> sqlite3.Connection:
    """返回配置好 WAL / 超时参数的新连接；首次连接时自动建表。"""
    global _db_initialized
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=15000")
    if not _db_initialized:
        for ddl in SCHEMA.values():
            conn.execute(ddl)
        _migrate_columns(conn)
        for table in DATE_PARTITIONED:
            conn.execute(f"CREATE INDEX IF NOT EXISTS idx_{table}_date ON {table} (trade_date)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_concept_member_code ON concept_member (code)")
        conn.commit()
        _db_initialized = True
    return conn


@contextmanager
def connection():
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


def init_db() -> None:
    """创建全部表与常用索引；可重复调用。"""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _WRITE_LOCK, connection() as conn:
        for ddl in SCHEMA.values():
            conn.execute(ddl)
        _migrate_columns(conn)
        for table in DATE_PARTITIONED:
            conn.execute(
                f"CREATE INDEX IF NOT EXISTS idx_{table}_date ON {table} (trade_date)"
            )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_concept_member_code ON concept_member (code)")
        conn.commit()


def table_columns(table: str, conn: sqlite3.Connection | None = None) -> list[str]:
    if table not in SCHEMA:
        raise KeyError(f"未知数据表: {table}")
    own = conn is None
    c = conn or get_connection()
    try:
        return [row[1] for row in c.execute(f"PRAGMA table_info({table})").fetchall()]
    finally:
        if own:
            c.close()


def _clean_value(v):
    if v is None or v is pd.NaT:
        return None
    if isinstance(v, float) and np.isnan(v):
        return None
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        return float(v)
    if isinstance(v, (str, int, float)):
        return v
    return str(v)


def save_df(
    table: str,
    df: pd.DataFrame,
    trade_date: str | None = None,
    replace_partition: bool = True,
) -> int:
    """将 DataFrame 按主键 upsert 写入表中。

    trade_date 不为空且 replace_partition=True 时先删除该日期分区的旧数据，
    保证重跑不会累积重复/过期记录。DataFrame 中不在表结构内的列会被忽略。
    """
    if df is None or df.empty:
        return 0
    with _WRITE_LOCK, connection() as conn:
        cols_all = table_columns(table, conn)
        cols = [c for c in cols_all if c in df.columns]
        if not cols:
            return 0
        pk = [c for c in PK.get(table, ()) if c in cols]
        placeholders = ",".join("?" for _ in cols)
        sql = f"INSERT INTO {table} ({','.join(cols)}) VALUES ({placeholders})"
        if pk:
            updates = ",".join(f"{c}=excluded.{c}" for c in cols if c not in pk)
            sql += (
                f" ON CONFLICT({','.join(pk)}) DO UPDATE SET {updates}"
                if updates
                else f" ON CONFLICT({','.join(pk)}) DO NOTHING"
            )
        rows = [
            tuple(_clean_value(v) for v in rec)
            for rec in df[cols].itertuples(index=False, name=None)
        ]
        if trade_date is not None and replace_partition and table in DATE_PARTITIONED:
            conn.execute(f"DELETE FROM {table} WHERE trade_date = ?", (trade_date,))
        conn.executemany(sql, rows)
        conn.commit()
        return len(rows)


def read_table(
    table: str,
    trade_date: str | None = None,
    order_by: str | None = None,
) -> pd.DataFrame:
    if table not in SCHEMA:
        raise KeyError(f"未知数据表: {table}")
    sql = f"SELECT * FROM {table}"
    params: tuple = ()
    if trade_date is not None and table in DATE_PARTITIONED:
        sql += " WHERE trade_date = ?"
        params = (trade_date,)
    if order_by:
        sql += f" ORDER BY {order_by}"
    with connection() as conn:
        return pd.read_sql_query(sql, conn, params=params)


def query(sql: str, params: Sequence | tuple = ()) -> pd.DataFrame:
    with connection() as conn:
        return pd.read_sql_query(sql, conn, params=params)


def execute(sql: str, params: Sequence | tuple = ()) -> None:
    with _WRITE_LOCK, connection() as conn:
        conn.execute(sql, params)
        conn.commit()


def delete_partition(table: str, trade_date: str) -> None:
    if table in DATE_PARTITIONED:
        execute(f"DELETE FROM {table} WHERE trade_date = ?", (trade_date,))


def clear_computed(trade_date: str) -> None:
    """清空某个交易日的派生计算结果，便于重算。"""
    for table in ("limit_up", "board_tier", "tier_event", "promotion", "sector_heat"):
        delete_partition(table, trade_date)


def get_meta(key: str, default: str | None = None) -> str | None:
    df = query("SELECT value FROM meta WHERE key = ?", (key,))
    return str(df.iloc[0]["value"]) if not df.empty else default


def set_meta(key: str, value: str) -> None:
    execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )


def get_available_dates() -> list[str]:
    """返回库中已有数据的交易日，倒序（最新在前）。"""
    frames = []
    for table in ("zt_pool", "limit_up", "daily_quote", "board_tier"):
        frames.append(query(f"SELECT DISTINCT trade_date FROM {table}"))
    all_dates = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    if all_dates.empty:
        return []
    dates = sorted(
        {str(d) for d in all_dates["trade_date"].dropna().tolist()},
        reverse=True,
    )
    return dates


def get_latest_date() -> str | None:
    dates = get_available_dates()
    return dates[0] if dates else None


def get_history_dates(end_date: str | None = None, limit: int = 30) -> list[str]:
    """返回 end_date（含）之前的交易日列表，正序；优先用涨停池日期，其次用交易日历表。"""
    dates = get_available_dates()
    if end_date:
        dates = [d for d in dates if d <= end_date]
    dates = sorted(dates)
    if len(dates) >= limit:
        return dates[-limit:]
    return dates


def get_zt_dates(limit: int = 30) -> list[str]:
    df = query(
        "SELECT DISTINCT trade_date FROM zt_pool ORDER BY trade_date DESC LIMIT ?",
        (limit,),
    )
    return [str(d) for d in df["trade_date"].tolist()]


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def to_ak_date(trade_date: str) -> str:
    """YYYY-MM-DD -> YYYYMMDD。"""
    return str(trade_date).replace("-", "")[:8]


def from_ak_date(value) -> str | None:
    """把 AkShare 返回的日期字段统一为 YYYY-MM-DD。"""
    if value is None or value is pd.NaT:
        return None
    s = str(value).strip()
    if not s or s.lower() in ("nan", "none"):
        return None
    s = s.split(" ")[0].split(".")[0]
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:]}"
    if len(s) >= 10:
        try:
            return pd.to_datetime(s[:10]).strftime("%Y-%m-%d")
        except Exception:
            return None
    return None


def ensure_schema() -> None:
    """供外部显式调用，等价于 init_db()。"""
    init_db()


def batch_dates(values: Iterable) -> list[str]:
    return sorted({v for v in (from_ak_date(x) for x in values) if v})
