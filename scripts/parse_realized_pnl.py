#!/usr/bin/env python3
import re
from datetime import datetime

LOG='logs/trading_bot.log'
pattern = re.compile(r"^(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}).*Realized P&L: \$(?P<pnl>[-+\d\.]+)")

results = []
with open(LOG,'r',encoding='utf-8') as f:
    for line in f:
        m = pattern.search(line)
        if m:
            ts = datetime.fromisoformat(m.group('ts'))
            pnl = float(m.group('pnl'))
            results.append((ts,pnl))

for ts,pnl in results[-20:]:
    print(ts.isoformat(), pnl)

if results:
    print('\nFirst:', results[0])
    print('Last:', results[-1])
    changes = [results[i+1][1]-results[i][1] for i in range(len(results)-1)]
    print('\nTotal change from first to last:', results[-1][1]-results[0][1])
    if any(changes):
        print('Max step change:', max(changes), 'Min step change:', min(changes))
