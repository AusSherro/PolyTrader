"""Test the confidence calculation after fix"""
import numpy as np
from src.evaluator import EnsemblePredictor
from src.signal_sweep import MarketSignal, MarketData

# Create test market
market = MarketData(
    id='test', 
    question='Test?', 
    slug='test', 
    active=True, 
    closed=False, 
    outcome_prices=[0.5, 0.5], 
    clob_token_ids=['t1','t2'], 
    volume=1000, 
    liquidity=1000, 
    end_date='2025-12-31'
)

signal = MarketSignal(
    market=market, 
    composite_score=0.5, 
    price_momentum=0, 
    volume_momentum=0, 
    confidence=0.5, 
    news_sentiment=0, 
    social_sentiment=0, 
    news_signals=[], 
    social_signals=[]
)

# Run multiple predictions to see variance
print("Testing confidence calculation (10 runs):")
print("-" * 50)

predictor = EnsemblePredictor()
for i in range(10):
    pred = predictor.predict(signal)
    probs = pred.features['model_probs']
    std = np.std(probs)
    print(f"Run {i+1}: prob={pred.predicted_probability:.2%}, conf={pred.confidence:.2%}, edge={pred.edge:.2%}, std={std:.3f}")

print("-" * 50)
print(f"Confidence threshold for trading: 20%")
print(f"With new formula, minimum confidence floor: 15-35%")
