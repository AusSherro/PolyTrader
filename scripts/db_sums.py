#!/usr/bin/env python3
import sqlite3
from pprint import pprint

DB='data/trading_bot.db'
conn = sqlite3.connect(DB)
cur = conn.cursor()

print('Tables:')
cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
print([r[0] for r in cur.fetchall()])

print('\nTrades summary:')
cur.execute('SELECT COUNT(*), SUM(pnl) FROM trades')
print(cur.fetchone())

print('\nPositions summary:')
cur.execute('SELECT COUNT(*), SUM(size), SUM(avg_entry_price*size), SUM(realized_pnl) FROM positions')
print(cur.fetchone())

print('\nLast 5 trades with non-zero pnl:')
cur.execute('SELECT timestamp, market_id, token_id, position_side, price, size, pnl FROM trades WHERE pnl IS NOT NULL AND pnl != 0 ORDER BY timestamp DESC LIMIT 5')
for r in cur.fetchall():
    print(r)

print('\nDaily stats total pnl:')
cur.execute('SELECT SUM(pnl) FROM daily_stats')
print(cur.fetchone())

conn.close()