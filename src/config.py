"""
Configuration module for Polymarket Trading Bot
Handles all settings, API keys, and trading parameters
"""
import os
from typing import Optional
from pydantic_settings import BaseSettings
from pydantic import Field
from enum import Enum


class SignatureType(int, Enum):
    """Polymarket signature types"""
    EOA = 0  # MetaMask, hardware wallets
    EMAIL_MAGIC = 1  # Email/Magic wallet
    BROWSER_PROXY = 2  # Browser wallet proxy


class TradingMode(str, Enum):
    """Trading operation modes"""
    PAPER = "paper"  # Simulated trading
    LIVE = "live"  # Real trading


class Settings(BaseSettings):
    """Application settings loaded from environment variables"""
    
    # Polymarket Configuration
    polymarket_host: str = "https://clob.polymarket.com"
    gamma_api_host: str = "https://gamma-api.polymarket.com"
    chain_id: int = 137  # Polygon mainnet
    
    polymarket_private_key: str = Field(..., env="POLYMARKET_PRIVATE_KEY")
    polymarket_funder_address: Optional[str] = Field(None, env="POLYMARKET_FUNDER_ADDRESS")
    polymarket_signature_type: int = Field(0, env="POLYMARKET_SIGNATURE_TYPE")
    
    # News API
    news_api_key: Optional[str] = Field(None, env="NEWS_API_KEY")
    
    # Twitter/X API
    twitter_api_key: Optional[str] = Field(None, env="TWITTER_API_KEY")
    twitter_api_secret: Optional[str] = Field(None, env="TWITTER_API_SECRET")
    twitter_access_token: Optional[str] = Field(None, env="TWITTER_ACCESS_TOKEN")
    twitter_access_secret: Optional[str] = Field(None, env="TWITTER_ACCESS_SECRET")
    twitter_bearer_token: Optional[str] = Field(None, env="TWITTER_BEARER_TOKEN")
    
    # OpenAI API (optional)
    openai_api_key: Optional[str] = Field(None, env="OPENAI_API_KEY")
    
    # Trading Parameters
    trading_mode: TradingMode = TradingMode.PAPER
    max_position_size: float = Field(100.0, env="MAX_POSITION_SIZE")
    min_edge_threshold: float = Field(0.05, env="MIN_EDGE_THRESHOLD")  # 5% edge minimum
    max_daily_trades: int = Field(50, env="MAX_DAILY_TRADES")
    risk_per_trade: float = Field(0.02, env="RISK_PER_TRADE")
    min_confidence_threshold: float = Field(0.05, env="MIN_CONFIDENCE_THRESHOLD")  # 0.05 = 5%  # 2% of bankroll
    
    # Kelly Criterion settings
    kelly_fraction: float = 0.25  # Use 25% Kelly for safety
    max_kelly_bet: float = 0.10  # Never bet more than 10% of bankroll
    
    # Polymarket Fee Settings
    trading_fee_rate: float = Field(0.02, env="TRADING_FEE_RATE")  # 2% fee per trade
    min_edge_after_fees: float = Field(0.01, env="MIN_EDGE_AFTER_FEES")  # Minimum 1% edge after fees
    
    # Market filters
    min_market_volume: float = 10000  # Minimum $10k volume
    min_market_liquidity: float = 5000  # Minimum $5k liquidity
    max_market_spread: float = 0.10  # Maximum 10% spread
    
    # Bot operational settings
    scan_interval_minutes: int = Field(3, env="SCAN_INTERVAL_MINUTES")
    rebalance_interval_minutes: int = Field(10, env="REBALANCE_INTERVAL_MINUTES")
    
    # AI Analysis settings
    enable_ai: bool = Field(True, env="ENABLE_AI")  # Enable/disable OpenAI analysis
    ai_max_markets: int = Field(25, env="AI_MAX_MARKETS")  # How many markets to analyze with OpenAI
    ai_analysis_interval: int = Field(5, env="AI_ANALYSIS_INTERVAL")  # Run AI every N cycles (saves cost)
    
    # Categories to trade (sports, politics, crypto, etc.)
    enabled_categories: list[str] = ["sports", "politics", "crypto", "finance", "entertainment"]
    
    # Database
    database_path: str = "data/trading_bot.db"
    
    # Logging
    log_level: str = Field("INFO", env="LOG_LEVEL")
    log_file: str = "logs/trading_bot.log"
    
    @property
    def data_dir(self):
        """Get data directory path"""
        from pathlib import Path
        path = Path("data")
        path.mkdir(parents=True, exist_ok=True)
        return path
    
    @property
    def logs_dir(self):
        """Get logs directory path"""
        from pathlib import Path
        path = Path("logs")
        path.mkdir(parents=True, exist_ok=True)
        return path
    
    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"


# Global settings instance
settings = Settings()


# Trading categories mapping
CATEGORY_KEYWORDS = {
    "sports": ["nfl", "nba", "mlb", "nhl", "soccer", "football", "basketball", "baseball", "hockey", "tennis", "ufc", "boxing"],
    "politics": ["election", "president", "senate", "congress", "vote", "poll", "trump", "biden", "democrat", "republican"],
    "crypto": ["bitcoin", "ethereum", "btc", "eth", "crypto", "blockchain", "defi", "token"],
    "finance": ["stock", "market", "fed", "interest rate", "inflation", "gdp", "economy"],
    "entertainment": ["oscar", "grammy", "emmy", "movie", "tv", "celebrity", "award"],
}

# Signal weights for evaluation
SIGNAL_WEIGHTS = {
    "news_sentiment": 0.25,
    "social_sentiment": 0.20,
    "volume_momentum": 0.15,
    "price_momentum": 0.15,
    "model_prediction": 0.25,
}
