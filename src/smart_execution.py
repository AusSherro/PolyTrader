"""
Smart Order Execution Module
Inspired by Polymarket MCP Server's trading tools
Provides intelligent order execution with slippage protection,
order optimization, and retry logic
"""
import asyncio
from datetime import datetime, timedelta
from typing import Optional, Tuple
from dataclasses import dataclass, field
from enum import Enum
from loguru import logger
import aiohttp

from py_clob_client.client import ClobClient
from py_clob_client.clob_types import (
    OrderArgs,
    OrderType,
    MarketOrderArgs,
    BookParams,
)
from py_clob_client.order_builder.constants import BUY, SELL

from .config import settings, TradingMode


class ExecutionStrategy(str, Enum):
    """Order execution strategies"""
    MARKET = "market"           # Immediate execution at market price
    LIMIT = "limit"             # Limit order at specified price
    AGGRESSIVE = "aggressive"   # Cross the spread for faster fills
    PASSIVE = "passive"         # Post at best bid/ask for better price
    TWAP = "twap"               # Time-weighted average price
    ICEBERG = "iceberg"         # Split large orders to hide size


class OrderStatus(str, Enum):
    PENDING = "pending"
    PARTIALLY_FILLED = "partially_filled"
    FILLED = "filled"
    CANCELLED = "cancelled"
    FAILED = "failed"
    EXPIRED = "expired"


@dataclass
class ExecutionConfig:
    """Configuration for order execution"""
    max_slippage: float = 0.02      # Maximum 2% slippage
    retry_attempts: int = 3          # Number of retry attempts
    retry_delay: float = 1.0         # Seconds between retries
    timeout: float = 30.0            # Order timeout in seconds
    min_fill_pct: float = 0.8        # Minimum 80% fill or cancel
    use_post_only: bool = False      # Only post liquidity, don't take
    split_threshold: float = 500.0   # Split orders above this USD value
    chunk_size: float = 100.0        # Size of each chunk for large orders


@dataclass
class OrderResult:
    """Result of order execution"""
    order_id: str
    status: OrderStatus
    side: str
    token_id: str
    requested_size: float
    filled_size: float
    average_price: float
    total_cost: float
    slippage: float  # Actual slippage from expected price
    fees: float
    execution_time: float  # Seconds taken to execute
    retries: int
    error: Optional[str] = None
    timestamp: datetime = field(default_factory=datetime.utcnow)
    
    @property
    def fill_rate(self) -> float:
        return self.filled_size / self.requested_size if self.requested_size > 0 else 0


@dataclass
class OrderBookSnapshot:
    """Current state of order book"""
    token_id: str
    best_bid: float
    best_ask: float
    bid_size: float  # Size at best bid
    ask_size: float  # Size at best ask
    spread: float
    spread_pct: float
    mid_price: float
    bid_depth: list[Tuple[float, float]]  # [(price, size), ...]
    ask_depth: list[Tuple[float, float]]
    timestamp: datetime = field(default_factory=datetime.utcnow)
    
    def get_execution_price(self, side: str, size: float) -> Tuple[float, float]:
        """
        Estimate execution price for a given size
        Returns (avg_price, slippage_from_mid)
        """
        depth = self.ask_depth if side == "BUY" else self.bid_depth
        remaining = size
        total_cost = 0.0
        
        for price, level_size in depth:
            fill_at_level = min(remaining, level_size)
            total_cost += fill_at_level * price
            remaining -= fill_at_level
            if remaining <= 0:
                break
        
        if remaining > 0:
            # Not enough liquidity
            return None, None
        
        avg_price = total_cost / size
        slippage = (avg_price - self.mid_price) / self.mid_price
        if side == "SELL":
            slippage = -slippage  # Selling below mid is negative slippage
        
        return avg_price, slippage


class SmartExecutor:
    """
    Intelligent order execution engine
    Handles slippage, retries, order splitting, and execution strategies
    """
    
    def __init__(
        self,
        mode: TradingMode = None,
        config: ExecutionConfig = None
    ):
        self.mode = mode or settings.trading_mode
        self.config = config or ExecutionConfig()
        self.client: Optional[ClobClient] = None
        self._session: Optional[aiohttp.ClientSession] = None
        
        # Stats tracking
        self.total_orders = 0
        self.successful_orders = 0
        self.total_volume = 0.0
        self.total_slippage = 0.0
        self.total_fees = 0.0
        
        if self.mode == TradingMode.LIVE:
            self._init_client()
    
    async def __aenter__(self):
        self._session = aiohttp.ClientSession()
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self._session:
            await self._session.close()
    
    def _init_client(self):
        """Initialize Polymarket CLOB client"""
        self.client = ClobClient(
            settings.polymarket_host,
            key=settings.polymarket_private_key,
            chain_id=settings.chain_id,
            signature_type=settings.polymarket_signature_type,
            funder=settings.polymarket_funder_address,
        )
        self.client.set_api_creds(self.client.create_or_derive_api_creds())
        logger.info("Smart executor initialized with CLOB client")
    
    async def get_order_book(self, token_id: str) -> Optional[OrderBookSnapshot]:
        """Fetch current order book for a token"""
        try:
            if self.mode == TradingMode.PAPER or not self.client:
                # Return mock order book for paper trading
                return OrderBookSnapshot(
                    token_id=token_id,
                    best_bid=0.49,
                    best_ask=0.51,
                    bid_size=1000,
                    ask_size=1000,
                    spread=0.02,
                    spread_pct=0.04,
                    mid_price=0.50,
                    bid_depth=[(0.49, 1000), (0.48, 2000), (0.47, 3000)],
                    ask_depth=[(0.51, 1000), (0.52, 2000), (0.53, 3000)],
                )
            
            # Fetch real order book
            book = self.client.get_order_book(token_id)
            
            bids = [(float(b["price"]), float(b["size"])) for b in book.get("bids", [])]
            asks = [(float(a["price"]), float(a["size"])) for a in book.get("asks", [])]
            
            bids.sort(key=lambda x: x[0], reverse=True)
            asks.sort(key=lambda x: x[0])
            
            best_bid = bids[0][0] if bids else 0
            best_ask = asks[0][0] if asks else 1
            
            return OrderBookSnapshot(
                token_id=token_id,
                best_bid=best_bid,
                best_ask=best_ask,
                bid_size=bids[0][1] if bids else 0,
                ask_size=asks[0][1] if asks else 0,
                spread=best_ask - best_bid,
                spread_pct=(best_ask - best_bid) / best_bid if best_bid > 0 else 0,
                mid_price=(best_bid + best_ask) / 2,
                bid_depth=bids[:10],
                ask_depth=asks[:10],
            )
            
        except Exception as e:
            logger.error(f"Failed to fetch order book: {e}")
            return None
    
    def calculate_optimal_price(
        self,
        book: OrderBookSnapshot,
        side: str,
        strategy: ExecutionStrategy,
        urgency: float = 0.5  # 0 = patient, 1 = urgent
    ) -> float:
        """Calculate optimal limit price based on strategy and urgency"""
        
        if strategy == ExecutionStrategy.MARKET:
            # Cross the spread
            return book.best_ask if side == "BUY" else book.best_bid
        
        elif strategy == ExecutionStrategy.AGGRESSIVE:
            # Improve on the best price slightly
            if side == "BUY":
                return book.best_ask - 0.001  # Just below best ask
            else:
                return book.best_bid + 0.001  # Just above best bid
        
        elif strategy == ExecutionStrategy.PASSIVE:
            # Post at best bid/ask
            if side == "BUY":
                return book.best_bid  # Join the bid
            else:
                return book.best_ask  # Join the ask
        
        else:
            # Default: interpolate between passive and aggressive based on urgency
            if side == "BUY":
                passive_price = book.best_bid
                aggressive_price = book.best_ask
            else:
                passive_price = book.best_ask
                aggressive_price = book.best_bid
            
            return passive_price + urgency * (aggressive_price - passive_price)
    
    async def check_slippage(
        self,
        token_id: str,
        side: str,
        size: float,
        expected_price: float
    ) -> Tuple[bool, float, float]:
        """
        Check if expected slippage is within limits
        Returns (is_acceptable, estimated_price, estimated_slippage)
        """
        book = await self.get_order_book(token_id)
        if not book:
            return False, 0, 1.0  # No book data, assume bad slippage
        
        est_price, slippage = book.get_execution_price(side, size / expected_price)
        
        if est_price is None:
            logger.warning(f"Insufficient liquidity for {size} shares")
            return False, 0, 1.0
        
        is_acceptable = abs(slippage) <= self.config.max_slippage
        
        if not is_acceptable:
            logger.warning(
                f"Slippage too high: {slippage:.2%} > {self.config.max_slippage:.2%}"
            )
        
        return is_acceptable, est_price, slippage
    
    async def execute_order(
        self,
        token_id: str,
        side: str,  # "BUY" or "SELL"
        size: float,  # Dollar amount
        expected_price: float,
        strategy: ExecutionStrategy = ExecutionStrategy.AGGRESSIVE,
        urgency: float = 0.5,
    ) -> OrderResult:
        """
        Execute an order with smart execution logic
        
        Args:
            token_id: The token to trade
            side: "BUY" or "SELL"
            size: Dollar amount to trade
            expected_price: Expected execution price
            strategy: Execution strategy
            urgency: How urgently to fill (0=patient, 1=urgent)
        
        Returns:
            OrderResult with execution details
        """
        start_time = datetime.utcnow()
        self.total_orders += 1
        
        logger.info(f"Executing {side} ${size:.2f} of {token_id[:20]}... ({strategy.value})")
        
        # Check if we should split the order
        if size > self.config.split_threshold:
            return await self._execute_split_order(
                token_id, side, size, expected_price, strategy, urgency
            )
        
        # Get current order book
        book = await self.get_order_book(token_id)
        if not book:
            return OrderResult(
                order_id="",
                status=OrderStatus.FAILED,
                side=side,
                token_id=token_id,
                requested_size=size,
                filled_size=0,
                average_price=0,
                total_cost=0,
                slippage=0,
                fees=0,
                execution_time=0,
                retries=0,
                error="Failed to fetch order book",
            )
        
        # Check slippage
        is_acceptable, est_price, slippage = await self.check_slippage(
            token_id, side, size, expected_price
        )
        
        if not is_acceptable and strategy != ExecutionStrategy.MARKET:
            # Reduce size to limit slippage
            original_size = size
            size = size * (self.config.max_slippage / abs(slippage))
            logger.warning(f"Reduced order size from ${original_size:.2f} to ${size:.2f} due to slippage")
        
        # Calculate execution price
        limit_price = self.calculate_optimal_price(book, side, strategy, urgency)
        
        # Execute with retries
        result = await self._execute_with_retry(
            token_id, side, size, limit_price, expected_price
        )
        
        execution_time = (datetime.utcnow() - start_time).total_seconds()
        result.execution_time = execution_time
        
        # Update stats
        if result.status == OrderStatus.FILLED:
            self.successful_orders += 1
            self.total_volume += result.total_cost
            self.total_slippage += result.slippage * result.total_cost
            self.total_fees += result.fees
        
        return result
    
    async def _execute_with_retry(
        self,
        token_id: str,
        side: str,
        size: float,
        limit_price: float,
        expected_price: float
    ) -> OrderResult:
        """Execute order with retry logic"""
        
        retries = 0
        last_error = None
        
        while retries < self.config.retry_attempts:
            try:
                if self.mode == TradingMode.PAPER:
                    result = await self._paper_execute(
                        token_id, side, size, limit_price, expected_price
                    )
                else:
                    result = await self._live_execute(
                        token_id, side, size, limit_price, expected_price
                    )
                
                result.retries = retries
                
                # Check if we got acceptable fill
                if result.fill_rate >= self.config.min_fill_pct:
                    return result
                elif result.status == OrderStatus.PARTIALLY_FILLED:
                    # Retry for remaining size
                    remaining = size - (result.filled_size * result.average_price)
                    if remaining > 1.0:  # Minimum $1 to retry
                        size = remaining
                        retries += 1
                        await asyncio.sleep(self.config.retry_delay)
                        continue
                
                return result
                
            except Exception as e:
                last_error = str(e)
                retries += 1
                logger.warning(f"Order attempt {retries} failed: {e}")
                await asyncio.sleep(self.config.retry_delay)
        
        return OrderResult(
            order_id="",
            status=OrderStatus.FAILED,
            side=side,
            token_id=token_id,
            requested_size=size,
            filled_size=0,
            average_price=0,
            total_cost=0,
            slippage=0,
            fees=0,
            execution_time=0,
            retries=retries,
            error=f"Failed after {retries} retries: {last_error}",
        )
    
    async def _paper_execute(
        self,
        token_id: str,
        side: str,
        size: float,
        limit_price: float,
        expected_price: float
    ) -> OrderResult:
        """Simulate order execution for paper trading"""
        import uuid
        
        # Simulate some slippage and partial fills
        import random
        
        # Random fill between 85-100%
        fill_pct = random.uniform(0.85, 1.0)
        
        # Random slippage -0.5% to +1%
        slippage = random.uniform(-0.005, 0.01) if side == "BUY" else random.uniform(-0.01, 0.005)
        
        actual_price = limit_price * (1 + slippage)
        shares = size / actual_price
        filled_shares = shares * fill_pct
        
        # Simulate fees (0.1%)
        fees = size * fill_pct * 0.001
        
        await asyncio.sleep(random.uniform(0.1, 0.5))  # Simulate latency
        
        return OrderResult(
            order_id=str(uuid.uuid4()),
            status=OrderStatus.FILLED if fill_pct >= 0.95 else OrderStatus.PARTIALLY_FILLED,
            side=side,
            token_id=token_id,
            requested_size=size,
            filled_size=filled_shares,
            average_price=actual_price,
            total_cost=filled_shares * actual_price,
            slippage=(actual_price - expected_price) / expected_price,
            fees=fees,
            execution_time=0,
            retries=0,
        )
    
    async def _live_execute(
        self,
        token_id: str,
        side: str,
        size: float,
        limit_price: float,
        expected_price: float
    ) -> OrderResult:
        """Execute real order on Polymarket"""
        if not self.client:
            raise RuntimeError("CLOB client not initialized")
        
        shares = size / limit_price
        
        # Create order
        order_args = OrderArgs(
            token_id=token_id,
            price=limit_price,
            size=shares,
            side=BUY if side == "BUY" else SELL,
        )
        
        # Use GTC (Good Till Cancelled) for limit orders
        signed = self.client.create_order(order_args)
        response = self.client.post_order(signed, OrderType.GTC)
        
        if not response.get("success"):
            raise RuntimeError(f"Order rejected: {response}")
        
        order_id = response.get("orderID", "")
        
        # Wait for fill
        fill_result = await self._wait_for_fill(order_id, timeout=self.config.timeout)
        
        return OrderResult(
            order_id=order_id,
            status=fill_result["status"],
            side=side,
            token_id=token_id,
            requested_size=size,
            filled_size=fill_result["filled_size"],
            average_price=fill_result["avg_price"],
            total_cost=fill_result["filled_size"] * fill_result["avg_price"],
            slippage=(fill_result["avg_price"] - expected_price) / expected_price,
            fees=fill_result.get("fees", 0),
            execution_time=0,
            retries=0,
        )
    
    async def _wait_for_fill(self, order_id: str, timeout: float) -> dict:
        """Wait for order to fill or timeout"""
        start = datetime.utcnow()
        
        while (datetime.utcnow() - start).total_seconds() < timeout:
            try:
                order = self.client.get_order(order_id)
                
                status = order.get("status", "").lower()
                filled = float(order.get("sizeFilled", 0) or 0)
                avg_price = float(order.get("avgPriceMatched", 0) or 0)
                
                if status == "filled" or filled > 0:
                    return {
                        "status": OrderStatus.FILLED if status == "filled" else OrderStatus.PARTIALLY_FILLED,
                        "filled_size": filled,
                        "avg_price": avg_price,
                        "fees": 0,
                    }
                elif status in ("cancelled", "expired"):
                    return {
                        "status": OrderStatus.CANCELLED,
                        "filled_size": filled,
                        "avg_price": avg_price,
                        "fees": 0,
                    }
                
                await asyncio.sleep(0.5)
                
            except Exception as e:
                logger.error(f"Error checking order status: {e}")
                await asyncio.sleep(1)
        
        # Timeout - cancel remaining order
        try:
            self.client.cancel(order_id)
        except:
            pass
        
        return {
            "status": OrderStatus.EXPIRED,
            "filled_size": 0,
            "avg_price": 0,
            "fees": 0,
        }
    
    async def _execute_split_order(
        self,
        token_id: str,
        side: str,
        size: float,
        expected_price: float,
        strategy: ExecutionStrategy,
        urgency: float
    ) -> OrderResult:
        """Split large order into chunks to minimize market impact"""
        
        chunks = []
        remaining = size
        chunk_size = self.config.chunk_size
        
        while remaining > 0:
            chunk = min(remaining, chunk_size)
            chunks.append(chunk)
            remaining -= chunk
        
        logger.info(f"Splitting ${size:.2f} order into {len(chunks)} chunks")
        
        total_filled = 0
        total_cost = 0
        total_fees = 0
        all_order_ids = []
        
        for i, chunk in enumerate(chunks):
            # Add small delay between chunks
            if i > 0:
                await asyncio.sleep(0.5)
            
            # Get fresh order book
            book = await self.get_order_book(token_id)
            if book:
                limit_price = self.calculate_optimal_price(book, side, strategy, urgency)
            else:
                limit_price = expected_price
            
            result = await self._execute_with_retry(
                token_id, side, chunk, limit_price, expected_price
            )
            
            if result.filled_size > 0:
                total_filled += result.filled_size
                total_cost += result.total_cost
                total_fees += result.fees
                all_order_ids.append(result.order_id)
            
            logger.info(f"Chunk {i+1}/{len(chunks)}: filled {result.filled_size:.2f} @ {result.average_price:.4f}")
        
        avg_price = total_cost / total_filled if total_filled > 0 else 0
        
        return OrderResult(
            order_id=",".join(all_order_ids),
            status=OrderStatus.FILLED if total_filled >= size * 0.95 else OrderStatus.PARTIALLY_FILLED,
            side=side,
            token_id=token_id,
            requested_size=size,
            filled_size=total_filled,
            average_price=avg_price,
            total_cost=total_cost,
            slippage=(avg_price - expected_price) / expected_price if expected_price > 0 else 0,
            fees=total_fees,
            execution_time=0,
            retries=0,
        )
    
    async def execute_twap(
        self,
        token_id: str,
        side: str,
        total_size: float,
        duration_minutes: float,
        num_slices: int = 10
    ) -> OrderResult:
        """
        Execute order using Time-Weighted Average Price strategy
        Spreads order over time to minimize market impact
        """
        slice_size = total_size / num_slices
        interval = (duration_minutes * 60) / num_slices
        
        logger.info(f"TWAP: ${total_size:.2f} over {duration_minutes}min ({num_slices} slices)")
        
        total_filled = 0
        total_cost = 0
        total_fees = 0
        order_ids = []
        
        for i in range(num_slices):
            # Get current price
            book = await self.get_order_book(token_id)
            if not book:
                continue
            
            price = book.best_ask if side == "BUY" else book.best_bid
            
            result = await self._execute_with_retry(
                token_id, side, slice_size, price, price
            )
            
            if result.filled_size > 0:
                total_filled += result.filled_size
                total_cost += result.total_cost
                total_fees += result.fees
                order_ids.append(result.order_id)
            
            logger.info(f"TWAP slice {i+1}/{num_slices}: {result.filled_size:.2f} @ {result.average_price:.4f}")
            
            # Wait for next slice
            if i < num_slices - 1:
                await asyncio.sleep(interval)
        
        avg_price = total_cost / total_filled if total_filled > 0 else 0
        
        return OrderResult(
            order_id=",".join(order_ids),
            status=OrderStatus.FILLED if total_filled > 0 else OrderStatus.FAILED,
            side=side,
            token_id=token_id,
            requested_size=total_size,
            filled_size=total_filled,
            average_price=avg_price,
            total_cost=total_cost,
            slippage=0,  # TWAP doesn't have a fixed expected price
            fees=total_fees,
            execution_time=duration_minutes * 60,
            retries=0,
        )
    
    def get_execution_stats(self) -> dict:
        """Get execution statistics"""
        avg_slippage = self.total_slippage / self.total_volume if self.total_volume > 0 else 0
        success_rate = self.successful_orders / self.total_orders if self.total_orders > 0 else 0
        
        return {
            "total_orders": self.total_orders,
            "successful_orders": self.successful_orders,
            "success_rate": success_rate,
            "total_volume": self.total_volume,
            "average_slippage": avg_slippage,
            "total_fees": self.total_fees,
        }


# Convenience class for simple execution
class QuickExecutor:
    """Simple wrapper for quick order execution"""
    
    def __init__(self, mode: TradingMode = None):
        self.executor = SmartExecutor(mode=mode)
    
    async def buy(
        self, 
        token_id: str, 
        amount: float, 
        max_slippage: float = 0.02
    ) -> OrderResult:
        """Quick buy order"""
        self.executor.config.max_slippage = max_slippage
        
        book = await self.executor.get_order_book(token_id)
        price = book.best_ask if book else 0.5
        
        return await self.executor.execute_order(
            token_id=token_id,
            side="BUY",
            size=amount,
            expected_price=price,
            strategy=ExecutionStrategy.AGGRESSIVE,
            urgency=0.7,
        )
    
    async def sell(
        self, 
        token_id: str, 
        amount: float,
        max_slippage: float = 0.02
    ) -> OrderResult:
        """Quick sell order"""
        self.executor.config.max_slippage = max_slippage
        
        book = await self.executor.get_order_book(token_id)
        price = book.best_bid if book else 0.5
        
        return await self.executor.execute_order(
            token_id=token_id,
            side="SELL",
            size=amount,
            expected_price=price,
            strategy=ExecutionStrategy.AGGRESSIVE,
            urgency=0.7,
        )
