# US Stock & Index Real-Time Database

A self-hosted, real-time database and dashboard covering US equities and major
indices. It ingests live market data from Yahoo Finance (free, no API key),
stores everything in SQLite, scores every stock 0–100, tracks Wall Street
analyst ratings and price targets, pulls the news affecting each name and the
broad market, and generates a plain-English summary for every ticker.

![Dashboard](docs/dashboard.png)

![Stock detail](docs/stock-detail.png)

## What you get

| Capability | Details |
|---|---|
| **Universe** | S&P 500 constituents out of the box (`stockdb/data/sp500.csv`), plus any ticker you add with `python -m stockdb add TICKER` |
| **Indices** | S&P 500, Dow, Nasdaq Composite, Nasdaq-100, Russell 2000, VIX |
| **Quotes** | Price, day change, open/high/low, volume — refreshed every 60 s in live mode |
| **History** | 6 months of daily bars per ticker (drives momentum scoring and sparklines) |
| **Fundamentals** | P/E (trailing/forward), PEG, P/B, P/S, EPS, dividend yield, margins, ROE, debt/equity, revenue & earnings growth, beta, 52-week range |
| **Analyst ratings** | Consensus rating (Strong Buy → Strong Sell), consensus mean, analyst count, low/mean/high price targets, buy/hold/sell breakdown, target upside % |
| **News** | Per-ticker headlines for the largest names plus market-wide news (via SPY/QQQ/DIA/IWM), deduplicated |
| **Scoring** | 0–100 composite + letter grade from four pillars: momentum (30%), quality (25%), analyst sentiment (25%), value (20%) |
| **Summaries** | Auto-generated readable summary per stock from its own data |
| **API + UI** | REST API and a live dashboard: index tiles, sortable/searchable scored stock table, sector pulse, top movers, news feed, per-stock detail drawer with chart |

## Quick start

```bash
pip install -r requirements.txt

# Option A — live market data (requires internet access to Yahoo Finance)
python -m stockdb refresh              # first full pull: prices, fundamentals, ratings, news
python -m stockdb serve --live         # dashboard at http://127.0.0.1:8000 + auto-refresh

# Option B — no network / instant demo
python -m stockdb demo                 # seed realistic synthetic data
python -m stockdb serve
```

Open **http://127.0.0.1:8000**. The UI shows a banner whenever the database
contains demo data instead of live data.

### Live refresh cadence (`serve --live`)

| Job | Default | Env override |
|---|---|---|
| Quotes + index levels | 60 s | `STOCKDB_QUOTE_REFRESH` |
| News | 15 min | `STOCKDB_NEWS_REFRESH` |
| Fundamentals + analyst ratings | 24 h | `STOCKDB_DETAIL_REFRESH` |

Scores are recomputed after every refresh cycle.

## CLI

```
python -m stockdb init                 # create DB, load S&P 500 universe + indices
python -m stockdb refresh              # full live pull (add --what prices|details|news)
python -m stockdb refresh --tickers AAPL,MSFT --what details
python -m stockdb add SOFI RIVN        # track tickers beyond the S&P 500
python -m stockdb score                # recompute composite scores
python -m stockdb summary NVDA         # print the generated summary
python -m stockdb serve [--live] [--host 0.0.0.0] [--port 8000]
```

The database is a single file, `stockdb.sqlite3` (override with `STOCKDB_PATH`),
so you can also query it directly with any SQLite client:

```sql
SELECT s.ticker, s.name, sc.total, sc.grade, r.recommendation_key, r.target_mean
FROM stocks s JOIN scores sc USING(ticker) JOIN analyst_ratings r USING(ticker)
ORDER BY sc.total DESC LIMIT 20;
```

## REST API

| Endpoint | Returns |
|---|---|
| `GET /api/status` | data source (live/demo), last refresh times, row counts |
| `GET /api/indices` | all index levels and day changes |
| `GET /api/stocks` | scored stock screener — `q`, `sector`, `sort`, `direction`, `limit`, `offset` |
| `GET /api/stocks/{ticker}` | everything for one stock: quote, fundamentals, ratings, score breakdown, summary, news, 6-month price history |
| `GET /api/news` | latest headlines (`?ticker=AAPL` to filter; blank ticker = market-wide) |
| `GET /api/movers` | top gainers and losers |
| `GET /api/sectors` | per-sector average day change and score |

## Scoring methodology

Each pillar maps observable data onto 0–100 (missing data falls back to a
neutral 50, so sparse coverage is never rewarded or punished):

- **Momentum (30%)** — 1/3/6-month returns and distance below the 52-week high
- **Quality (25%)** — profit margin, ROE, revenue growth, debt/equity
- **Analyst (25%)** — consensus recommendation mean and upside to the mean price target
- **Value (20%)** — trailing & forward P/E, PEG, price/sales

Composite ≥85 = A, ≥70 = B, ≥55 = C, ≥40 = D, else F. Weights live in
`stockdb/config.py`.

> **Disclaimer:** scores and summaries are heuristic research aids computed
> from public data. They are not investment advice.

## Expanding the universe

The bundled universe is the S&P 500 — that covers ~80% of total US market
capitalization. To track more, `python -m stockdb add T1 T2 …` or drop extra
rows into `stockdb/data/sp500.csv`. Every fetcher is fault-tolerant, so an
invalid or delisted symbol is skipped, never fatal.
