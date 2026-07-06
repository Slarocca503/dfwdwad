"""SQLite schema and connection helpers."""
import sqlite3
from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS stocks (
    ticker      TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    sector      TEXT,
    industry    TEXT,
    exchange    TEXT,
    market_cap  REAL,
    description TEXT,
    updated_at  TEXT
);

CREATE TABLE IF NOT EXISTS quotes (
    ticker       TEXT PRIMARY KEY REFERENCES stocks(ticker),
    price        REAL,
    change       REAL,
    change_pct   REAL,
    day_high     REAL,
    day_low      REAL,
    day_open     REAL,
    prev_close   REAL,
    volume       INTEGER,
    updated_at   TEXT
);

CREATE TABLE IF NOT EXISTS price_history (
    ticker  TEXT NOT NULL REFERENCES stocks(ticker),
    date    TEXT NOT NULL,
    open    REAL, high REAL, low REAL, close REAL,
    volume  INTEGER,
    PRIMARY KEY (ticker, date)
);

CREATE TABLE IF NOT EXISTS fundamentals (
    ticker            TEXT PRIMARY KEY REFERENCES stocks(ticker),
    pe                REAL,
    forward_pe        REAL,
    peg               REAL,
    price_to_book     REAL,
    price_to_sales    REAL,
    eps               REAL,
    dividend_yield    REAL,
    profit_margin     REAL,
    operating_margin  REAL,
    roe               REAL,
    debt_to_equity    REAL,
    revenue_growth    REAL,
    earnings_growth   REAL,
    free_cash_flow    REAL,
    beta              REAL,
    week52_high       REAL,
    week52_low        REAL,
    avg_volume        INTEGER,
    updated_at        TEXT
);

CREATE TABLE IF NOT EXISTS analyst_ratings (
    ticker               TEXT PRIMARY KEY REFERENCES stocks(ticker),
    recommendation_key   TEXT,     -- strong_buy / buy / hold / sell / strong_sell
    recommendation_mean  REAL,     -- 1 (strong buy) .. 5 (strong sell)
    num_analysts         INTEGER,
    target_mean          REAL,
    target_high          REAL,
    target_low           REAL,
    strong_buy           INTEGER,
    buy                  INTEGER,
    hold                 INTEGER,
    sell                 INTEGER,
    strong_sell          INTEGER,
    updated_at           TEXT
);

CREATE TABLE IF NOT EXISTS scores (
    ticker    TEXT PRIMARY KEY REFERENCES stocks(ticker),
    total     REAL,
    momentum  REAL,
    value     REAL,
    quality   REAL,
    analyst   REAL,
    grade     TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS news (
    id           TEXT PRIMARY KEY,
    ticker       TEXT,             -- NULL/empty = market-wide news
    title        TEXT NOT NULL,
    publisher    TEXT,
    link         TEXT,
    summary      TEXT,
    published_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_news_ticker ON news(ticker);
CREATE INDEX IF NOT EXISTS idx_news_published ON news(published_at DESC);

CREATE TABLE IF NOT EXISTS indices (
    symbol      TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    level       REAL,
    change      REAL,
    change_pct  REAL,
    week52_high REAL,
    week52_low  REAL,
    updated_at  TEXT
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(config.DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(conn: sqlite3.Connection | None = None) -> sqlite3.Connection:
    own = conn is None
    conn = conn or connect()
    conn.executescript(SCHEMA)
    conn.commit()
    if own:
        return conn
    return conn


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None
