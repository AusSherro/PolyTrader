"""
Polymarket Trading Bot
AI-powered trading bot for Polymarket prediction markets
Enhanced with MCP Server-style features
"""

from .config import settings
from .signal_sweep import SignalSweep, MarketData, MarketSignal
from .evaluator import MarketEvaluator, ModelPrediction
from .trading_engine import TradingEngine, PositionManager
from .copy_trading import TopTraderTracker, CopyTrader, InsiderFlowAnalyzer
from .ai_analyzer import OpenAIAnalyzer, AIAnalysis, Recommendation, RiskLevel, MarketInsight
from .trader_scanner import TraderScanner, TraderAnalysis, run_trader_scan
from .advanced_copy import AdvancedCopyTrader, CopyStrategyEngine, StalePositionManager
from .risk_analytics import RiskAnalyzer, RiskMetrics
from .websocket_feed import WebSocketFeed, RealTimeMonitor, PriceUpdate, TradeAlert
from .smart_execution import SmartExecutor, ExecutionStrategy, OrderResult
from .market_discovery import MarketDiscovery, MarketOpportunity, TrendingMarket
from .bot import TradingBot

__version__ = "0.5.0"
__all__ = [
    "settings",
    "SignalSweep",
    "MarketData",
    "MarketSignal",
    "MarketEvaluator",
    "ModelPrediction",
    "TradingEngine",
    "PositionManager",
    "TopTraderTracker",
    "CopyTrader",
    "InsiderFlowAnalyzer",
    "OpenAIAnalyzer",
    "AIAnalysis",
    "Recommendation",
    "RiskLevel",
    "MarketInsight",
    "TraderScanner",
    "TraderAnalysis",
    "run_trader_scan",
    "AdvancedCopyTrader",
    "CopyStrategyEngine",
    "StalePositionManager",
    "RiskAnalyzer",
    "RiskMetrics",
    # New MCP-style modules
    "WebSocketFeed",
    "RealTimeMonitor",
    "PriceUpdate",
    "TradeAlert",
    "SmartExecutor",
    "ExecutionStrategy",
    "OrderResult",
    "MarketDiscovery",
    "MarketOpportunity",
    "TrendingMarket",
    "TradingBot",
]
