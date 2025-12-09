"""
Risk Analytics Module
Advanced risk metrics for portfolio and trader analysis
Inspired by vladmeer/polymarket-copy-trading-bot
"""
import math
from datetime import datetime, timezone, timedelta
from typing import Optional
from dataclasses import dataclass
from loguru import logger
import sqlite3
from pathlib import Path

from .config import settings


@dataclass
class RiskMetrics:
    """Complete risk metrics for a trading strategy"""
    # Returns
    total_return: float = 0.0        # Total return %
    daily_return_avg: float = 0.0    # Average daily return
    daily_return_std: float = 0.0    # Std dev of daily returns
    
    # Risk metrics
    sharpe_ratio: float = 0.0        # Risk-adjusted return (vs risk-free rate)
    sortino_ratio: float = 0.0       # Downside risk-adjusted return
    calmar_ratio: float = 0.0        # Return / max drawdown
    
    # Drawdown
    max_drawdown: float = 0.0        # Maximum peak-to-trough decline
    max_drawdown_duration: int = 0   # Days in max drawdown
    current_drawdown: float = 0.0    # Current drawdown from peak
    
    # Trade metrics
    win_rate: float = 0.0
    profit_factor: float = 0.0       # Gross profit / gross loss
    avg_win: float = 0.0
    avg_loss: float = 0.0
    win_loss_ratio: float = 0.0      # avg_win / avg_loss
    
    # Portfolio
    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    largest_win: float = 0.0
    largest_loss: float = 0.0
    
    # Value at Risk
    var_95: float = 0.0              # 95% VaR
    var_99: float = 0.0              # 99% VaR
    
    # Score
    overall_score: float = 0.0       # Composite score 0-100


class RiskAnalyzer:
    """
    Calculates comprehensive risk metrics for trading performance
    """
    
    RISK_FREE_RATE = 0.05  # 5% annual risk-free rate
    
    def __init__(self, db_path: str = None):
        self.db_path = db_path or settings.data_dir / "trading_bot.db"
    
    def calculate_from_equity_curve(
        self,
        equity_values: list[float],
        timestamps: list[datetime] = None
    ) -> RiskMetrics:
        """Calculate risk metrics from equity curve"""
        metrics = RiskMetrics()
        
        if len(equity_values) < 2:
            return metrics
        
        initial_equity = equity_values[0]
        final_equity = equity_values[-1]
        
        # Total return
        metrics.total_return = (final_equity - initial_equity) / initial_equity * 100
        
        # Daily returns
        returns = []
        for i in range(1, len(equity_values)):
            if equity_values[i-1] > 0:
                ret = (equity_values[i] - equity_values[i-1]) / equity_values[i-1]
                returns.append(ret)
        
        if not returns:
            return metrics
        
        # Return statistics
        metrics.daily_return_avg = sum(returns) / len(returns)
        
        if len(returns) > 1:
            variance = sum((r - metrics.daily_return_avg) ** 2 for r in returns) / (len(returns) - 1)
            metrics.daily_return_std = math.sqrt(variance)
        
        # Sharpe Ratio (annualized)
        if metrics.daily_return_std > 0:
            daily_rf = self.RISK_FREE_RATE / 252
            excess_return = metrics.daily_return_avg - daily_rf
            metrics.sharpe_ratio = (excess_return * 252) / (metrics.daily_return_std * math.sqrt(252))
        
        # Sortino Ratio (downside deviation)
        negative_returns = [r for r in returns if r < 0]
        if negative_returns:
            downside_variance = sum(r ** 2 for r in negative_returns) / len(negative_returns)
            downside_std = math.sqrt(downside_variance)
            if downside_std > 0:
                daily_rf = self.RISK_FREE_RATE / 252
                metrics.sortino_ratio = (metrics.daily_return_avg - daily_rf) * math.sqrt(252) / downside_std
        
        # Max Drawdown
        peak = equity_values[0]
        max_dd = 0.0
        dd_start = 0
        max_dd_duration = 0
        current_dd_start = 0
        
        for i, value in enumerate(equity_values):
            if value > peak:
                peak = value
                if max_dd > 0:
                    duration = i - current_dd_start
                    if duration > max_dd_duration:
                        max_dd_duration = duration
                current_dd_start = i
            
            dd = (peak - value) / peak if peak > 0 else 0
            if dd > max_dd:
                max_dd = dd
                dd_start = current_dd_start
        
        metrics.max_drawdown = max_dd * 100
        metrics.max_drawdown_duration = max_dd_duration
        metrics.current_drawdown = (peak - equity_values[-1]) / peak * 100 if peak > 0 else 0
        
        # Calmar Ratio
        if metrics.max_drawdown > 0:
            annualized_return = metrics.total_return  # Simplified
            metrics.calmar_ratio = annualized_return / metrics.max_drawdown
        
        # Value at Risk (Historical method)
        sorted_returns = sorted(returns)
        n = len(sorted_returns)
        if n >= 20:
            var_95_idx = int(n * 0.05)
            var_99_idx = int(n * 0.01)
            metrics.var_95 = -sorted_returns[var_95_idx] * 100 if var_95_idx < n else 0
            metrics.var_99 = -sorted_returns[var_99_idx] * 100 if var_99_idx < n else 0
        
        return metrics
    
    def calculate_from_trades(
        self,
        trades: list[dict]
    ) -> RiskMetrics:
        """Calculate risk metrics from trade history"""
        metrics = RiskMetrics()
        
        if not trades:
            return metrics
        
        pnls = [t.get("pnl", 0) for t in trades if "pnl" in t]
        
        if not pnls:
            return metrics
        
        # Trade metrics
        metrics.total_trades = len(pnls)
        
        wins = [p for p in pnls if p > 0]
        losses = [p for p in pnls if p < 0]
        
        metrics.winning_trades = len(wins)
        metrics.losing_trades = len(losses)
        metrics.win_rate = (metrics.winning_trades / metrics.total_trades) * 100 if metrics.total_trades > 0 else 0
        
        # PnL stats
        if wins:
            metrics.avg_win = sum(wins) / len(wins)
            metrics.largest_win = max(wins)
        
        if losses:
            metrics.avg_loss = abs(sum(losses) / len(losses))
            metrics.largest_loss = abs(min(losses))
        
        # Win/Loss ratio
        if metrics.avg_loss > 0:
            metrics.win_loss_ratio = metrics.avg_win / metrics.avg_loss
        
        # Profit factor
        gross_profit = sum(wins) if wins else 0
        gross_loss = abs(sum(losses)) if losses else 0
        if gross_loss > 0:
            metrics.profit_factor = gross_profit / gross_loss
        elif gross_profit > 0:
            metrics.profit_factor = float('inf')
        
        return metrics
    
    def calculate_composite_metrics(
        self,
        equity_values: list[float],
        trades: list[dict]
    ) -> RiskMetrics:
        """Calculate complete metrics from both equity curve and trades"""
        # Get metrics from equity curve
        equity_metrics = self.calculate_from_equity_curve(equity_values)
        
        # Get metrics from trades
        trade_metrics = self.calculate_from_trades(trades)
        
        # Combine
        combined = RiskMetrics()
        
        # From equity curve
        combined.total_return = equity_metrics.total_return
        combined.daily_return_avg = equity_metrics.daily_return_avg
        combined.daily_return_std = equity_metrics.daily_return_std
        combined.sharpe_ratio = equity_metrics.sharpe_ratio
        combined.sortino_ratio = equity_metrics.sortino_ratio
        combined.calmar_ratio = equity_metrics.calmar_ratio
        combined.max_drawdown = equity_metrics.max_drawdown
        combined.max_drawdown_duration = equity_metrics.max_drawdown_duration
        combined.current_drawdown = equity_metrics.current_drawdown
        combined.var_95 = equity_metrics.var_95
        combined.var_99 = equity_metrics.var_99
        
        # From trades
        combined.win_rate = trade_metrics.win_rate
        combined.profit_factor = trade_metrics.profit_factor
        combined.avg_win = trade_metrics.avg_win
        combined.avg_loss = trade_metrics.avg_loss
        combined.win_loss_ratio = trade_metrics.win_loss_ratio
        combined.total_trades = trade_metrics.total_trades
        combined.winning_trades = trade_metrics.winning_trades
        combined.losing_trades = trade_metrics.losing_trades
        combined.largest_win = trade_metrics.largest_win
        combined.largest_loss = trade_metrics.largest_loss
        
        # Calculate overall score (0-100)
        combined.overall_score = self._calculate_score(combined)
        
        return combined
    
    def _calculate_score(self, metrics: RiskMetrics) -> float:
        """Calculate composite risk-adjusted score"""
        score = 50.0  # Base score
        
        # Return contribution (max +20)
        if metrics.total_return > 0:
            score += min(metrics.total_return / 5, 20)
        else:
            score += max(metrics.total_return / 2, -20)
        
        # Sharpe contribution (max +15)
        if metrics.sharpe_ratio > 0:
            score += min(metrics.sharpe_ratio * 5, 15)
        else:
            score += max(metrics.sharpe_ratio * 5, -15)
        
        # Win rate contribution (max +10)
        if metrics.win_rate > 50:
            score += (metrics.win_rate - 50) / 5
        else:
            score -= (50 - metrics.win_rate) / 5
        
        # Profit factor contribution (max +10)
        if metrics.profit_factor > 1:
            score += min((metrics.profit_factor - 1) * 5, 10)
        elif metrics.profit_factor > 0:
            score -= 5
        else:
            score -= 10
        
        # Max drawdown penalty (max -15)
        if metrics.max_drawdown > 0:
            score -= min(metrics.max_drawdown / 3, 15)
        
        return max(0, min(100, score))
    
    def get_portfolio_metrics(self) -> RiskMetrics:
        """Get risk metrics for the current portfolio from database"""
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            
            # Check if trades table exists and get trades with PnL
            cursor.execute("""
                SELECT name FROM sqlite_master 
                WHERE type='table' AND name='trades'
            """)
            if cursor.fetchone():
                cursor.execute("""
                    SELECT * FROM trades 
                    WHERE pnl IS NOT NULL 
                    ORDER BY timestamp ASC
                """)
                trades = [dict(row) for row in cursor.fetchall()]
            else:
                trades = []
            
            # Check if portfolio_snapshots table exists
            cursor.execute("""
                SELECT name FROM sqlite_master 
                WHERE type='table' AND name='portfolio_snapshots'
            """)
            
            snapshots = []
            if cursor.fetchone():
                cursor.execute("""
                    SELECT timestamp, portfolio_value 
                    FROM portfolio_snapshots 
                    ORDER BY timestamp ASC
                """)
                snapshots = cursor.fetchall()
            
            conn.close()
            
            if snapshots:
                equity_values = [s["portfolio_value"] for s in snapshots]
            elif trades:
                # Reconstruct equity from trades
                equity = 1000.0  # Starting capital
                equity_values = [equity]
                for t in trades:
                    equity += t.get("pnl", 0) or 0
                    equity_values.append(equity)
            else:
                equity_values = [1000.0]
            
            return self.calculate_composite_metrics(equity_values, trades)
            
        except Exception as e:
            logger.warning(f"Error getting portfolio metrics: {e}")
            return RiskMetrics()
    
    def print_report(self, metrics: RiskMetrics):
        """Print a formatted risk report"""
        status_emoji = "🏆" if metrics.overall_score >= 70 else "✅" if metrics.overall_score >= 50 else "⚠️"
        
        logger.info(f"""
{status_emoji} RISK ANALYSIS REPORT
══════════════════════════════════════════════════════════════════

📈 RETURNS
   Total Return:        {metrics.total_return:+.2f}%
   Daily Avg:           {metrics.daily_return_avg*100:+.4f}%
   Daily Std:           {metrics.daily_return_std*100:.4f}%

📊 RISK-ADJUSTED METRICS
   Sharpe Ratio:        {metrics.sharpe_ratio:.2f}
   Sortino Ratio:       {metrics.sortino_ratio:.2f}
   Calmar Ratio:        {metrics.calmar_ratio:.2f}

📉 DRAWDOWN
   Max Drawdown:        {metrics.max_drawdown:.2f}%
   Max DD Duration:     {metrics.max_drawdown_duration} periods
   Current Drawdown:    {metrics.current_drawdown:.2f}%

💰 TRADE STATISTICS
   Total Trades:        {metrics.total_trades}
   Win Rate:            {metrics.win_rate:.1f}%
   Profit Factor:       {metrics.profit_factor:.2f}
   Avg Win:             ${metrics.avg_win:.2f}
   Avg Loss:            ${metrics.avg_loss:.2f}
   Win/Loss Ratio:      {metrics.win_loss_ratio:.2f}
   Largest Win:         ${metrics.largest_win:.2f}
   Largest Loss:        ${metrics.largest_loss:.2f}

⚠️  VALUE AT RISK
   VaR (95%):           {metrics.var_95:.2f}%
   VaR (99%):           {metrics.var_99:.2f}%

🎯 OVERALL SCORE:       {metrics.overall_score:.0f}/100
══════════════════════════════════════════════════════════════════
""")


def demo_risk_analysis():
    """Demo of risk analysis"""
    analyzer = RiskAnalyzer()
    
    # Simulate equity curve
    import random
    equity = [10000.0]
    for _ in range(100):
        change = random.gauss(0.001, 0.02)  # Small positive drift
        new_equity = equity[-1] * (1 + change)
        equity.append(new_equity)
    
    # Simulate trades
    trades = []
    for i in range(50):
        is_win = random.random() < 0.55
        if is_win:
            pnl = random.uniform(10, 100)
        else:
            pnl = -random.uniform(5, 80)
        trades.append({"pnl": pnl, "id": i})
    
    metrics = analyzer.calculate_composite_metrics(equity, trades)
    analyzer.print_report(metrics)


if __name__ == "__main__":
    demo_risk_analysis()
