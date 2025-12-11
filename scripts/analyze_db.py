#!/usr/bin/env python3
import sqlite3
import sys
from datetime import datetime

DB = "data/trading_bot.db"

def main(db_path=DB):
    try:
        conn = sqlite3.connect(db_path)
    except Exception as e:
        print(f"Failed to open DB {db_path}: {e}")
        sys.exit(1)

    cur = conn.cursor()

    # List tables
    cur.execute("SELECT name FROM sqlite_master WHERE type='table';")
    tables = [r[0] for r in cur.fetchall()]
    print("Tables:", tables)

    # Trades summary
    try:
        cur.execute("SELECT COUNT(*), SUM(pnl) FROM trades")
        total_trades, total_pnl = cur.fetchone()
        print(f"Total trades: {total_trades}, Total P&L: {total_pnl}")
    except Exception as e:
        print("No trades table or error reading trades:", e)

    # Positions
    try:
        cur.execute("SELECT COUNT(*), SUM(size*avg_entry_price) FROM positions")
        open_count, open_value = cur.fetchone()
        print(f"Open positions: {open_count}, Open value: {open_value}")
    except Exception as e:
        print("No positions table or error reading positions:", e)

    # Recent trades
    try:
        cur.execute("SELECT timestamp, market_id, token_id, side, position_side, price, size, pnl FROM trades ORDER BY timestamp DESC LIMIT 10")
        rows = cur.fetchall()
        print("Recent trades:")
        for r in rows:
            ts, market_id, token_id, side, position_side, price, size, pnl = r
            print(f" - {ts} | {market_id} | {token_id} | {position_side} | {side} | ${price:.4f} | size={size:.4f} | pnl={pnl}")
    except Exception as e:
        print("Couldn't read recent trades:", e)

    # Daily stats
    try:
        cur.execute("SELECT date, trades, pnl, win_rate FROM daily_stats ORDER BY date DESC LIMIT 10")
        rows = cur.fetchall()
        print("Daily stats:")
        for r in rows:
            print(f" - {r[0]} | trades={r[1]} | pnl={r[2]} | win_rate={r[3]}")
    except Exception as e:
        print("Couldn't read daily_stats:", e)

    conn.close()

if __name__ == '__main__':
    path = sys.argv[1] if len(sys.argv) > 1 else DB
    main(path)
