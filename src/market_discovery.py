"""
Market Discovery Module
Inspired by Polymarket MCP Server's market discovery tools
Provides trending markets, closing soon alerts, category filtering,
and opportunity scoring
"""
import asyncio
from datetime import datetime, timedelta
from typing import Optional, List
from dataclasses import dataclass, field
from enum import Enum
from collections import defaultdict
import aiohttp
from loguru import logger

from .config import settings, CATEGORY_KEYWORDS


class MarketCategory(str, Enum):
    """Market categories"""
    POLITICS = "politics"
    SPORTS = "sports"
    CRYPTO = "crypto"
    ENTERTAINMENT = "entertainment"
    SCIENCE = "science"
    BUSINESS = "business"
    WEATHER = "weather"
    OTHER = "other"


class OpportunityType(str, Enum):
    """Types of trading opportunities"""
    HIGH_VOLUME = "high_volume"           # Volume surge
    CLOSING_SOON = "closing_soon"         # Market ending soon
    PRICE_DISLOCATION = "price_dislocation"  # Price far from fair value
    NEW_MARKET = "new_market"             # Recently opened market
    TRENDING = "trending"                 # Rapid activity increase
    ARBITRAGE = "arbitrage"               # Multi-outcome mispricing


@dataclass
class MarketOpportunity:
    """A discovered market opportunity"""
    market_id: str
    question: str
    opportunity_type: OpportunityType
    score: float  # 0-100 opportunity score
    reason: str
    
    # Market data
    yes_price: float
    no_price: float
    volume_24h: float
    liquidity: float
    spread: float
    
    # Time data
    end_date: Optional[datetime]
    hours_until_close: Optional[float]
    
    # Metadata
    category: MarketCategory
    tags: list[str] = field(default_factory=list)
    token_ids: list[str] = field(default_factory=list)
    
    # Recommendation
    suggested_side: Optional[str] = None  # "YES" or "NO"
    estimated_edge: float = 0.0
    risk_level: str = "MEDIUM"  # "LOW", "MEDIUM", "HIGH"
    
    discovered_at: datetime = field(default_factory=datetime.utcnow)


@dataclass
class TrendingMarket:
    """A market with significant activity increase"""
    market_id: str
    question: str
    
    # Volume metrics
    volume_24h: float
    volume_1h: float
    volume_change_pct: float  # vs previous period
    
    # Price metrics
    price_change_24h: float
    price_momentum: float
    
    # Activity metrics
    trade_count_24h: int
    unique_traders_24h: int
    
    # Rank
    trending_score: float
    rank: int = 0


@dataclass
class ClosingSoonMarket:
    """A market closing soon"""
    market_id: str
    question: str
    token_ids: list[str]
    
    end_date: datetime
    hours_remaining: float
    
    yes_price: float
    volume: float
    liquidity: float
    
    # Risk assessment
    is_risky: bool = False  # True if very close to expiry
    risk_reason: str = ""


class MarketDiscovery:
    """
    Market discovery engine
    Finds trading opportunities across Polymarket
    """
    
    def __init__(self):
        self._session: Optional[aiohttp.ClientSession] = None
        
        # Cache
        self._markets_cache: dict = {}
        self._last_fetch: Optional[datetime] = None
        self._cache_ttl = 60  # seconds
        
        # Discovery results
        self.opportunities: list[MarketOpportunity] = []
        self.trending: list[TrendingMarket] = []
        self.closing_soon: list[ClosingSoonMarket] = []
    
    async def __aenter__(self):
        self._session = aiohttp.ClientSession()
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self._session:
            await self._session.close()
    
    async def fetch_all_markets(self, force_refresh: bool = False) -> list[dict]:
        """Fetch all active markets from Polymarket"""
        
        # Check cache
        if not force_refresh and self._markets_cache and self._last_fetch:
            age = (datetime.utcnow() - self._last_fetch).total_seconds()
            if age < self._cache_ttl:
                return list(self._markets_cache.values())
        
        logger.info("Fetching markets from Polymarket...")
        
        all_markets = []
        offset = 0
        limit = 100
        
        while True:
            params = {
                "limit": limit,
                "offset": offset,
                "closed": "false",
                "order": "volume24hr",
                "ascending": "false",
            }
            
            try:
                async with self._session.get(
                    f"{settings.gamma_api_host}/markets",
                    params=params
                ) as response:
                    if response.status != 200:
                        break
                    
                    data = await response.json()
                    if not data:
                        break
                    
                    all_markets.extend(data)
                    offset += limit
                    
                    if len(data) < limit:
                        break
                        
            except Exception as e:
                logger.error(f"Error fetching markets: {e}")
                break
        
        # Update cache
        self._markets_cache = {m.get("id"): m for m in all_markets}
        self._last_fetch = datetime.utcnow()
        
        logger.info(f"Fetched {len(all_markets)} active markets")
        return all_markets
    
    def categorize_market(self, question: str, tags: list = None) -> MarketCategory:
        """Determine market category from question text"""
        question_lower = question.lower()
        tags = tags or []
        tags_lower = [t.lower() for t in tags]
        
        for category, keywords in CATEGORY_KEYWORDS.items():
            for keyword in keywords:
                if keyword in question_lower or keyword in tags_lower:
                    try:
                        return MarketCategory(category.lower())
                    except:
                        pass
        
        return MarketCategory.OTHER
    
    async def find_trending_markets(
        self, 
        limit: int = 20,
        min_volume: float = 10000
    ) -> list[TrendingMarket]:
        """Find markets with highest activity increase"""
        
        markets = await self.fetch_all_markets()
        
        trending = []
        for m in markets:
            volume_24h = float(m.get("volume24hr", 0) or 0)
            volume_total = float(m.get("volumeNum", 0) or 0)
            
            if volume_24h < min_volume:
                continue
            
            # Estimate volume change (24h vs average)
            days_active = 30  # Default
            if m.get("startDate"):
                try:
                    start_date = datetime.fromisoformat(m["startDate"].replace("Z", "+00:00"))
                    start_date = start_date.replace(tzinfo=None)  # Make naive for comparison
                    days_active = max(1, (datetime.utcnow() - start_date).days)
                except:
                    pass
            
            avg_daily_volume = volume_total / days_active
            volume_change = (volume_24h / avg_daily_volume - 1) if avg_daily_volume > 0 else 0
            
            # Calculate trending score
            trending_score = (
                volume_24h * 0.4 +                    # Raw volume
                volume_change * volume_24h * 0.3 +   # Volume momentum
                float(m.get("liquidityNum", 0) or 0) * 0.3  # Liquidity (easier to trade)
            )
            
            trending.append(TrendingMarket(
                market_id=m.get("id", ""),
                question=m.get("question", ""),
                volume_24h=volume_24h,
                volume_1h=volume_24h / 24,  # Estimate
                volume_change_pct=volume_change,
                price_change_24h=0,  # Would need historical data
                price_momentum=0,
                trade_count_24h=0,
                unique_traders_24h=0,
                trending_score=trending_score,
            ))
        
        # Sort by trending score and assign ranks
        trending.sort(key=lambda t: t.trending_score, reverse=True)
        for i, t in enumerate(trending[:limit]):
            t.rank = i + 1
        
        self.trending = trending[:limit]
        return self.trending
    
    async def find_closing_soon(
        self,
        hours_threshold: float = 24,
        min_liquidity: float = 1000
    ) -> list[ClosingSoonMarket]:
        """Find markets closing within specified hours"""
        
        markets = await self.fetch_all_markets()
        now = datetime.utcnow()
        
        closing_soon = []
        for m in markets:
            if not m.get("endDate"):
                continue
            
            try:
                end_date = datetime.fromisoformat(m["endDate"].replace("Z", "+00:00"))
                end_date = end_date.replace(tzinfo=None)  # Make naive for comparison
            except:
                continue
            
            hours_remaining = (end_date - now).total_seconds() / 3600
            
            if hours_remaining <= 0 or hours_remaining > hours_threshold:
                continue
            
            liquidity = float(m.get("liquidityNum", 0) or 0)
            if liquidity < min_liquidity:
                continue
            
            # Parse token IDs
            import json
            clob_ids = m.get("clobTokenIds", [])
            if isinstance(clob_ids, str):
                clob_ids = json.loads(clob_ids) if clob_ids.startswith("[") else clob_ids.split(",")
            
            # Parse prices
            outcome_prices = []
            if m.get("outcomePrices"):
                raw = m["outcomePrices"]
                if isinstance(raw, str) and raw.startswith("["):
                    outcome_prices = [float(p) for p in json.loads(raw)]
            
            is_risky = hours_remaining < 2  # Very close to expiry
            
            closing_soon.append(ClosingSoonMarket(
                market_id=m.get("id", ""),
                question=m.get("question", ""),
                token_ids=clob_ids,
                end_date=end_date,
                hours_remaining=hours_remaining,
                yes_price=outcome_prices[0] if outcome_prices else 0.5,
                volume=float(m.get("volumeNum", 0) or 0),
                liquidity=liquidity,
                is_risky=is_risky,
                risk_reason="Very close to expiry - high uncertainty" if is_risky else "",
            ))
        
        # Sort by hours remaining
        closing_soon.sort(key=lambda c: c.hours_remaining)
        
        self.closing_soon = closing_soon
        return closing_soon
    
    async def find_price_dislocations(
        self,
        min_spread: float = 0.03,
        max_spread: float = 0.15,
        min_liquidity: float = 5000
    ) -> list[MarketOpportunity]:
        """Find markets with wide spreads (potential mispricing)"""
        
        markets = await self.fetch_all_markets()
        
        dislocations = []
        for m in markets:
            spread = float(m.get("spread", 0) or 0)
            liquidity = float(m.get("liquidityNum", 0) or 0)
            
            if spread < min_spread or spread > max_spread:
                continue
            if liquidity < min_liquidity:
                continue
            
            # Parse prices
            import json
            outcome_prices = []
            if m.get("outcomePrices"):
                raw = m["outcomePrices"]
                if isinstance(raw, str) and raw.startswith("["):
                    outcome_prices = [float(p) for p in json.loads(raw)]
            
            yes_price = outcome_prices[0] if outcome_prices else 0.5
            no_price = outcome_prices[1] if len(outcome_prices) > 1 else 1 - yes_price
            
            # Parse token IDs
            clob_ids = m.get("clobTokenIds", [])
            if isinstance(clob_ids, str):
                clob_ids = json.loads(clob_ids) if clob_ids.startswith("[") else clob_ids.split(",")
            
            # Calculate opportunity score
            # Higher spread = more opportunity, but also more risk
            opportunity_score = min(spread * 500 + liquidity / 1000, 100)
            
            # Parse end date
            end_date = None
            hours_until_close = None
            if m.get("endDate"):
                try:
                    end_date = datetime.fromisoformat(m["endDate"].replace("Z", "+00:00"))
                    hours_until_close = (end_date.replace(tzinfo=None) - datetime.utcnow()).total_seconds() / 3600
                except:
                    pass
            
            dislocations.append(MarketOpportunity(
                market_id=m.get("id", ""),
                question=m.get("question", ""),
                opportunity_type=OpportunityType.PRICE_DISLOCATION,
                score=opportunity_score,
                reason=f"Wide spread ({spread:.1%}) indicates potential mispricing",
                yes_price=yes_price,
                no_price=no_price,
                volume_24h=float(m.get("volume24hr", 0) or 0),
                liquidity=liquidity,
                spread=spread,
                end_date=end_date,
                hours_until_close=hours_until_close,
                category=self.categorize_market(m.get("question", "")),
                token_ids=clob_ids,
                estimated_edge=spread / 2,  # Conservative edge estimate
                risk_level="MEDIUM" if spread < 0.08 else "HIGH",
            ))
        
        # Sort by score
        dislocations.sort(key=lambda d: d.score, reverse=True)
        return dislocations
    
    async def find_new_markets(
        self,
        hours_old: float = 48,
        min_volume: float = 1000
    ) -> list[MarketOpportunity]:
        """Find recently created markets with early momentum"""
        
        markets = await self.fetch_all_markets()
        now = datetime.utcnow()
        
        new_markets = []
        for m in markets:
            if not m.get("startDate"):
                continue
            
            try:
                start_date = datetime.fromisoformat(m["startDate"].replace("Z", "+00:00"))
                start_date = start_date.replace(tzinfo=None)
            except:
                continue
            
            hours_since_start = (now - start_date).total_seconds() / 3600
            
            if hours_since_start > hours_old:
                continue
            
            volume = float(m.get("volumeNum", 0) or 0)
            if volume < min_volume:
                continue
            
            # Parse prices and tokens
            import json
            outcome_prices = []
            if m.get("outcomePrices"):
                raw = m["outcomePrices"]
                if isinstance(raw, str) and raw.startswith("["):
                    outcome_prices = [float(p) for p in json.loads(raw)]
            
            clob_ids = m.get("clobTokenIds", [])
            if isinstance(clob_ids, str):
                clob_ids = json.loads(clob_ids) if clob_ids.startswith("[") else clob_ids.split(",")
            
            # Score based on early traction
            volume_per_hour = volume / max(hours_since_start, 1)
            score = min(volume_per_hour / 100 + volume / 10000, 100)
            
            end_date = None
            hours_until_close = None
            if m.get("endDate"):
                try:
                    end_date = datetime.fromisoformat(m["endDate"].replace("Z", "+00:00"))
                    hours_until_close = (end_date.replace(tzinfo=None) - now).total_seconds() / 3600
                except:
                    pass
            
            new_markets.append(MarketOpportunity(
                market_id=m.get("id", ""),
                question=m.get("question", ""),
                opportunity_type=OpportunityType.NEW_MARKET,
                score=score,
                reason=f"New market ({hours_since_start:.0f}h old) with ${volume:,.0f} volume",
                yes_price=outcome_prices[0] if outcome_prices else 0.5,
                no_price=outcome_prices[1] if len(outcome_prices) > 1 else 0.5,
                volume_24h=float(m.get("volume24hr", 0) or 0),
                liquidity=float(m.get("liquidityNum", 0) or 0),
                spread=float(m.get("spread", 0) or 0),
                end_date=end_date,
                hours_until_close=hours_until_close,
                category=self.categorize_market(m.get("question", "")),
                token_ids=clob_ids,
                risk_level="HIGH",  # New markets are inherently risky
            ))
        
        new_markets.sort(key=lambda n: n.score, reverse=True)
        return new_markets
    
    async def search_markets(
        self,
        query: str = None,
        category: MarketCategory = None,
        min_volume: float = 0,
        min_liquidity: float = 0,
        max_spread: float = 1.0,
        limit: int = 50
    ) -> list[dict]:
        """Search markets with filters"""
        
        markets = await self.fetch_all_markets()
        
        results = []
        for m in markets:
            # Text search
            if query:
                question = m.get("question", "").lower()
                if query.lower() not in question:
                    continue
            
            # Category filter
            if category:
                market_category = self.categorize_market(m.get("question", ""))
                if market_category != category:
                    continue
            
            # Volume filter
            volume = float(m.get("volumeNum", 0) or 0)
            if volume < min_volume:
                continue
            
            # Liquidity filter
            liquidity = float(m.get("liquidityNum", 0) or 0)
            if liquidity < min_liquidity:
                continue
            
            # Spread filter
            spread = float(m.get("spread", 0) or 0)
            if spread > max_spread:
                continue
            
            results.append(m)
            
            if len(results) >= limit:
                break
        
        return results
    
    async def discover_all_opportunities(
        self,
        min_score: float = 50
    ) -> list[MarketOpportunity]:
        """Run full discovery and return all opportunities"""
        
        logger.info("🔍 Running full market discovery...")
        
        all_opportunities = []
        
        # Find trending markets
        trending = await self.find_trending_markets()
        for t in trending[:10]:
            markets = await self.search_markets(query=t.question[:30])
            if markets:
                m = markets[0]
                import json
                outcome_prices = []
                if m.get("outcomePrices"):
                    raw = m["outcomePrices"]
                    if isinstance(raw, str) and raw.startswith("["):
                        outcome_prices = [float(p) for p in json.loads(raw)]
                
                clob_ids = m.get("clobTokenIds", [])
                if isinstance(clob_ids, str):
                    clob_ids = json.loads(clob_ids) if clob_ids.startswith("[") else clob_ids.split(",")
                
                all_opportunities.append(MarketOpportunity(
                    market_id=t.market_id,
                    question=t.question,
                    opportunity_type=OpportunityType.TRENDING,
                    score=min(t.trending_score / 10000, 100),
                    reason=f"#{t.rank} trending with {t.volume_change_pct:+.0%} volume increase",
                    yes_price=outcome_prices[0] if outcome_prices else 0.5,
                    no_price=outcome_prices[1] if len(outcome_prices) > 1 else 0.5,
                    volume_24h=t.volume_24h,
                    liquidity=float(m.get("liquidityNum", 0) or 0),
                    spread=float(m.get("spread", 0) or 0),
                    end_date=None,
                    hours_until_close=None,
                    category=self.categorize_market(t.question),
                    token_ids=clob_ids,
                    risk_level="MEDIUM",
                ))
        
        # Find price dislocations
        dislocations = await self.find_price_dislocations()
        all_opportunities.extend(dislocations[:10])
        
        # Find new markets
        new_markets = await self.find_new_markets()
        all_opportunities.extend(new_markets[:5])
        
        # Find closing soon (for short-term plays)
        closing = await self.find_closing_soon(hours_threshold=12)
        for c in closing[:5]:
            if not c.is_risky:
                all_opportunities.append(MarketOpportunity(
                    market_id=c.market_id,
                    question=c.question,
                    opportunity_type=OpportunityType.CLOSING_SOON,
                    score=80 - c.hours_remaining * 5,  # Higher score for sooner expiry
                    reason=f"Closing in {c.hours_remaining:.1f} hours",
                    yes_price=c.yes_price,
                    no_price=1 - c.yes_price,
                    volume_24h=c.volume,
                    liquidity=c.liquidity,
                    spread=0,
                    end_date=c.end_date,
                    hours_until_close=c.hours_remaining,
                    category=self.categorize_market(c.question),
                    token_ids=c.token_ids,
                    risk_level="HIGH",  # Time risk
                ))
        
        # Filter by minimum score
        all_opportunities = [o for o in all_opportunities if o.score >= min_score]
        
        # Sort by score
        all_opportunities.sort(key=lambda o: o.score, reverse=True)
        
        self.opportunities = all_opportunities
        
        logger.info(f"✅ Discovered {len(all_opportunities)} opportunities")
        return all_opportunities
    
    def get_discovery_summary(self) -> dict:
        """Get summary of discovered opportunities"""
        
        by_type = defaultdict(int)
        by_category = defaultdict(int)
        total_score = 0
        
        for opp in self.opportunities:
            by_type[opp.opportunity_type.value] += 1
            by_category[opp.category.value] += 1
            total_score += opp.score
        
        return {
            "total_opportunities": len(self.opportunities),
            "average_score": total_score / len(self.opportunities) if self.opportunities else 0,
            "by_type": dict(by_type),
            "by_category": dict(by_category),
            "trending_markets": len(self.trending),
            "closing_soon": len(self.closing_soon),
            "top_opportunity": {
                "question": self.opportunities[0].question if self.opportunities else None,
                "score": self.opportunities[0].score if self.opportunities else 0,
                "type": self.opportunities[0].opportunity_type.value if self.opportunities else None,
            } if self.opportunities else None,
        }
    
    def print_opportunities_report(self):
        """Print formatted opportunities report"""
        
        if not self.opportunities:
            logger.info("📭 No opportunities discovered yet. Run discover_all_opportunities() first.")
            return
        
        logger.info("""
🔍 MARKET DISCOVERY REPORT
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
""")
        
        # Top 10 opportunities
        logger.info("🏆 TOP OPPORTUNITIES:")
        for i, opp in enumerate(self.opportunities[:10], 1):
            risk_emoji = {"LOW": "🟢", "MEDIUM": "🟡", "HIGH": "🔴"}[opp.risk_level]
            type_emoji = {
                "trending": "📈",
                "closing_soon": "⏰",
                "price_dislocation": "💰",
                "new_market": "🆕",
                "high_volume": "🔥",
            }.get(opp.opportunity_type.value, "❓")
            
            logger.info(f"""
  {i}. {type_emoji} {opp.question[:60]}...
     Score: {opp.score:.0f}/100 | Risk: {risk_emoji} {opp.risk_level}
     YES: {opp.yes_price:.1%} | Vol: ${opp.volume_24h:,.0f} | Liq: ${opp.liquidity:,.0f}
     {opp.reason}
""")
        
        # Trending markets
        if self.trending:
            logger.info("\n📈 TRENDING MARKETS:")
            for t in self.trending[:5]:
                logger.info(f"  #{t.rank} {t.question[:50]}... (Vol: ${t.volume_24h:,.0f}, +{t.volume_change_pct:.0%})")
        
        # Closing soon
        if self.closing_soon:
            logger.info("\n⏰ CLOSING SOON:")
            for c in self.closing_soon[:5]:
                status = "⚠️ RISKY" if c.is_risky else "✓"
                logger.info(f"  {status} {c.question[:50]}... ({c.hours_remaining:.1f}h remaining)")
        
        logger.info("\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")


# Convenience function for quick discovery
async def quick_discover(min_score: float = 50) -> list[MarketOpportunity]:
    """Quick helper to discover opportunities"""
    async with MarketDiscovery() as discovery:
        return await discovery.discover_all_opportunities(min_score=min_score)
