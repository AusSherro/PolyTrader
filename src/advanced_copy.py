"""
Advanced Copy Trading with Position Tracking
Enhanced copy trading system with accurate position tracking and risk management
Inspired by vladmeer/polymarket-copy-trading-bot
"""
import asyncio
import aiohttp
from datetime import datetime, timezone, timedelta
from typing import Optional
from dataclasses import dataclass, field
from loguru import logger
import json
import sqlite3
from pathlib import Path

from .config import settings


@dataclass
class TrackedPosition:
    """Enhanced position tracking with actual shares bought"""
    id: str
    trader_address: str
    market_id: str
    token_id: str
    outcome: str
    
    # What we bought (tracking actual execution)
    my_bought_size: float = 0.0  # Total tokens we bought
    my_avg_price: float = 0.0    # Our average entry price
    my_invested: float = 0.0      # Total USD invested
    
    # What the trader has
    trader_size: float = 0.0
    trader_avg_price: float = 0.0
    
    # Current state
    current_price: float = 0.0
    unrealized_pnl: float = 0.0
    realized_pnl: float = 0.0
    
    # Metadata
    opened_at: str = ""
    last_updated: str = ""
    closed: bool = False
    
    def update_pnl(self, current_price: float):
        """Update unrealized PnL based on current price"""
        self.current_price = current_price
        current_value = self.my_bought_size * current_price
        self.unrealized_pnl = current_value - self.my_invested


@dataclass
class AggregatedTrade:
    """Aggregated trade combining multiple small trades"""
    token_id: str
    side: str  # BUY or SELL
    total_size: float = 0.0
    avg_price: float = 0.0
    trade_count: int = 0
    traders: list = field(default_factory=list)
    
    def add_trade(self, size: float, price: float, trader: str):
        """Add a trade to the aggregation"""
        old_total = self.total_size
        self.total_size += size
        
        if self.total_size > 0:
            # Weighted average price
            self.avg_price = (
                (old_total * self.avg_price) + (size * price)
            ) / self.total_size
        
        self.trade_count += 1
        self.traders.append({
            "address": trader,
            "size": size,
            "price": price
        })


class CopyStrategyEngine:
    """
    Advanced copy trading strategy engine
    Supports PERCENTAGE, FIXED, and ADAPTIVE strategies
    """
    
    PERCENTAGE = "PERCENTAGE"
    FIXED = "FIXED"
    ADAPTIVE = "ADAPTIVE"
    
    def __init__(
        self,
        strategy: str = "PERCENTAGE",
        copy_size: float = 10.0,  # % for PERCENTAGE, $ for FIXED
        min_order: float = 1.0,
        max_order: float = 100.0,
        balance: float = 1000.0,
        adaptive_tiers: list = None,
        slippage_limit: float = 0.05,  # 5% max slippage
    ):
        self.strategy = strategy
        self.copy_size = copy_size
        self.min_order = min_order
        self.max_order = max_order
        self.balance = balance
        self.slippage_limit = slippage_limit
        
        self.adaptive_tiers = adaptive_tiers or [
            {"min": 0, "max": 50, "multiplier": 2.0},
            {"min": 50, "max": 200, "multiplier": 1.5},
            {"min": 200, "max": 1000, "multiplier": 1.0},
            {"min": 1000, "max": float('inf'), "multiplier": 0.5},
        ]
    
    def calculate_order_size(
        self,
        trader_size: float,
        trader_price: float,
        current_price: float
    ) -> tuple[float, str]:
        """
        Calculate order size based on strategy
        Returns (size, reason) - reason explains if order is modified/rejected
        """
        # Check slippage
        if trader_price > 0:
            slippage = abs(current_price - trader_price) / trader_price
            if slippage > self.slippage_limit:
                return 0.0, f"Slippage too high: {slippage*100:.1f}%"
        
        # Calculate base size based on strategy
        if self.strategy == self.PERCENTAGE:
            order_size = trader_size * (self.copy_size / 100)
            
        elif self.strategy == self.FIXED:
            order_size = self.copy_size
            
        elif self.strategy == self.ADAPTIVE:
            # Find the appropriate tier
            multiplier = 1.0
            for tier in self.adaptive_tiers:
                if tier["min"] <= trader_size < tier["max"]:
                    multiplier = tier["multiplier"]
                    break
            order_size = trader_size * (self.copy_size / 100) * multiplier
            
        else:
            order_size = self.min_order
        
        # Apply limits
        reason = "OK"
        
        if order_size < self.min_order:
            order_size = 0.0
            reason = f"Below minimum order size (${self.min_order})"
        elif order_size > self.max_order:
            order_size = self.max_order
            reason = f"Capped at max order (${self.max_order})"
        
        # Check balance
        if order_size > self.balance * 0.95:
            if self.balance * 0.95 >= self.min_order:
                order_size = self.balance * 0.95
                reason = f"Reduced to 95% of balance (${order_size:.2f})"
            else:
                order_size = 0.0
                reason = "Insufficient balance"
        
        return round(order_size, 2), reason
    
    def update_balance(self, amount: float):
        """Update available balance after trade"""
        self.balance += amount


class StalePositionManager:
    """
    Manages stale positions - closes positions when tracked traders have exited
    """
    
    def __init__(self, db_path: str = None):
        self.db_path = db_path or settings.data_dir / "trading_bot.db"
        self._ensure_tables()
    
    def _ensure_tables(self):
        """Create necessary tables if they don't exist"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS tracked_positions (
                id TEXT PRIMARY KEY,
                trader_address TEXT,
                market_id TEXT,
                token_id TEXT,
                outcome TEXT,
                my_bought_size REAL,
                my_avg_price REAL,
                my_invested REAL,
                trader_size REAL,
                trader_avg_price REAL,
                current_price REAL,
                unrealized_pnl REAL,
                realized_pnl REAL,
                opened_at TEXT,
                last_updated TEXT,
                closed INTEGER DEFAULT 0
            )
        """)
        
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS trade_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                position_id TEXT,
                trader_address TEXT,
                side TEXT,
                size REAL,
                price REAL,
                usdc_value REAL,
                timestamp TEXT,
                reason TEXT
            )
        """)
        
        conn.commit()
        conn.close()
    
    def save_position(self, position: TrackedPosition):
        """Save or update a tracked position"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute("""
            INSERT OR REPLACE INTO tracked_positions 
            (id, trader_address, market_id, token_id, outcome,
             my_bought_size, my_avg_price, my_invested,
             trader_size, trader_avg_price, current_price,
             unrealized_pnl, realized_pnl, opened_at, last_updated, closed)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            position.id, position.trader_address, position.market_id,
            position.token_id, position.outcome, position.my_bought_size,
            position.my_avg_price, position.my_invested, position.trader_size,
            position.trader_avg_price, position.current_price,
            position.unrealized_pnl, position.realized_pnl,
            position.opened_at, position.last_updated, int(position.closed)
        ))
        
        conn.commit()
        conn.close()
    
    def get_open_positions(self, trader_address: str = None) -> list[TrackedPosition]:
        """Get all open positions, optionally filtered by trader"""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        if trader_address:
            cursor.execute(
                "SELECT * FROM tracked_positions WHERE closed = 0 AND trader_address = ?",
                (trader_address,)
            )
        else:
            cursor.execute("SELECT * FROM tracked_positions WHERE closed = 0")
        
        positions = []
        for row in cursor.fetchall():
            pos = TrackedPosition(
                id=row["id"],
                trader_address=row["trader_address"],
                market_id=row["market_id"],
                token_id=row["token_id"],
                outcome=row["outcome"],
                my_bought_size=row["my_bought_size"],
                my_avg_price=row["my_avg_price"],
                my_invested=row["my_invested"],
                trader_size=row["trader_size"],
                trader_avg_price=row["trader_avg_price"],
                current_price=row["current_price"],
                unrealized_pnl=row["unrealized_pnl"],
                realized_pnl=row["realized_pnl"],
                opened_at=row["opened_at"],
                last_updated=row["last_updated"],
                closed=bool(row["closed"])
            )
            positions.append(pos)
        
        conn.close()
        return positions
    
    def record_trade(
        self,
        position_id: str,
        trader_address: str,
        side: str,
        size: float,
        price: float,
        usdc_value: float,
        reason: str = ""
    ):
        """Record a trade in history"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute("""
            INSERT INTO trade_history 
            (position_id, trader_address, side, size, price, usdc_value, timestamp, reason)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            position_id, trader_address, side, size, price, usdc_value,
            datetime.now(timezone.utc).isoformat(), reason
        ))
        
        conn.commit()
        conn.close()
    
    async def check_trader_exited(
        self, 
        trader_address: str, 
        token_id: str,
        session: aiohttp.ClientSession
    ) -> bool:
        """Check if trader has exited a position"""
        try:
            async with session.get(
                f"https://data-api.polymarket.com/positions",
                params={"user": trader_address},
                headers={"User-Agent": "Mozilla/5.0"}
            ) as response:
                if response.status == 200:
                    positions = await response.json()
                    
                    # Check if trader still has this position
                    for pos in positions:
                        if pos.get("asset") == token_id and pos.get("size", 0) > 0.01:
                            return False
                    
                    # Trader doesn't have this position anymore
                    return True
        except Exception as e:
            logger.debug(f"Error checking trader position: {e}")
        
        return False
    
    async def find_stale_positions(
        self,
        session: aiohttp.ClientSession
    ) -> list[TrackedPosition]:
        """Find positions where the tracked trader has exited"""
        stale = []
        open_positions = self.get_open_positions()
        
        logger.info(f"🔍 Checking {len(open_positions)} open positions for stale exits...")
        
        for position in open_positions:
            exited = await self.check_trader_exited(
                position.trader_address,
                position.token_id,
                session
            )
            
            if exited:
                logger.info(
                    f"📤 Trader {position.trader_address[:10]}... exited "
                    f"{position.outcome} - marking position as stale"
                )
                stale.append(position)
            
            await asyncio.sleep(0.1)
        
        if stale:
            logger.info(f"Found {len(stale)} stale positions to close")
        
        return stale
    
    def close_position(
        self,
        position: TrackedPosition,
        exit_price: float,
        exit_value: float
    ):
        """Mark a position as closed and record the exit"""
        position.closed = True
        position.realized_pnl = exit_value - position.my_invested
        position.last_updated = datetime.now(timezone.utc).isoformat()
        
        self.save_position(position)
        self.record_trade(
            position.id,
            position.trader_address,
            "SELL",
            position.my_bought_size,
            exit_price,
            exit_value,
            "Trader exited - stale position closed"
        )


class TradeAggregator:
    """
    Aggregates multiple small trades into larger, more efficient orders
    """
    
    def __init__(
        self,
        aggregation_window: int = 60,  # seconds
        min_aggregate_size: float = 5.0,  # minimum $ to aggregate
    ):
        self.aggregation_window = aggregation_window
        self.min_aggregate_size = min_aggregate_size
        self.pending_trades: dict[str, AggregatedTrade] = {}  # token_id:side -> trade
        self.last_flush: datetime = datetime.now(timezone.utc)
    
    def add_trade(
        self,
        token_id: str,
        side: str,
        size: float,
        price: float,
        trader: str
    ) -> Optional[AggregatedTrade]:
        """
        Add a trade to the aggregation buffer
        Returns AggregatedTrade if threshold reached, else None
        """
        key = f"{token_id}:{side}"
        
        if key not in self.pending_trades:
            self.pending_trades[key] = AggregatedTrade(
                token_id=token_id,
                side=side
            )
        
        self.pending_trades[key].add_trade(size, price, trader)
        
        # Check if we should flush this trade
        agg = self.pending_trades[key]
        if agg.total_size >= self.min_aggregate_size:
            del self.pending_trades[key]
            return agg
        
        return None
    
    def flush_all(self) -> list[AggregatedTrade]:
        """Flush all pending trades regardless of size"""
        trades = []
        
        for key, agg in self.pending_trades.items():
            if agg.total_size > 0:
                trades.append(agg)
        
        self.pending_trades.clear()
        self.last_flush = datetime.now(timezone.utc)
        
        return trades
    
    def should_flush(self) -> bool:
        """Check if we should flush based on time"""
        elapsed = (datetime.now(timezone.utc) - self.last_flush).total_seconds()
        return elapsed >= self.aggregation_window


class AdvancedCopyTrader:
    """
    Advanced copy trading system combining all enhanced features
    """
    
    def __init__(
        self,
        strategy: str = "PERCENTAGE",
        copy_size: float = 10.0,
        balance: float = 1000.0,
        paper_trading: bool = True,
    ):
        self.strategy_engine = CopyStrategyEngine(
            strategy=strategy,
            copy_size=copy_size,
            balance=balance
        )
        self.position_manager = StalePositionManager()
        self.aggregator = TradeAggregator()
        self.paper_trading = paper_trading
        
        self._session: Optional[aiohttp.ClientSession] = None
        self.tracked_traders: set[str] = set()
        self.last_activity_timestamps: dict[str, int] = {}
    
    async def __aenter__(self):
        timeout = aiohttp.ClientTimeout(total=30)
        self._session = aiohttp.ClientSession(timeout=timeout)
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self._session:
            await self._session.close()
    
    def add_trader(self, address: str):
        """Add a trader to track"""
        self.tracked_traders.add(address.lower())
        logger.info(f"📌 Now tracking trader: {address[:10]}...")
    
    def remove_trader(self, address: str):
        """Remove a trader from tracking"""
        self.tracked_traders.discard(address.lower())
        logger.info(f"🗑️ Stopped tracking trader: {address[:10]}...")
    
    async def fetch_trader_activity(
        self, 
        trader_address: str,
        since_timestamp: int = None
    ) -> list[dict]:
        """Fetch recent activity for a trader"""
        if since_timestamp is None:
            # Default to last activity or 1 hour ago
            since_timestamp = self.last_activity_timestamps.get(
                trader_address,
                int((datetime.now(timezone.utc) - timedelta(hours=1)).timestamp())
            )
        
        try:
            async with self._session.get(
                f"https://data-api.polymarket.com/activity",
                params={
                    "user": trader_address,
                    "type": "TRADE",
                    "limit": 100
                },
                headers={"User-Agent": "Mozilla/5.0"}
            ) as response:
                if response.status == 200:
                    activities = await response.json()
                    
                    # Filter new activities only
                    new_activities = [
                        a for a in activities 
                        if a.get("timestamp", 0) > since_timestamp
                    ]
                    
                    # Update last timestamp
                    if new_activities:
                        max_ts = max(a.get("timestamp", 0) for a in new_activities)
                        self.last_activity_timestamps[trader_address] = max_ts
                    
                    return sorted(new_activities, key=lambda x: x.get("timestamp", 0))
        except Exception as e:
            logger.debug(f"Error fetching activity: {e}")
        
        return []
    
    async def process_trade(self, trade: dict, trader_address: str):
        """Process a single trade from a tracked trader"""
        side = trade.get("side", "BUY")
        asset = trade.get("asset", "")
        outcome = trade.get("outcome", "")
        price = trade.get("price", 0.5)
        trader_size = trade.get("usdcSize", 0)
        market = trade.get("market", "")
        
        # Calculate our order size
        order_size, reason = self.strategy_engine.calculate_order_size(
            trader_size=trader_size,
            trader_price=price,
            current_price=price  # In real mode, fetch current price
        )
        
        if order_size <= 0:
            logger.debug(f"Skipping trade: {reason}")
            return
        
        # Add to aggregator
        aggregated = self.aggregator.add_trade(
            token_id=asset,
            side=side,
            size=order_size,
            price=price,
            trader=trader_address
        )
        
        # Execute if aggregated
        if aggregated:
            await self._execute_aggregated_trade(aggregated, market, outcome)
    
    async def _execute_aggregated_trade(
        self, 
        trade: AggregatedTrade, 
        market: str,
        outcome: str
    ):
        """Execute an aggregated trade"""
        position_id = f"{trade.token_id}:{trade.side}:{datetime.now(timezone.utc).timestamp()}"
        
        if self.paper_trading:
            logger.info(
                f"📝 [PAPER] {'BUY' if trade.side == 'BUY' else 'SELL'} "
                f"${trade.total_size:.2f} of {outcome} @ {trade.avg_price:.4f} "
                f"(aggregated {trade.trade_count} trades from {len(trade.traders)} traders)"
            )
            
            # Update balance
            if trade.side == "BUY":
                self.strategy_engine.update_balance(-trade.total_size)
            else:
                self.strategy_engine.update_balance(trade.total_size)
        else:
            # Real trading - would use CLOB API
            logger.info(
                f"🔥 [LIVE] {'BUY' if trade.side == 'BUY' else 'SELL'} "
                f"${trade.total_size:.2f} of {outcome}"
            )
            # TODO: Implement actual CLOB order execution
        
        # Record in position manager
        for t in trade.traders:
            self.position_manager.record_trade(
                position_id=position_id,
                trader_address=t["address"],
                side=trade.side,
                size=t["size"],
                price=t["price"],
                usdc_value=t["size"],
                reason=f"Copy trade (aggregated)"
            )
    
    async def run_monitoring_cycle(self):
        """Run a single monitoring cycle"""
        if not self.tracked_traders:
            logger.warning("No traders being tracked")
            return
        
        logger.debug(f"📡 Monitoring {len(self.tracked_traders)} traders...")
        
        # Fetch activity for all traders
        all_trades = []
        for trader in self.tracked_traders:
            trades = await self.fetch_trader_activity(trader)
            for t in trades:
                t["_trader"] = trader
            all_trades.extend(trades)
            await asyncio.sleep(0.2)
        
        # Sort by timestamp
        all_trades.sort(key=lambda x: x.get("timestamp", 0))
        
        # Process each trade
        for trade in all_trades:
            await self.process_trade(trade, trade.get("_trader", ""))
        
        # Check for time-based flush
        if self.aggregator.should_flush():
            pending = self.aggregator.flush_all()
            for agg in pending:
                await self._execute_aggregated_trade(agg, "", "")
        
        # Check for stale positions
        stale_positions = await self.position_manager.find_stale_positions(self._session)
        
        for position in stale_positions:
            if self.paper_trading:
                # Simulate closing
                exit_value = position.my_bought_size * position.current_price
                self.position_manager.close_position(
                    position, position.current_price, exit_value
                )
                logger.info(
                    f"📤 [PAPER] Closed stale position: {position.outcome} "
                    f"PnL: ${position.realized_pnl:+.2f}"
                )
            else:
                # TODO: Execute real sell order
                pass
    
    async def run_continuous(self, interval_seconds: int = 5):
        """Run continuous copy trading"""
        logger.info(f"""
╔══════════════════════════════════════════════════════════════╗
║            ADVANCED COPY TRADER STARTED                      ║
║━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━║
║  Mode:         {'PAPER' if self.paper_trading else 'LIVE':15s}                          ║
║  Strategy:     {self.strategy_engine.strategy:15s}                          ║
║  Copy Size:    {self.strategy_engine.copy_size}{'%' if self.strategy_engine.strategy == 'PERCENTAGE' else '$':14s}                          ║
║  Balance:      ${self.strategy_engine.balance:<14.2f}                        ║
║  Tracking:     {len(self.tracked_traders)} traders                                     ║
╚══════════════════════════════════════════════════════════════╝
""")
        
        while True:
            try:
                await self.run_monitoring_cycle()
            except Exception as e:
                logger.error(f"Error in monitoring cycle: {e}")
            
            await asyncio.sleep(interval_seconds)


async def demo_copy_trader():
    """Demo of the advanced copy trader"""
    async with AdvancedCopyTrader(
        strategy="ADAPTIVE",
        copy_size=10.0,
        balance=1000.0,
        paper_trading=True
    ) as trader:
        # Add some known profitable traders
        trader.add_trader("0x7c3db723f1d4d8cb9c550095203b686cb11e5c6b")
        trader.add_trader("0x6bab41a0dc40d6dd4c1a915b8c01969479fd1292")
        
        # Run a few cycles
        for i in range(3):
            logger.info(f"\n--- Cycle {i+1} ---")
            await trader.run_monitoring_cycle()
            await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(demo_copy_trader())
