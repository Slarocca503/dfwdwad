"""Command-line interface.

Usage:
    python -m stockdb init                    # create DB and load the S&P 500 universe
    python -m stockdb demo                    # seed realistic offline demo data
    python -m stockdb refresh [--what all|prices|details|news] [--tickers AAPL,MSFT]
    python -m stockdb score                   # recompute all composite scores
    python -m stockdb add TICKER [TICKER...]  # track extra tickers
    python -m stockdb summary TICKER          # print the generated stock summary
    python -m stockdb serve [--host H] [--port P] [--live]
"""
import argparse
import logging
import sys

from . import db, scoring

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="stockdb", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="create the database and load the ticker universe")
    sub.add_parser("demo", help="seed offline demo data (no network needed)")
    sub.add_parser("score", help="recompute composite scores")

    p_refresh = sub.add_parser("refresh", help="pull live data from Yahoo Finance")
    p_refresh.add_argument("--what", choices=["all", "prices", "details", "news"], default="all")
    p_refresh.add_argument("--tickers", help="comma-separated subset to refresh")

    p_add = sub.add_parser("add", help="track additional tickers")
    p_add.add_argument("tickers", nargs="+")

    p_summary = sub.add_parser("summary", help="print the generated summary for a ticker")
    p_summary.add_argument("ticker")

    p_serve = sub.add_parser("serve", help="run the API + dashboard")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8000)
    p_serve.add_argument("--live", action="store_true",
                         help="run the background live-refresh scheduler")

    args = parser.parse_args(argv)
    conn = db.connect()
    db.init_db(conn)

    if args.cmd == "init":
        from . import fetcher
        fetcher.load_universe(conn)

    elif args.cmd == "demo":
        from . import demo
        demo.seed(conn)

    elif args.cmd == "score":
        print(f"scored {scoring.score_all(conn)} stocks")

    elif args.cmd == "add":
        from . import fetcher
        fetcher.add_tickers(conn, args.tickers)
        print(f"tracking {', '.join(t.upper() for t in args.tickers)}")

    elif args.cmd == "summary":
        from . import summarize
        text = summarize.summary_for(conn, args.ticker.upper())
        if text is None:
            sys.exit(f"unknown ticker {args.ticker.upper()} — try `python -m stockdb add`")
        print(text)

    elif args.cmd == "refresh":
        from . import fetcher
        if not fetcher.all_tickers(conn):
            fetcher.load_universe(conn)
        subset = [t.strip().upper() for t in args.tickers.split(",")] if args.tickers else None
        if args.what in ("all", "prices"):
            fetcher.refresh_prices(conn)
        if args.what in ("all", "details"):
            fetcher.refresh_details(conn, subset)
            fetcher.refresh_rating_breakdown(conn, subset or None)
        if args.what in ("all", "news"):
            fetcher.refresh_news(conn)
        print(f"scored {scoring.score_all(conn)} stocks")

    elif args.cmd == "serve":
        import os
        import uvicorn
        if args.live:
            os.environ["STOCKDB_LIVE"] = "1"
        conn.close()
        uvicorn.run("stockdb.api:app", host=args.host, port=args.port, log_level="info")
        return

    conn.close()


if __name__ == "__main__":
    main()
