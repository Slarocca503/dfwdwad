"""Plain-English per-stock summaries generated from stored data."""
import sqlite3

REC_LABELS = {
    "strong_buy": "Strong Buy", "buy": "Buy", "hold": "Hold",
    "underperform": "Underperform", "sell": "Sell", "strong_sell": "Strong Sell",
    "none": None,
}

PILLAR_ADJECTIVES = [(75, "strong"), (55, "solid"), (40, "middling"), (0, "weak")]


def _adj(score) -> str:
    for cutoff, word in PILLAR_ADJECTIVES:
        if score is not None and score >= cutoff:
            return word
    return "weak"


def _fmt_cap(cap) -> str | None:
    if not cap:
        return None
    for div, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if cap >= div:
            return f"${cap / div:.2f}{unit}"
    return f"${cap:,.0f}"


def summarize(stock: dict, quote: dict | None, fund: dict | None,
              rating: dict | None, score: dict | None) -> str:
    """Build a readable multi-sentence summary from whatever data exists."""
    parts = []
    name, ticker = stock.get("name") or stock["ticker"], stock["ticker"]
    sector = stock.get("sector")
    cap = _fmt_cap(stock.get("market_cap"))
    intro = f"{name} ({ticker})"
    if sector:
        article = "an" if sector[0].upper() in "AEIOU" else "a"
        intro += f" is {article} {sector} company"
        if cap:
            intro += f" with a market cap of {cap}"
    elif cap:
        intro += f" has a market cap of {cap}"
    parts.append(intro + ".")

    if quote and quote.get("price") is not None:
        s = f"The stock trades at ${quote['price']:,.2f}"
        if quote.get("change_pct") is not None:
            s += f", {'up' if quote['change_pct'] >= 0 else 'down'} {abs(quote['change_pct']):.2f}% on the day"
        if fund and fund.get("week52_high") and quote["price"]:
            off = (1 - quote["price"] / fund["week52_high"]) * 100
            if off > 1:
                s += f" and {off:.0f}% below its 52-week high of ${fund['week52_high']:,.2f}"
            else:
                s += ", near its 52-week high"
        parts.append(s + ".")

    if fund:
        bits = []
        if fund.get("pe") and fund["pe"] > 0:
            bits.append(f"a trailing P/E of {fund['pe']:.1f}")
        if fund.get("profit_margin") is not None:
            bits.append(f"a {fund['profit_margin'] * 100:.1f}% profit margin")
        if fund.get("revenue_growth") is not None:
            g = fund["revenue_growth"] * 100
            bits.append(f"revenue {'growth' if g >= 0 else 'decline'} of {abs(g):.1f}%")
        if fund.get("dividend_yield"):
            # dividend_yield is stored in percent (matching yfinance >= 0.2.50)
            bits.append(f"a {fund['dividend_yield']:.2f}% dividend yield")
        if bits:
            parts.append("Fundamentals show " + ", ".join(bits) + ".")

    if rating and (rating.get("recommendation_key") or rating.get("target_mean")):
        label = REC_LABELS.get(rating.get("recommendation_key"),
                               (rating.get("recommendation_key") or "").title() or None)
        s = ""
        if label:
            s = f"Wall Street's consensus rating is {label}"
            if rating.get("num_analysts"):
                s += f" across {rating['num_analysts']} analysts"
        if rating.get("target_mean"):
            tgt = f"the mean price target is ${rating['target_mean']:,.2f}"
            if quote and quote.get("price"):
                upside = (rating["target_mean"] / quote["price"] - 1) * 100
                tgt += f" ({upside:+.1f}% vs. the current price)"
            s = (s + "; " + tgt) if s else tgt[0].upper() + tgt[1:]
        parts.append(s + ".")

    if score and score.get("total") is not None:
        pillars = sorted(
            [("momentum", score.get("momentum")), ("value", score.get("value")),
             ("quality", score.get("quality")), ("analyst sentiment", score.get("analyst"))],
            key=lambda kv: -(kv[1] or 0),
        )
        best, worst = pillars[0], pillars[-1]
        parts.append(
            f"Composite score: {score['total']:.0f}/100 (grade {score.get('grade', '?')}), "
            f"led by {_adj(best[1])} {best[0]} ({best[1]:.0f}) with "
            f"{_adj(worst[1])} {worst[0]} ({worst[1]:.0f}) the laggard."
        )
    return " ".join(parts)


def summary_for(conn: sqlite3.Connection, ticker: str) -> str | None:
    stock = conn.execute("SELECT * FROM stocks WHERE ticker=?", (ticker,)).fetchone()
    if not stock:
        return None
    row = lambda table: conn.execute(f"SELECT * FROM {table} WHERE ticker=?", (ticker,)).fetchone()  # noqa: E731
    to_d = lambda r: dict(r) if r else None  # noqa: E731
    return summarize(dict(stock), to_d(row("quotes")), to_d(row("fundamentals")),
                     to_d(row("analyst_ratings")), to_d(row("scores")))
