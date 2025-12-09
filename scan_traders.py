#!/usr/bin/env python
"""
Trader Scanner CLI
Discover profitable traders to copy on Polymarket
"""
import asyncio
import argparse
import sys
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent))

from src.trader_scanner import TraderScanner, run_trader_scan


async def main():
    parser = argparse.ArgumentParser(
        description="Scan Polymarket to discover profitable traders"
    )
    parser.add_argument(
        "--days",
        type=int,
        default=30,
        help="History to analyze in days (default: 30)"
    )
    parser.add_argument(
        "--markets",
        type=int,
        default=30,
        help="Max markets to scan for traders (default: 30)"
    )
    parser.add_argument(
        "--traders",
        type=int,
        default=50,
        help="Max traders to analyze (default: 50)"
    )
    parser.add_argument(
        "--min-roi",
        type=float,
        default=10.0,
        help="Minimum ROI to show (default: 10%%)"
    )
    parser.add_argument(
        "--min-win-rate",
        type=float,
        default=55.0,
        help="Minimum win rate to show (default: 55%%)"
    )
    parser.add_argument(
        "--output",
        type=str,
        default="trader_scan_results.json",
        help="Output file for results (default: trader_scan_results.json)"
    )
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="Verbose output"
    )
    
    args = parser.parse_args()
    
    print("""
╔══════════════════════════════════════════════════════════════╗
║           POLYMARKET TRADER SCANNER                          ║
║           Find Profitable Traders to Copy                    ║
╚══════════════════════════════════════════════════════════════╝
""")
    
    print(f"📊 Settings:")
    print(f"   History:     {args.days} days")
    print(f"   Max Markets: {args.markets}")
    print(f"   Max Traders: {args.traders}")
    print(f"   Min ROI:     {args.min_roi}%")
    print(f"   Min Win:     {args.min_win_rate}%")
    print()
    
    # Run the scan
    results = await run_trader_scan(
        history_days=args.days,
        max_markets=args.markets,
        max_traders=args.traders,
        output_file=args.output
    )
    
    # Filter results
    profitable = [
        t for t in results 
        if t.roi >= args.min_roi 
        and t.win_rate >= args.min_win_rate 
        and not t.error
    ]
    
    print(f"\n✅ Found {len(profitable)} profitable traders matching criteria")
    print()
    
    if profitable:
        print("=" * 80)
        print("TOP TRADERS TO COPY")
        print("=" * 80)
        
        for i, trader in enumerate(profitable[:20], 1):
            status_emoji = "🏆" if trader.status == "excellent" else "✅" if trader.status == "good" else "📈"
            
            print(f"""
{i}. {status_emoji} {trader.address}
   ROI: {trader.roi:+.1f}% | Win Rate: {trader.win_rate:.1f}% | Trades: {trader.copied_trades}
   Max Drawdown: {trader.max_drawdown:.1f}% | Sharpe: {trader.sharpe_ratio:.2f} | Profit Factor: {trader.profit_factor:.2f}
   Profile: {trader.profile_url}
   Last Active: {trader.last_activity_date}
""")
        
        # Print as command to copy
        print("\n" + "=" * 80)
        print("COPY THESE TRADERS WITH:")
        print("=" * 80)
        top_addresses = " ".join([t.address for t in profitable[:5]])
        print(f"\npython run_bot.py --copy-trading --follow {top_addresses}\n")
    else:
        print("⚠️  No profitable traders found matching your criteria.")
        print("    Try lowering --min-roi or --min-win-rate")
    
    print(f"\n📁 Full results saved to: {args.output}")


if __name__ == "__main__":
    asyncio.run(main())
