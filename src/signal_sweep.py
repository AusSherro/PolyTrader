"""
Signal Sweep Module
Pulls market data from Polymarket, monitors news and social feeds
Identifies trading opportunities based on information flow
"""
import asyncio
import re
from datetime import datetime, timedelta
from typing import Optional
from dataclasses import dataclass, field
import aiohttp
import feedparser
from loguru import logger

from .config import settings, CATEGORY_KEYWORDS


@dataclass
class MarketData:
    """Represents a Polymarket market with all relevant data"""
    id: str
    question: str
    condition_id: str
    slug: str
    category: Optional[str]
    
    # Token IDs for trading
    clob_token_ids: list[str] = field(default_factory=list)
    
    # Pricing
    outcomes: list[str] = field(default_factory=list)
    outcome_prices: list[float] = field(default_factory=list)
    
    # Market metrics
    volume: float = 0.0
    volume_24hr: float = 0.0
    liquidity: float = 0.0
    spread: float = 0.0
    
    # Order book
    best_bid: float = 0.0
    best_ask: float = 0.0
    
    # Timestamps
    end_date: Optional[datetime] = None
    last_updated: datetime = field(default_factory=datetime.utcnow)
    
    # Trading eligibility
    enable_order_book: bool = False
    accepting_orders: bool = False
    closed: bool = False


@dataclass
class NewsSignal:
    """News article with sentiment analysis"""
    title: str
    description: str
    source: str
    url: str
    published_at: datetime
    sentiment_score: float = 0.0  # -1 to 1
    relevance_score: float = 0.0  # 0 to 1
    keywords: list[str] = field(default_factory=list)


@dataclass 
class SocialSignal:
    """Social media signal (Twitter/X, Reddit, etc.)"""
    platform: str
    content: str
    author: str
    timestamp: datetime
    engagement: int = 0  # likes, retweets, etc.
    sentiment_score: float = 0.0
    relevance_score: float = 0.0


@dataclass
class MarketSignal:
    """Aggregated signal for a market"""
    market: MarketData
    news_signals: list[NewsSignal] = field(default_factory=list)
    social_signals: list[SocialSignal] = field(default_factory=list)
    
    # Computed scores
    news_sentiment: float = 0.0
    social_sentiment: float = 0.0
    volume_momentum: float = 0.0
    price_momentum: float = 0.0
    
    # Overall signal
    composite_score: float = 0.0
    confidence: float = 0.0
    
    # Suggested action
    suggested_side: Optional[str] = None  # "YES" or "NO"
    suggested_price: float = 0.0
    edge: float = 0.0  # Estimated edge over market price


class SignalSweep:
    """
    Main signal sweep engine
    Continuously monitors markets, news, and social media
    """
    
    def __init__(self):
        self.markets: dict[str, MarketData] = {}
        self.signals: dict[str, MarketSignal] = {}
        self.news_cache: list[NewsSignal] = []
        self.social_cache: list[SocialSignal] = []
        self._session: Optional[aiohttp.ClientSession] = None
        
    async def __aenter__(self):
        self._session = aiohttp.ClientSession()
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self._session:
            await self._session.close()
    
    async def fetch_markets(self, limit: int = 100) -> list[MarketData]:
        """Fetch active markets from Polymarket Gamma API"""
        logger.info("Fetching markets from Polymarket...")
        
        markets = []
        params = {
            "limit": limit,
            "closed": "false",
            "order": "volume24hr",
            "ascending": "false",
        }
        
        try:
            async with self._session.get(
                f"{settings.gamma_api_host}/markets",
                params=params
            ) as response:
                if response.status == 200:
                    data = await response.json()
                    for item in data:
                        market = self._parse_market(item)
                        if market and self._is_tradeable(market):
                            markets.append(market)
                            self.markets[market.id] = market
                    
                    logger.info(f"Fetched {len(markets)} tradeable markets")
                else:
                    logger.error(f"Failed to fetch markets: {response.status}")
                    
        except Exception as e:
            logger.error(f"Error fetching markets: {e}")
        
        return markets
    
    def _parse_market(self, data: dict) -> Optional[MarketData]:
        """Parse raw API response into MarketData"""
        try:
            import json
            
            # Parse CLOB token IDs - can be JSON array string or comma-separated
            clob_token_ids = []
            if data.get("clobTokenIds"):
                raw = data["clobTokenIds"]
                if isinstance(raw, str):
                    if raw.startswith("["):
                        clob_token_ids = json.loads(raw)
                    else:
                        clob_token_ids = raw.split(",")
                elif isinstance(raw, list):
                    clob_token_ids = raw
            
            # Parse outcomes - can be JSON array string or comma-separated
            outcomes = []
            if data.get("outcomes"):
                raw = data["outcomes"]
                if isinstance(raw, str):
                    if raw.startswith("["):
                        outcomes = json.loads(raw)
                    else:
                        outcomes = raw.split(",")
                elif isinstance(raw, list):
                    outcomes = raw
            
            # Parse outcome prices - API returns JSON array string like '["0.5", "0.5"]'
            outcome_prices = []
            if data.get("outcomePrices"):
                raw = data["outcomePrices"]
                if isinstance(raw, str):
                    if raw.startswith("["):
                        # Parse JSON array and convert to floats
                        parsed = json.loads(raw)
                        outcome_prices = [float(p) for p in parsed]
                    else:
                        outcome_prices = [float(p) for p in raw.split(",")]
                elif isinstance(raw, list):
                    outcome_prices = [float(p) for p in raw]
            
            # Parse end date
            end_date = None
            if data.get("endDate"):
                try:
                    end_date = datetime.fromisoformat(data["endDate"].replace("Z", "+00:00"))
                except:
                    pass
            
            return MarketData(
                id=str(data.get("id", "")),
                question=data.get("question", ""),
                condition_id=data.get("conditionId", ""),
                slug=data.get("slug", ""),
                category=data.get("category"),
                clob_token_ids=clob_token_ids,
                outcomes=outcomes,
                outcome_prices=outcome_prices,
                volume=float(data.get("volumeNum", 0) or 0),
                volume_24hr=float(data.get("volume24hr", 0) or 0),
                liquidity=float(data.get("liquidityNum", 0) or 0),
                spread=float(data.get("spread", 0) or 0),
                best_bid=float(data.get("bestBid", 0) or 0),
                best_ask=float(data.get("bestAsk", 0) or 0),
                end_date=end_date,
                enable_order_book=bool(data.get("enableOrderBook")),
                accepting_orders=bool(data.get("acceptingOrders")),
                closed=bool(data.get("closed")),
            )
        except Exception as e:
            logger.warning(f"Failed to parse market: {e}")
            return None
    
    def _is_tradeable(self, market: MarketData) -> bool:
        """Check if market meets trading criteria"""
        if not market.enable_order_book:
            return False
        if market.closed:
            return False
        if market.volume < settings.min_market_volume:
            return False
        if market.liquidity < settings.min_market_liquidity:
            return False
        if market.spread > settings.max_market_spread:
            return False
        if not market.clob_token_ids:
            return False
        return True
    
    async def fetch_news(self, keywords: list[str] = None) -> list[NewsSignal]:
        """Fetch news from NewsAPI and RSS feeds"""
        logger.info("Fetching news signals...")
        
        news_signals = []
        
        # NewsAPI
        if settings.news_api_key:
            news_signals.extend(await self._fetch_newsapi(keywords))
        
        # Crypto/Finance RSS feeds
        rss_feeds = [
            "https://cointelegraph.com/rss",
            "https://feeds.bloomberg.com/markets/news.rss",
            "https://www.coindesk.com/arc/outboundfeeds/rss/",
        ]
        
        for feed_url in rss_feeds:
            news_signals.extend(await self._fetch_rss(feed_url))
        
        self.news_cache = news_signals
        logger.info(f"Fetched {len(news_signals)} news articles")
        return news_signals
    
    async def _fetch_newsapi(self, keywords: list[str] = None) -> list[NewsSignal]:
        """Fetch from NewsAPI"""
        signals = []
        
        if not keywords:
            keywords = ["polymarket", "prediction market", "election", "crypto", "bitcoin"]
        
        query = " OR ".join(keywords[:5])  # NewsAPI limits query length
        
        try:
            params = {
                "q": query,
                "language": "en",
                "sortBy": "publishedAt",
                "pageSize": 50,
                "apiKey": settings.news_api_key,
            }
            
            async with self._session.get(
                "https://newsapi.org/v2/everything",
                params=params
            ) as response:
                if response.status == 200:
                    data = await response.json()
                    for article in data.get("articles", []):
                        published = datetime.fromisoformat(
                            article["publishedAt"].replace("Z", "+00:00")
                        ) if article.get("publishedAt") else datetime.utcnow()
                        
                        signals.append(NewsSignal(
                            title=article.get("title", ""),
                            description=article.get("description", "") or "",
                            source=article.get("source", {}).get("name", "Unknown"),
                            url=article.get("url", ""),
                            published_at=published,
                        ))
        except Exception as e:
            logger.error(f"NewsAPI error: {e}")
        
        return signals
    
    async def _fetch_rss(self, feed_url: str) -> list[NewsSignal]:
        """Fetch from RSS feed"""
        signals = []
        
        try:
            async with self._session.get(feed_url, timeout=10) as response:
                if response.status == 200:
                    content = await response.text()
                    feed = feedparser.parse(content)
                    
                    for entry in feed.entries[:20]:
                        published = datetime.utcnow()
                        if hasattr(entry, "published_parsed") and entry.published_parsed:
                            published = datetime(*entry.published_parsed[:6])
                        
                        signals.append(NewsSignal(
                            title=entry.get("title", ""),
                            description=entry.get("summary", "") or "",
                            source=feed.feed.get("title", feed_url),
                            url=entry.get("link", ""),
                            published_at=published,
                        ))
        except Exception as e:
            logger.warning(f"RSS feed error ({feed_url}): {e}")
        
        return signals
    
    async def fetch_social_signals(self, keywords: list[str] = None) -> list[SocialSignal]:
        """Fetch social media signals from Twitter/X"""
        logger.info("Fetching social signals...")
        
        signals = []
        
        # Twitter API v2 search
        if settings.twitter_bearer_token:
            signals.extend(await self._fetch_twitter(keywords))
        
        self.social_cache = signals
        logger.info(f"Fetched {len(signals)} social signals")
        return signals
    
    async def _fetch_twitter(self, keywords: list[str] = None) -> list[SocialSignal]:
        """Fetch tweets using Twitter API v2"""
        signals = []
        
        if not keywords:
            keywords = ["polymarket", "$BTC", "election odds"]
        
        query = " OR ".join(keywords[:5]) + " -is:retweet lang:en"
        
        try:
            headers = {"Authorization": f"Bearer {settings.twitter_bearer_token}"}
            params = {
                "query": query,
                "max_results": 100,
                "tweet.fields": "created_at,public_metrics,author_id",
            }
            
            async with self._session.get(
                "https://api.twitter.com/2/tweets/search/recent",
                headers=headers,
                params=params
            ) as response:
                if response.status == 200:
                    data = await response.json()
                    for tweet in data.get("data", []):
                        metrics = tweet.get("public_metrics", {})
                        engagement = (
                            metrics.get("like_count", 0) +
                            metrics.get("retweet_count", 0) * 2 +
                            metrics.get("reply_count", 0)
                        )
                        
                        signals.append(SocialSignal(
                            platform="twitter",
                            content=tweet.get("text", ""),
                            author=tweet.get("author_id", ""),
                            timestamp=datetime.fromisoformat(
                                tweet["created_at"].replace("Z", "+00:00")
                            ) if tweet.get("created_at") else datetime.utcnow(),
                            engagement=engagement,
                        ))
                else:
                    # Log the error response from Twitter
                    error_data = await response.text()
                    logger.warning(f"Twitter API returned {response.status}: {error_data[:200]}")
        except Exception as e:
            logger.error(f"Twitter API error: {e}")
        
        return signals
    
    def analyze_sentiment(self, text: str) -> float:
        """
        Simple rule-based sentiment analysis
        Returns score from -1 (negative) to 1 (positive)
        For production, use a proper NLP model
        """
        text = text.lower()
        
        positive_words = [
            "win", "surge", "rally", "bullish", "gain", "up", "rise", "soar",
            "positive", "strong", "success", "victory", "lead", "ahead", "favorite"
        ]
        negative_words = [
            "lose", "crash", "drop", "bearish", "down", "fall", "plunge",
            "negative", "weak", "fail", "defeat", "behind", "underdog", "risk"
        ]
        
        pos_count = sum(1 for word in positive_words if word in text)
        neg_count = sum(1 for word in negative_words if word in text)
        
        total = pos_count + neg_count
        if total == 0:
            return 0.0
        
        return (pos_count - neg_count) / total
    
    def match_news_to_market(self, market: MarketData, news: list[NewsSignal]) -> list[NewsSignal]:
        """Find news articles relevant to a specific market"""
        relevant = []
        
        # Extract keywords from market question
        question_words = set(re.findall(r'\b\w+\b', market.question.lower()))
        question_words -= {"will", "the", "a", "an", "be", "is", "in", "on", "at", "to", "for"}
        
        for article in news:
            text = f"{article.title} {article.description}".lower()
            
            # Check keyword overlap
            matches = sum(1 for word in question_words if word in text)
            
            if matches >= 2:  # At least 2 keyword matches
                article.relevance_score = min(matches / len(question_words), 1.0)
                article.sentiment_score = self.analyze_sentiment(text)
                relevant.append(article)
        
        return sorted(relevant, key=lambda x: x.relevance_score, reverse=True)[:10]
    
    async def generate_signals(self) -> list[MarketSignal]:
        """Generate trading signals for all markets"""
        logger.info("Generating trading signals...")
        
        # Fetch fresh data
        await self.fetch_markets()
        await self.fetch_news()
        await self.fetch_social_signals()
        
        signals = []
        
        for market_id, market in self.markets.items():
            signal = MarketSignal(market=market)
            
            # Match news to this market
            signal.news_signals = self.match_news_to_market(market, self.news_cache)
            
            # Calculate news sentiment
            if signal.news_signals:
                signal.news_sentiment = sum(
                    n.sentiment_score * n.relevance_score 
                    for n in signal.news_signals
                ) / len(signal.news_signals)
            
            # Volume momentum (24hr volume vs average)
            if market.volume > 0:
                signal.volume_momentum = market.volume_24hr / (market.volume / 30) - 1  # vs 30-day average
            
            # Calculate composite score
            signal.composite_score = self._calculate_composite_score(signal)
            
            # Determine suggested trade
            self._suggest_trade(signal)
            
            signals.append(signal)
            self.signals[market_id] = signal
        
        # Sort by absolute score (strongest signals first)
        signals.sort(key=lambda x: abs(x.composite_score), reverse=True)
        
        logger.info(f"Generated {len(signals)} trading signals")
        return signals
    
    def _calculate_composite_score(self, signal: MarketSignal) -> float:
        """Calculate weighted composite score"""
        from .config import SIGNAL_WEIGHTS
        
        score = 0.0
        score += signal.news_sentiment * SIGNAL_WEIGHTS["news_sentiment"]
        score += signal.social_sentiment * SIGNAL_WEIGHTS["social_sentiment"]
        score += min(max(signal.volume_momentum, -1), 1) * SIGNAL_WEIGHTS["volume_momentum"]
        score += signal.price_momentum * SIGNAL_WEIGHTS["price_momentum"]
        # model_prediction weight is used by the evaluator module
        
        return score
    
    def _suggest_trade(self, signal: MarketSignal):
        """Suggest a trade based on the signal"""
        market = signal.market
        
        if not market.outcome_prices or len(market.outcome_prices) < 2:
            return
        
        yes_price = market.outcome_prices[0]
        no_price = market.outcome_prices[1] if len(market.outcome_prices) > 1 else 1 - yes_price
        
        # Positive composite score suggests YES is underpriced
        # Negative composite score suggests NO is underpriced
        if signal.composite_score > 0:
            signal.suggested_side = "YES"
            signal.suggested_price = yes_price
            # Estimated "fair" probability based on signal
            fair_prob = min(yes_price + signal.composite_score * 0.2, 0.95)
            signal.edge = fair_prob - yes_price
        elif signal.composite_score < 0:
            signal.suggested_side = "NO"
            signal.suggested_price = no_price
            fair_prob = min(no_price + abs(signal.composite_score) * 0.2, 0.95)
            signal.edge = fair_prob - no_price
        
        # Confidence based on number and quality of signals
        signal.confidence = min(
            (len(signal.news_signals) * 0.1 + len(signal.social_signals) * 0.05),
            1.0
        )
