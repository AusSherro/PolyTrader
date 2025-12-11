"""
Auto Trading and Position Control Module
Executes trades via Polymarket API and manages positions
"""
import asyncio
from datetime import datetime, timedelta
from typing import Optional
from dataclasses import dataclass, field
from enum import Enum
import sqlite3
import json
from loguru import logger

from py_clob_client.client import ClobClient
from py_clob_client.clob_types import (
    OrderArgs, 
    OrderType, 
    MarketOrderArgs,
    OpenOrderParams,
)
from py_clob_client.order_builder.constants import BUY, SELL

from .config import settings, TradingMode
from .signal_sweep import MarketData, MarketSignal
from .evaluator import ModelPrediction


class PositionSide(str, Enum):
    YES = "YES"
    NO = "NO"


class OrderStatus(str, Enum):
    PENDING = "pending"
    FILLED = "filled"
    PARTIALLY_FILLED = "partially_filled"
    CANCELLED = "cancelled"
    REJECTED = "rejected"


@dataclass
class Position:
    """Represents a position in a market"""
    market_id: str
    token_id: str
    side: PositionSide
    size: float  # Number of shares
    avg_entry_price: float
    current_price: float = 0.0
    unrealized_pnl: float = 0.0
    realized_pnl: float = 0.0
    opened_at: datetime = field(default_factory=datetime.utcnow)
    last_updated: datetime = field(default_factory=datetime.utcnow)


@dataclass
class Order:
    """Represents an order"""
    id: str
    market_id: str
    token_id: str
    side: str  # BUY or SELL
    position_side: PositionSide  # YES or NO
    price: float
    size: float
    order_type: str
    status: OrderStatus
    filled_size: float = 0.0
    avg_fill_price: float = 0.0
    created_at: datetime = field(default_factory=datetime.utcnow)


@dataclass
class TradeDecision:
    """A trading decision from the bot"""
    market_id: str
    token_id: str
    action: str  # "open_long", "open_short", "close", "add", "reduce"
    side: PositionSide
    size: float
    price: float
    reason: str
    prediction: ModelPrediction
    signal: MarketSignal


class PositionManager:
    """Manages all open positions and calculates P&L"""
    
    def __init__(self, db_path: str = None):
        self.positions: dict[str, Position] = {}  # token_id -> Position
        self.orders: dict[str, Order] = {}  # order_id -> Order
        self.total_pnl: float = 0.0
        self.daily_trades: int = 0
        self.last_trade_date: datetime = datetime.utcnow().date()
        
        # Database for persistence
        self.db_path = db_path or settings.database_path
        self._init_db()
    
    def _init_db(self):
        """Initialize SQLite database"""
        import os
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS positions (
                token_id TEXT PRIMARY KEY,
                market_id TEXT,
                side TEXT,
                size REAL,
                avg_entry_price REAL,
                realized_pnl REAL,
                opened_at TEXT,
                last_updated TEXT
            )
        """)
        
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id TEXT,
                market_id TEXT,
                token_id TEXT,
                side TEXT,
                position_side TEXT,
                price REAL,
                size REAL,
                pnl REAL,
                timestamp TEXT
            )
        """)
        
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS daily_stats (
                date TEXT PRIMARY KEY,
                trades INTEGER,
                pnl REAL,
                win_rate REAL
            )
        """)
        
        # Meta table for persistent state like total_pnl
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value REAL
            )
        """)
        
        conn.commit()
        conn.close()
        
        self._load_positions()
        self._load_total_pnl()
    
    def _load_positions(self):
        """Load positions from database"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # Use COALESCE to handle NULL values
        cursor.execute("""
            SELECT token_id, market_id, side, size, avg_entry_price, 
                   COALESCE(realized_pnl, 0.0) as realized_pnl, opened_at, last_updated 
            FROM positions WHERE size > 0
        """)
        rows = cursor.fetchall()
        
        for row in rows:
            token_id, market_id, side, size, avg_price, realized_pnl, opened_at, last_updated = row
            self.positions[token_id] = Position(
                market_id=market_id,
                token_id=token_id,
                side=PositionSide(side),
                size=float(size) if size is not None else 0.0,
                avg_entry_price=float(avg_price) if avg_price is not None else 0.0,
                realized_pnl=float(realized_pnl) if realized_pnl is not None else 0.0,
                opened_at=datetime.fromisoformat(opened_at),
                last_updated=datetime.fromisoformat(last_updated),
            )
        
        conn.close()
        logger.info(f"Loaded {len(self.positions)} open positions")
    
    def _load_total_pnl(self):
        """Load total_pnl from meta table"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute("SELECT value FROM meta WHERE key = 'total_pnl'")
        row = cursor.fetchone()
        
        if row and row[0] is not None:
            self.total_pnl = float(row[0])
            logger.info(f"Restored total_pnl: ${self.total_pnl:.2f}")
        else:
            # Fallback: calculate from trades if no meta record
            cursor.execute("SELECT COALESCE(SUM(COALESCE(pnl, 0.0)), 0.0) FROM trades")
            trade_sum = cursor.fetchone()[0]
            self.total_pnl = float(trade_sum) if trade_sum is not None else 0.0
            logger.info(f"Calculated total_pnl from trades: ${self.total_pnl:.2f}")
            self._save_total_pnl()  # Persist for next time
        
        conn.close()
    
    def _save_total_pnl(self):
        """Persist total_pnl to meta table"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute("""
            INSERT OR REPLACE INTO meta (key, value) VALUES ('total_pnl', ?)
        """, (self.total_pnl,))
        
        conn.commit()
        conn.close()
    
    def _save_position(self, position: Position):
        """Save position to database"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute("""
            INSERT OR REPLACE INTO positions 
            (token_id, market_id, side, size, avg_entry_price, realized_pnl, opened_at, last_updated)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            position.token_id,
            position.market_id,
            position.side.value,
            position.size,
            position.avg_entry_price,
            position.realized_pnl,
            position.opened_at.isoformat(),
            position.last_updated.isoformat(),
        ))
        
        conn.commit()
        conn.close()
    
    def _record_trade(self, order: Order, pnl: float = 0.0):
        """Record trade to database"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute("""
            INSERT INTO trades 
            (order_id, market_id, token_id, side, position_side, price, size, pnl, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            order.id,
            order.market_id,
            order.token_id,
            order.side,
            order.position_side.value,
            order.avg_fill_price,
            order.filled_size,
            pnl,
            datetime.utcnow().isoformat(),
        ))
        
        conn.commit()
        conn.close()
    
    def add_position(
        self, 
        market_id: str,
        token_id: str, 
        side: PositionSide, 
        size: float, 
        price: float
    ):
        """Add or update a position"""
        if token_id in self.positions:
            pos = self.positions[token_id]
            # Average in the new position
            total_cost = pos.size * pos.avg_entry_price + size * price
            pos.size += size
            pos.avg_entry_price = total_cost / pos.size
            pos.last_updated = datetime.utcnow()
        else:
            pos = Position(
                market_id=market_id,
                token_id=token_id,
                side=side,
                size=size,
                avg_entry_price=price,
            )
            self.positions[token_id] = pos
        
        self._save_position(pos)
        logger.info(f"Position updated: {side.value} {size} @ {price} (Total: {pos.size})")
    
    def reduce_position(self, token_id: str, size: float, price: float) -> float:
        """Reduce a position and return realized P&L"""
        if token_id not in self.positions:
            logger.warning(f"No position found for token {token_id}")
            return 0.0
        
        pos = self.positions[token_id]
        size_to_close = min(size, pos.size)
        
        # Calculate P&L (accounting for trading fees)
        entry_fee = pos.avg_entry_price * size_to_close * settings.trading_fee_rate
        exit_fee = price * size_to_close * settings.trading_fee_rate
        total_fees = entry_fee + exit_fee
        
        if pos.side == PositionSide.YES:
            # Bought YES, selling at current price
            gross_pnl = (price - pos.avg_entry_price) * size_to_close
        else:
            # Bought NO, which is like shorting YES
            gross_pnl = (pos.avg_entry_price - price) * size_to_close
        
        # Net P&L after fees
        pnl = gross_pnl - total_fees
        
        pos.size -= size_to_close
        pos.realized_pnl += pnl
        pos.last_updated = datetime.utcnow()
        self.total_pnl += pnl
        
        self._save_position(pos)
        self._save_total_pnl()  # Persist total_pnl after each realization
        
        if pos.size <= 0:
            del self.positions[token_id]
        
        logger.info(f"Position reduced: -{size_to_close} @ {price}, Gross: ${gross_pnl:.2f}, Fees: ${total_fees:.2f}, Net P&L: ${pnl:.2f}")
        return pnl
    
    def update_prices(self, price_updates: dict[str, float]):
        """Update current prices and unrealized P&L for all positions (accounting for fees)"""
        for token_id, price in price_updates.items():
            if token_id in self.positions:
                pos = self.positions[token_id]
                pos.current_price = price
                
                # Calculate gross unrealized P&L
                if pos.side == PositionSide.YES:
                    gross_pnl = (price - pos.avg_entry_price) * pos.size
                else:
                    gross_pnl = (pos.avg_entry_price - price) * pos.size
                
                # Estimate fees for closing (entry fee already paid)
                exit_fee = price * pos.size * settings.trading_fee_rate
                
                # Net unrealized P&L
                pos.unrealized_pnl = gross_pnl - exit_fee
    
    def get_total_exposure(self) -> float:
        """Get total dollar exposure across all positions"""
        import math
        total = 0.0
        for p in self.positions.values():
            val = p.size * p.current_price
            if val is not None and not math.isnan(val):
                total += val
        return total
    
    def get_position_summary(self) -> dict:
        """Get summary of all positions"""
        import math
        positions = list(self.positions.values())
        
        def safe_value(v):
            """Return 0.0 for None or nan values"""
            if v is None or (isinstance(v, float) and math.isnan(v)):
                return 0.0
            return float(v)
        
        # Calculate winners/losers with safe comparisons (using epsilon)
        winners = [p for p in positions if safe_value(p.unrealized_pnl) > 0.0001]
        losers = [p for p in positions if safe_value(p.unrealized_pnl) < -0.0001]
        
        # Safe sum for unrealized P&L
        unrealized = sum(safe_value(p.unrealized_pnl) for p in positions)
        
        # Safe realized P&L
        realized = safe_value(self.total_pnl)
        
        # Safe best/worst
        pnl_values = [safe_value(p.unrealized_pnl) for p in positions]
        best = max(pnl_values, default=0.0)
        worst = min(pnl_values, default=0.0)
        
        return {
            "n_positions": len(self.positions),
            "total_exposure": self.get_total_exposure(),
            "unrealized_pnl": unrealized,
            "realized_pnl": realized,
            "daily_trades": self.daily_trades,
            "winning_positions": len(winners),
            "losing_positions": len(losers),
            "best_position": best,
            "worst_position": worst,
        }
    
    def print_positions_summary(self):
        """Print a detailed positions summary"""
        from loguru import logger
        import math
        
        if not self.positions:
            logger.info("📭 No open positions")
            return
        
        def safe_val(v):
            if v is None or (isinstance(v, float) and math.isnan(v)):
                return 0.0
            return float(v)
        
        positions = sorted(
            self.positions.values(), 
            key=lambda p: safe_val(p.unrealized_pnl), 
            reverse=True
        )
        
        total_pnl = sum(safe_val(p.unrealized_pnl) for p in positions)
        winners = len([p for p in positions if safe_val(p.unrealized_pnl) > 0.0001])
        losers = len([p for p in positions if safe_val(p.unrealized_pnl) < -0.0001])
        flat = len(positions) - winners - losers
        
        logger.info(f"""
📊 POSITIONS SUMMARY
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  Total Positions: {len(positions)}
  Winners: {winners} 🟢 | Losers: {losers} 🔴 | Flat: {flat} ⚪
  Unrealized P&L: ${total_pnl:+.2f}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
""")
        
        # Show top 3 winners and losers
        if winners > 0:
            logger.info("🏆 Top Winners:")
            for p in positions[:min(3, winners)]:
                val = safe_val(p.unrealized_pnl)
                if val > 0.0001:
                    pct = (val / (p.size * p.avg_entry_price) * 100) if p.size > 0 else 0
                    logger.info(f"   +${val:.2f} ({pct:+.1f}%) - {p.market_id[:20]}...")
        
        if losers > 0:
            logger.info("📉 Top Losers:")
            # Get actual losers from the sorted list (last N items)
            actual_losers = [p for p in positions if safe_val(p.unrealized_pnl) < -0.0001]
            # Sort by P&L ascending (worst first)
            actual_losers.sort(key=lambda p: safe_val(p.unrealized_pnl))
            
            for p in actual_losers[:3]:
                val = safe_val(p.unrealized_pnl)
                pct = (val / (p.size * p.avg_entry_price) * 100) if p.size > 0 else 0
                logger.info(f"   ${val:.2f} ({pct:.1f}%) - {p.market_id[:20]}...")
    
    def can_trade(self) -> bool:
        """Check if we can make more trades today"""
        today = datetime.utcnow().date()
        if today != self.last_trade_date:
            self.daily_trades = 0
            self.last_trade_date = today
        
        return self.daily_trades < settings.max_daily_trades
    
    def increment_trade_count(self):
        """Increment daily trade counter"""
        self.daily_trades += 1


class TradingEngine:
    """
    Main trading engine
    Connects to Polymarket API and executes trades
    """
    
    def __init__(self, mode: TradingMode = None):
        self.mode = mode or settings.trading_mode
        self.position_manager = PositionManager()
        self.client: Optional[ClobClient] = None
        self.bankroll: float = 0.0
        
        if self.mode == TradingMode.LIVE:
            self._init_client()
    
    def _init_client(self):
        """Initialize Polymarket CLOB client"""
        logger.info("Initializing Polymarket client...")
        
        self.client = ClobClient(
            settings.polymarket_host,
            key=settings.polymarket_private_key,
            chain_id=settings.chain_id,
            signature_type=settings.polymarket_signature_type,
            funder=settings.polymarket_funder_address,
        )
        
        # Create/derive API credentials
        self.client.set_api_creds(self.client.create_or_derive_api_creds())
        
        # Test connection
        try:
            ok = self.client.get_ok()
            logger.info(f"Polymarket client connected: {ok}")
        except Exception as e:
            logger.error(f"Failed to connect to Polymarket: {e}")
            raise
    
    def calculate_position_size(
        self, 
        prediction: ModelPrediction,
        market: MarketData
    ) -> float:
        """
        Calculate position size using simplified approach
        Falls back from Kelly to fixed percentage if Kelly is too conservative
        Now accounts for trading fees in edge calculation
        """
        # Account for fees: effective edge = raw edge - fees (entry + exit)
        fee_cost = settings.trading_fee_rate * 2  # Fee on entry and exit
        raw_edge = abs(prediction.edge)
        effective_edge = raw_edge - fee_cost
        
        # Skip if edge doesn't cover fees
        if effective_edge < settings.min_edge_after_fees:
            logger.debug(f"Skipped: edge {raw_edge:.2%} - fees {fee_cost:.2%} = {effective_edge:.2%} below min {settings.min_edge_after_fees:.2%}")
            return 0.0
        
        win_prob = prediction.predicted_probability if prediction.edge > 0 else 1 - prediction.predicted_probability
        
        # Method 1: Kelly Criterion (using effective edge)
        market_price = market.outcome_prices[0] if market.outcome_prices else 0.5
        
        if market_price <= 0 or market_price >= 1:
            market_price = 0.5
        
        # Odds (payout if win, excluding stake) - adjusted for fees
        gross_odds = (1 / market_price) - 1 if prediction.edge > 0 else (1 / (1 - market_price)) - 1
        net_odds = gross_odds * (1 - settings.trading_fee_rate)  # Reduce payout by fee
        
        kelly = 0.0
        if net_odds > 0:
            kelly = (net_odds * win_prob - (1 - win_prob)) / net_odds
            kelly = max(0, kelly) * settings.kelly_fraction
            kelly = min(kelly, settings.max_kelly_bet)
        
        # Method 2: Simple edge-based sizing (fallback) - using effective edge
        simple_pct = min(effective_edge * 2, 0.05)  # Max 5% of bankroll, scales with edge
        
        # Use the larger of Kelly or simple sizing
        bet_pct = max(kelly, simple_pct)
        
        # Calculate dollar size
        size = self.bankroll * bet_pct * prediction.confidence
        
        logger.debug(f"Sizing: bankroll=${self.bankroll:.0f}, raw_edge={raw_edge:.2%}, eff_edge={effective_edge:.2%}, kelly={kelly:.4f}, conf={prediction.confidence:.2f} → ${size:.2f}")
        
        # Apply position limits
        size = min(size, settings.max_position_size)
        
        # Ensure minimum trade size
        if size < 1.0:  # Minimum $1 trade
            # If we have a real edge but size is too small, use minimum
            if effective_edge >= settings.min_edge_after_fees and prediction.confidence >= 0.25:
                size = 5.0  # Minimum $5 for valid opportunities
                logger.debug(f"Using minimum size ${size} due to small Kelly")
            else:
                return 0.0
        
        return round(size, 2)
    
    def make_decision(
        self, 
        signal: MarketSignal, 
        prediction: ModelPrediction
    ) -> Optional[TradeDecision]:
        """
        Make a trading decision based on signal and prediction
        """
        market = signal.market
        
        # Check if we can trade
        if not self.position_manager.can_trade():
            logger.warning("Daily trade limit reached")
            return None
        
        # Check minimum edge (lowered threshold for more activity)
        min_edge = settings.min_edge_threshold
        if abs(prediction.edge) < min_edge:
            logger.debug(f"Skipped: edge {prediction.edge:.2%} below threshold {min_edge:.2%}")
            return None
        
        # Check confidence (lowered to 20% to allow more trades with new confidence floor)
        min_conf = 0.20
        if prediction.confidence < min_conf:
            logger.debug(f"Skipped: confidence {prediction.confidence:.2%} too low (need {min_conf:.0%})")
            return None
        
        # Determine side and token
        if prediction.edge > 0:
            # Model thinks YES is underpriced -> buy YES
            side = PositionSide.YES
            token_id = market.clob_token_ids[0] if market.clob_token_ids else None
            price = market.outcome_prices[0] if market.outcome_prices else 0.5
        else:
            # Model thinks NO is underpriced -> buy NO
            side = PositionSide.NO
            token_id = market.clob_token_ids[1] if len(market.clob_token_ids) > 1 else None
            price = market.outcome_prices[1] if len(market.outcome_prices) > 1 else 0.5
        
        if not token_id:
            logger.debug(f"Skipped: No token ID for market {market.id}")
            return None
        
        # Check existing position
        existing_position = self.position_manager.positions.get(token_id)
        
        if existing_position:
            # Already have a position
            if existing_position.side == side:
                # Same direction - check if we should add (lowered thresholds)
                if prediction.confidence > 0.5 and abs(prediction.edge) > 0.06:
                    action = "add"
                    logger.info(f"Adding to existing {side.value} position")
                else:
                    logger.debug(f"Skipped: Already have {side.value} position, not adding")
                    return None  # Don't add to position
            else:
                # Opposite direction - close existing position
                action = "close"
                logger.info(f"Closing {existing_position.side.value} position - signal reversed")
        else:
            action = "open_long" if side == PositionSide.YES else "open_short"
        
        # Calculate size
        size = self.calculate_position_size(prediction, market)
        if size <= 0:
            logger.debug(f"Skipped: Position size calculated as ${size}")
            return None
        
        logger.info(f"Decision: {action} {side.value} ${size:.2f} @ {price:.4f} (edge={prediction.edge:.2%})")
        
        return TradeDecision(
            market_id=market.id,
            token_id=token_id,
            action=action,
            side=side,
            size=size,
            price=price,
            reason=f"Edge: {prediction.edge:.2%}, Confidence: {prediction.confidence:.2%}",
            prediction=prediction,
            signal=signal,
        )
    
    async def execute_trade(self, decision: TradeDecision) -> Optional[Order]:
        """Execute a trading decision"""
        logger.info(
            f"Executing {decision.action}: {decision.side.value} "
            f"${decision.size} @ {decision.price:.4f}"
        )
        
        if self.mode == TradingMode.PAPER:
            return await self._paper_trade(decision)
        else:
            return await self._live_trade(decision)
    
    async def _paper_trade(self, decision: TradeDecision) -> Order:
        """Execute paper trade (simulation)"""
        import uuid
        
        # Guard against zero/invalid price
        if not decision.price or decision.price <= 0:
            logger.warning(f"Invalid price {decision.price} for {decision.token_id}, skipping trade")
            return None
        
        order = Order(
            id=str(uuid.uuid4()),
            market_id=decision.market_id,
            token_id=decision.token_id,
            side=BUY,  # Always buying the chosen outcome
            position_side=decision.side,
            price=decision.price,
            size=decision.size / decision.price,  # Convert to shares
            order_type="MARKET",
            status=OrderStatus.FILLED,
            filled_size=decision.size / decision.price,
            avg_fill_price=decision.price,
        )
        
        # Update position
        shares = decision.size / decision.price
        
        if decision.action == "close":
            pnl = self.position_manager.reduce_position(
                decision.token_id, shares, decision.price
            )
            self.position_manager._record_trade(order, pnl)
        else:
            self.position_manager.add_position(
                decision.market_id,
                decision.token_id,
                decision.side,
                shares,
                decision.price,
            )
            self.position_manager._record_trade(order)
        
        self.position_manager.increment_trade_count()
        self.position_manager.orders[order.id] = order
        
        logger.info(f"Paper trade executed: {order.id}")
        return order
    
    async def _live_trade(self, decision: TradeDecision) -> Optional[Order]:
        """Execute live trade on Polymarket"""
        if not self.client:
            logger.error("Client not initialized")
            return None
        
        try:
            # Create market order for immediate execution
            shares = decision.size / decision.price
            
            market_order = MarketOrderArgs(
                token_id=decision.token_id,
                amount=decision.size,  # Dollar amount
                side=BUY,
                order_type=OrderType.FOK,  # Fill or Kill
            )
            
            signed_order = self.client.create_market_order(market_order)
            response = self.client.post_order(signed_order, OrderType.FOK)
            
            if response.get("success"):
                order = Order(
                    id=response.get("orderID", ""),
                    market_id=decision.market_id,
                    token_id=decision.token_id,
                    side=BUY,
                    position_side=decision.side,
                    price=decision.price,
                    size=shares,
                    order_type="MARKET",
                    status=OrderStatus.FILLED,
                    filled_size=shares,
                    avg_fill_price=decision.price,
                )
                
                # Update position
                if decision.action == "close":
                    pnl = self.position_manager.reduce_position(
                        decision.token_id, shares, decision.price
                    )
                    self.position_manager._record_trade(order, pnl)
                else:
                    self.position_manager.add_position(
                        decision.market_id,
                        decision.token_id,
                        decision.side,
                        shares,
                        decision.price,
                    )
                    self.position_manager._record_trade(order)
                
                self.position_manager.increment_trade_count()
                logger.info(f"Live trade executed: {order.id}")
                return order
            else:
                logger.error(f"Trade failed: {response}")
                return None
                
        except Exception as e:
            logger.error(f"Error executing trade: {e}")
            return None
    
    async def place_limit_order(
        self,
        token_id: str,
        side: str,
        price: float,
        size: float
    ) -> Optional[str]:
        """Place a limit order"""
        if self.mode == TradingMode.PAPER:
            logger.info(f"Paper limit order: {side} {size} @ {price}")
            return "paper-order-id"
        
        if not self.client:
            return None
        
        try:
            order_args = OrderArgs(
                token_id=token_id,
                price=price,
                size=size,
                side=BUY if side == "BUY" else SELL,
            )
            
            signed = self.client.create_order(order_args)
            response = self.client.post_order(signed, OrderType.GTC)
            
            return response.get("orderID")
        except Exception as e:
            logger.error(f"Error placing limit order: {e}")
            return None
    
    async def cancel_order(self, order_id: str) -> bool:
        """Cancel an open order"""
        if self.mode == TradingMode.PAPER:
            return True
        
        if not self.client:
            return False
        
        try:
            self.client.cancel(order_id)
            return True
        except Exception as e:
            logger.error(f"Error cancelling order: {e}")
            return False
    
    async def cancel_all_orders(self) -> bool:
        """Cancel all open orders"""
        if self.mode == TradingMode.PAPER:
            return True
        
        if not self.client:
            return False
        
        try:
            self.client.cancel_all()
            return True
        except Exception as e:
            logger.error(f"Error cancelling all orders: {e}")
            return False
    
    async def get_open_orders(self) -> list[dict]:
        """Get all open orders"""
        if self.mode == TradingMode.PAPER:
            return []
        
        if not self.client:
            return []
        
        try:
            return self.client.get_orders(OpenOrderParams())
        except Exception as e:
            logger.error(f"Error getting orders: {e}")
            return []
    
    def update_bankroll(self, amount: float):
        """Update bankroll amount"""
        self.bankroll = amount
        logger.info(f"Bankroll updated: ${amount:.2f}")
    
    async def _fetch_market_by_id(self, market_id: str, signal_sweep=None):
        """Fetch a specific market by ID to check its status"""
        import aiohttp
        from .config import settings
        
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    f"{settings.gamma_api_host}/markets/{market_id}"
                ) as response:
                    if response.status == 200:
                        data = await response.json()
                        # Use signal_sweep's parser if available, otherwise parse minimally
                        if signal_sweep:
                            return signal_sweep._parse_market(data)
                        else:
                            # Minimal parsing for position management
                            import json
                            outcome_prices = []
                            if data.get("outcomePrices"):
                                raw = data["outcomePrices"]
                                if isinstance(raw, str) and raw.startswith("["):
                                    parsed = json.loads(raw)
                                    outcome_prices = [float(p) for p in parsed]
                                elif isinstance(raw, list):
                                    outcome_prices = [float(p) for p in raw]
                            
                            from .signal_sweep import MarketData
                            return MarketData(
                                id=str(data.get("id", "")),
                                question=data.get("question", ""),
                                condition_id=data.get("conditionId", ""),
                                slug=data.get("slug", ""),
                                category=data.get("category"),
                                outcome_prices=outcome_prices,
                                closed=bool(data.get("closed")),
                            )
                    elif response.status == 404:
                        logger.info(f"Market {market_id} not found (may have been removed)")
                        return None
                    else:
                        logger.warning(f"Failed to fetch market {market_id}: HTTP {response.status}")
                        return None
        except Exception as e:
            logger.error(f"Error fetching market {market_id}: {e}")
            return None
    
    async def rebalance_positions(self, signals: list[MarketSignal], signal_sweep=None):
        """
        Rebalance existing positions based on updated signals
        Close positions where edge has disappeared or reversed
        Also implements profit-taking and stop-loss
        """
        logger.info("Rebalancing positions...")
        
        signal_map = {s.market.id: s for s in signals}
        positions_closed = 0
        
        for token_id, position in list(self.position_manager.positions.items()):
            signal = signal_map.get(position.market_id)
            
            if not signal:
                # Market not in current scan - try to fetch it directly
                market_data = await self._fetch_market_by_id(position.market_id, signal_sweep)
                
                if not market_data:
                    logger.warning(f"Position in market {position.market_id} - market may be closed/resolved, consider manual review")
                    continue
                
                if market_data.closed:
                    logger.info(f"Market {position.market_id} is closed - closing position")
                    # Get final price for closed market (with fallback)
                    if position.side == PositionSide.YES:
                        current_price = market_data.outcome_prices[0] if market_data.outcome_prices and market_data.outcome_prices[0] else 0.5
                    else:
                        current_price = market_data.outcome_prices[1] if len(market_data.outcome_prices) > 1 and market_data.outcome_prices[1] else 0.5
                    
                    if current_price <= 0:
                        logger.warning(f"Invalid price {current_price} for closed market, using 0.5")
                        current_price = 0.5
                    
                    await self._close_position(position, current_price)
                    positions_closed += 1
                    continue
                
                # Create a minimal signal for this market
                signal = MarketSignal(market=market_data, composite_score=0.0)
            
            # Get current price with validation
            if position.side == PositionSide.YES:
                current_price = signal.market.outcome_prices[0] if signal.market.outcome_prices and signal.market.outcome_prices[0] else 0.5
            else:
                current_price = signal.market.outcome_prices[1] if len(signal.market.outcome_prices) > 1 and signal.market.outcome_prices[1] else 0.5
            
            # Ensure price is valid
            if not current_price or current_price <= 0:
                logger.warning(f"Invalid price {current_price} for {position.market_id}, using 0.5")
                current_price = 0.5
            
            # Update position with current price
            position.current_price = current_price
            entry_value = position.size * position.avg_entry_price
            current_value = position.size * current_price
            position.unrealized_pnl = current_value - entry_value
            pnl_pct = (position.unrealized_pnl / entry_value * 100) if entry_value > 0 else 0
            
            should_close = False
            close_reason = ""
            
            # 1. PROFIT TAKING: Close if up 20%+
            if pnl_pct >= 20:
                should_close = True
                close_reason = f"Profit taking: +{pnl_pct:.1f}%"
            
            # 2. STOP LOSS: Close if down 15%+
            elif pnl_pct <= -15:
                should_close = True
                close_reason = f"Stop loss: {pnl_pct:.1f}%"
            
            # 3. SIGNAL REVERSAL: Close if signal strongly reversed
            elif position.side == PositionSide.YES and signal.composite_score < -0.15:
                should_close = True
                close_reason = f"Signal reversed: {signal.composite_score:.2f}"
            elif position.side == PositionSide.NO and signal.composite_score > 0.15:
                should_close = True
                close_reason = f"Signal reversed: {signal.composite_score:.2f}"
            
            # 4. EDGE GONE: Close if edge has disappeared (price moved to fair value)
            elif abs(signal.composite_score) < 0.02:
                should_close = True
                close_reason = f"Edge gone: score={signal.composite_score:.2f}"
            
            # 5. STALE POSITION: Close positions older than 24 hours with minimal movement
            elif position.opened_at:
                from datetime import timezone
                age_hours = (datetime.now(timezone.utc) - position.opened_at.replace(tzinfo=timezone.utc)).total_seconds() / 3600
                if age_hours > 24 and abs(pnl_pct) < 5:
                    should_close = True
                    close_reason = f"Stale position: {age_hours:.0f}h old, {pnl_pct:+.1f}%"
            
            if should_close:
                logger.info(f"Closing position: {close_reason}")
                await self._close_position(position, current_price)
                positions_closed += 1
        
        if positions_closed > 0:
            logger.info(f"Rebalancing complete: closed {positions_closed} positions")
        else:
            logger.info("Rebalancing complete: no changes")
    
    async def _close_position(self, position: Position, price: float):
        """Close a position"""
        decision = TradeDecision(
            market_id=position.market_id,
            token_id=position.token_id,
            action="close",
            side=position.side,
            size=position.size * price,
            price=price,
            reason="Signal reversed",
            prediction=None,
            signal=None,
        )
        
        await self.execute_trade(decision)
