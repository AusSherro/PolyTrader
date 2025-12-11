#!/usr/bin/env python3
import sqlite3
import sys
from datetime import datetime, timedelta

DB = 'data/trading_bot.db'

def inspect_window(center_iso, minutes=5, db_path=DB):
    center = datetime.fromisoformat(center_iso)
    start = (center - timedelta(minutes=minutes)).isoformat()
    end = (center + timedelta(minutes=minutes)).isoformat()

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    print(f"Inspecting trades between {start} and {end}")
    try:
        cur.execute("SELECT timestamp, market_id, token_id, side, position_side, price, size, pnl FROM trades WHERE timestamp BETWEEN ? AND ? ORDER BY timestamp", (start, end))
        rows = cur.fetchall()
        if not rows:
            print("No trades in window.")
        else:
            for r in rows:
                print(r)
    except Exception as e:
        print('Error querying trades:', e)

    # Daily stats for that date
    date_str = center.date().isoformat()
    print('\nDaily stats for', date_str)
    try:
        cur.execute("SELECT date, trades, pnl, win_rate FROM daily_stats WHERE date = ?", (date_str,))
        row = cur.fetchone()
        print(row)
    except Exception as e:
        print('Error querying daily_stats:', e)

    conn.close()

if __name__ == '__main__':
    if len(sys.argv) < 2:
        print('Usage: inspect_cycle.py <center_timestamp_iso> [minutes]')
        sys.exit(1)
    center = sys.argv[1]
    minutes = int(sys.argv[2]) if len(sys.argv) > 2 else 5
    inspect_window(center, minutes)
