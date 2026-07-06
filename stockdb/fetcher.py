"""Live data ingestion from Yahoo Finance via yfinance.

All fetchers are fault-tolerant: a failing ticker is logged and skipped so a
single bad symbol never aborts a refresh cycle.
"""
import csv
import hashlib
import logging
import math
import sqlite3
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

from . import config, db

log = logging.getLogger("stockdb.fetcher")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _f(value):
    """Coerce to float, mapping None/NaN/bad values to None."""
    try:
        v = float(value)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def load_universe(conn: sqlite3.Connection) -> None:
    """Load the bundled ticker universe and index list into the database."""
    with open(config.UNIVERSE_CSV, newline="") as fh:
        rows = list(csv.DictReader(fh))
    conn.executemany(
        "INSERT INTO stocks(ticker, name, sector, updated_at) VALUES(?, ?, ?, ?) "
        "ON CONFLICT(ticker) DO UPDATE SET name=excluded.name, sector=excluded.sector",
        [(r["ticker"], r["name"], r["sector"], now_iso()) for r in rows],
    )
    with open(config.INDICES_CSV, newline="") as fh:
        idx = list(csv.DictReader(fh))
    conn.executemany(
        "INSERT INTO indices(symbol, name, updated_at) VALUES(?, ?, ?) "
        "ON CONFLICT(symbol) DO UPDATE SET name=excluded.name",
        [(r["symbol"], r["name"], now_iso()) for r in idx],
    )
    conn.commit()
    log.info("universe loaded: %d stocks, %d indices", len(rows), len(idx))


def add_tickers(conn: sqlite3.Connection, tickers: list[str]) -> None:
    """Add extra tickers to the tracked universe (names filled on next detail refresh)."""
    conn.executemany(
        "INSERT OR IGNORE INTO stocks(ticker, name, updated_at) VALUES(?, ?, ?)",
        [(t.upper(), t.upper(), now_iso()) for t in tickers],
    )
    conn.commit()


def all_tickers(conn: sqlite3.Connection) -> list[str]:
    return [r["ticker"] for r in conn.execute("SELECT ticker FROM stocks ORDER BY ticker")]


# ---------------------------------------------------------------- prices ----

def refresh_prices(conn: sqlite3.Connection, period: str = "6mo") -> None:
    """Batch-download daily bars for the whole universe; update quotes + history."""
    import yfinance as yf

    tickers = all_tickers(conn)
    symbols = tickers + [r["symbol"] for r in conn.execute("SELECT symbol FROM indices")]
    data = yf.download(
        symbols, period=period, interval="1d", group_by="ticker",
        threads=True, progress=False, auto_adjust=False,
    )
    ts = now_iso()
    for sym in symbols:
        try:
            frame = data[sym].dropna(subset=["Close"])
        except KeyError:
            log.warning("no price data for %s", sym)
            continue
        if frame.empty:
            continue
        bars = [
            (sym, d.strftime("%Y-%m-%d"), _f(r["Open"]), _f(r["High"]),
             _f(r["Low"]), _f(r["Close"]),
             int(r["Volume"]) if _f(r["Volume"]) else None)
            for d, r in frame.iterrows()
        ]
        last, prev = frame.iloc[-1], (frame.iloc[-2] if len(frame) > 1 else frame.iloc[-1])
        price, prev_close = _f(last["Close"]), _f(prev["Close"])
        change = (price - prev_close) if price is not None and prev_close else None
        change_pct = (change / prev_close * 100) if change is not None and prev_close else None
        if sym.startswith("^"):
            conn.execute(
                "UPDATE indices SET level=?, change=?, change_pct=?, "
                "week52_high=?, week52_low=?, updated_at=? WHERE symbol=?",
                (price, change, change_pct, _f(frame["High"].max()),
                 _f(frame["Low"].min()), ts, sym),
            )
        else:
            conn.executemany(
                "INSERT INTO price_history(ticker, date, open, high, low, close, volume) "
                "VALUES(?, ?, ?, ?, ?, ?, ?) ON CONFLICT(ticker, date) DO UPDATE SET "
                "open=excluded.open, high=excluded.high, low=excluded.low, "
                "close=excluded.close, volume=excluded.volume",
                bars,
            )
            conn.execute(
                "INSERT INTO quotes(ticker, price, change, change_pct, day_high, day_low, "
                "day_open, prev_close, volume, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(ticker) DO UPDATE SET price=excluded.price, "
                "change=excluded.change, change_pct=excluded.change_pct, "
                "day_high=excluded.day_high, day_low=excluded.day_low, "
                "day_open=excluded.day_open, prev_close=excluded.prev_close, "
                "volume=excluded.volume, updated_at=excluded.updated_at",
                (sym, price, change, change_pct, _f(last["High"]), _f(last["Low"]),
                 _f(last["Open"]), prev_close,
                 int(last["Volume"]) if _f(last["Volume"]) else None, ts),
            )
    db.set_meta(conn, "last_price_refresh", ts)
    db.set_meta(conn, "data_source", "live")
    conn.commit()
    log.info("prices refreshed for %d symbols", len(symbols))


# --------------------------------------------------- fundamentals/ratings ----

def _fetch_one_detail(ticker: str) -> dict | None:
    import yfinance as yf
    try:
        return {"ticker": ticker, "info": yf.Ticker(ticker).info}
    except Exception as exc:  # network hiccups, delisted tickers, etc.
        log.warning("detail fetch failed for %s: %s", ticker, exc)
        return None


def refresh_details(conn: sqlite3.Connection, tickers: list[str] | None = None) -> None:
    """Per-ticker fundamentals + analyst ratings (heavier; run daily)."""
    tickers = tickers or all_tickers(conn)
    ts = now_iso()
    done = 0
    with ThreadPoolExecutor(max_workers=config.FETCH_THREADS) as pool:
        futures = [pool.submit(_fetch_one_detail, t) for t in tickers]
        for fut in as_completed(futures):
            res = fut.result()
            if not res:
                continue
            t, info = res["ticker"], res["info"]
            conn.execute(
                "UPDATE stocks SET name=COALESCE(?, name), sector=COALESCE(?, sector), "
                "industry=?, exchange=?, market_cap=?, description=?, updated_at=? "
                "WHERE ticker=?",
                (info.get("shortName") or info.get("longName"), info.get("sector"),
                 info.get("industry"), info.get("exchange"), _f(info.get("marketCap")),
                 (info.get("longBusinessSummary") or "")[:1200], ts, t),
            )
            conn.execute(
                "INSERT INTO fundamentals(ticker, pe, forward_pe, peg, price_to_book, "
                "price_to_sales, eps, dividend_yield, profit_margin, operating_margin, roe, "
                "debt_to_equity, revenue_growth, earnings_growth, free_cash_flow, beta, "
                "week52_high, week52_low, avg_volume, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(ticker) DO UPDATE SET pe=excluded.pe, "
                "forward_pe=excluded.forward_pe, peg=excluded.peg, "
                "price_to_book=excluded.price_to_book, price_to_sales=excluded.price_to_sales, "
                "eps=excluded.eps, dividend_yield=excluded.dividend_yield, "
                "profit_margin=excluded.profit_margin, operating_margin=excluded.operating_margin, "
                "roe=excluded.roe, debt_to_equity=excluded.debt_to_equity, "
                "revenue_growth=excluded.revenue_growth, earnings_growth=excluded.earnings_growth, "
                "free_cash_flow=excluded.free_cash_flow, beta=excluded.beta, "
                "week52_high=excluded.week52_high, week52_low=excluded.week52_low, "
                "avg_volume=excluded.avg_volume, updated_at=excluded.updated_at",
                (t, _f(info.get("trailingPE")), _f(info.get("forwardPE")),
                 _f(info.get("trailingPegRatio")), _f(info.get("priceToBook")),
                 _f(info.get("priceToSalesTrailing12Months")), _f(info.get("trailingEps")),
                 _f(info.get("dividendYield")), _f(info.get("profitMargins")),
                 _f(info.get("operatingMargins")), _f(info.get("returnOnEquity")),
                 _f(info.get("debtToEquity")), _f(info.get("revenueGrowth")),
                 _f(info.get("earningsGrowth")), _f(info.get("freeCashflow")),
                 _f(info.get("beta")), _f(info.get("fiftyTwoWeekHigh")),
                 _f(info.get("fiftyTwoWeekLow")),
                 int(info["averageVolume"]) if info.get("averageVolume") else None, ts),
            )
            conn.execute(
                "INSERT INTO analyst_ratings(ticker, recommendation_key, recommendation_mean, "
                "num_analysts, target_mean, target_high, target_low, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(ticker) DO UPDATE SET "
                "recommendation_key=excluded.recommendation_key, "
                "recommendation_mean=excluded.recommendation_mean, "
                "num_analysts=excluded.num_analysts, target_mean=excluded.target_mean, "
                "target_high=excluded.target_high, target_low=excluded.target_low, "
                "updated_at=excluded.updated_at",
                (t, info.get("recommendationKey"), _f(info.get("recommendationMean")),
                 info.get("numberOfAnalystOpinions"), _f(info.get("targetMeanPrice")),
                 _f(info.get("targetHighPrice")), _f(info.get("targetLowPrice")), ts),
            )
            done += 1
            if done % 50 == 0:
                conn.commit()
                log.info("details: %d/%d", done, len(tickers))
    db.set_meta(conn, "last_detail_refresh", ts)
    conn.commit()
    log.info("details refreshed for %d/%d tickers", done, len(tickers))


def refresh_rating_breakdown(conn: sqlite3.Connection, tickers: list[str] | None = None) -> None:
    """Strong-buy/buy/hold/sell counts from the analyst recommendations table."""
    import yfinance as yf

    tickers = tickers or all_tickers(conn)
    ts = now_iso()
    for t in tickers:
        try:
            recs = yf.Ticker(t).recommendations
            if recs is None or recs.empty:
                continue
            row = recs.iloc[0]  # most recent period ("0m")
            conn.execute(
                "UPDATE analyst_ratings SET strong_buy=?, buy=?, hold=?, sell=?, "
                "strong_sell=?, updated_at=? WHERE ticker=?",
                (int(row.get("strongBuy", 0)), int(row.get("buy", 0)),
                 int(row.get("hold", 0)), int(row.get("sell", 0)),
                 int(row.get("strongSell", 0)), ts, t),
            )
        except Exception as exc:
            log.warning("rating breakdown failed for %s: %s", t, exc)
    conn.commit()


# ------------------------------------------------------------------ news ----

def _news_id(title: str, link: str) -> str:
    return hashlib.sha1(f"{title}|{link}".encode()).hexdigest()[:16]


def refresh_news(conn: sqlite3.Connection, limit: int | None = None) -> None:
    """Pull news for the largest names plus broad-market news via index ETFs."""
    import yfinance as yf

    limit = limit or config.NEWS_TICKER_LIMIT
    top = [
        r["ticker"] for r in conn.execute(
            "SELECT ticker FROM stocks ORDER BY market_cap DESC NULLS LAST LIMIT ?",
            (limit,),
        )
    ]
    # SPY/QQQ/DIA/IWM proxy the indices for market-wide headlines.
    market_proxies = ["SPY", "QQQ", "DIA", "IWM"]
    for sym in top + market_proxies:
        try:
            items = yf.Ticker(sym).news or []
        except Exception as exc:
            log.warning("news fetch failed for %s: %s", sym, exc)
            continue
        for item in items:
            content = item.get("content", item)  # yfinance >=0.2.50 nests under "content"
            title = content.get("title")
            if not title:
                continue
            link = (content.get("canonicalUrl") or {}).get("url") or content.get("link") or ""
            pub = content.get("pubDate") or content.get("providerPublishTime") or ""
            provider = (content.get("provider") or {}).get("displayName") \
                or content.get("publisher") or ""
            summary = content.get("summary") or content.get("description") or ""
            conn.execute(
                "INSERT OR IGNORE INTO news(id, ticker, title, publisher, link, summary, "
                "published_at) VALUES(?,?,?,?,?,?,?)",
                (_news_id(title, link), "" if sym in market_proxies else sym,
                 title, provider, link, summary[:500], str(pub)),
            )
    db.set_meta(conn, "last_news_refresh", now_iso())
    conn.commit()
    log.info("news refreshed (%d symbols polled)", len(top) + len(market_proxies))
