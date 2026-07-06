"""Seed the database with realistic synthetic data (no network required).

Useful for demos, development, and environments where Yahoo Finance is
unreachable. Every record is deterministic per ticker (seeded by the ticker
name) so repeated runs are stable. The UI shows a banner when the database
is in demo mode.
"""
import random
import sqlite3
from datetime import datetime, timedelta, timezone

from . import db, fetcher, scoring

# Rough anchor prices for household names so demo data looks plausible;
# everything else gets a seeded random price.
ANCHORS = {
    "AAPL": 255, "MSFT": 500, "NVDA": 180, "AMZN": 230, "GOOGL": 200, "GOOG": 202,
    "META": 700, "TSLA": 330, "BRK-B": 495, "JPM": 300, "V": 340, "WMT": 105,
    "LLY": 800, "UNH": 320, "XOM": 115, "JNJ": 155, "PG": 165, "HD": 400,
    "COST": 950, "NFLX": 1200, "ORCL": 200, "KO": 70, "PEP": 150, "MCD": 300,
}
INDEX_ANCHORS = {"^GSPC": 6300, "^DJI": 44500, "^IXIC": 20800, "^NDX": 22900,
                 "^RUT": 2250, "^VIX": 16.5}

SECTOR_PROFILES = {
    # (pe_range, margin_range, growth_range, div_yield_range)
    "Information Technology": ((22, 60), (0.12, 0.35), (0.05, 0.35), (0, 1.2)),
    "Communication Services": ((15, 40), (0.08, 0.30), (0.02, 0.20), (0, 2.5)),
    "Consumer Discretionary": ((14, 45), (0.04, 0.15), (-0.02, 0.15), (0, 2.0)),
    "Consumer Staples": ((16, 28), (0.05, 0.18), (-0.02, 0.08), (1.5, 4.0)),
    "Energy": ((8, 16), (0.06, 0.15), (-0.10, 0.10), (2.5, 5.0)),
    "Financials": ((10, 22), (0.15, 0.35), (0.00, 0.15), (1.0, 4.0)),
    "Health Care": ((14, 35), (0.05, 0.25), (0.00, 0.15), (0, 3.0)),
    "Industrials": ((16, 32), (0.06, 0.16), (0.00, 0.12), (0.5, 2.5)),
    "Materials": ((10, 24), (0.05, 0.15), (-0.05, 0.10), (1.5, 3.5)),
    "Real Estate": ((25, 45), (0.10, 0.35), (0.00, 0.08), (3.0, 5.5)),
    "Utilities": ((15, 24), (0.08, 0.15), (0.00, 0.06), (3.0, 5.0)),
}

HEADLINES = [
    ("{name} beats Q2 earnings estimates as revenue climbs", "Reuters"),
    ("{name} shares move after analyst day guidance update", "Bloomberg"),
    ("Why {name} is drawing fresh institutional buying", "Barron's"),
    ("{name} announces expanded buyback program", "MarketWatch"),
    ("Analysts revisit {name} price targets after sector rotation", "Yahoo Finance"),
    ("{name} unveils new product roadmap at investor conference", "CNBC"),
    ("What the latest macro data means for {name}", "The Wall Street Journal"),
    ("{name} insiders add to positions, filings show", "Benzinga"),
]
MARKET_HEADLINES = [
    ("Stocks edge higher as traders weigh Fed rate-path signals", "Reuters"),
    ("S&P 500 hovers near records ahead of jobs report", "Bloomberg"),
    ("Treasury yields dip; megacap tech leads Nasdaq gains", "CNBC"),
    ("Earnings season kicks off with banks in focus", "The Wall Street Journal"),
    ("Oil steadies as supply outlook offsets demand worries", "MarketWatch"),
    ("Small caps outperform as rate-cut bets build", "Yahoo Finance"),
    ("Volatility stays muted with VIX below its long-run average", "Barron's"),
    ("Breadth improves as cyclicals join the market rally", "Investor's Business Daily"),
]

REC_KEYS = ["strong_buy", "buy", "buy", "buy", "hold", "hold", "sell"]


def _series(rng: random.Random, start_price: float, days: int = 180) -> list[float]:
    drift = rng.uniform(-0.0008, 0.0015)
    vol = rng.uniform(0.008, 0.025)
    price = start_price
    out = []
    for _ in range(days):
        price = max(1.0, price * (1 + rng.gauss(drift, vol)))
        out.append(price)
    return out


def seed(conn: sqlite3.Connection) -> None:
    fetcher.load_universe(conn)
    ts = fetcher.now_iso()
    today = datetime.now(timezone.utc).date()

    for row in conn.execute("SELECT ticker, name, sector FROM stocks").fetchall():
        t, name, sector = row["ticker"], row["name"], row["sector"] or "Industrials"
        rng = random.Random(t)
        anchor = ANCHORS.get(t, rng.uniform(25, 600))
        closes = _series(rng, anchor * rng.uniform(0.75, 1.1))
        dates = [today - timedelta(days=len(closes) - i) for i in range(len(closes))]
        bars = []
        for d, c in zip(dates, closes):
            if d.weekday() >= 5:
                continue
            o = c * rng.uniform(0.99, 1.01)
            bars.append((t, d.isoformat(), round(o, 2), round(max(o, c) * rng.uniform(1.0, 1.012), 2),
                         round(min(o, c) * rng.uniform(0.988, 1.0), 2), round(c, 2),
                         int(rng.uniform(1e6, 6e7))))
        conn.executemany(
            "INSERT OR REPLACE INTO price_history(ticker, date, open, high, low, close, volume) "
            "VALUES(?,?,?,?,?,?,?)", bars)

        price, prev = bars[-1][5], bars[-2][5]
        change = round(price - prev, 2)
        conn.execute(
            "INSERT OR REPLACE INTO quotes(ticker, price, change, change_pct, day_high, day_low, "
            "day_open, prev_close, volume, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (t, price, change, round(change / prev * 100, 2), bars[-1][3], bars[-1][4],
             bars[-1][2], prev, bars[-1][6], ts))

        pe_r, m_r, g_r, dy_r = SECTOR_PROFILES.get(sector, SECTOR_PROFILES["Industrials"])
        pe = rng.uniform(*pe_r)
        margin = rng.uniform(*m_r)
        growth = rng.uniform(*g_r)
        wk_high = round(max(b[3] for b in bars), 2)
        wk_low = round(min(b[4] for b in bars), 2)
        cap = price * rng.uniform(2e8, 8e9)
        conn.execute("UPDATE stocks SET market_cap=?, industry=?, exchange=?, description=?, "
                     "updated_at=? WHERE ticker=?",
                     (cap, sector, rng.choice(["NMS", "NYQ"]),
                      f"{name} is a leading US-listed {sector} company. (Demo profile — run a "
                      f"live refresh for the real business description.)", ts, t))
        conn.execute(
            "INSERT OR REPLACE INTO fundamentals(ticker, pe, forward_pe, peg, price_to_book, "
            "price_to_sales, eps, dividend_yield, profit_margin, operating_margin, roe, "
            "debt_to_equity, revenue_growth, earnings_growth, free_cash_flow, beta, week52_high, "
            "week52_low, avg_volume, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (t, round(pe, 1), round(pe * rng.uniform(0.75, 0.95), 1),
             round(rng.uniform(0.6, 3.5), 2), round(rng.uniform(1.5, 12), 2),
             round(rng.uniform(1, 10), 2), round(price / pe, 2),
             round(rng.uniform(*dy_r), 2), round(margin, 4),
             round(margin * rng.uniform(1.0, 1.4), 4), round(rng.uniform(0.05, 0.40), 4),
             round(rng.uniform(10, 220), 1), round(growth, 4),
             round(growth * rng.uniform(0.5, 1.8), 4), cap * rng.uniform(0.01, 0.05),
             round(rng.uniform(0.6, 1.8), 2), wk_high, wk_low, int(rng.uniform(1e6, 4e7)), ts))

        rec = rng.choice(REC_KEYS)
        mean = {"strong_buy": rng.uniform(1.2, 1.7), "buy": rng.uniform(1.8, 2.4),
                "hold": rng.uniform(2.5, 3.2), "sell": rng.uniform(3.5, 4.2)}[rec]
        n = rng.randint(8, 45)
        upside = rng.uniform(-0.1, 0.3)
        conn.execute(
            "INSERT OR REPLACE INTO analyst_ratings(ticker, recommendation_key, "
            "recommendation_mean, num_analysts, target_mean, target_high, target_low, strong_buy, "
            "buy, hold, sell, strong_sell, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (t, rec, round(mean, 2), n, round(price * (1 + upside), 2),
             round(price * (1 + upside + rng.uniform(0.1, 0.3)), 2),
             round(price * (1 + upside - rng.uniform(0.1, 0.25)), 2),
             int(n * rng.uniform(0.1, 0.5)), int(n * rng.uniform(0.2, 0.5)),
             int(n * rng.uniform(0.1, 0.4)), int(n * rng.uniform(0, 0.15)),
             int(n * rng.uniform(0, 0.05)), ts))

        # A couple of ticker-specific headlines for the biggest seeded names.
        if rng.random() < 0.35:
            for tpl, pub in rng.sample(HEADLINES, k=rng.randint(1, 3)):
                title = tpl.format(name=name)
                hours = rng.randint(1, 72)
                conn.execute(
                    "INSERT OR IGNORE INTO news(id, ticker, title, publisher, link, summary, "
                    "published_at) VALUES(?,?,?,?,?,?,?)",
                    (fetcher._news_id(title, t), t, title, pub, "",
                     f"Demo headline for {name}. Run a live news refresh for real coverage.",
                     (datetime.now(timezone.utc) - timedelta(hours=hours))
                     .isoformat(timespec="seconds")))

    for row in conn.execute("SELECT symbol, name FROM indices").fetchall():
        rng = random.Random(row["symbol"])
        level = INDEX_ANCHORS.get(row["symbol"], rng.uniform(1000, 6000))
        chg_pct = rng.uniform(-1.2, 1.2)
        conn.execute(
            "UPDATE indices SET level=?, change=?, change_pct=?, week52_high=?, week52_low=?, "
            "updated_at=? WHERE symbol=?",
            (round(level, 2), round(level * chg_pct / 100, 2), round(chg_pct, 2),
             round(level * rng.uniform(1.01, 1.08), 2), round(level * rng.uniform(0.75, 0.92), 2),
             ts, row["symbol"]))

    for i, (tpl, pub) in enumerate(MARKET_HEADLINES):
        conn.execute(
            "INSERT OR IGNORE INTO news(id, ticker, title, publisher, link, summary, published_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (fetcher._news_id(tpl, "market"), "", tpl, pub, "",
             "Demo market headline. Run a live news refresh for real coverage.",
             (datetime.now(timezone.utc) - timedelta(hours=i * 3 + 1)).isoformat(timespec="seconds")))

    db.set_meta(conn, "data_source", "demo")
    db.set_meta(conn, "last_price_refresh", ts)
    db.set_meta(conn, "last_detail_refresh", ts)
    db.set_meta(conn, "last_news_refresh", ts)
    conn.commit()
    scored = scoring.score_all(conn)
    print(f"Demo data seeded and {scored} stocks scored.")
