"""
WebSocket Real-Time Data Feed Module
Inspired by Polymarket MCP Server's real-time monitoring
Provides live price feeds, order book updates, and trade alerts
"""
import asyncio
import json
from datetime import datetime
from typing import Optional, Callable, Any
from dataclasses import dataclass, field
from collections import defaultdict
from loguru import logger
import aiohttp

from .config import settings


@dataclass
class PriceUpdate:
    """Real-time price update for a market"""
    token_id: str
    market_id: str
    price: float
    previous_price: float
    change_pct: float
    bid: float
    ask: float
    spread: float
    timestamp: datetime = field(default_factory=datetime.utcnow)
    
    @property
    def direction(self) -> str:
        if self.change_pct > 0:
            return "UP"
        elif self.change_pct < 0:
            return "DOWN"
        return "FLAT"


@dataclass
class OrderBookUpdate:
    """Order book snapshot"""
    token_id: str
    bids: list[tuple[float, float]]  # (price, size)
    asks: list[tuple[float, float]]  # (price, size)
    best_bid: float = 0.0
    best_ask: float = 0.0
    spread: float = 0.0
    depth_imbalance: float = 0.0  # Positive = more bids, negative = more asks
    timestamp: datetime = field(default_factory=datetime.utcnow)
    
    def calculate_metrics(self):
        """Calculate order book metrics"""
        if self.bids:
            self.best_bid = self.bids[0][0]
        if self.asks:
            self.best_ask = self.asks[0][0]
        
        if self.best_bid and self.best_ask:
            self.spread = self.best_ask - self.best_bid
        
        # Calculate depth imbalance (bid volume vs ask volume in top 5 levels)
        bid_volume = sum(size for _, size in self.bids[:5])
        ask_volume = sum(size for _, size in self.asks[:5])
        total_volume = bid_volume + ask_volume
        
        if total_volume > 0:
            self.depth_imbalance = (bid_volume - ask_volume) / total_volume


@dataclass
class TradeAlert:
    """Real-time trade alert"""
    token_id: str
    market_id: str
    side: str  # "BUY" or "SELL"
    price: float
    size: float
    value: float  # USD value
    maker: str
    taker: str
    is_large_trade: bool = False
    timestamp: datetime = field(default_factory=datetime.utcnow)


@dataclass
class MarketAlert:
    """Market alert (price spike, volume surge, etc.)"""
    market_id: str
    alert_type: str  # "PRICE_SPIKE", "VOLUME_SURGE", "SPREAD_WIDENING", "WHALE_TRADE"
    message: str
    severity: str  # "LOW", "MEDIUM", "HIGH"
    data: dict = field(default_factory=dict)
    timestamp: datetime = field(default_factory=datetime.utcnow)


class PriceTracker:
    """Tracks price history and detects significant moves"""
    
    def __init__(self, window_size: int = 100):
        self.prices: dict[str, list[float]] = defaultdict(list)
        self.window_size = window_size
        self.alerts: list[MarketAlert] = []
        
        # Thresholds for alerts
        self.price_spike_threshold = 0.05  # 5% move
        self.volume_surge_threshold = 2.0   # 2x average
        self.whale_trade_threshold = 1000   # $1000+
    
    def add_price(self, token_id: str, price: float) -> Optional[PriceUpdate]:
        """Add price and detect significant moves"""
        history = self.prices[token_id]
        previous = history[-1] if history else price
        
        history.append(price)
        if len(history) > self.window_size:
            history.pop(0)
        
        change_pct = (price - previous) / previous if previous > 0 else 0
        
        update = PriceUpdate(
            token_id=token_id,
            market_id="",  # Set by caller
            price=price,
            previous_price=previous,
            change_pct=change_pct,
            bid=0,
            ask=0,
            spread=0,
        )
        
        # Check for price spike alert
        if abs(change_pct) >= self.price_spike_threshold:
            self.alerts.append(MarketAlert(
                market_id=token_id,
                alert_type="PRICE_SPIKE",
                message=f"Price {'spiked' if change_pct > 0 else 'dropped'} {abs(change_pct):.1%}",
                severity="HIGH" if abs(change_pct) >= 0.10 else "MEDIUM",
                data={"change_pct": change_pct, "price": price}
            ))
        
        return update
    
    def get_momentum(self, token_id: str, lookback: int = 10) -> float:
        """Calculate price momentum over lookback period"""
        history = self.prices.get(token_id, [])
        if len(history) < lookback:
            return 0.0
        
        recent = history[-lookback:]
        start_price = recent[0]
        end_price = recent[-1]
        
        return (end_price - start_price) / start_price if start_price > 0 else 0.0
    
    def get_volatility(self, token_id: str, lookback: int = 20) -> float:
        """Calculate recent volatility (standard deviation of returns)"""
        history = self.prices.get(token_id, [])
        if len(history) < lookback:
            return 0.0
        
        recent = history[-lookback:]
        returns = [(recent[i] - recent[i-1]) / recent[i-1] 
                   for i in range(1, len(recent)) if recent[i-1] > 0]
        
        if not returns:
            return 0.0
        
        mean = sum(returns) / len(returns)
        variance = sum((r - mean) ** 2 for r in returns) / len(returns)
        return variance ** 0.5
    
    def pop_alerts(self) -> list[MarketAlert]:
        """Get and clear pending alerts"""
        alerts = self.alerts
        self.alerts = []
        return alerts


class WebSocketFeed:
    """
    Real-time WebSocket feed for Polymarket
    Provides live price updates, order book data, and trade notifications
    
    Note: Polymarket's public WebSocket may have limited availability.
    This implementation falls back to polling if WebSocket fails.
    """
    
    def __init__(self):
        # Polymarket CLOB WebSocket endpoints
        self.ws_url = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
        self.ws_user_url = "wss://ws-subscriptions-clob.polymarket.com/ws/user"
        self._session: Optional[aiohttp.ClientSession] = None
        self._ws: Optional[aiohttp.ClientWebSocketResponse] = None
        self._running = False
        self._use_polling = False  # Fallback to REST polling
        
        # Data stores
        self.price_tracker = PriceTracker()
        self.order_books: dict[str, OrderBookUpdate] = {}
        self.recent_trades: list[TradeAlert] = []
        self.subscribed_tokens: set[str] = set()
        
        # Callbacks for real-time updates
        self._price_callbacks: list[Callable[[PriceUpdate], Any]] = []
        self._trade_callbacks: list[Callable[[TradeAlert], Any]] = []
        self._alert_callbacks: list[Callable[[MarketAlert], Any]] = []
        
        # Stats
        self.messages_received = 0
        self.last_message_time: Optional[datetime] = None
    
    async def __aenter__(self):
        self._session = aiohttp.ClientSession()
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.disconnect()
        if self._session:
            await self._session.close()
    
    def on_price_update(self, callback: Callable[[PriceUpdate], Any]):
        """Register callback for price updates"""
        self._price_callbacks.append(callback)
    
    def on_trade(self, callback: Callable[[TradeAlert], Any]):
        """Register callback for trade alerts"""
        self._trade_callbacks.append(callback)
    
    def on_alert(self, callback: Callable[[MarketAlert], Any]):
        """Register callback for market alerts"""
        self._alert_callbacks.append(callback)
    
    async def connect(self):
        """Establish WebSocket connection"""
        if self._ws and not self._ws.closed:
            return
        
        logger.info("Connecting to Polymarket WebSocket...")
        
        try:
            self._ws = await self._session.ws_connect(
                self.ws_url,
                heartbeat=30,
                receive_timeout=60,
            )
            self._running = True
            self._use_polling = False
            logger.info("✅ WebSocket connected")
        except Exception as e:
            logger.warning(f"WebSocket connection failed: {e}")
            logger.info("📡 Falling back to REST polling mode")
            self._use_polling = True
            self._running = True
    
    async def disconnect(self):
        """Close WebSocket connection"""
        self._running = False
        if self._ws and not self._ws.closed:
            await self._ws.close()
            logger.info("WebSocket disconnected")
    
    async def subscribe(self, token_ids: list[str]):
        """Subscribe to price updates for specific tokens"""
        if not self._ws or self._ws.closed:
            await self.connect()
        
        for token_id in token_ids:
            if token_id not in self.subscribed_tokens:
                # Subscribe message format for Polymarket
                subscribe_msg = {
                    "type": "subscribe",
                    "channel": "market",
                    "market": token_id,
                }
                await self._ws.send_json(subscribe_msg)
                self.subscribed_tokens.add(token_id)
                logger.debug(f"Subscribed to token: {token_id[:20]}...")
        
        logger.info(f"Subscribed to {len(token_ids)} tokens")
    
    async def unsubscribe(self, token_ids: list[str]):
        """Unsubscribe from specific tokens"""
        if not self._ws or self._ws.closed:
            return
        
        for token_id in token_ids:
            if token_id in self.subscribed_tokens:
                unsubscribe_msg = {
                    "type": "unsubscribe",
                    "channel": "market",
                    "market": token_id,
                }
                await self._ws.send_json(unsubscribe_msg)
                self.subscribed_tokens.discard(token_id)
    
    async def _handle_message(self, msg: dict):
        """Process incoming WebSocket message"""
        self.messages_received += 1
        self.last_message_time = datetime.utcnow()
        
        msg_type = msg.get("type", msg.get("event_type", ""))
        
        if msg_type in ("price_change", "book"):
            await self._handle_price_update(msg)
        elif msg_type in ("trade", "last_trade_price"):
            await self._handle_trade(msg)
        elif msg_type == "orderbook":
            await self._handle_orderbook(msg)
    
    async def _handle_price_update(self, msg: dict):
        """Handle price update message"""
        token_id = msg.get("market", msg.get("asset_id", ""))
        
        # Extract price from various message formats
        price = msg.get("price") or msg.get("yes")
        if isinstance(price, str):
            price = float(price)
        
        if not price:
            return
        
        update = self.price_tracker.add_price(token_id, price)
        if update:
            update.market_id = msg.get("condition_id", "")
            update.bid = float(msg.get("best_bid", 0) or 0)
            update.ask = float(msg.get("best_ask", 0) or 0)
            if update.bid and update.ask:
                update.spread = update.ask - update.bid
            
            # Fire callbacks
            for callback in self._price_callbacks:
                try:
                    result = callback(update)
                    if asyncio.iscoroutine(result):
                        await result
                except Exception as e:
                    logger.error(f"Price callback error: {e}")
        
        # Check for alerts
        alerts = self.price_tracker.pop_alerts()
        for alert in alerts:
            for callback in self._alert_callbacks:
                try:
                    result = callback(alert)
                    if asyncio.iscoroutine(result):
                        await result
                except Exception as e:
                    logger.error(f"Alert callback error: {e}")
    
    async def _handle_trade(self, msg: dict):
        """Handle trade notification"""
        token_id = msg.get("market", msg.get("asset_id", ""))
        
        trade = TradeAlert(
            token_id=token_id,
            market_id=msg.get("condition_id", ""),
            side=msg.get("side", "BUY"),
            price=float(msg.get("price", 0) or 0),
            size=float(msg.get("size", 0) or 0),
            value=float(msg.get("price", 0) or 0) * float(msg.get("size", 0) or 0),
            maker=msg.get("maker", ""),
            taker=msg.get("taker", ""),
        )
        
        # Check if whale trade
        if trade.value >= self.price_tracker.whale_trade_threshold:
            trade.is_large_trade = True
            
            # Create whale alert
            alert = MarketAlert(
                market_id=token_id,
                alert_type="WHALE_TRADE",
                message=f"Large {trade.side} trade: ${trade.value:,.0f}",
                severity="HIGH",
                data={"value": trade.value, "side": trade.side, "price": trade.price}
            )
            
            for callback in self._alert_callbacks:
                try:
                    result = callback(alert)
                    if asyncio.iscoroutine(result):
                        await result
                except Exception as e:
                    logger.error(f"Alert callback error: {e}")
        
        # Store recent trade
        self.recent_trades.append(trade)
        if len(self.recent_trades) > 1000:
            self.recent_trades = self.recent_trades[-500:]
        
        # Fire callbacks
        for callback in self._trade_callbacks:
            try:
                result = callback(trade)
                if asyncio.iscoroutine(result):
                    await result
            except Exception as e:
                logger.error(f"Trade callback error: {e}")
    
    async def _handle_orderbook(self, msg: dict):
        """Handle order book update"""
        token_id = msg.get("market", msg.get("asset_id", ""))
        
        bids = [(float(b.get("price", 0)), float(b.get("size", 0))) 
                for b in msg.get("bids", [])]
        asks = [(float(a.get("price", 0)), float(a.get("size", 0))) 
                for a in msg.get("asks", [])]
        
        # Sort order book
        bids.sort(key=lambda x: x[0], reverse=True)  # Highest bid first
        asks.sort(key=lambda x: x[0])  # Lowest ask first
        
        book = OrderBookUpdate(
            token_id=token_id,
            bids=bids,
            asks=asks,
        )
        book.calculate_metrics()
        
        self.order_books[token_id] = book
    
    async def listen(self, duration: Optional[float] = None):
        """
        Start listening for WebSocket messages or poll REST API
        
        Args:
            duration: Optional duration in seconds. If None, runs indefinitely.
        """
        if self._use_polling:
            await self._poll_prices(duration)
            return
        
        if not self._ws or self._ws.closed:
            await self.connect()
            if self._use_polling:
                await self._poll_prices(duration)
                return
        
        start_time = asyncio.get_event_loop().time()
        
        logger.info("🎧 Listening for real-time updates...")
        
        try:
            async for msg in self._ws:
                if not self._running:
                    break
                
                if duration:
                    elapsed = asyncio.get_event_loop().time() - start_time
                    if elapsed >= duration:
                        break
                
                if msg.type == aiohttp.WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                        await self._handle_message(data)
                    except json.JSONDecodeError:
                        logger.warning(f"Invalid JSON: {msg.data[:100]}")
                elif msg.type == aiohttp.WSMsgType.ERROR:
                    logger.error(f"WebSocket error: {msg.data}")
                    break
                elif msg.type == aiohttp.WSMsgType.CLOSED:
                    logger.info("WebSocket closed by server")
                    break
                    
        except asyncio.CancelledError:
            logger.info("WebSocket listener cancelled")
        except Exception as e:
            logger.error(f"WebSocket error: {e}")
            # Try polling fallback
            logger.info("Switching to polling fallback...")
            remaining = duration - (asyncio.get_event_loop().time() - start_time) if duration else None
            if remaining and remaining > 0:
                await self._poll_prices(remaining)
        finally:
            logger.info(f"Received {self.messages_received} messages")
    
    async def _poll_prices(self, duration: Optional[float] = None):
        """Fallback: Poll REST API for price updates"""
        from .config import settings
        
        logger.info("📡 Polling mode active - fetching prices every 2 seconds")
        
        start_time = asyncio.get_event_loop().time()
        poll_interval = 2.0  # seconds
        
        while self._running:
            if duration:
                elapsed = asyncio.get_event_loop().time() - start_time
                if elapsed >= duration:
                    break
            
            # Fetch current prices for subscribed tokens
            for token_id in list(self.subscribed_tokens):
                try:
                    async with self._session.get(
                        f"{settings.clob_api_host}/book",
                        params={"token_id": token_id}
                    ) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            
                            # Extract best bid/ask
                            bids = data.get("bids", [])
                            asks = data.get("asks", [])
                            
                            best_bid = float(bids[0]["price"]) if bids else 0
                            best_ask = float(asks[0]["price"]) if asks else 0
                            mid_price = (best_bid + best_ask) / 2 if best_bid and best_ask else best_bid or best_ask
                            
                            if mid_price > 0:
                                update = self.price_tracker.add_price(token_id, mid_price)
                                if update:
                                    update.bid = best_bid
                                    update.ask = best_ask
                                    update.spread = best_ask - best_bid if best_bid and best_ask else 0
                                    
                                    self.messages_received += 1
                                    self.last_message_time = datetime.utcnow()
                                    
                                    for callback in self._price_callbacks:
                                        try:
                                            result = callback(update)
                                            if asyncio.iscoroutine(result):
                                                await result
                                        except Exception as e:
                                            logger.error(f"Price callback error: {e}")
                                    
                                    # Check alerts
                                    alerts = self.price_tracker.pop_alerts()
                                    for alert in alerts:
                                        for cb in self._alert_callbacks:
                                            try:
                                                result = cb(alert)
                                                if asyncio.iscoroutine(result):
                                                    await result
                                            except Exception as e:
                                                logger.error(f"Alert callback error: {e}")
                except Exception as e:
                    logger.debug(f"Poll error for {token_id[:20]}: {e}")
            
            await asyncio.sleep(poll_interval)
    
    def get_current_price(self, token_id: str) -> Optional[float]:
        """Get most recent price for a token"""
        history = self.price_tracker.prices.get(token_id, [])
        return history[-1] if history else None
    
    def get_order_book(self, token_id: str) -> Optional[OrderBookUpdate]:
        """Get current order book for a token"""
        return self.order_books.get(token_id)
    
    def get_recent_trades(self, token_id: str = None, limit: int = 100) -> list[TradeAlert]:
        """Get recent trades, optionally filtered by token"""
        trades = self.recent_trades
        if token_id:
            trades = [t for t in trades if t.token_id == token_id]
        return trades[-limit:]
    
    def get_whale_trades(self, min_value: float = 1000, limit: int = 50) -> list[TradeAlert]:
        """Get recent whale trades"""
        whales = [t for t in self.recent_trades if t.value >= min_value]
        return sorted(whales, key=lambda t: t.value, reverse=True)[:limit]
    
    def get_market_metrics(self, token_id: str) -> dict:
        """Get comprehensive metrics for a market"""
        price = self.get_current_price(token_id)
        book = self.get_order_book(token_id)
        
        return {
            "price": price,
            "momentum_10": self.price_tracker.get_momentum(token_id, 10),
            "momentum_30": self.price_tracker.get_momentum(token_id, 30),
            "volatility": self.price_tracker.get_volatility(token_id),
            "spread": book.spread if book else None,
            "depth_imbalance": book.depth_imbalance if book else None,
            "best_bid": book.best_bid if book else None,
            "best_ask": book.best_ask if book else None,
        }


class RealTimeMonitor:
    """
    High-level real-time monitoring system
    Integrates WebSocket feed with alerting and analysis
    """
    
    def __init__(self):
        self.feed = WebSocketFeed()
        self.alerts: list[MarketAlert] = []
        self.watched_markets: dict[str, dict] = {}  # market_id -> config
        
        # Alert thresholds
        self.price_alert_threshold = 0.03  # 3% move
        self.volume_alert_threshold = 5000  # $5000 volume spike
    
    async def __aenter__(self):
        await self.feed.__aenter__()
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.feed.__aexit__(exc_type, exc_val, exc_tb)
    
    def add_price_alert(
        self, 
        token_id: str, 
        target_price: float, 
        direction: str = "above",
        callback: Callable = None
    ):
        """Set a price alert for when price crosses target"""
        self.watched_markets[token_id] = {
            "target_price": target_price,
            "direction": direction,
            "callback": callback,
            "triggered": False,
        }
    
    def _check_price_alerts(self, update: PriceUpdate):
        """Check if any price alerts should trigger"""
        config = self.watched_markets.get(update.token_id)
        if not config or config.get("triggered"):
            return
        
        should_trigger = False
        if config["direction"] == "above" and update.price >= config["target_price"]:
            should_trigger = True
        elif config["direction"] == "below" and update.price <= config["target_price"]:
            should_trigger = True
        
        if should_trigger:
            config["triggered"] = True
            alert = MarketAlert(
                market_id=update.market_id,
                alert_type="PRICE_TARGET",
                message=f"Price hit target {config['target_price']:.4f} ({config['direction']})",
                severity="MEDIUM",
                data={"price": update.price, "target": config["target_price"]}
            )
            self.alerts.append(alert)
            
            if config.get("callback"):
                config["callback"](alert)
    
    async def start_monitoring(self, token_ids: list[str], duration: float = None):
        """Start real-time monitoring for specified tokens"""
        # Register price alert checker
        self.feed.on_price_update(self._check_price_alerts)
        
        # Subscribe to tokens
        await self.feed.subscribe(token_ids)
        
        # Start listening
        await self.feed.listen(duration=duration)
    
    def get_summary(self) -> dict:
        """Get monitoring summary"""
        return {
            "subscribed_tokens": len(self.feed.subscribed_tokens),
            "messages_received": self.feed.messages_received,
            "last_message": self.feed.last_message_time.isoformat() if self.feed.last_message_time else None,
            "pending_alerts": len(self.alerts),
            "recent_trades": len(self.feed.recent_trades),
            "whale_trades": len(self.feed.get_whale_trades()),
        }


# Convenience function for quick price fetch
async def get_live_prices(token_ids: list[str], duration: float = 5.0) -> dict[str, float]:
    """Quick helper to fetch current prices via WebSocket"""
    prices = {}
    
    async with WebSocketFeed() as feed:
        await feed.subscribe(token_ids)
        
        # Listen briefly to get prices
        await feed.listen(duration=duration)
        
        for token_id in token_ids:
            price = feed.get_current_price(token_id)
            if price:
                prices[token_id] = price
    
    return prices
