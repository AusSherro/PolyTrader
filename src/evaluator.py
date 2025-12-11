"""
Neural Network Evaluation Module
Uses ML models to evaluate market mispricing and predict outcomes
"""
import torch
import torch.nn as nn
import numpy as np
from typing import Optional, Tuple
from dataclasses import dataclass
from datetime import datetime, timezone
from loguru import logger

from .config import settings
from .signal_sweep import MarketData, MarketSignal


@dataclass
class ModelPrediction:
    """Model prediction for a market outcome"""
    market_id: str
    predicted_probability: float  # Model's predicted probability for YES
    confidence: float  # Model confidence in prediction
    edge: float  # Difference between model price and market price
    features: dict  # Input features used
    timestamp: datetime


class MarketFeatureExtractor:
    """Extract numerical features from market data for model input"""
    
    FEATURE_DIM = 32  # Total number of features
    
    def extract_features(self, signal: MarketSignal) -> np.ndarray:
        """Extract feature vector from market signal"""
        market = signal.market
        
        features = []
        
        # Price features
        yes_price = market.outcome_prices[0] if market.outcome_prices else 0.5
        no_price = market.outcome_prices[1] if len(market.outcome_prices) > 1 else 1 - yes_price
        
        features.extend([
            yes_price,  # Current YES price
            no_price,   # Current NO price
            yes_price - 0.5,  # Deviation from 50%
            market.spread,  # Bid-ask spread
            market.best_bid,  # Best bid
            market.best_ask,  # Best ask
        ])
        
        # Volume/Liquidity features
        features.extend([
            np.log1p(market.volume),  # Log volume
            np.log1p(market.volume_24hr),  # Log 24hr volume
            np.log1p(market.liquidity),  # Log liquidity
            market.volume_24hr / max(market.volume, 1) * 30,  # Volume momentum
        ])
        
        # Time features
        if market.end_date:
            # Make sure we compare timezone-aware datetimes
            now = datetime.now(timezone.utc)
            end_date = market.end_date
            if end_date.tzinfo is None:
                end_date = end_date.replace(tzinfo=timezone.utc)
            days_to_end = (end_date - now).days
            features.extend([
                min(days_to_end, 365) / 365,  # Normalized days to end
                1 if days_to_end < 7 else 0,  # Near-term indicator
                1 if days_to_end < 1 else 0,  # Same-day indicator
            ])
        else:
            features.extend([0.5, 0, 0])
        
        # Signal features
        features.extend([
            signal.news_sentiment,
            signal.social_sentiment,
            signal.volume_momentum,
            signal.price_momentum,
            signal.composite_score,
            signal.confidence,
            len(signal.news_signals) / 10,  # Normalized news count
            len(signal.social_signals) / 20,  # Normalized social count
        ])
        
        # Category one-hot encoding (5 categories)
        category = market.category.lower() if market.category else ""
        category_features = [0] * 5
        categories = ["sports", "politics", "crypto", "finance", "entertainment"]
        for i, cat in enumerate(categories):
            if cat in category:
                category_features[i] = 1
                break
        features.extend(category_features)
        
        # Pad or truncate to fixed size
        features = features[:self.FEATURE_DIM]
        while len(features) < self.FEATURE_DIM:
            features.append(0.0)
        
        return np.array(features, dtype=np.float32)


class ProbabilityPredictor(nn.Module):
    """
    Neural network for predicting market outcome probabilities
    Architecture: Feed-forward network with residual connections
    """
    
    def __init__(self, input_dim: int = 32, hidden_dim: int = 64):
        super().__init__()
        
        self.input_norm = nn.BatchNorm1d(input_dim)
        
        # First block
        self.fc1 = nn.Linear(input_dim, hidden_dim)
        self.bn1 = nn.BatchNorm1d(hidden_dim)
        
        # Second block with residual
        self.fc2 = nn.Linear(hidden_dim, hidden_dim)
        self.bn2 = nn.BatchNorm1d(hidden_dim)
        
        # Third block
        self.fc3 = nn.Linear(hidden_dim, hidden_dim // 2)
        self.bn3 = nn.BatchNorm1d(hidden_dim // 2)
        
        # Output heads
        self.prob_head = nn.Linear(hidden_dim // 2, 1)  # Probability output
        self.conf_head = nn.Linear(hidden_dim // 2, 1)  # Confidence output
        
        self.dropout = nn.Dropout(0.2)
        self.activation = nn.GELU()
        
    def forward(self, x: torch.Tensor) -> Tuple[torch.Tensor, torch.Tensor]:
        """
        Forward pass
        Returns: (probability, confidence)
        """
        # Input normalization
        x = self.input_norm(x)
        
        # Block 1
        h1 = self.activation(self.bn1(self.fc1(x)))
        h1 = self.dropout(h1)
        
        # Block 2 with residual connection
        h2 = self.activation(self.bn2(self.fc2(h1)))
        h2 = self.dropout(h2) + h1  # Residual
        
        # Block 3
        h3 = self.activation(self.bn3(self.fc3(h2)))
        h3 = self.dropout(h3)
        
        # Output heads
        prob = torch.sigmoid(self.prob_head(h3))  # Probability in [0, 1]
        conf = torch.sigmoid(self.conf_head(h3))  # Confidence in [0, 1]
        
        return prob.squeeze(-1), conf.squeeze(-1)


class EnsemblePredictor:
    """
    Ensemble of multiple models for more robust predictions
    Uses voting/averaging across models
    """
    
    def __init__(self, n_models: int = 3):
        self.models = [ProbabilityPredictor() for _ in range(n_models)]
        self.feature_extractor = MarketFeatureExtractor()
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        
        for model in self.models:
            model.to(self.device)
            model.eval()
    
    def predict(self, signal: MarketSignal) -> ModelPrediction:
        """Make ensemble prediction for a market signal"""
        # Extract features
        features = self.feature_extractor.extract_features(signal)
        features_tensor = torch.tensor(features).unsqueeze(0).to(self.device)
        
        # Get predictions from all models
        probs = []
        confs = []
        
        with torch.no_grad():
            for model in self.models:
                prob, conf = model(features_tensor)
                probs.append(prob.item())
                confs.append(conf.item())
        
        # Ensemble averaging
        mean_prob = np.mean(probs)
        mean_conf = np.mean(confs)
        
        # Adjust confidence based on model agreement (less aggressive penalty)
        prob_std = np.std(probs)
        # Old: agreement_factor = max(0, 1 - prob_std * 5) - too aggressive, killed confidence
        # New: softer penalty, keeps minimum of 0.3
        agreement_factor = max(0.3, 1 - prob_std * 2)
        adjusted_conf = mean_conf * agreement_factor
        
        # Ensure minimum confidence floor based on edge strength
        # Strong edges should still be tradeable even with model disagreement
        edge_boost = min(0.2, abs(mean_prob - 0.5) * 0.5)  # Up to 0.2 boost for extreme predictions
        adjusted_conf = max(adjusted_conf, 0.15 + edge_boost)  # Minimum 15-35% confidence
        
        # Calculate edge
        market_price = signal.market.outcome_prices[0] if signal.market.outcome_prices else 0.5
        edge = mean_prob - market_price
        
        return ModelPrediction(
            market_id=signal.market.id,
            predicted_probability=mean_prob,
            confidence=adjusted_conf,
            edge=edge,
            features={
                "yes_price": market_price,
                "news_sentiment": signal.news_sentiment,
                "volume_momentum": signal.volume_momentum,
                "model_probs": probs,
            },
            timestamp=datetime.utcnow()
        )
    
    def batch_predict(self, signals: list[MarketSignal]) -> list[ModelPrediction]:
        """Make predictions for multiple signals"""
        return [self.predict(signal) for signal in signals]


class MarketEvaluator:
    """
    Main evaluation engine
    Combines signal analysis with model predictions to identify opportunities
    """
    
    def __init__(self):
        self.predictor = EnsemblePredictor()
        self.predictions: dict[str, ModelPrediction] = {}
        
    def evaluate_market(self, signal: MarketSignal) -> Optional[ModelPrediction]:
        """Evaluate a single market for trading opportunity"""
        try:
            prediction = self.predictor.predict(signal)
            self.predictions[signal.market.id] = prediction
            
            logger.debug(
                f"Market {signal.market.question[:50]}... "
                f"Predicted: {prediction.predicted_probability:.2%}, "
                f"Market: {signal.market.outcome_prices[0] if signal.market.outcome_prices else 0:.2%}, "
                f"Edge: {prediction.edge:.2%}"
            )
            
            return prediction
        except Exception as e:
            logger.error(f"Error evaluating market {signal.market.id}: {e}")
            return None
    
    def evaluate_all(self, signals: list[MarketSignal]) -> list[ModelPrediction]:
        """Evaluate all signals and return predictions"""
        logger.info(f"Evaluating {len(signals)} markets...")
        
        predictions = []
        for signal in signals:
            pred = self.evaluate_market(signal)
            if pred:
                predictions.append(pred)
        
        # Sort by absolute edge (best opportunities first)
        predictions.sort(key=lambda x: abs(x.edge), reverse=True)
        
        logger.info(f"Found {len([p for p in predictions if abs(p.edge) > settings.min_edge_threshold])} markets with sufficient edge")
        
        return predictions
    
    def get_trading_opportunities(
        self, 
        predictions: list[ModelPrediction],
        min_edge: float = None,
        min_confidence: float = None
    ) -> list[ModelPrediction]:
        """Filter predictions to actionable trading opportunities"""
        
        if min_edge is None:
            min_edge = settings.min_edge_threshold
        if min_confidence is None:
            min_confidence = settings.min_confidence_threshold
        
        opportunities = [
            p for p in predictions
            if abs(p.edge) >= min_edge and p.confidence >= min_confidence
        ]
        
        logger.info(f"Found {len(opportunities)} trading opportunities")
        return opportunities


class OnlineTrainer:
    """
    Online learning component for continuous model improvement
    Tracks predictions vs outcomes for model calibration
    """
    
    def __init__(self):
        self.prediction_history: list[dict] = []
        self.outcome_history: list[dict] = []
        
    def record_prediction(self, prediction: ModelPrediction, signal: MarketSignal):
        """Record a prediction for later evaluation"""
        self.prediction_history.append({
            "market_id": prediction.market_id,
            "question": signal.market.question,
            "predicted_prob": prediction.predicted_probability,
            "market_price": signal.market.outcome_prices[0] if signal.market.outcome_prices else 0.5,
            "edge": prediction.edge,
            "confidence": prediction.confidence,
            "timestamp": prediction.timestamp.isoformat(),
        })
    
    def record_outcome(self, market_id: str, outcome: bool):
        """Record actual outcome for a market"""
        self.outcome_history.append({
            "market_id": market_id,
            "outcome": 1.0 if outcome else 0.0,
            "timestamp": datetime.utcnow().isoformat(),
        })
    
    def calculate_calibration(self) -> dict:
        """Calculate model calibration metrics"""
        # Match predictions with outcomes
        matched = []
        outcomes_dict = {o["market_id"]: o["outcome"] for o in self.outcome_history}
        
        for pred in self.prediction_history:
            if pred["market_id"] in outcomes_dict:
                matched.append({
                    "predicted": pred["predicted_prob"],
                    "actual": outcomes_dict[pred["market_id"]],
                })
        
        if not matched:
            return {"calibration_error": None, "accuracy": None, "n_samples": 0}
        
        # Brier score (lower is better)
        brier = np.mean([
            (m["predicted"] - m["actual"]) ** 2 
            for m in matched
        ])
        
        # Accuracy (threshold at 0.5)
        correct = sum(
            1 for m in matched 
            if (m["predicted"] > 0.5) == (m["actual"] > 0.5)
        )
        accuracy = correct / len(matched)
        
        return {
            "brier_score": brier,
            "accuracy": accuracy,
            "n_samples": len(matched),
        }
