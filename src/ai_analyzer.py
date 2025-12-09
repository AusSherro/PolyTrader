"""
OpenAI-Powered Analysis Module
Enhanced with MCP Server-style BUY/SELL/HOLD recommendations
Uses GPT for market analysis, risk assessment, and trading signals
"""
import json
from typing import Optional, Tuple
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
import aiohttp
from loguru import logger

from .config import settings
from .signal_sweep import MarketData, NewsSignal, SocialSignal, MarketSignal


class Recommendation(str, Enum):
    """Trading recommendation"""
    STRONG_BUY = "STRONG_BUY"
    BUY = "BUY"
    HOLD = "HOLD"
    SELL = "SELL"
    STRONG_SELL = "STRONG_SELL"


class RiskLevel(str, Enum):
    """Risk assessment level"""
    VERY_LOW = "VERY_LOW"
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    VERY_HIGH = "VERY_HIGH"


@dataclass
class AIAnalysis:
    """Result of AI analysis for a market"""
    market_id: str
    sentiment_score: float  # -1 to 1
    confidence: float  # 0 to 1
    reasoning: str  # GPT's explanation
    key_factors: list[str]  # Main factors affecting the market
    predicted_direction: str  # "YES", "NO", or "NEUTRAL"
    news_summary: str  # Summary of relevant news
    timestamp: datetime
    
    # Enhanced fields from MCP Server style
    recommendation: Recommendation = Recommendation.HOLD
    risk_level: RiskLevel = RiskLevel.MEDIUM
    target_price: Optional[float] = None
    stop_loss: Optional[float] = None
    position_size_pct: float = 0.0  # Recommended position size as % of bankroll
    time_horizon: str = "SHORT"  # SHORT, MEDIUM, LONG
    
    @property
    def is_actionable(self) -> bool:
        """Check if this analysis suggests taking action"""
        return self.recommendation in (
            Recommendation.STRONG_BUY, 
            Recommendation.BUY,
            Recommendation.SELL,
            Recommendation.STRONG_SELL
        ) and self.confidence >= 0.5


@dataclass
class MarketInsight:
    """Quick insight about a market"""
    market_id: str
    headline: str
    bullish_factors: list[str]
    bearish_factors: list[str]
    catalyst: Optional[str]  # Upcoming event that could move price
    fair_value_estimate: Optional[float]
    current_price: float
    edge: float  # fair_value - current_price


class OpenAIAnalyzer:
    """
    Uses OpenAI GPT models for intelligent market analysis
    """
    
    def __init__(self):
        self.api_key = settings.openai_api_key
        self.model = "gpt-4o-mini"  # Cost-effective for high volume
        self.enabled = bool(self.api_key and self.api_key != "your_openai_key")
        self._session: Optional[aiohttp.ClientSession] = None
        
        if self.enabled:
            logger.info("OpenAI analyzer enabled")
        else:
            logger.info("OpenAI analyzer disabled (no API key)")
    
    async def __aenter__(self):
        self._session = aiohttp.ClientSession()
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self._session:
            await self._session.close()
    
    async def _call_openai(self, messages: list[dict], temperature: float = 0.3) -> Optional[str]:
        """Make a call to OpenAI API"""
        if not self.enabled or not self._session:
            return None
        
        try:
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json"
            }
            
            payload = {
                "model": self.model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": 500
            }
            
            async with self._session.post(
                "https://api.openai.com/v1/chat/completions",
                headers=headers,
                json=payload
            ) as response:
                if response.status == 200:
                    data = await response.json()
                    return data["choices"][0]["message"]["content"]
                else:
                    error = await response.text()
                    logger.warning(f"OpenAI API error {response.status}: {error[:200]}")
                    return None
                    
        except Exception as e:
            logger.error(f"OpenAI API call failed: {e}")
            return None
    
    async def analyze_sentiment(self, text: str) -> tuple[float, float]:
        """
        Analyze sentiment of text using GPT
        Returns: (sentiment_score, confidence)
        """
        if not self.enabled:
            return 0.0, 0.0
        
        messages = [
            {
                "role": "system",
                "content": """You are a sentiment analysis expert for prediction markets.
Analyze the given text and return a JSON object with:
- sentiment: float from -1 (very negative) to 1 (very positive)
- confidence: float from 0 to 1 (how confident you are)

Only return the JSON, no other text."""
            },
            {
                "role": "user",
                "content": f"Analyze this text:\n\n{text[:1000]}"
            }
        ]
        
        response = await self._call_openai(messages)
        
        if response:
            try:
                # Try to parse JSON from response
                result = json.loads(response)
                return (
                    float(result.get("sentiment", 0)),
                    float(result.get("confidence", 0.5))
                )
            except:
                pass
        
        return 0.0, 0.0
    
    async def analyze_market(
        self, 
        market: MarketData, 
        news: list[NewsSignal],
        social: list[SocialSignal] = None
    ) -> Optional[AIAnalysis]:
        """
        Comprehensive AI analysis of a market
        """
        if not self.enabled:
            return None
        
        # Build context from news
        news_context = ""
        if news:
            news_items = [f"- {n.title}: {n.description[:200]}" for n in news[:5]]
            news_context = "\n".join(news_items)
        
        # Build context from social
        social_context = ""
        if social:
            social_items = [f"- {s.content[:150]}" for s in social[:5]]
            social_context = "\n".join(social_items)
        
        # Current market state
        yes_price = market.outcome_prices[0] if market.outcome_prices else 0.5
        
        messages = [
            {
                "role": "system",
                "content": """You are an expert prediction market analyst. Analyze the market and news to determine if the current price is accurate.

Return a JSON object with:
- sentiment: float from -1 to 1 (negative = market should go down, positive = should go up)
- confidence: float from 0 to 1
- direction: "YES", "NO", or "NEUTRAL" (which side to bet on)
- reasoning: string explaining your analysis (max 100 words)
- key_factors: array of 3-5 key factors
- news_summary: brief summary of relevant news (max 50 words)

Only return valid JSON, no markdown or other text."""
            },
            {
                "role": "user",
                "content": f"""Market Question: {market.question}

Current YES Price: {yes_price:.1%}
24h Volume: ${market.volume_24hr:,.0f}
Total Volume: ${market.volume:,.0f}

Recent News:
{news_context if news_context else "No recent news found"}

Social Signals:
{social_context if social_context else "No social signals"}

Analyze whether the current price of {yes_price:.1%} is accurate based on the information available."""
            }
        ]
        
        response = await self._call_openai(messages, temperature=0.3)
        
        if response:
            try:
                # Clean response - remove markdown if present
                clean_response = response.strip()
                if clean_response.startswith("```"):
                    clean_response = clean_response.split("```")[1]
                    if clean_response.startswith("json"):
                        clean_response = clean_response[4:]
                
                result = json.loads(clean_response)
                
                return AIAnalysis(
                    market_id=market.id,
                    sentiment_score=float(result.get("sentiment", 0)),
                    confidence=float(result.get("confidence", 0.5)),
                    reasoning=result.get("reasoning", ""),
                    key_factors=result.get("key_factors", []),
                    predicted_direction=result.get("direction", "NEUTRAL"),
                    news_summary=result.get("news_summary", ""),
                    timestamp=datetime.utcnow()
                )
            except Exception as e:
                logger.warning(f"Failed to parse AI response: {e}")
        
        return None
    
    async def batch_analyze_signals(
        self, 
        signals: list[MarketSignal],
        max_markets: int = 10
    ) -> dict[str, AIAnalysis]:
        """
        Analyze multiple market signals with AI
        Limited to top markets to control API costs
        """
        if not self.enabled:
            return {}
        
        results = {}
        
        # Sort by volume and take top N
        sorted_signals = sorted(
            signals, 
            key=lambda s: s.market.volume_24hr, 
            reverse=True
        )[:max_markets]
        
        for signal in sorted_signals:
            analysis = await self.analyze_market(
                signal.market,
                signal.news_signals,
                signal.social_signals
            )
            
            if analysis:
                results[signal.market.id] = analysis
                logger.debug(
                    f"AI Analysis for '{signal.market.question[:50]}...': "
                    f"{analysis.predicted_direction} (conf: {analysis.confidence:.0%})"
                )
        
        logger.info(f"Completed AI analysis for {len(results)} markets")
        return results
    
    async def get_market_insight(self, market: MarketData) -> Optional[str]:
        """
        Get a quick insight about a market for logging/display
        """
        if not self.enabled:
            return None
        
        yes_price = market.outcome_prices[0] if market.outcome_prices else 0.5
        
        messages = [
            {
                "role": "system",
                "content": "You are a prediction market expert. Give a brief 1-2 sentence insight about the market. Be concise and actionable."
            },
            {
                "role": "user",
                "content": f"Market: {market.question}\nCurrent YES price: {yes_price:.1%}\nVolume: ${market.volume:,.0f}"
            }
        ]
        
        return await self._call_openai(messages, temperature=0.5)
    
    async def explain_trade(
        self, 
        market: MarketData, 
        side: str, 
        edge: float,
        news: list[NewsSignal] = None
    ) -> Optional[str]:
        """
        Generate an explanation for why a trade is being made
        Useful for logging and understanding bot decisions
        """
        if not self.enabled:
            return None
        
        yes_price = market.outcome_prices[0] if market.outcome_prices else 0.5
        
        news_context = ""
        if news:
            news_context = "\n".join([f"- {n.title}" for n in news[:3]])
        
        messages = [
            {
                "role": "system",
                "content": "You are a trading analyst. Explain in 2-3 sentences why this trade makes sense. Be specific and cite the edge."
            },
            {
                "role": "user",
                "content": f"""Trade: {side} on "{market.question}"
Current price: {yes_price:.1%}
Estimated edge: {edge:.1%}
Recent news: {news_context if news_context else 'None'}

Why is this a good trade?"""
            }
        ]
        
        return await self._call_openai(messages, temperature=0.3)
    
    async def get_recommendation(
        self,
        market: MarketData,
        news: list[NewsSignal] = None,
        social: list[SocialSignal] = None
    ) -> Optional[AIAnalysis]:
        """
        Get a full BUY/SELL/HOLD recommendation with risk assessment
        Inspired by Polymarket MCP Server's AI analysis
        """
        if not self.enabled:
            return None
        
        yes_price = market.outcome_prices[0] if market.outcome_prices else 0.5
        no_price = market.outcome_prices[1] if len(market.outcome_prices) > 1 else 1 - yes_price
        
        # Build context
        news_context = ""
        if news:
            news_items = [f"- {n.title}" for n in news[:5]]
            news_context = "\n".join(news_items)
        
        social_context = ""
        if social:
            social_items = [f"- {s.content[:100]}" for s in social[:3]]
            social_context = "\n".join(social_items)
        
        messages = [
            {
                "role": "system",
                "content": """You are an expert prediction market analyst and risk manager. 
Provide a trading recommendation with full risk assessment.

Return a JSON object with these exact fields:
{
  "recommendation": "STRONG_BUY" | "BUY" | "HOLD" | "SELL" | "STRONG_SELL",
  "direction": "YES" | "NO" | "NEUTRAL",
  "confidence": 0.0 to 1.0,
  "sentiment": -1.0 to 1.0,
  "risk_level": "VERY_LOW" | "LOW" | "MEDIUM" | "HIGH" | "VERY_HIGH",
  "target_price": float (expected fair price for YES),
  "stop_loss": float (price to exit if wrong),
  "position_size_pct": 0.0 to 0.1 (recommended position as % of bankroll),
  "time_horizon": "SHORT" | "MEDIUM" | "LONG",
  "reasoning": "1-2 sentence explanation",
  "key_factors": ["factor1", "factor2", "factor3"],
  "news_summary": "brief summary of relevant news"
}

Rules:
- STRONG_BUY: >15% edge, high confidence
- BUY: 5-15% edge, medium-high confidence  
- HOLD: <5% edge or low confidence
- SELL: already holding but edge gone
- STRONG_SELL: already holding but signal reversed

Only return valid JSON."""
            },
            {
                "role": "user",
                "content": f"""Market: {market.question}

Current Prices:
- YES: {yes_price:.1%}
- NO: {no_price:.1%}
- Spread: {market.spread:.1%}

Volume Metrics:
- 24h Volume: ${market.volume_24hr:,.0f}
- Total Volume: ${market.volume:,.0f}
- Liquidity: ${market.liquidity:,.0f}

Recent News:
{news_context if news_context else "No recent news"}

Social Sentiment:
{social_context if social_context else "No social data"}

End Date: {market.end_date.isoformat() if market.end_date else "Unknown"}

Provide your trading recommendation."""
            }
        ]
        
        response = await self._call_openai(messages, temperature=0.2)
        
        if response:
            try:
                # Clean response
                clean = response.strip()
                if clean.startswith("```"):
                    clean = clean.split("```")[1]
                    if clean.startswith("json"):
                        clean = clean[4:]
                
                result = json.loads(clean)
                
                # Map recommendation string to enum
                rec_map = {
                    "STRONG_BUY": Recommendation.STRONG_BUY,
                    "BUY": Recommendation.BUY,
                    "HOLD": Recommendation.HOLD,
                    "SELL": Recommendation.SELL,
                    "STRONG_SELL": Recommendation.STRONG_SELL,
                }
                
                risk_map = {
                    "VERY_LOW": RiskLevel.VERY_LOW,
                    "LOW": RiskLevel.LOW,
                    "MEDIUM": RiskLevel.MEDIUM,
                    "HIGH": RiskLevel.HIGH,
                    "VERY_HIGH": RiskLevel.VERY_HIGH,
                }
                
                return AIAnalysis(
                    market_id=market.id,
                    sentiment_score=float(result.get("sentiment", 0)),
                    confidence=float(result.get("confidence", 0.5)),
                    reasoning=result.get("reasoning", ""),
                    key_factors=result.get("key_factors", []),
                    predicted_direction=result.get("direction", "NEUTRAL"),
                    news_summary=result.get("news_summary", ""),
                    timestamp=datetime.utcnow(),
                    recommendation=rec_map.get(result.get("recommendation", "HOLD"), Recommendation.HOLD),
                    risk_level=risk_map.get(result.get("risk_level", "MEDIUM"), RiskLevel.MEDIUM),
                    target_price=result.get("target_price"),
                    stop_loss=result.get("stop_loss"),
                    position_size_pct=float(result.get("position_size_pct", 0)),
                    time_horizon=result.get("time_horizon", "SHORT"),
                )
                
            except Exception as e:
                logger.warning(f"Failed to parse recommendation: {e}")
        
        return None
    
    async def batch_recommendations(
        self,
        signals: list[MarketSignal],
        max_markets: int = 10
    ) -> list[AIAnalysis]:
        """
        Get recommendations for multiple markets
        Returns only actionable recommendations
        """
        if not self.enabled:
            return []
        
        recommendations = []
        
        # Sort by volume and potential
        sorted_signals = sorted(
            signals,
            key=lambda s: s.market.volume_24hr * (1 + abs(s.composite_score)),
            reverse=True
        )[:max_markets]
        
        for signal in sorted_signals:
            rec = await self.get_recommendation(
                signal.market,
                signal.news_signals,
                signal.social_signals
            )
            
            if rec and rec.is_actionable:
                recommendations.append(rec)
                
                emoji = {
                    Recommendation.STRONG_BUY: "🚀",
                    Recommendation.BUY: "📈",
                    Recommendation.SELL: "📉",
                    Recommendation.STRONG_SELL: "🔻",
                }.get(rec.recommendation, "➖")
                
                logger.info(
                    f"{emoji} {rec.recommendation.value}: {signal.market.question[:40]}... "
                    f"(conf: {rec.confidence:.0%}, risk: {rec.risk_level.value})"
                )
        
        logger.info(f"Generated {len(recommendations)} actionable recommendations")
        return recommendations
    
    async def get_market_insight_detailed(self, market: MarketData) -> Optional[MarketInsight]:
        """
        Get detailed market insight including fair value estimate
        """
        if not self.enabled:
            return None
        
        yes_price = market.outcome_prices[0] if market.outcome_prices else 0.5
        
        messages = [
            {
                "role": "system",
                "content": """You are a prediction market analyst. Analyze the market and provide insights.

Return JSON with:
{
  "headline": "One-line market summary",
  "bullish_factors": ["factor1", "factor2"],
  "bearish_factors": ["factor1", "factor2"],
  "catalyst": "Upcoming event that could move price" or null,
  "fair_value": 0.0 to 1.0 (your estimate of true probability)
}

Only return valid JSON."""
            },
            {
                "role": "user",
                "content": f"""Market: {market.question}
Current YES price: {yes_price:.1%}
Volume: ${market.volume:,.0f}
Liquidity: ${market.liquidity:,.0f}
End Date: {market.end_date.isoformat() if market.end_date else "Unknown"}"""
            }
        ]
        
        response = await self._call_openai(messages, temperature=0.3)
        
        if response:
            try:
                clean = response.strip()
                if clean.startswith("```"):
                    clean = clean.split("```")[1]
                    if clean.startswith("json"):
                        clean = clean[4:]
                
                result = json.loads(clean)
                fair_value = result.get("fair_value")
                
                return MarketInsight(
                    market_id=market.id,
                    headline=result.get("headline", ""),
                    bullish_factors=result.get("bullish_factors", []),
                    bearish_factors=result.get("bearish_factors", []),
                    catalyst=result.get("catalyst"),
                    fair_value_estimate=fair_value,
                    current_price=yes_price,
                    edge=(fair_value - yes_price) if fair_value else 0,
                )
            except Exception as e:
                logger.warning(f"Failed to parse insight: {e}")
        
        return None
    
    def format_recommendation(self, analysis: AIAnalysis) -> str:
        """Format analysis as readable string"""
        emoji = {
            Recommendation.STRONG_BUY: "🚀 STRONG BUY",
            Recommendation.BUY: "📈 BUY",
            Recommendation.HOLD: "➖ HOLD",
            Recommendation.SELL: "📉 SELL",
            Recommendation.STRONG_SELL: "🔻 STRONG SELL",
        }
        
        risk_emoji = {
            RiskLevel.VERY_LOW: "🟢",
            RiskLevel.LOW: "🟢",
            RiskLevel.MEDIUM: "🟡",
            RiskLevel.HIGH: "🔴",
            RiskLevel.VERY_HIGH: "🔴",
        }
        
        return f"""
{emoji.get(analysis.recommendation, "?")}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Direction: {analysis.predicted_direction}
Confidence: {analysis.confidence:.0%}
Risk: {risk_emoji.get(analysis.risk_level, "?")} {analysis.risk_level.value}
Target: {analysis.target_price:.1%} if analysis.target_price else "N/A"
Stop Loss: {analysis.stop_loss:.1%} if analysis.stop_loss else "N/A"
Position Size: {analysis.position_size_pct:.1%} of bankroll
Time Horizon: {analysis.time_horizon}

{analysis.reasoning}

Key Factors:
{chr(10).join(f"• {f}" for f in analysis.key_factors)}
"""

