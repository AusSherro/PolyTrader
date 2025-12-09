"""
Main Bot Orchestrator
Coordinates signal sweep, evaluation, and trading
Runs the main loop every few minutes
"""
import asyncio
import signal
import sys
from datetime import datetime
from typing import Optional
from loguru import logger
import schedule

from .config import settings, TradingMode
from .signal_sweep import SignalSweep, MarketSignal
from .evaluator import MarketEvaluator, ModelPrediction, OnlineTrainer
from .trading_engine import TradingEngine, TradeDecision
from .copy_trading import TopTraderTracker, CopyTrader, InsiderFlowAnalyzer
from .ai_analyzer import OpenAIAnalyzer, AIAnalysis, Recommendation, RiskLevel
from .risk_analytics import RiskAnalyzer
from .trader_scanner import TraderScanner, run_trader_scan
from .advanced_copy import AdvancedCopyTrader, CopyStrategyEngine
# New MCP-style modules
from .websocket_feed import WebSocketFeed, RealTimeMonitor, PriceUpdate, TradeAlert
from .smart_execution import SmartExecutor, ExecutionStrategy, QuickExecutor
from .market_discovery import MarketDiscovery, MarketOpportunity, TrendingMarket


class TradingBot:
    """
    Main trading bot orchestrator
    Implements the full pipeline:
    1. Signal Sweep - Gather market data and signals
    2. Neural Net Evaluation - Score markets for mispricing
    3. Auto Trading - Execute trades and manage positions
    """
    
    def __init__(self, mode: TradingMode = None, enable_copy_trading: bool = False):
        self.mode = mode or settings.trading_mode
        self.running = False
        self.enable_copy_trading = enable_copy_trading
        
        # Initialize components
        self.signal_sweep: Optional[SignalSweep] = None
        self.evaluator = MarketEvaluator()
        self.trading_engine = TradingEngine(mode=self.mode)
        self.trainer = OnlineTrainer()
        
        # AI analyzer (uses OpenAI if API key is set)
        self.ai_analyzer: Optional[OpenAIAnalyzer] = None
        self.ai_analyses: dict[str, AIAnalysis] = {}
        
        # Risk analytics
        self.risk_analyzer = RiskAnalyzer()
        
        # Copy trading components (basic)
        self.trader_tracker: Optional[TopTraderTracker] = None
        self.copy_trader: Optional[CopyTrader] = None
        self.flow_analyzer: Optional[InsiderFlowAnalyzer] = None
        
        # Advanced copy trading
        self.advanced_copy_trader: Optional[AdvancedCopyTrader] = None
        self.trader_scanner: Optional[TraderScanner] = None
        
        # New MCP-style components
        self.websocket_feed: Optional[WebSocketFeed] = None
        self.realtime_monitor: Optional[RealTimeMonitor] = None
        self.smart_executor: Optional[SmartExecutor] = None
        self.market_discovery: Optional[MarketDiscovery] = None
        self.price_alerts: list[TradeAlert] = []  # Recent alerts
        self.discovered_opportunities: list[MarketOpportunity] = []
        
        # Stats
        self.cycles_completed = 0
        self.last_cycle_time: Optional[datetime] = None
        self.last_ai_cycle: int = 0  # Track when we last ran AI analysis
        self.opportunities_found = 0
        self.trades_executed = 0
        self.copy_trades_executed = 0
        self.last_trader_scan: Optional[datetime] = None
        
        # Configure logging
        self._setup_logging()
        
        logger.info(f"Trading bot initialized in {self.mode.value} mode")
        if enable_copy_trading:
            logger.info("Copy trading enabled")
    
    def _setup_logging(self):
        """Configure logging"""
        import os
        
        # Create logs directory
        os.makedirs("logs", exist_ok=True)
        
        # Remove default handler
        logger.remove()
        
        # Add console handler with color (use stdout for normal output)
        logger.add(
            sys.stdout,
            level=settings.log_level,
            format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level: <8}</level> | <cyan>{name}</cyan>:<cyan>{function}</cyan> - <level>{message}</level>",
            colorize=True,
        )
        
        # Add file handler
        logger.add(
            settings.log_file,
            rotation="1 day",
            retention="7 days",
            level="DEBUG",
            format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {name}:{function} - {message}",
        )
    
    async def run_cycle(self):
        """
        Run one complete trading cycle:
        1. Fetch market data and signals
        2. Market Discovery - Find trending/hot opportunities
        3. Evaluate markets with ML model
        4. AI Analysis with BUY/SELL recommendations
        5. Make trading decisions
        6. Execute trades with Smart Execution
        7. Rebalance existing positions
        """
        cycle_start = datetime.utcnow()
        logger.info("=" * 50)
        logger.info(f"Starting trading cycle #{self.cycles_completed + 1}")
        logger.info("=" * 50)
        
        try:
            # Step 1: Signal Sweep
            logger.info("Step 1: Signal Sweep")
            async with SignalSweep() as sweep:
                self.signal_sweep = sweep
                signals = await sweep.generate_signals()
                logger.info(f"Generated {len(signals)} market signals")
            
            # Step 1.5: Market Discovery (find hot opportunities)
            if self.market_discovery:
                logger.info("Step 1.5: 🔍 Market Discovery")
                try:
                    # Get trending markets
                    trending = await self.market_discovery.get_trending_markets(limit=5)
                    if trending:
                        logger.info(f"  🔥 {len(trending)} trending markets:")
                        for tm in trending[:3]:
                            logger.info(f"    • {tm.question[:50]}... (Vol: ${tm.volume_24h:,.0f})")
                    
                    # Find price dislocations (wide spreads = opportunity)
                    dislocations = await self.market_discovery.find_price_dislocations(min_spread=0.08)
                    if dislocations:
                        logger.info(f"  💰 {len(dislocations)} price dislocations (wide spreads)")
                        self.discovered_opportunities = dislocations
                    
                    # Get closing soon markets (high urgency)
                    closing = await self.market_discovery.get_closing_soon(hours=48, limit=5)
                    if closing:
                        logger.info(f"  ⏰ {len(closing)} markets closing soon")
                except Exception as e:
                    logger.debug(f"Market discovery: {e}")
            
            # Step 2: AI Analysis with BUY/SELL Recommendations
            should_run_ai = (
                settings.enable_ai and
                settings.openai_api_key and 
                settings.openai_api_key != "your_openai_key" and
                (self.cycles_completed - self.last_ai_cycle) >= settings.ai_analysis_interval
            )
            
            if should_run_ai:
                logger.info(f"Step 2: 🧠 AI Analysis with Recommendations")
                async with OpenAIAnalyzer() as ai:
                    self.ai_analyzer = ai
                    # Analyze markets - prioritize by edge potential (spread + signal strength)
                    sorted_by_edge_potential = sorted(
                        signals,
                        key=lambda s: abs(s.composite_score) + (s.market.spread * 10),
                        reverse=True
                    )
                    self.ai_analyses = await ai.batch_analyze_signals(
                        sorted_by_edge_potential, 
                        max_markets=settings.ai_max_markets
                    )
                    self.last_ai_cycle = self.cycles_completed
                    
                    # Get batch recommendations for actionable insights
                    market_ids = [s.market.id for s in sorted_by_edge_potential[:settings.ai_max_markets]]
                    recommendations = await ai.batch_recommendations(market_ids)
                    
                    # Log strong signals
                    buy_signals = [(mid, rec) for mid, rec in recommendations.items() 
                                   if rec in (Recommendation.STRONG_BUY, Recommendation.BUY)]
                    sell_signals = [(mid, rec) for mid, rec in recommendations.items()
                                    if rec in (Recommendation.STRONG_SELL, Recommendation.SELL)]
                    
                    if buy_signals:
                        logger.info(f"  📈 {len(buy_signals)} BUY recommendations")
                    if sell_signals:
                        logger.info(f"  📉 {len(sell_signals)} SELL recommendations")
                    
                    # Enhance signals with AI analysis
                    for signal in signals:
                        if signal.market.id in self.ai_analyses:
                            analysis = self.ai_analyses[signal.market.id]
                            # Boost signal with AI sentiment
                            signal.news_sentiment = (signal.news_sentiment + analysis.sentiment_score) / 2
                            signal.confidence = max(signal.confidence, analysis.confidence)
                            
                            # Apply recommendation boost
                            if analysis.recommendation in (Recommendation.STRONG_BUY, Recommendation.BUY):
                                signal.composite_score = abs(signal.composite_score) * 1.2
                            elif analysis.recommendation in (Recommendation.STRONG_SELL, Recommendation.SELL):
                                signal.composite_score = -abs(signal.composite_score) * 1.2
                    
                    logger.info(f"  ✅ AI analyzed {len(self.ai_analyses)} markets")
            elif self.ai_analyses:
                # Reuse previous AI analysis
                logger.info(f"Step 2: Using cached AI analysis ({len(self.ai_analyses)} markets)")
                for signal in signals:
                    if signal.market.id in self.ai_analyses:
                        analysis = self.ai_analyses[signal.market.id]
                        signal.news_sentiment = (signal.news_sentiment + analysis.sentiment_score) / 2
                        signal.confidence = max(signal.confidence, analysis.confidence)
            
            # Step 3: Neural Net Evaluation
            logger.info("Step 3: Neural Net Evaluation")
            predictions = self.evaluator.evaluate_all(signals)
            opportunities = self.evaluator.get_trading_opportunities(predictions)
            self.opportunities_found += len(opportunities)
            logger.info(f"Found {len(opportunities)} trading opportunities")
            
            # Step 4: Trading Decisions
            logger.info("Step 4: Making Trading Decisions")
            decisions = []
            signal_map = {s.market.id: s for s in signals}
            
            for pred in opportunities[:10]:  # Limit to top 10 opportunities
                signal = signal_map.get(pred.market_id)
                if signal:
                    decision = self.trading_engine.make_decision(signal, pred)
                    if decision:
                        decisions.append(decision)
                        # Record for training
                        self.trainer.record_prediction(pred, signal)
            
            logger.info(f"Made {len(decisions)} trading decisions")
            
            # Step 5: Execute Trades with Smart Execution
            logger.info("Step 5: ⚡ Executing Trades (Smart Execution)")
            for decision in decisions:
                # Use smart executor if available and trade size warrants it
                if self.smart_executor and decision.size >= 50:
                    try:
                        # Choose execution strategy based on urgency
                        strategy = ExecutionStrategy.AGGRESSIVE if decision.signal.confidence > 0.8 else ExecutionStrategy.LIMIT
                        
                        result = await self.smart_executor.execute_order(
                            token_id=decision.token_id,
                            side="BUY",
                            size=decision.size,
                            expected_price=decision.price,
                            strategy=strategy
                        )
                        if result.status.value == "filled":
                            self.trades_executed += 1
                            logger.info(
                                f"⚡ Smart execution: {decision.side.value} "
                                f"${result.filled_size:.2f} @ {result.average_price:.4f} "
                                f"(slippage: {result.slippage:.2f}%)"
                            )
                        else:
                            logger.warning(f"Smart execution failed: {result.status.value}")
                            # Fallback to regular execution
                            order = await self.trading_engine.execute_trade(decision)
                            if order:
                                self.trades_executed += 1
                    except Exception as e:
                        logger.warning(f"Smart executor error, falling back: {e}")
                        order = await self.trading_engine.execute_trade(decision)
                        if order:
                            self.trades_executed += 1
                else:
                    # Regular execution for smaller trades
                    order = await self.trading_engine.execute_trade(decision)
                    if order:
                        self.trades_executed += 1
                        logger.info(
                            f"Trade executed: {decision.side.value} "
                            f"${decision.size:.2f} on {decision.signal.market.question[:50]}..."
                        )
                await asyncio.sleep(0.5)  # Rate limiting
            
            # Step 6: Rebalance Positions
            logger.info("Step 6: Rebalancing Positions")
            await self.trading_engine.rebalance_positions(signals, self.signal_sweep)
            
            # Step 7: Copy Trading (if enabled)
            if self.enable_copy_trading and self.copy_trader:
                logger.info("Step 7: Copy Trading")
                await self._run_copy_trading()
            
            # Step 8: Insider Flow Analysis
            if self.trader_tracker:
                logger.info("Step 8: Insider Flow Analysis")
                await self._analyze_insider_flow(signals)
            
            # Log cycle summary
            self.cycles_completed += 1
            self.last_cycle_time = cycle_start
            
            position_summary = self.trading_engine.position_manager.get_position_summary()
            cycle_duration = (datetime.utcnow() - cycle_start).total_seconds()
            
            logger.info("-" * 50)
            logger.info("📊 Cycle Summary:")
            logger.info(f"  Duration: {cycle_duration:.1f}s")
            logger.info(f"  Markets scanned: {len(signals)}")
            logger.info(f"  Opportunities: {len(opportunities)}")
            logger.info(f"  Trades executed: {len([d for d in decisions if True])}")
            if self.enable_copy_trading:
                logger.info(f"  Copy trades: {self.copy_trades_executed}")
            if self.discovered_opportunities:
                logger.info(f"  🔍 Discovered opportunities: {len(self.discovered_opportunities)}")
            if self.ai_analyses:
                actionable = sum(1 for a in self.ai_analyses.values() if a.is_actionable)
                logger.info(f"  🧠 AI actionable signals: {actionable}")
            logger.info(f"  Open positions: {position_summary['n_positions']}")
            logger.info(f"  Winners: {position_summary.get('winning_positions', 0)} 🟢 | Losers: {position_summary.get('losing_positions', 0)} 🔴")
            logger.info(f"  Unrealized P&L: ${position_summary['unrealized_pnl']:.2f}")
            logger.info(f"  Realized P&L: ${position_summary['realized_pnl']:.2f}")
            
            # Show positions breakdown every 5 cycles
            if self.cycles_completed % 5 == 0 and position_summary['n_positions'] > 0:
                self.trading_engine.position_manager.print_positions_summary()
            
            logger.info("-" * 50)
            
            # Step 9: Risk Report (every 10 cycles)
            if self.cycles_completed % 10 == 0:
                logger.info("Step 9: Risk Analysis")
                try:
                    metrics = self.risk_analyzer.get_portfolio_metrics()
                    if metrics.total_trades > 0:
                        logger.info(f"  Win Rate: {metrics.win_rate:.1f}%")
                        logger.info(f"  Sharpe Ratio: {metrics.sharpe_ratio:.2f}")
                        logger.info(f"  Max Drawdown: {metrics.max_drawdown:.1f}%")
                        logger.info(f"  Score: {metrics.overall_score:.0f}/100")
                except Exception as e:
                    logger.debug(f"Risk analysis skipped: {e}")
            
        except Exception as e:
            logger.error(f"Error in trading cycle: {e}")
            import traceback
            logger.error(traceback.format_exc())
    
    async def _run_copy_trading(self):
        """Execute copy trading logic"""
        if not self.copy_trader:
            return
        
        try:
            # Scan for trades to copy
            trades_to_copy = await self.copy_trader.scan_for_copies()
            
            for activity in trades_to_copy:
                if activity.should_copy and activity.copy_size > 0:
                    logger.info(
                        f"Copying trade from {activity.trader_name or activity.trader_address[:8]}...: "
                        f"{activity.side} ${activity.copy_size:.2f} on {activity.market_question[:40]}..."
                    )
                    
                    # Create a synthetic decision for the copy trade
                    from .trading_engine import TradeDecision, PositionSide
                    
                    decision = TradeDecision(
                        market_id=activity.market_id,
                        token_id="",  # Would need to lookup
                        action="open_long" if activity.side == "YES" else "open_short",
                        side=PositionSide.YES if activity.side == "YES" else PositionSide.NO,
                        size=activity.copy_size,
                        price=activity.price,
                        reason=f"Copy trade from {activity.trader_name or activity.trader_address[:8]}",
                        prediction=None,
                        signal=None,
                    )
                    
                    # Execute the copy trade
                    # Note: In production, would need proper token_id lookup
                    self.copy_trader.mark_as_copied(activity)
                    self.copy_trades_executed += 1
                    
        except Exception as e:
            logger.error(f"Error in copy trading: {e}")
    
    async def _analyze_insider_flow(self, signals: list[MarketSignal]):
        """Analyze insider flow for all markets"""
        if not self.flow_analyzer:
            return
        
        try:
            # Calculate flow for each market
            for signal in signals:
                self.trader_tracker.calculate_insider_flow(signal.market.id)
            
            # Get hot markets
            hot_markets = self.flow_analyzer.get_hot_markets(min_flow=10000)
            if hot_markets:
                logger.info(f"🔥 Hot insider flow in {len(hot_markets)} markets:")
                for flow in hot_markets[:5]:
                    direction = "📈 BULLISH" if flow.net_flow > 0 else "📉 BEARISH"
                    logger.info(f"  {direction}: ${abs(flow.net_flow):,.0f} flow")
            
            # Get smart money signals
            smart_signals = self.flow_analyzer.get_smart_money_signals(min_score=0.5)
            if smart_signals:
                logger.info(f"🧠 Smart money signals in {len(smart_signals)} markets")
                
        except Exception as e:
            logger.error(f"Error analyzing insider flow: {e}")
    
    async def follow_trader(self, address: str):
        """Start following a trader for copy trading"""
        if not self.trader_tracker:
            async with TopTraderTracker() as tracker:
                self.trader_tracker = tracker
                self.copy_trader = CopyTrader(tracker)
                self.flow_analyzer = InsiderFlowAnalyzer(tracker)
        
        self.trader_tracker.follow_trader(address)
        logger.info(f"Now following trader: {address}")
    
    async def unfollow_trader(self, address: str):
        """Stop following a trader"""
        if self.trader_tracker:
            self.trader_tracker.unfollow_trader(address)
    
    async def get_top_traders(self, limit: int = 20) -> list:
        """Get top performing traders"""
        if not self.trader_tracker:
            async with TopTraderTracker() as tracker:
                return await tracker.fetch_leaderboard(limit)
        return await self.trader_tracker.fetch_leaderboard(limit)
    
    async def scan_for_traders(
        self, 
        max_markets: int = 30, 
        max_traders: int = 50,
        min_roi: float = 10.0
    ) -> list:
        """
        Scan markets to discover profitable traders automatically
        Uses the advanced trader scanner to find copy-worthy traders
        """
        logger.info("🔍 Starting trader discovery scan...")
        
        results = await run_trader_scan(
            history_days=30,
            max_markets=max_markets,
            max_traders=max_traders,
            output_file=str(settings.data_dir / "trader_scan_results.json")
        )
        
        # Filter to profitable traders
        profitable = [t for t in results if t.roi >= min_roi and not t.error]
        
        logger.info(f"✅ Found {len(profitable)} profitable traders to copy")
        
        # Auto-follow excellent traders
        for trader in profitable[:5]:  # Top 5 only
            if trader.status in ("excellent", "good"):
                if self.advanced_copy_trader:
                    self.advanced_copy_trader.add_trader(trader.address)
                elif self.trader_tracker:
                    self.trader_tracker.follow_trader(trader.address)
        
        self.last_trader_scan = datetime.utcnow()
        return profitable
    
    async def setup_advanced_copy_trading(
        self,
        strategy: str = "ADAPTIVE",
        copy_size: float = 10.0,
        balance: float = 1000.0
    ):
        """Initialize advanced copy trading with strategy engine"""
        self.advanced_copy_trader = AdvancedCopyTrader(
            strategy=strategy,
            copy_size=copy_size,
            balance=balance,
            paper_trading=(self.mode == TradingMode.PAPER)
        )
        await self.advanced_copy_trader.__aenter__()
        logger.info(f"🚀 Advanced copy trading initialized: {strategy} strategy")
    
    def get_risk_report(self) -> dict:
        """Get comprehensive risk report"""
        metrics = self.risk_analyzer.get_portfolio_metrics()
        return {
            "total_return": metrics.total_return,
            "sharpe_ratio": metrics.sharpe_ratio,
            "sortino_ratio": metrics.sortino_ratio,
            "max_drawdown": metrics.max_drawdown,
            "win_rate": metrics.win_rate,
            "profit_factor": metrics.profit_factor,
            "overall_score": metrics.overall_score,
            "total_trades": metrics.total_trades,
            "var_95": metrics.var_95,
        }
    
    async def start_realtime_monitoring(self, market_ids: list[str]) -> None:
        """
        Start real-time WebSocket monitoring for specific markets.
        Runs in background and triggers alerts on significant price moves.
        """
        if not self.websocket_feed or not self.realtime_monitor:
            logger.warning("Real-time monitoring not available")
            return
        
        logger.info(f"🔴 Starting real-time monitoring for {len(market_ids)} markets...")
        
        # Define alert callback
        async def on_alert(alert: TradeAlert):
            self.price_alerts.append(alert)
            # Keep only last 100 alerts
            if len(self.price_alerts) > 100:
                self.price_alerts = self.price_alerts[-100:]
            
            if alert.alert_type == "spike":
                logger.warning(f"🚨 PRICE SPIKE: {alert.market_id[:8]}... moved {alert.price_change_pct:.1f}%!")
            elif alert.alert_type == "whale":
                logger.info(f"🐋 WHALE TRADE: ${alert.trade_size:,.0f} on {alert.market_id[:8]}...")
        
        # Start monitoring
        await self.realtime_monitor.start_monitoring(
            market_ids=market_ids,
            alert_callback=on_alert,
            spike_threshold=5.0,  # 5% price move
            whale_threshold=1000.0  # $1000+ trades
        )
    
    async def discover_opportunities(self, min_score: int = 50) -> list:
        """
        Use Market Discovery to find trading opportunities.
        Returns list of MarketOpportunity objects with scores.
        """
        if not self.market_discovery:
            logger.warning("Market Discovery not available")
            return []
        
        # Get all opportunity types
        opportunities = await self.market_discovery.get_best_opportunities(
            limit=20,
            min_score=min_score
        )
        
        self.discovered_opportunities = opportunities
        
        # Log findings
        logger.info(f"🔍 Found {len(opportunities)} opportunities (score >= {min_score}):")
        for opp in opportunities[:5]:
            logger.info(f"  • [{opp.score}] {opp.opportunity_type.value}: {opp.market_question[:50]}...")
        
        return opportunities
    
    async def get_ai_recommendations(self, market_ids: list[str] = None) -> dict:
        """
        Get AI BUY/SELL/HOLD recommendations for markets.
        Uses enhanced AI analyzer with target prices and risk levels.
        """
        if not settings.enable_ai or not settings.openai_api_key:
            logger.warning("AI recommendations require OpenAI API key")
            return {}
        
        async with OpenAIAnalyzer() as ai:
            # Use provided market IDs or use current analyses
            if market_ids:
                recommendations = await ai.batch_recommendations(market_ids)
            elif self.ai_analyses:
                recommendations = {
                    mid: analysis.recommendation 
                    for mid, analysis in self.ai_analyses.items()
                }
            else:
                logger.warning("No markets to analyze - run a trading cycle first")
                return {}
            
            # Log recommendations
            buys = [(m, r) for m, r in recommendations.items() if r in (Recommendation.STRONG_BUY, Recommendation.BUY)]
            sells = [(m, r) for m, r in recommendations.items() if r in (Recommendation.STRONG_SELL, Recommendation.SELL)]
            holds = [(m, r) for m, r in recommendations.items() if r == Recommendation.HOLD]
            
            logger.info(f"🧠 AI Recommendations: {len(buys)} BUY, {len(sells)} SELL, {len(holds)} HOLD")
            
            return recommendations
    
    async def start(self, initial_bankroll: float = 1000.0):
        """
        Start the trading bot
        Runs continuously with scheduled cycles
        """
        logger.info("Starting trading bot...")
        logger.info(f"Initial bankroll: ${initial_bankroll:.2f}")
        logger.info(f"Mode: {self.mode.value}")
        logger.info(f"Scan interval: {settings.scan_interval_minutes} minutes")
        
        self.running = True
        self.trading_engine.update_bankroll(initial_bankroll)
        
        # Initialize NEW MCP-style components
        logger.info("🚀 Initializing smart trading components...")
        try:
            self.smart_executor = SmartExecutor()
            await self.smart_executor.__aenter__()
            logger.info("  ✅ Smart Order Execution ready")
        except Exception as e:
            logger.warning(f"  ⚠️ Smart Executor not available: {e}")
            
        try:
            self.market_discovery = MarketDiscovery()
            await self.market_discovery.__aenter__()
            logger.info("  ✅ Market Discovery ready")
        except Exception as e:
            logger.warning(f"  ⚠️ Market Discovery not available: {e}")
        
        # Initialize WebSocket for real-time monitoring (background)
        try:
            self.realtime_monitor = RealTimeMonitor()
            self.websocket_feed = self.realtime_monitor.feed
            logger.info("  ✅ Real-Time WebSocket Feed ready")
        except Exception as e:
            logger.warning(f"  ⚠️ WebSocket Feed not available: {e}")
        
        # Initialize copy trading if enabled
        if self.enable_copy_trading:
            self.trader_tracker = TopTraderTracker()
            await self.trader_tracker.__aenter__()
            self.copy_trader = CopyTrader(self.trader_tracker)
            self.flow_analyzer = InsiderFlowAnalyzer(self.trader_tracker)
            
            # Fetch initial leaderboard
            await self.trader_tracker.fetch_leaderboard()
        
        # Run initial cycle
        await self.run_cycle()
        
        # Schedule recurring cycles
        while self.running:
            try:
                await asyncio.sleep(settings.scan_interval_minutes * 60)
                if self.running:
                    await self.run_cycle()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in main loop: {e}")
                await asyncio.sleep(60)  # Wait before retry
    
    def stop(self):
        """Stop the trading bot"""
        logger.info("Stopping trading bot...")
        self.running = False
        
        # Cleanup new MCP-style components
        if self.smart_executor:
            asyncio.create_task(self.smart_executor.__aexit__(None, None, None))
        if self.market_discovery:
            asyncio.create_task(self.market_discovery.__aexit__(None, None, None))
        if self.websocket_feed:
            asyncio.create_task(self.websocket_feed.disconnect())
        
        # Cleanup copy trading
        if self.trader_tracker:
            asyncio.create_task(self.trader_tracker.__aexit__(None, None, None))
    
    def get_status(self) -> dict:
        """Get current bot status"""
        position_summary = self.trading_engine.position_manager.get_position_summary()
        
        status = {
            "running": self.running,
            "mode": self.mode.value,
            "cycles_completed": self.cycles_completed,
            "last_cycle": self.last_cycle_time.isoformat() if self.last_cycle_time else None,
            "opportunities_found": self.opportunities_found,
            "trades_executed": self.trades_executed,
            "positions": position_summary,
            "calibration": self.trainer.calculate_calibration(),
            # New MCP-style component status
            "smart_components": {
                "smart_executor": self.smart_executor is not None,
                "market_discovery": self.market_discovery is not None,
                "websocket_feed": self.websocket_feed is not None,
                "realtime_monitor": self.realtime_monitor is not None,
            },
        }
        
        # Add AI analysis stats
        if self.ai_analyses:
            actionable = sum(1 for a in self.ai_analyses.values() if a.is_actionable)
            buy_signals = sum(1 for a in self.ai_analyses.values() 
                            if a.recommendation in (Recommendation.STRONG_BUY, Recommendation.BUY))
            sell_signals = sum(1 for a in self.ai_analyses.values()
                             if a.recommendation in (Recommendation.STRONG_SELL, Recommendation.SELL))
            status["ai_analysis"] = {
                "markets_analyzed": len(self.ai_analyses),
                "actionable_signals": actionable,
                "buy_signals": buy_signals,
                "sell_signals": sell_signals,
            }
        
        # Add discovered opportunities
        if self.discovered_opportunities:
            status["discovered_opportunities"] = len(self.discovered_opportunities)
        
        # Add copy trading stats
        if self.enable_copy_trading and self.copy_trader:
            status["copy_trading"] = self.copy_trader.get_copy_stats()
            status["copy_trades_executed"] = self.copy_trades_executed
        
        return status


async def main():
    """Main entry point"""
    import argparse
    
    parser = argparse.ArgumentParser(description="Polymarket Trading Bot")
    parser.add_argument(
        "--mode", 
        choices=["paper", "live"], 
        default="paper",
        help="Trading mode (default: paper)"
    )
    parser.add_argument(
        "--bankroll",
        type=float,
        default=1000.0,
        help="Initial bankroll in USD (default: 1000)"
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run single cycle and exit"
    )
    parser.add_argument(
        "--copy-trading",
        action="store_true",
        help="Enable copy trading (follow top traders)"
    )
    parser.add_argument(
        "--follow",
        type=str,
        nargs="*",
        help="Trader addresses to follow for copy trading"
    )
    parser.add_argument(
        "--scan-traders",
        action="store_true",
        help="Scan markets to discover profitable traders"
    )
    parser.add_argument(
        "--copy-strategy",
        choices=["PERCENTAGE", "FIXED", "ADAPTIVE"],
        default="ADAPTIVE",
        help="Copy trading strategy (default: ADAPTIVE)"
    )
    parser.add_argument(
        "--risk-report",
        action="store_true",
        help="Print risk report and exit"
    )
    
    args = parser.parse_args()
    
    # Set mode
    mode = TradingMode.LIVE if args.mode == "live" else TradingMode.PAPER
    
    # Create bot
    bot = TradingBot(mode=mode, enable_copy_trading=args.copy_trading)
    
    # Handle special commands first
    if args.risk_report:
        logger.info("📊 Generating Risk Report...")
        risk = bot.get_risk_report()
        bot.risk_analyzer.print_report(bot.risk_analyzer.get_portfolio_metrics())
        return
    
    # Handle shutdown signals
    def signal_handler(sig, frame):
        logger.info("Received shutdown signal")
        bot.stop()
    
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    try:
        # Scan for traders first if requested
        if args.scan_traders:
            profitable = await bot.scan_for_traders()
            if not args.once and not args.copy_trading:
                return  # Just scan and exit
        
        if args.once:
            # Single cycle mode
            bot.trading_engine.update_bankroll(args.bankroll)
            
            # Setup copy trading if requested
            if args.copy_trading:
                bot.trader_tracker = TopTraderTracker()
                await bot.trader_tracker.__aenter__()
                bot.copy_trader = CopyTrader(bot.trader_tracker)
                bot.flow_analyzer = InsiderFlowAnalyzer(bot.trader_tracker)
                
                # Follow specified traders
                if args.follow:
                    for address in args.follow:
                        bot.trader_tracker.follow_trader(address)
            
            await bot.run_cycle()
        else:
            # Continuous mode
            # Setup advanced copy trading if using new strategies
            if args.copy_trading and args.copy_strategy:
                await bot.setup_advanced_copy_trading(
                    strategy=args.copy_strategy,
                    copy_size=10.0,
                    balance=args.bankroll
                )
            
            # Follow specified traders before starting
            if args.follow and args.copy_trading:
                for address in args.follow:
                    if bot.advanced_copy_trader:
                        bot.advanced_copy_trader.add_trader(address)
                    else:
                        await bot.follow_trader(address)
            
            await bot.start(initial_bankroll=args.bankroll)
    except KeyboardInterrupt:
        logger.info("Keyboard interrupt received")
    finally:
        bot.stop()
        logger.info("Bot shutdown complete")
        
        # Print final status
        status = bot.get_status()
        logger.info(f"Final Status: {status}")


if __name__ == "__main__":
    asyncio.run(main())
