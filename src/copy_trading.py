"""
Copy Trading & Insider Flow Module
Tracks top traders and whale activity on Polymarket
Enables copy trading strategies
"""
import asyncio
from datetime import datetime, timedelta
from typing import Optional
from dataclasses import dataclass, field
import aiohttp
from loguru import logger

from .config import settings


@dataclass
class TraderProfile:
    """Profile of a Polymarket trader"""
    address: str
    username: Optional[str] = None
    
    # Performance metrics
    total_pnl: float = 0.0
    total_volume: float = 0.0
    win_rate: float = 0.0
    total_trades: int = 0
    
    # Recent activity
    positions_value: float = 0.0
    biggest_win: float = 0.0
    
    # Tracking
    is_following: bool = False
    last_updated: datetime = field(default_factory=datetime.utcnow)


@dataclass
class TraderActivity:
    """A trade/activity from a tracked trader"""
    trader_address: str
    trader_name: Optional[str]
    market_id: str
    market_question: str
    
    action: str  # "BUY", "SELL"
    side: str  # "YES", "NO"
    amount: float  # USD amount
    price: float
    
    timestamp: datetime = field(default_factory=datetime.utcnow)
    
    # For copy trading
    should_copy: bool = False
    copy_size: float = 0.0


@dataclass
class InsiderFlow:
    """Aggregated insider/whale flow for a market"""
    market_id: str
    market_question: str
    
    # Flow metrics
    total_buy_volume: float = 0.0
    total_sell_volume: float = 0.0
    net_flow: float = 0.0  # positive = bullish
    
    # Whale activity
    whale_buys: int = 0
    whale_sells: int = 0
    whale_net: float = 0.0
    
    # Top trader activity
    top_trader_buys: int = 0
    top_trader_sells: int = 0
    
    # Smart money signal
    smart_money_score: float = 0.0  # -1 to 1
    
    timestamp: datetime = field(default_factory=datetime.utcnow)


class TopTraderTracker:
    """
    Tracks top-performing traders on Polymarket
    Identifies smart money flow and copy trading opportunities
    """
    
    # Known top traders (addresses from leaderboard)
    # These would be populated from the Polymarket leaderboard API
    TOP_TRADERS = [
        # Format: (address, known_name)
        # Add addresses of top performers like "ilovecircle"
    ]
    
    # Whale threshold (USD)
    WHALE_THRESHOLD = 10000
    
    def __init__(self):
        self.traders: dict[str, TraderProfile] = {}
        self.recent_activity: list[TraderActivity] = []
        self.insider_flows: dict[str, InsiderFlow] = {}
        self._session: Optional[aiohttp.ClientSession] = None
    
    async def __aenter__(self):
        self._session = aiohttp.ClientSession()
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self._session:
            await self._session.close()
    
    async def fetch_leaderboard(self, limit: int = 100) -> list[TraderProfile]:
        """
        Fetch top traders from Polymarket leaderboard
        Note: This endpoint may require authentication or may not be public
        """
        logger.info("Fetching trader leaderboard...")
        
        traders = []
        
        try:
            # Polymarket doesn't have a public leaderboard API
            # We'll use the profile endpoint for known traders
            # In production, you'd scrape the leaderboard or use unofficial APIs
            
            # Gamma API for trader profiles
            async with self._session.get(
                f"{settings.gamma_api_host}/leaderboard",
                params={"limit": limit}
            ) as response:
                if response.status == 200:
                    data = await response.json()
                    for item in data:
                        trader = TraderProfile(
                            address=item.get("address", ""),
                            username=item.get("username"),
                            total_pnl=float(item.get("pnl", 0)),
                            total_volume=float(item.get("volume", 0)),
                            win_rate=float(item.get("winRate", 0)),
                            total_trades=int(item.get("trades", 0)),
                            positions_value=float(item.get("positionsValue", 0)),
                        )
                        traders.append(trader)
                        self.traders[trader.address] = trader
                else:
                    logger.warning(f"Leaderboard fetch failed: {response.status}")
                    
        except Exception as e:
            logger.error(f"Error fetching leaderboard: {e}")
        
        logger.info(f"Fetched {len(traders)} traders from leaderboard")
        return traders
    
    async def fetch_trader_profile(self, address: str) -> Optional[TraderProfile]:
        """Fetch detailed profile for a specific trader"""
        try:
            async with self._session.get(
                f"{settings.gamma_api_host}/profiles/{address}"
            ) as response:
                if response.status == 200:
                    data = await response.json()
                    profile = TraderProfile(
                        address=address,
                        username=data.get("username"),
                        total_pnl=float(data.get("pnl", 0)),
                        total_volume=float(data.get("volume", 0)),
                        win_rate=float(data.get("winRate", 0)),
                        total_trades=int(data.get("trades", 0)),
                        positions_value=float(data.get("positionsValue", 0)),
                        biggest_win=float(data.get("biggestWin", 0)),
                    )
                    self.traders[address] = profile
                    return profile
        except Exception as e:
            logger.error(f"Error fetching profile for {address}: {e}")
        
        return None
    
    async def fetch_trader_activity(
        self, 
        address: str, 
        since: datetime = None
    ) -> list[TraderActivity]:
        """Fetch recent trading activity for a trader"""
        if since is None:
            since = datetime.utcnow() - timedelta(hours=24)
        
        activities = []
        
        try:
            async with self._session.get(
                f"{settings.gamma_api_host}/activity/{address}",
                params={"since": since.isoformat()}
            ) as response:
                if response.status == 200:
                    data = await response.json()
                    for item in data:
                        activity = TraderActivity(
                            trader_address=address,
                            trader_name=self.traders.get(address, TraderProfile(address=address)).username,
                            market_id=item.get("marketId", ""),
                            market_question=item.get("question", ""),
                            action=item.get("action", "BUY"),
                            side=item.get("side", "YES"),
                            amount=float(item.get("amount", 0)),
                            price=float(item.get("price", 0)),
                            timestamp=datetime.fromisoformat(item.get("timestamp", datetime.utcnow().isoformat())),
                        )
                        activities.append(activity)
                        self.recent_activity.append(activity)
        except Exception as e:
            logger.error(f"Error fetching activity for {address}: {e}")
        
        return activities
    
    async def scan_whale_activity(self, market_ids: list[str] = None) -> list[TraderActivity]:
        """
        Scan for whale activity (large trades)
        Uses the CLOB API to monitor large orders
        """
        logger.info("Scanning for whale activity...")
        
        whale_trades = []
        
        try:
            # Fetch recent trades from CLOB
            async with self._session.get(
                f"{settings.polymarket_host}/trades",
                params={"limit": 500}
            ) as response:
                if response.status == 200:
                    data = await response.json()
                    
                    for trade in data:
                        amount = float(trade.get("size", 0)) * float(trade.get("price", 0))
                        
                        if amount >= self.WHALE_THRESHOLD:
                            activity = TraderActivity(
                                trader_address=trade.get("maker", ""),
                                trader_name=None,
                                market_id=trade.get("asset_id", ""),
                                market_question="",  # Would need to lookup
                                action="BUY" if trade.get("side") == "BUY" else "SELL",
                                side=trade.get("outcome", "YES"),
                                amount=amount,
                                price=float(trade.get("price", 0)),
                                timestamp=datetime.utcnow(),
                            )
                            whale_trades.append(activity)
                            
        except Exception as e:
            logger.error(f"Error scanning whale activity: {e}")
        
        logger.info(f"Found {len(whale_trades)} whale trades")
        return whale_trades
    
    def calculate_insider_flow(self, market_id: str) -> InsiderFlow:
        """Calculate insider/smart money flow for a market"""
        flow = InsiderFlow(
            market_id=market_id,
            market_question=""
        )
        
        # Filter activities for this market
        market_activities = [
            a for a in self.recent_activity 
            if a.market_id == market_id
        ]
        
        for activity in market_activities:
            # Track volume
            if activity.action == "BUY":
                flow.total_buy_volume += activity.amount
            else:
                flow.total_sell_volume += activity.amount
            
            # Check if whale
            if activity.amount >= self.WHALE_THRESHOLD:
                if activity.action == "BUY":
                    flow.whale_buys += 1
                    flow.whale_net += activity.amount
                else:
                    flow.whale_sells += 1
                    flow.whale_net -= activity.amount
            
            # Check if top trader
            if activity.trader_address in self.traders:
                trader = self.traders[activity.trader_address]
                if trader.total_pnl > 10000:  # Profitable trader
                    if activity.action == "BUY":
                        flow.top_trader_buys += 1
                    else:
                        flow.top_trader_sells += 1
        
        # Calculate net flow
        flow.net_flow = flow.total_buy_volume - flow.total_sell_volume
        
        # Smart money score (-1 to 1)
        total_volume = flow.total_buy_volume + flow.total_sell_volume
        if total_volume > 0:
            flow.smart_money_score = flow.net_flow / total_volume
        
        self.insider_flows[market_id] = flow
        return flow
    
    def get_copy_candidates(
        self, 
        min_pnl: float = 10000,
        min_win_rate: float = 0.55,
        min_trades: int = 50
    ) -> list[TraderProfile]:
        """Get traders that are good candidates for copy trading"""
        candidates = []
        
        for trader in self.traders.values():
            if (trader.total_pnl >= min_pnl and 
                trader.win_rate >= min_win_rate and
                trader.total_trades >= min_trades):
                candidates.append(trader)
        
        # Sort by PnL
        candidates.sort(key=lambda x: x.total_pnl, reverse=True)
        return candidates
    
    def follow_trader(self, address: str):
        """Start following a trader for copy trading"""
        if address in self.traders:
            self.traders[address].is_following = True
            logger.info(f"Now following trader {address}")
        else:
            # Create new profile
            self.traders[address] = TraderProfile(address=address, is_following=True)
            logger.info(f"Created profile and following trader {address}")
    
    def unfollow_trader(self, address: str):
        """Stop following a trader"""
        if address in self.traders:
            self.traders[address].is_following = False
            logger.info(f"Unfollowed trader {address}")
    
    def get_followed_traders(self) -> list[TraderProfile]:
        """Get list of followed traders"""
        return [t for t in self.traders.values() if t.is_following]


class CopyTrader:
    """
    Copy trading engine
    Automatically copies trades from followed traders
    """
    
    def __init__(self, tracker: TopTraderTracker, copy_ratio: float = 0.1):
        """
        Args:
            tracker: TopTraderTracker instance
            copy_ratio: Ratio of original trade to copy (0.1 = copy 10% of their size)
        """
        self.tracker = tracker
        self.copy_ratio = copy_ratio
        self.max_copy_size = settings.max_position_size
        self.min_copy_size = 5.0  # Minimum $5 to copy
        
        # Track copied trades
        self.copied_trades: list[TraderActivity] = []
        self.pending_copies: list[TraderActivity] = []
    
    async def scan_for_copies(self) -> list[TraderActivity]:
        """Scan followed traders for new trades to copy"""
        trades_to_copy = []
        
        followed = self.tracker.get_followed_traders()
        logger.info(f"Scanning {len(followed)} followed traders for copy opportunities...")
        
        for trader in followed:
            activities = await self.tracker.fetch_trader_activity(
                trader.address,
                since=datetime.utcnow() - timedelta(minutes=settings.scan_interval_minutes)
            )
            
            for activity in activities:
                # Check if we should copy this trade
                if self._should_copy(activity, trader):
                    activity.should_copy = True
                    activity.copy_size = self._calculate_copy_size(activity, trader)
                    trades_to_copy.append(activity)
        
        logger.info(f"Found {len(trades_to_copy)} trades to copy")
        self.pending_copies = trades_to_copy
        return trades_to_copy
    
    def _should_copy(self, activity: TraderActivity, trader: TraderProfile) -> bool:
        """Determine if we should copy a trade"""
        # Only copy buys (opening positions)
        if activity.action != "BUY":
            return False
        
        # Check minimum trade size
        if activity.amount < 100:  # Don't copy small trades
            return False
        
        # Check if already copied
        for copied in self.copied_trades:
            if (copied.market_id == activity.market_id and 
                copied.trader_address == activity.trader_address and
                abs((copied.timestamp - activity.timestamp).total_seconds()) < 60):
                return False
        
        return True
    
    def _calculate_copy_size(self, activity: TraderActivity, trader: TraderProfile) -> float:
        """Calculate size to copy based on trader performance"""
        base_size = activity.amount * self.copy_ratio
        
        # Adjust based on trader's performance
        if trader.win_rate > 0.7:
            base_size *= 1.5
        elif trader.win_rate > 0.6:
            base_size *= 1.2
        
        # Apply limits
        size = max(self.min_copy_size, min(base_size, self.max_copy_size))
        
        return round(size, 2)
    
    def mark_as_copied(self, activity: TraderActivity):
        """Mark a trade as copied"""
        self.copied_trades.append(activity)
        if activity in self.pending_copies:
            self.pending_copies.remove(activity)
    
    def get_copy_stats(self) -> dict:
        """Get copy trading statistics"""
        return {
            "total_copied": len(self.copied_trades),
            "pending": len(self.pending_copies),
            "followed_traders": len(self.tracker.get_followed_traders()),
        }


class InsiderFlowAnalyzer:
    """
    Analyzes insider flow patterns across markets
    Identifies markets with unusual smart money activity
    """
    
    def __init__(self, tracker: TopTraderTracker):
        self.tracker = tracker
    
    def get_hot_markets(self, min_flow: float = 5000) -> list[InsiderFlow]:
        """Get markets with significant insider flow"""
        hot = []
        
        for flow in self.tracker.insider_flows.values():
            if abs(flow.net_flow) >= min_flow:
                hot.append(flow)
        
        # Sort by absolute flow
        hot.sort(key=lambda x: abs(x.net_flow), reverse=True)
        return hot
    
    def get_smart_money_signals(self, min_score: float = 0.3) -> list[InsiderFlow]:
        """Get markets with strong smart money signals"""
        signals = []
        
        for flow in self.tracker.insider_flows.values():
            if abs(flow.smart_money_score) >= min_score:
                signals.append(flow)
        
        # Sort by absolute score
        signals.sort(key=lambda x: abs(x.smart_money_score), reverse=True)
        return signals
    
    def analyze_market(self, market_id: str) -> dict:
        """Get detailed insider analysis for a specific market"""
        flow = self.tracker.insider_flows.get(market_id)
        
        if not flow:
            flow = self.tracker.calculate_insider_flow(market_id)
        
        return {
            "market_id": market_id,
            "net_flow": flow.net_flow,
            "smart_money_score": flow.smart_money_score,
            "whale_activity": {
                "buys": flow.whale_buys,
                "sells": flow.whale_sells,
                "net": flow.whale_net,
            },
            "top_trader_activity": {
                "buys": flow.top_trader_buys,
                "sells": flow.top_trader_sells,
            },
            "signal": "BULLISH" if flow.smart_money_score > 0.3 else "BEARISH" if flow.smart_money_score < -0.3 else "NEUTRAL",
        }
