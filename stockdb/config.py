"""Configuration for the stock database service."""
import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
DATA_DIR = PACKAGE_DIR / "data"
STATIC_DIR = PACKAGE_DIR / "static"

# Database file lives at the repo root by default; override with STOCKDB_PATH.
DB_PATH = Path(os.environ.get("STOCKDB_PATH", PACKAGE_DIR.parent / "stockdb.sqlite3"))

# Refresh cadences (seconds) for the live scheduler.
QUOTE_REFRESH_SEC = int(os.environ.get("STOCKDB_QUOTE_REFRESH", 60))
NEWS_REFRESH_SEC = int(os.environ.get("STOCKDB_NEWS_REFRESH", 900))
DETAIL_REFRESH_SEC = int(os.environ.get("STOCKDB_DETAIL_REFRESH", 86400))

# How many tickers (by market cap) get per-ticker news pulled each news cycle.
NEWS_TICKER_LIMIT = int(os.environ.get("STOCKDB_NEWS_TICKER_LIMIT", 60))

# Concurrency for per-ticker detail fetches.
FETCH_THREADS = int(os.environ.get("STOCKDB_FETCH_THREADS", 8))

UNIVERSE_CSV = DATA_DIR / "sp500.csv"
INDICES_CSV = DATA_DIR / "indices.csv"

# Composite score weights (must sum to 1.0).
SCORE_WEIGHTS = {
    "momentum": 0.30,
    "value": 0.20,
    "quality": 0.25,
    "analyst": 0.25,
}
