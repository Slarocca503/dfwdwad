"""Composite 0-100 scoring engine.

Each stock gets four pillar scores plus a weighted composite:

- momentum : 1m/3m/6m price returns and distance from the 52-week high
- value    : trailing & forward P/E, PEG, price/sales vs. broad-market norms
- quality  : profit margin, return on equity, revenue growth, leverage
- analyst  : Wall Street recommendation mean and upside to mean price target

Every pillar degrades gracefully: missing inputs fall back to a neutral 50 so
a stock with sparse data is neither rewarded nor punished for the gaps.
"""
import sqlite3
from datetime import datetime, timezone

from . import config

GRADES = [(85, "A"), (70, "B"), (55, "C"), (40, "D"), (0, "F")]


def _clamp(v: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, v))


def _scale(value, worst, best) -> float | None:
    """Linearly map value onto 0-100 where `worst`->0 and `best`->100."""
    if value is None:
        return None
    if worst == best:
        return 50.0
    return _clamp((value - worst) / (best - worst) * 100.0)


def _blend(parts: list[float | None]) -> float:
    known = [p for p in parts if p is not None]
    return round(sum(known) / len(known), 1) if known else 50.0


def momentum_score(returns: dict, price, week52_high) -> float:
    parts = [
        _scale(returns.get("1m"), -15, 15),
        _scale(returns.get("3m"), -25, 25),
        _scale(returns.get("6m"), -35, 35),
    ]
    if price and week52_high:
        # 0% off the high -> 100; 40%+ below the high -> 0.
        parts.append(_scale((price / week52_high - 1) * 100, -40, 0))
    return _blend(parts)


def value_score(f: sqlite3.Row | dict | None) -> float:
    if not f:
        return 50.0
    f = dict(f)
    pe, fpe, peg, ps = f.get("pe"), f.get("forward_pe"), f.get("peg"), f.get("price_to_sales")
    parts = [
        _scale(pe, 60, 8) if pe and pe > 0 else (0.0 if pe is not None and pe < 0 else None),
        _scale(fpe, 50, 8) if fpe and fpe > 0 else None,
        _scale(peg, 4, 0.5) if peg and peg > 0 else None,
        _scale(ps, 15, 1) if ps and ps > 0 else None,
    ]
    return _blend(parts)


def quality_score(f: sqlite3.Row | dict | None) -> float:
    if not f:
        return 50.0
    f = dict(f)
    dte = f.get("debt_to_equity")
    parts = [
        _scale((f.get("profit_margin") or 0) * 100 if f.get("profit_margin") is not None else None, -5, 30),
        _scale((f.get("roe") or 0) * 100 if f.get("roe") is not None else None, 0, 35),
        _scale((f.get("revenue_growth") or 0) * 100 if f.get("revenue_growth") is not None else None, -10, 25),
        _scale(dte, 300, 0) if dte is not None else None,
    ]
    return _blend(parts)


def analyst_score(r: sqlite3.Row | dict | None, price) -> float:
    if not r:
        return 50.0
    r = dict(r)
    parts = []
    mean = r.get("recommendation_mean")
    if mean:
        parts.append(_scale(mean, 5, 1))  # 1 = strong buy .. 5 = strong sell
    if price and r.get("target_mean"):
        upside = (r["target_mean"] / price - 1) * 100
        parts.append(_scale(upside, -20, 30))
    return _blend(parts)


def grade_for(total: float) -> str:
    for cutoff, letter in GRADES:
        if total >= cutoff:
            return letter
    return "F"


def compute_returns(conn: sqlite3.Connection, ticker: str) -> dict:
    """Trailing percent returns over ~1m/3m/6m from stored daily closes."""
    rows = conn.execute(
        "SELECT close FROM price_history WHERE ticker=? ORDER BY date DESC LIMIT 130",
        (ticker,),
    ).fetchall()
    closes = [r["close"] for r in rows if r["close"]]
    out = {}
    for label, days in (("1m", 21), ("3m", 63), ("6m", 126)):
        if len(closes) > days and closes[days]:
            out[label] = (closes[0] / closes[days] - 1) * 100
    return out


def score_all(conn: sqlite3.Connection) -> int:
    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    w = config.SCORE_WEIGHTS
    count = 0
    for stock in conn.execute("SELECT ticker FROM stocks").fetchall():
        t = stock["ticker"]
        quote = conn.execute("SELECT * FROM quotes WHERE ticker=?", (t,)).fetchone()
        fund = conn.execute("SELECT * FROM fundamentals WHERE ticker=?", (t,)).fetchone()
        rating = conn.execute("SELECT * FROM analyst_ratings WHERE ticker=?", (t,)).fetchone()
        price = quote["price"] if quote else None
        wk_high = fund["week52_high"] if fund else None

        m = momentum_score(compute_returns(conn, t), price, wk_high)
        v = value_score(fund)
        q = quality_score(fund)
        a = analyst_score(rating, price)
        total = round(m * w["momentum"] + v * w["value"] + q * w["quality"] + a * w["analyst"], 1)

        conn.execute(
            "INSERT INTO scores(ticker, total, momentum, value, quality, analyst, grade, "
            "updated_at) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(ticker) DO UPDATE SET "
            "total=excluded.total, momentum=excluded.momentum, value=excluded.value, "
            "quality=excluded.quality, analyst=excluded.analyst, grade=excluded.grade, "
            "updated_at=excluded.updated_at",
            (t, total, m, v, q, a, grade_for(total), ts),
        )
        count += 1
    conn.commit()
    return count
