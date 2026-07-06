"""FastAPI application: REST API + dashboard, with an optional live scheduler."""
import asyncio
import logging
import os
import sqlite3
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse

from . import config, db, scoring, summarize

log = logging.getLogger("stockdb.api")

SORTABLE = {
    "score": "sc.total", "ticker": "s.ticker", "name": "s.name", "sector": "s.sector",
    "price": "q.price", "change_pct": "q.change_pct", "market_cap": "s.market_cap",
    "pe": "f.pe", "dividend_yield": "f.dividend_yield", "target_upside": "target_upside",
    "recommendation": "r.recommendation_mean", "momentum": "sc.momentum",
    "value": "sc.value", "quality": "sc.quality", "analyst": "sc.analyst",
}


def _rows(cursor) -> list[dict]:
    return [dict(r) for r in cursor.fetchall()]


async def _scheduler(app: FastAPI):
    """Periodic live refresh loops (only when STOCKDB_LIVE=1 / --live)."""
    from . import fetcher

    def cycle(fn, *args):
        conn = db.connect()
        try:
            fn(conn, *args)
            scoring.score_all(conn)
        except Exception:
            log.exception("refresh cycle failed (%s)", fn.__name__)
        finally:
            conn.close()

    async def loop(fn, interval):
        while True:
            await asyncio.to_thread(cycle, fn)
            await asyncio.sleep(interval)

    await asyncio.gather(
        loop(fetcher.refresh_prices, config.QUOTE_REFRESH_SEC),
        loop(fetcher.refresh_news, config.NEWS_REFRESH_SEC),
        loop(fetcher.refresh_details, config.DETAIL_REFRESH_SEC),
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    conn = db.connect()
    db.init_db(conn)
    conn.close()
    task = None
    if os.environ.get("STOCKDB_LIVE") == "1":
        log.info("live mode: starting background refresh scheduler")
        task = asyncio.create_task(_scheduler(app))
    yield
    if task:
        task.cancel()


app = FastAPI(title="US Stock & Index Real-Time Database", lifespan=lifespan)


@app.get("/")
def dashboard():
    return FileResponse(config.STATIC_DIR / "index.html")


@app.get("/api/status")
def status():
    conn = db.connect()
    try:
        counts = {
            t: conn.execute(f"SELECT COUNT(*) c FROM {t}").fetchone()["c"]
            for t in ("stocks", "quotes", "news", "price_history")
        }
        return {
            "data_source": db.get_meta(conn, "data_source") or "empty",
            "last_price_refresh": db.get_meta(conn, "last_price_refresh"),
            "last_detail_refresh": db.get_meta(conn, "last_detail_refresh"),
            "last_news_refresh": db.get_meta(conn, "last_news_refresh"),
            "counts": counts,
        }
    finally:
        conn.close()


@app.get("/api/indices")
def indices():
    conn = db.connect()
    try:
        return _rows(conn.execute("SELECT * FROM indices ORDER BY rowid"))
    finally:
        conn.close()


@app.get("/api/sectors")
def sectors():
    conn = db.connect()
    try:
        return _rows(conn.execute(
            "SELECT s.sector, COUNT(*) AS stocks, ROUND(AVG(q.change_pct), 2) AS avg_change_pct, "
            "ROUND(AVG(sc.total), 1) AS avg_score FROM stocks s "
            "LEFT JOIN quotes q ON q.ticker = s.ticker "
            "LEFT JOIN scores sc ON sc.ticker = s.ticker "
            "WHERE s.sector IS NOT NULL GROUP BY s.sector ORDER BY avg_change_pct DESC"))
    finally:
        conn.close()


@app.get("/api/stocks")
def stocks(
    q: str = Query("", description="search ticker or name"),
    sector: str = "",
    sort: str = "score",
    direction: str = "desc",
    limit: int = Query(50, le=1000),
    offset: int = 0,
):
    order_col = SORTABLE.get(sort, "sc.total")
    order_dir = "ASC" if direction.lower() == "asc" else "DESC"
    where, params = [], []
    if q:
        where.append("(s.ticker LIKE ? OR s.name LIKE ?)")
        params += [f"%{q.upper()}%", f"%{q}%"]
    if sector:
        where.append("s.sector = ?")
        params.append(sector)
    where_sql = ("WHERE " + " AND ".join(where)) if where else ""
    conn = db.connect()
    try:
        total = conn.execute(
            f"SELECT COUNT(*) c FROM stocks s {where_sql}", params).fetchone()["c"]
        rows = _rows(conn.execute(
            f"""
            SELECT s.ticker, s.name, s.sector, s.market_cap,
                   q.price, q.change, q.change_pct, q.volume, q.updated_at AS quote_time,
                   f.pe, f.forward_pe, f.dividend_yield, f.week52_high, f.week52_low,
                   r.recommendation_key, r.recommendation_mean, r.num_analysts, r.target_mean,
                   CASE WHEN q.price > 0 AND r.target_mean IS NOT NULL
                        THEN ROUND((r.target_mean / q.price - 1) * 100, 1) END AS target_upside,
                   sc.total AS score, sc.momentum, sc.value, sc.quality, sc.analyst, sc.grade
            FROM stocks s
            LEFT JOIN quotes q ON q.ticker = s.ticker
            LEFT JOIN fundamentals f ON f.ticker = s.ticker
            LEFT JOIN analyst_ratings r ON r.ticker = s.ticker
            LEFT JOIN scores sc ON sc.ticker = s.ticker
            {where_sql}
            ORDER BY {order_col} {order_dir} NULLS LAST
            LIMIT ? OFFSET ?
            """,
            params + [limit, offset]))
        return {"total": total, "count": len(rows), "offset": offset, "stocks": rows}
    finally:
        conn.close()


@app.get("/api/stocks/{ticker}")
def stock_detail(ticker: str):
    ticker = ticker.upper()
    conn = db.connect()
    try:
        stock = conn.execute("SELECT * FROM stocks WHERE ticker=?", (ticker,)).fetchone()
        if not stock:
            raise HTTPException(404, f"unknown ticker {ticker}")
        def one(table):
            row = conn.execute(f"SELECT * FROM {table} WHERE ticker=?", (ticker,)).fetchone()
            return dict(row) if row else None

        history = _rows(conn.execute(
            "SELECT date, close FROM price_history WHERE ticker=? ORDER BY date DESC LIMIT 130",
            (ticker,)))
        history.reverse()
        return {
            "stock": dict(stock),
            "quote": one("quotes"),
            "fundamentals": one("fundamentals"),
            "analyst_ratings": one("analyst_ratings"),
            "score": one("scores"),
            "summary": summarize.summary_for(conn, ticker),
            "news": _rows(conn.execute(
                "SELECT * FROM news WHERE ticker=? ORDER BY published_at DESC LIMIT 15",
                (ticker,))),
            "price_history": history,
        }
    finally:
        conn.close()


@app.get("/api/news")
def news(ticker: str = "", limit: int = Query(40, le=200)):
    conn = db.connect()
    try:
        if ticker:
            cur = conn.execute(
                "SELECT * FROM news WHERE ticker=? ORDER BY published_at DESC LIMIT ?",
                (ticker.upper(), limit))
        else:
            cur = conn.execute("SELECT * FROM news ORDER BY published_at DESC LIMIT ?", (limit,))
        return _rows(cur)
    finally:
        conn.close()


@app.get("/api/movers")
def movers(limit: int = Query(8, le=50)):
    conn = db.connect()
    try:
        base = (
            "SELECT s.ticker, s.name, q.price, q.change_pct, sc.total AS score FROM stocks s "
            "JOIN quotes q ON q.ticker = s.ticker LEFT JOIN scores sc ON sc.ticker = s.ticker "
            "WHERE q.change_pct IS NOT NULL ORDER BY q.change_pct {} LIMIT ?")
        return {
            "gainers": _rows(conn.execute(base.format("DESC"), (limit,))),
            "losers": _rows(conn.execute(base.format("ASC"), (limit,))),
        }
    finally:
        conn.close()
