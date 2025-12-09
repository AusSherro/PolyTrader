"""
Trader Scanner & Discovery Module
Scans Polymarket to discover profitable traders to copy
Inspired by vladmeer/polymarket-copy-trading-bot
"""
import asyncio
import aiohttp
from datetime import datetime, timezone, timedelta
from typing import Optional
from dataclasses import dataclass, field
from loguru import logger
import json

from .config import settings


@dataclass
class TraderAnalysis:
    """Complete analysis of a trader's performance"""
    address: str
    
    # Performance
    roi: float = 0.0
    total_pnl: float = 0.0
    win_rate: float = 0.0
    
    # Trade stats
    total_trades: int = 0
    copied_trades: int = 0
    avg_trade_size: float = 0.0
    
    # Position stats
    open_positions: int = 0
    closed_positions: int = 0
    
    # Risk metrics
    max_drawdown: float = 0.0
    sharpe_ratio: float = 0.0
    profit_factor: float = 0.0
    
    # Activity
    last_activity_time: int = 0
    last_activity_date: str = ""
    profile_url: str = ""
    
    # Status
    status: str = "unknown"  # excellent, good, average, poor, bad
    error: Optional[str] = None
    
    def __post_init__(self):
        self.profile_url = f"https://polymarket.com/profile/{self.address}"


@dataclass 
class SimulatedPosition:
    """Simulated position for backtesting"""
    market: str
    outcome: str
    entry_price: float
    exit_price: Optional[float] = None
    invested: float = 0.0
    current_value: float = 0.0
    shares_held: float = 0.0
    pnl: float = 0.0
    closed: bool = False
    trades: list = field(default_factory=list)


@dataclass
class CopyStrategyConfig:
    """Copy trading strategy configuration"""
    strategy: str = "PERCENTAGE"  # PERCENTAGE, FIXED, ADAPTIVE
    copy_size: float = 10.0  # % for PERCENTAGE, $ for FIXED
    trade_multiplier: float = 1.0
    min_order_size: float = 1.0
    max_order_size: float = 100.0
    
    # Tiered multipliers for ADAPTIVE strategy
    tiers: list = field(default_factory=lambda: [
        {"min": 0, "max": 50, "multiplier": 2.0},     # Small trades: 2x
        {"min": 50, "max": 200, "multiplier": 1.5},   # Medium trades: 1.5x
        {"min": 200, "max": 1000, "multiplier": 1.0}, # Large trades: 1x
        {"min": 1000, "max": float('inf'), "multiplier": 0.5},  # Very large: 0.5x
    ])


class TraderScanner:
    """
    Scans Polymarket to discover profitable traders
    Uses multiple discovery methods:
    1. Extract traders from order books
    2. Scan recent market activity
    3. Network expansion from known traders
    """
    
    GAMMA_API = "https://gamma-api.polymarket.com"
    DATA_API = "https://data-api.polymarket.com"
    CLOB_API = "https://clob.polymarket.com"
    
    # Known profitable trader addresses to start with
    SEED_TRADERS = [
        "0x7c3db723f1d4d8cb9c550095203b686cb11e5c6b",  # From vladmeer
        "0x6bab41a0dc40d6dd4c1a915b8c01969479fd1292",
        "0xa4b366ad22fc0d06f1e934ff468e8922431a87b8",
    ]
    
    def __init__(
        self,
        history_days: int = 30,
        min_trades: int = 50,
        min_win_rate: float = 0.55,
        starting_capital: float = 1000.0,
        copy_percentage: float = 1.0,
        multiplier: float = 1.0,
    ):
        self.history_days = history_days
        self.min_trades = min_trades
        self.min_win_rate = min_win_rate
        self.starting_capital = starting_capital
        self.copy_percentage = copy_percentage
        self.multiplier = multiplier
        
        self._session: Optional[aiohttp.ClientSession] = None
        self.discovered_traders: set[str] = set()
        self.analyzed_traders: list[TraderAnalysis] = []
    
    async def __aenter__(self):
        timeout = aiohttp.ClientTimeout(total=30)
        self._session = aiohttp.ClientSession(timeout=timeout)
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self._session:
            await self._session.close()
    
    async def discover_traders_from_markets(
        self, 
        max_markets: int = 50,
        max_traders: int = 500
    ) -> set[str]:
        """Discover traders by scanning active market order books"""
        logger.info(f"🔍 Scanning up to {max_markets} markets for traders...")
        
        traders = set()
        
        try:
            # Fetch active markets
            async with self._session.get(
                f"{self.GAMMA_API}/markets",
                params={"limit": max_markets, "closed": "false"}
            ) as response:
                if response.status != 200:
                    logger.warning(f"Failed to fetch markets: {response.status}")
                    return traders
                
                markets = await response.json()
                logger.info(f"Found {len(markets)} active markets")
                
                # Extract traders from order books
                for market in markets[:max_markets]:
                    tokens = market.get("tokens", [])
                    for token in tokens[:2]:  # Max 2 tokens per market
                        token_id = token.get("token_id") or token.get("tokenId")
                        if not token_id:
                            continue
                        
                        try:
                            async with self._session.get(
                                f"{self.CLOB_API}/book",
                                params={"token_id": token_id}
                            ) as book_response:
                                if book_response.status == 200:
                                    book = await book_response.json()
                                    
                                    # Extract from bids and asks
                                    for bid in book.get("bids", []):
                                        if bid.get("owner"):
                                            traders.add(bid["owner"].lower())
                                    for ask in book.get("asks", []):
                                        if ask.get("owner"):
                                            traders.add(ask["owner"].lower())
                                            
                        except Exception as e:
                            continue
                        
                        await asyncio.sleep(0.1)  # Rate limiting
                    
                    if len(traders) >= max_traders:
                        break
                        
        except Exception as e:
            logger.error(f"Error discovering traders: {e}")
        
        self.discovered_traders.update(traders)
        logger.info(f"✅ Discovered {len(traders)} unique traders")
        return traders
    
    async def fetch_trader_activity(
        self, 
        address: str,
        limit: int = 500
    ) -> list[dict]:
        """Fetch trading activity for a trader"""
        trades = []
        
        since_timestamp = int((datetime.now(timezone.utc) - timedelta(days=self.history_days)).timestamp())
        
        try:
            offset = 0
            batch_size = 100
            
            while len(trades) < limit:
                async with self._session.get(
                    f"{self.DATA_API}/activity",
                    params={
                        "user": address,
                        "type": "TRADE",
                        "limit": batch_size,
                        "offset": offset
                    },
                    headers={"User-Agent": "Mozilla/5.0"}
                ) as response:
                    if response.status != 200:
                        break
                    
                    data = await response.json()
                    if not data:
                        break
                    
                    # Filter by timestamp
                    for trade in data:
                        if trade.get("timestamp", 0) >= since_timestamp:
                            trades.append(trade)
                    
                    if len(data) < batch_size:
                        break
                    
                    offset += batch_size
                    await asyncio.sleep(0.1)
                    
        except Exception as e:
            logger.debug(f"Error fetching activity for {address[:10]}...: {e}")
        
        return sorted(trades, key=lambda x: x.get("timestamp", 0))
    
    async def fetch_trader_positions(self, address: str) -> list[dict]:
        """Fetch current positions for a trader"""
        try:
            async with self._session.get(
                f"{self.DATA_API}/positions",
                params={"user": address},
                headers={"User-Agent": "Mozilla/5.0"}
            ) as response:
                if response.status == 200:
                    return await response.json()
        except Exception as e:
            logger.debug(f"Error fetching positions for {address[:10]}...: {e}")
        
        return []
    
    async def simulate_copy_trading(
        self,
        address: str,
        trades: list[dict]
    ) -> TraderAnalysis:
        """Simulate copy trading a trader to calculate metrics"""
        analysis = TraderAnalysis(address=address)
        
        if len(trades) < self.min_trades:
            analysis.error = f"Not enough trades ({len(trades)} < {self.min_trades})"
            analysis.status = "poor"
            return analysis
        
        # Initialize simulation
        capital = self.starting_capital
        positions: dict[str, SimulatedPosition] = {}
        total_invested = 0.0
        copied_trades = 0
        skipped_trades = 0
        
        # Track capital over time for risk metrics
        capital_history = [capital]
        
        for trade in trades:
            # Calculate order size based on copy strategy
            trader_size = trade.get("usdcSize", 0)
            order_size = trader_size * (self.copy_percentage / 100) * self.multiplier
            
            # Apply limits
            if order_size < 1.0:  # Min order
                skipped_trades += 1
                continue
            
            if order_size > capital * 0.95:
                order_size = capital * 0.95
                if order_size < 1.0:
                    skipped_trades += 1
                    continue
            
            asset = trade.get("asset", "")
            outcome = trade.get("outcome", "")
            price = trade.get("price", 0.5)
            side = trade.get("side", "BUY")
            position_key = f"{asset}:{outcome}"
            
            if side == "BUY":
                shares = order_size / price if price > 0 else 0
                
                if position_key not in positions:
                    positions[position_key] = SimulatedPosition(
                        market=trade.get("market", asset),
                        outcome=outcome,
                        entry_price=price
                    )
                
                pos = positions[position_key]
                pos.shares_held += shares
                pos.invested += order_size
                pos.current_value = pos.shares_held * price
                pos.trades.append({
                    "side": "BUY",
                    "price": price,
                    "size": shares,
                    "usdcSize": order_size
                })
                
                capital -= order_size
                total_invested += order_size
                copied_trades += 1
                
            elif side == "SELL":
                if position_key in positions:
                    pos = positions[position_key]
                    if pos.shares_held > 0:
                        # Sell proportionally
                        sell_ratio = min(order_size / (pos.shares_held * price), 1.0)
                        shares_to_sell = pos.shares_held * sell_ratio
                        sell_value = shares_to_sell * price
                        
                        pos.shares_held -= shares_to_sell
                        pos.current_value = pos.shares_held * price
                        pos.trades.append({
                            "side": "SELL",
                            "price": price,
                            "size": shares_to_sell,
                            "usdcSize": sell_value
                        })
                        
                        if pos.shares_held < 0.001:
                            pos.closed = True
                        
                        capital += sell_value
                        copied_trades += 1
                    else:
                        skipped_trades += 1
                else:
                    skipped_trades += 1
            
            # Track capital
            position_value = sum(p.current_value for p in positions.values() if not p.closed)
            capital_history.append(capital + position_value)
        
        # Fetch current prices for open positions
        trader_positions = await self.fetch_trader_positions(address)
        realized_pnl = 0.0
        unrealized_pnl = 0.0
        
        for key, pos in positions.items():
            if not pos.closed and pos.shares_held > 0:
                # Try to get current price
                asset_id = key.split(":")[0]
                current_price = pos.entry_price  # Default to entry
                
                for tp in trader_positions:
                    if tp.get("asset") == asset_id and tp.get("size", 0) > 0:
                        current_price = tp.get("currentValue", 0) / tp.get("size", 1)
                        break
                
                pos.current_value = pos.shares_held * current_price
                pos.pnl = pos.current_value - pos.invested
                unrealized_pnl += pos.pnl
            elif pos.closed:
                # Calculate realized PnL
                total_bought = sum(t["usdcSize"] for t in pos.trades if t["side"] == "BUY")
                total_sold = sum(t["usdcSize"] for t in pos.trades if t["side"] == "SELL")
                pos.pnl = total_sold - total_bought
                realized_pnl += pos.pnl
        
        # Calculate final metrics
        current_capital = capital + sum(
            p.current_value for p in positions.values() if not p.closed
        )
        
        total_pnl = current_capital - self.starting_capital
        roi = (total_pnl / self.starting_capital) * 100
        
        closed_positions = [p for p in positions.values() if p.closed]
        winning_positions = [p for p in closed_positions if p.pnl > 0]
        win_rate = len(winning_positions) / len(closed_positions) * 100 if closed_positions else 0
        
        avg_trade_size = total_invested / copied_trades if copied_trades > 0 else 0
        
        # Risk metrics
        max_drawdown = self._calculate_max_drawdown(capital_history)
        sharpe_ratio = self._calculate_sharpe_ratio(capital_history)
        profit_factor = self._calculate_profit_factor(positions)
        
        # Determine status
        if roi > 20 and win_rate > 60:
            status = "excellent"
        elif roi > 10 and win_rate > 55:
            status = "good"
        elif roi > 0:
            status = "average"
        elif roi > -10:
            status = "poor"
        else:
            status = "bad"
        
        # Update analysis
        analysis.roi = round(roi, 2)
        analysis.total_pnl = round(total_pnl, 2)
        analysis.win_rate = round(win_rate, 1)
        analysis.total_trades = len(trades)
        analysis.copied_trades = copied_trades
        analysis.avg_trade_size = round(avg_trade_size, 2)
        analysis.open_positions = len([p for p in positions.values() if not p.closed])
        analysis.closed_positions = len(closed_positions)
        analysis.max_drawdown = round(max_drawdown, 2)
        analysis.sharpe_ratio = round(sharpe_ratio, 2)
        analysis.profit_factor = round(profit_factor, 2)
        analysis.status = status
        
        if trades:
            analysis.last_activity_time = trades[-1].get("timestamp", 0)
            analysis.last_activity_date = datetime.fromtimestamp(
                analysis.last_activity_time, tz=timezone.utc
            ).strftime("%Y-%m-%d %H:%M")
        
        return analysis
    
    def _calculate_max_drawdown(self, capital_history: list[float]) -> float:
        """Calculate maximum drawdown percentage"""
        if len(capital_history) < 2:
            return 0.0
        
        peak = capital_history[0]
        max_dd = 0.0
        
        for value in capital_history:
            if value > peak:
                peak = value
            dd = (peak - value) / peak * 100 if peak > 0 else 0
            max_dd = max(max_dd, dd)
        
        return max_dd
    
    def _calculate_sharpe_ratio(self, capital_history: list[float]) -> float:
        """Calculate Sharpe ratio (simplified)"""
        if len(capital_history) < 10:
            return 0.0
        
        returns = []
        for i in range(1, len(capital_history)):
            if capital_history[i-1] > 0:
                ret = (capital_history[i] - capital_history[i-1]) / capital_history[i-1]
                returns.append(ret)
        
        if not returns:
            return 0.0
        
        avg_return = sum(returns) / len(returns)
        
        if len(returns) > 1:
            variance = sum((r - avg_return) ** 2 for r in returns) / (len(returns) - 1)
            std_dev = variance ** 0.5
        else:
            std_dev = 0.0
        
        # Annualized (assuming daily returns)
        if std_dev > 0:
            sharpe = (avg_return * 252) / (std_dev * (252 ** 0.5))
        else:
            sharpe = 0.0
        
        return sharpe
    
    def _calculate_profit_factor(self, positions: dict) -> float:
        """Calculate profit factor (gross profit / gross loss)"""
        gross_profit = 0.0
        gross_loss = 0.0
        
        for pos in positions.values():
            if pos.pnl > 0:
                gross_profit += pos.pnl
            else:
                gross_loss += abs(pos.pnl)
        
        if gross_loss > 0:
            return gross_profit / gross_loss
        elif gross_profit > 0:
            return float('inf')
        else:
            return 0.0
    
    async def analyze_trader(self, address: str) -> TraderAnalysis:
        """Complete analysis of a single trader"""
        logger.debug(f"Analyzing trader {address[:10]}...")
        
        trades = await self.fetch_trader_activity(address)
        analysis = await self.simulate_copy_trading(address, trades)
        
        self.analyzed_traders.append(analysis)
        return analysis
    
    async def scan_and_rank_traders(
        self,
        addresses: list[str] = None,
        max_analyze: int = 50
    ) -> list[TraderAnalysis]:
        """Scan and rank multiple traders"""
        if addresses is None:
            addresses = list(self.discovered_traders) or self.SEED_TRADERS
        
        logger.info(f"🔍 Analyzing {min(len(addresses), max_analyze)} traders...")
        
        results = []
        for i, address in enumerate(addresses[:max_analyze]):
            logger.debug(f"[{i+1}/{min(len(addresses), max_analyze)}] {address[:10]}...")
            
            analysis = await self.analyze_trader(address)
            results.append(analysis)
            
            await asyncio.sleep(0.2)  # Rate limiting
        
        # Sort by ROI
        results.sort(key=lambda x: x.roi, reverse=True)
        
        # Print summary
        profitable = [r for r in results if r.roi > 0 and not r.error]
        excellent = [r for r in results if r.status == "excellent"]
        good = [r for r in results if r.status == "good"]
        
        logger.info(f"""
📊 SCAN COMPLETE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Total Analyzed:     {len(results)}
Profitable:         {len(profitable)} ({len(profitable)/len(results)*100:.1f}%)
Excellent (🏆):     {len(excellent)}
Good (✅):          {len(good)}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
""")
        
        if excellent:
            logger.info("🏆 EXCELLENT TRADERS (Copy these!):")
            for t in excellent[:5]:
                logger.info(f"  • {t.address[:10]}... ROI: +{t.roi}% | Win: {t.win_rate}%")
                logger.info(f"    {t.profile_url}")
        
        return results
    
    def get_top_traders(
        self,
        min_roi: float = 10.0,
        min_win_rate: float = 55.0,
        min_trades: int = 50
    ) -> list[TraderAnalysis]:
        """Filter and return top traders"""
        return [
            t for t in self.analyzed_traders
            if t.roi >= min_roi 
            and t.win_rate >= min_win_rate
            and t.copied_trades >= min_trades
            and not t.error
        ]
    
    def save_results(self, filepath: str = "trader_scan_results.json"):
        """Save scan results to file"""
        data = {
            "scan_date": datetime.now(timezone.utc).isoformat(),
            "config": {
                "history_days": self.history_days,
                "min_trades": self.min_trades,
                "copy_percentage": self.copy_percentage,
                "multiplier": self.multiplier,
            },
            "results": [
                {
                    "address": t.address,
                    "profile_url": t.profile_url,
                    "roi": t.roi,
                    "total_pnl": t.total_pnl,
                    "win_rate": t.win_rate,
                    "total_trades": t.total_trades,
                    "copied_trades": t.copied_trades,
                    "avg_trade_size": t.avg_trade_size,
                    "open_positions": t.open_positions,
                    "closed_positions": t.closed_positions,
                    "max_drawdown": t.max_drawdown,
                    "sharpe_ratio": t.sharpe_ratio,
                    "profit_factor": t.profit_factor,
                    "status": t.status,
                    "last_activity": t.last_activity_date,
                }
                for t in self.analyzed_traders
                if not t.error
            ]
        }
        
        with open(filepath, "w") as f:
            json.dump(data, f, indent=2)
        
        logger.info(f"✅ Results saved to {filepath}")


async def run_trader_scan(
    history_days: int = 30,
    max_markets: int = 50,
    max_traders: int = 50,
    output_file: str = None
) -> list[TraderAnalysis]:
    """Convenience function to run a full trader scan"""
    async with TraderScanner(history_days=history_days) as scanner:
        # Discover traders from markets
        await scanner.discover_traders_from_markets(
            max_markets=max_markets,
            max_traders=max_traders * 2
        )
        
        # Add seed traders
        for addr in scanner.SEED_TRADERS:
            scanner.discovered_traders.add(addr.lower())
        
        # Analyze all discovered traders
        results = await scanner.scan_and_rank_traders(max_analyze=max_traders)
        
        # Save results
        if output_file:
            scanner.save_results(output_file)
        
        return results


if __name__ == "__main__":
    # Run as standalone script
    import sys
    
    async def main():
        results = await run_trader_scan(
            history_days=30,
            max_markets=30,
            max_traders=30,
            output_file="trader_scan_results.json"
        )
        
        print(f"\nTop 10 Traders by ROI:")
        print("=" * 80)
        for i, t in enumerate(results[:10], 1):
            print(f"{i}. {t.address}")
            print(f"   ROI: {t.roi:+.1f}% | Win Rate: {t.win_rate:.1f}% | Trades: {t.copied_trades}")
            print(f"   Max DD: {t.max_drawdown:.1f}% | Sharpe: {t.sharpe_ratio:.2f}")
            print()
    
    asyncio.run(main())
