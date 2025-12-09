#!/usr/bin/env python
"""
Polymarket Trading Bot - Interactive Menu
A beautiful CLI interface for the trading bot
Enhanced with MCP Server-style features
"""
import asyncio
import os
import sys
from pathlib import Path
from datetime import datetime

# Add src to path
sys.path.insert(0, str(Path(__file__).parent))

# Try to import rich for beautiful output
try:
    from rich.console import Console
    from rich.panel import Panel
    from rich.table import Table
    from rich.prompt import Prompt, Confirm, IntPrompt, FloatPrompt
    from rich.text import Text
    from rich.live import Live
    from rich.spinner import Spinner
    from rich.progress import Progress, SpinnerColumn, TextColumn
    from rich import box
    RICH_AVAILABLE = True
except ImportError:
    RICH_AVAILABLE = False
    print("Installing rich for beautiful menus...")
    os.system(f"{sys.executable} -m pip install rich")
    from rich.console import Console
    from rich.panel import Panel
    from rich.table import Table
    from rich.prompt import Prompt, Confirm, IntPrompt, FloatPrompt
    from rich.text import Text
    from rich.live import Live
    from rich.spinner import Spinner
    from rich.progress import Progress, SpinnerColumn, TextColumn
    from rich import box

console = Console()

# ASCII Art Logo
LOGO = """
[cyan]
 ____       _       _____              _           
|  _ \\ ___ | |_   _|_   _| __ __ _  __| | ___ _ __ 
| |_) / _ \\| | | | | | || '__/ _` |/ _` |/ _ \\ '__|
|  __/ (_) | | |_| | | || | | (_| | (_| |  __/ |   
|_|   \\___/|_|\\__, | |_||_|  \\__,_|\\__,_|\\___|_|   
              |___/                                
[/cyan]
[dim]AI-Powered Polymarket Trading Bot v0.5[/dim]
[dim cyan]Copy the best, automate success[/dim cyan]
"""


def clear_screen():
    """Clear the terminal screen"""
    os.system('cls' if os.name == 'nt' else 'clear')


def show_header():
    """Display the header with logo"""
    clear_screen()
    console.print(LOGO)
    console.print()


def load_env_config():
    """Load current configuration from .env"""
    config = {}
    env_path = Path(__file__).parent / ".env"
    
    if env_path.exists():
        with open(env_path) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    key, value = line.split('=', 1)
                    config[key.strip()] = value.strip()
    
    return config


def toggle_env_setting(key: str, new_value: str):
    """Toggle a setting in the .env file"""
    env_path = Path(__file__).parent / ".env"
    
    if not env_path.exists():
        return
    
    lines = []
    found = False
    
    with open(env_path, 'r') as f:
        for line in f:
            if line.strip().startswith(f"{key}="):
                lines.append(f"{key}={new_value}\n")
                found = True
            else:
                lines.append(line)
    
    if not found:
        lines.append(f"{key}={new_value}\n")
    
    with open(env_path, 'w') as f:
        f.writelines(lines)


def reset_database():
    """Reset the paper trading database"""
    import shutil
    
    db_path = Path(__file__).parent / "data" / "trading_bot.db"
    backup_path = Path(__file__).parent / "data" / f"trading_bot_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
    
    if db_path.exists():
        # Create backup first
        shutil.copy(db_path, backup_path)
        console.print(f"  [dim]Backup saved to {backup_path.name}[/dim]")
        
        # Delete the database
        db_path.unlink()
        console.print("  [dim]Database deleted[/dim]")
    
    # Also clear any cached positions in memory would require bot restart
    console.print("  [yellow]Restart the bot for changes to take effect[/yellow]")


def get_database_stats() -> dict:
    """Get statistics from the database"""
    import sqlite3
    
    db_path = Path(__file__).parent / "data" / "trading_bot.db"
    
    stats = {
        "exists": db_path.exists(),
        "positions": 0,
        "trades": 0,
        "size_kb": 0,
    }
    
    if db_path.exists():
        stats["size_kb"] = db_path.stat().st_size / 1024
        
        try:
            conn = sqlite3.connect(db_path)
            cursor = conn.cursor()
            
            # Count positions
            try:
                cursor.execute("SELECT COUNT(*) FROM positions")
                stats["positions"] = cursor.fetchone()[0]
            except:
                pass
            
            # Count trades
            try:
                cursor.execute("SELECT COUNT(*) FROM trades")
                stats["trades"] = cursor.fetchone()[0]
            except:
                pass
            
            conn.close()
        except:
            pass
    
    return stats


def get_wallet_display(address: str) -> str:
    """Mask wallet address for display"""
    if len(address) > 12:
        return f"{address[:6]}****{address[-4:]}"
    return address


async def health_check():
    """Perform system health check"""
    import aiohttp
    import sqlite3
    
    console.print("\n[yellow]Performing health check...[/yellow]\n")
    
    results = []
    
    # Database check
    try:
        db_path = Path("data") / "trading_bot.db"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        if db_path.exists():
            conn = sqlite3.connect(db_path)
            conn.execute("SELECT 1")
            conn.close()
            results.append(("Database", "✅ Connected", "green"))
        else:
            results.append(("Database", "⚠️ Not initialized (will create on first run)", "yellow"))
    except Exception as e:
        results.append(("Database", f"❌ Error: {e}", "red"))
    
    # API check
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                "https://gamma-api.polymarket.com/markets?limit=1",
                timeout=aiohttp.ClientTimeout(total=5)
            ) as resp:
                if resp.status == 200:
                    results.append(("Polymarket API", "✅ Responding", "green"))
                else:
                    results.append(("Polymarket API", f"⚠️ Status {resp.status}", "yellow"))
    except Exception as e:
        results.append(("Polymarket API", f"❌ Error: {e}", "red"))
    
    # Check API keys
    config = load_env_config()
    
    if config.get("POLYMARKET_FUNDER_ADDRESS"):
        results.append(("Wallet", f"✅ {get_wallet_display(config['POLYMARKET_FUNDER_ADDRESS'])}", "green"))
    else:
        results.append(("Wallet", "❌ Not configured", "red"))
    
    if config.get("OPENAI_API_KEY") and config["OPENAI_API_KEY"] != "your_openai_key":
        results.append(("OpenAI API", "✅ Configured", "green"))
    else:
        results.append(("OpenAI API", "⚠️ Not configured (optional)", "yellow"))
    
    if config.get("NEWS_API_KEY") and config["NEWS_API_KEY"] != "your_newsapi_key":
        results.append(("News API", "✅ Configured", "green"))
    else:
        results.append(("News API", "⚠️ Not configured (optional)", "yellow"))
    
    # Display results
    table = Table(title="🏥 HEALTH CHECK", box=box.ROUNDED)
    table.add_column("Component", style="cyan")
    table.add_column("Status")
    
    all_healthy = True
    for name, status, color in results:
        table.add_row(name, f"[{color}]{status}[/{color}]")
        if color == "red":
            all_healthy = False
    
    console.print(table)
    
    if all_healthy:
        console.print("\n[green]✅ Overall Status: Healthy[/green]")
    else:
        console.print("\n[yellow]⚠️ Overall Status: Some issues detected[/yellow]")
    
    return all_healthy


async def show_portfolio_status():
    """Show current portfolio and positions"""
    from src.trading_engine import PositionManager
    from src.risk_analytics import RiskAnalyzer
    
    pm = PositionManager()
    summary = pm.get_position_summary()
    
    # Portfolio overview
    table = Table(title="💼 PORTFOLIO STATUS", box=box.ROUNDED)
    table.add_column("Metric", style="cyan")
    table.add_column("Value", style="green")
    
    table.add_row("Open Positions", str(summary['n_positions']))
    table.add_row("Unrealized P&L", f"${summary['unrealized_pnl']:+.2f}")
    table.add_row("Realized P&L", f"${summary['realized_pnl']:+.2f}")
    table.add_row("Total Invested", f"${summary['total_invested']:.2f}")
    
    console.print(table)
    
    # Show positions if any
    if summary['n_positions'] > 0:
        positions = pm.get_open_positions()
        
        pos_table = Table(title="📊 Open Positions", box=box.SIMPLE)
        pos_table.add_column("Market", style="cyan", max_width=40)
        pos_table.add_column("Side", style="yellow")
        pos_table.add_column("Size", style="green")
        pos_table.add_column("Entry", style="blue")
        pos_table.add_column("P&L", style="magenta")
        
        for pos in positions[:10]:  # Show max 10
            pnl_color = "green" if pos.unrealized_pnl >= 0 else "red"
            pos_table.add_row(
                pos.market_question[:40] + "..." if len(pos.market_question) > 40 else pos.market_question,
                pos.side.value,
                f"${pos.size:.2f}",
                f"{pos.entry_price:.2f}",
                f"[{pnl_color}]${pos.unrealized_pnl:+.2f}[/{pnl_color}]"
            )
        
        console.print(pos_table)
    
    # Risk metrics
    try:
        analyzer = RiskAnalyzer()
        metrics = analyzer.get_portfolio_metrics()
        
        if metrics.total_trades > 0:
            risk_table = Table(title="📉 Risk Metrics", box=box.ROUNDED)
            risk_table.add_column("Metric", style="cyan")
            risk_table.add_column("Value", style="green")
            
            risk_table.add_row("Win Rate", f"{metrics.win_rate:.1f}%")
            risk_table.add_row("Sharpe Ratio", f"{metrics.sharpe_ratio:.2f}")
            risk_table.add_row("Max Drawdown", f"{metrics.max_drawdown:.1f}%")
            risk_table.add_row("Profit Factor", f"{metrics.profit_factor:.2f}")
            
            score_color = "green" if metrics.overall_score >= 60 else "yellow" if metrics.overall_score >= 40 else "red"
            risk_table.add_row("Risk Score", f"[{score_color}]{metrics.overall_score:.0f}/100[/{score_color}]")
            
            console.print(risk_table)
    except Exception:
        pass


async def run_trading_bot(mode: str, bankroll: float, copy_trading: bool, strategy: str, traders: list):
    """Run the main trading bot"""
    from src.bot import TradingBot, main as bot_main
    from src.config import TradingMode
    
    console.print(f"\n[green]🚀 Starting bot in {mode.upper()} mode...[/green]")
    console.print(f"   Bankroll: ${bankroll:.2f}")
    if copy_trading:
        console.print(f"   Copy Trading: Enabled ({strategy})")
        if traders:
            console.print(f"   Following: {len(traders)} traders")
    console.print()
    
    # Build command
    cmd = f'python run_bot.py --mode {mode} --bankroll {bankroll}'
    if copy_trading:
        cmd += f' --copy-trading --copy-strategy {strategy}'
        if traders:
            cmd += ' --follow ' + ' '.join(traders)
    
    console.print(f"[dim]Running: {cmd}[/dim]\n")
    
    # Execute
    os.system(cmd)


async def scan_traders_menu():
    """Trader scanner submenu"""
    show_header()
    
    console.print(Panel.fit(
        "[bold cyan]🔍 TRADER SCANNER[/bold cyan]\n"
        "[dim]Discover profitable traders to copy[/dim]",
        border_style="cyan"
    ))
    
    days = IntPrompt.ask("\n📅 History to analyze (days)", default=30)
    max_traders = IntPrompt.ask("👥 Max traders to scan", default=50)
    min_roi = FloatPrompt.ask("📈 Minimum ROI %", default=10.0)
    min_win = FloatPrompt.ask("🎯 Minimum win rate %", default=55.0)
    
    console.print("\n[yellow]Starting trader scan...[/yellow]\n")
    
    cmd = f'python scan_traders.py --days {days} --traders {max_traders} --min-roi {min_roi} --min-win-rate {min_win}'
    os.system(cmd)
    
    console.print("\n")
    Prompt.ask("[dim]Press Enter to continue[/dim]")


async def copy_trading_menu():
    """Copy trading submenu"""
    show_header()
    
    console.print(Panel.fit(
        "[bold cyan]👥 COPY TRADING[/bold cyan]\n"
        "[dim]Copy trades from profitable traders[/dim]",
        border_style="cyan"
    ))
    
    options = Table(box=None, show_header=False, padding=(0, 2))
    options.add_column()
    options.add_column()
    
    options.add_row("[1]", "🔍 Scan for profitable traders")
    options.add_row("[2]", "▶️  Start copy trading (paper)")
    options.add_row("[3]", "🔥 Start copy trading (LIVE)")
    options.add_row("[4]", "📝 Enter trader addresses manually")
    options.add_row("[5]", "⬅️  Back to main menu")
    
    console.print(options)
    
    choice = Prompt.ask("\nSelect option", choices=["1", "2", "3", "4", "5"], default="1")
    
    if choice == "1":
        await scan_traders_menu()
    elif choice in ["2", "3"]:
        mode = "paper" if choice == "2" else "live"
        
        if choice == "3":
            if not Confirm.ask("\n[red]⚠️ LIVE MODE uses REAL MONEY! Are you sure?[/red]"):
                return
        
        # Strategy selection
        console.print("\n[cyan]Select copy strategy:[/cyan]")
        console.print("  [1] PERCENTAGE - Copy X% of trader's size")
        console.print("  [2] FIXED - Fixed $ amount per trade")
        console.print("  [3] ADAPTIVE - Smart tiered sizing")
        
        strat_choice = Prompt.ask("Strategy", choices=["1", "2", "3"], default="3")
        strategy = ["PERCENTAGE", "FIXED", "ADAPTIVE"][int(strat_choice) - 1]
        
        bankroll = FloatPrompt.ask("💰 Bankroll ($)", default=1000.0)
        
        # Get traders to follow
        traders = []
        if Confirm.ask("\n📋 Scan for traders first?", default=True):
            await scan_traders_menu()
            manual = Prompt.ask("Enter trader addresses (space-separated, or press Enter to skip)")
            if manual.strip():
                traders = manual.strip().split()
        else:
            manual = Prompt.ask("Enter trader addresses (space-separated)")
            if manual.strip():
                traders = manual.strip().split()
        
        await run_trading_bot(mode, bankroll, True, strategy, traders)
        
    elif choice == "4":
        addresses = Prompt.ask("Enter trader addresses (space-separated)")
        console.print(f"\n[green]Added {len(addresses.split())} traders[/green]")
        Prompt.ask("[dim]Press Enter to continue[/dim]")


async def settings_menu():
    """Settings configuration menu"""
    show_header()
    
    config = load_env_config()
    db_stats = get_database_stats()
    
    console.print(Panel.fit(
        "[bold cyan]⚙️ SETTINGS[/bold cyan]\n"
        "[dim]Current configuration[/dim]",
        border_style="cyan"
    ))
    
    table = Table(box=box.ROUNDED)
    table.add_column("Setting", style="cyan")
    table.add_column("Value", style="green")
    
    ai_enabled = config.get('ENABLE_AI', 'true').lower() == 'true'
    
    table.add_row("Trading Mode", "Paper (safe)")
    table.add_row("Scan Interval", f"{config.get('SCAN_INTERVAL_MINUTES', '3')} minutes")
    table.add_row("Max Position Size", f"${config.get('MAX_POSITION_SIZE', '100')}")
    table.add_row("Min Edge Threshold", f"{float(config.get('MIN_EDGE_THRESHOLD', '0.05'))*100}%")
    table.add_row("Max Daily Trades", config.get('MAX_DAILY_TRADES', '50'))
    table.add_row("OpenAI Analysis", "✅ Enabled" if ai_enabled else "❌ Disabled")
    table.add_row("AI Analysis Interval", f"Every {config.get('AI_ANALYSIS_INTERVAL', '5')} cycles")
    table.add_row("─" * 20, "─" * 20)
    table.add_row("Database", "✅ Exists" if db_stats["exists"] else "❌ Not created")
    table.add_row("  Positions", str(db_stats["positions"]))
    table.add_row("  Trades", str(db_stats["trades"]))
    table.add_row("  Size", f"{db_stats['size_kb']:.1f} KB")
    
    console.print(table)
    
    console.print("\n[bold]Quick Toggles:[/bold]")
    
    if Confirm.ask(f"  🤖 Toggle OpenAI? (currently {'ON' if ai_enabled else 'OFF'})", default=False):
        toggle_env_setting('ENABLE_AI', 'false' if ai_enabled else 'true')
        console.print(f"  [green]✅ OpenAI {'disabled' if ai_enabled else 'enabled'}[/green]")
    
    # Database reset option
    if Confirm.ask("  🗑️  Reset paper trading database?", default=False):
        if Confirm.ask("     [red]⚠️ This will delete ALL positions and trade history![/red]", default=False):
            reset_database()
            console.print("  [green]✅ Database reset complete![/green]")
    
    console.print("\n[dim]Edit .env file directly for more settings[/dim]")
    
    if Confirm.ask("\n📝 Open .env in editor?", default=False):
        if os.name == 'nt':
            os.system('notepad .env')
        else:
            os.system('${EDITOR:-nano} .env')
    
    Prompt.ask("\n[dim]Press Enter to continue[/dim]")


async def market_discovery_menu():
    """Market discovery submenu - find trading opportunities"""
    show_header()
    
    console.print(Panel.fit(
        "[bold cyan]🔍 MARKET DISCOVERY[/bold cyan]\n"
        "[dim]Find trading opportunities across Polymarket[/dim]",
        border_style="cyan"
    ))
    
    options = Table(box=None, show_header=False, padding=(0, 2))
    options.add_column()
    options.add_column()
    
    options.add_row("[1]", "📈 Trending Markets (highest activity)")
    options.add_row("[2]", "⏰ Closing Soon (ending within 24h)")
    options.add_row("[3]", "💰 Price Dislocations (wide spreads)")
    options.add_row("[4]", "🆕 New Markets (recently created)")
    options.add_row("[5]", "🎯 Full Discovery Scan (all types)")
    options.add_row("[6]", "🔎 Search Markets")
    options.add_row("[7]", "⬅️  Back to main menu")
    
    console.print(options)
    
    choice = Prompt.ask("\nSelect option", choices=["1", "2", "3", "4", "5", "6", "7"], default="5")
    
    if choice == "7":
        return
    
    from src.market_discovery import MarketDiscovery
    
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        console=console
    ) as progress:
        task = progress.add_task("Scanning markets...", total=None)
        
        async with MarketDiscovery() as discovery:
            if choice == "1":
                progress.update(task, description="Finding trending markets...")
                results = await discovery.find_trending_markets(limit=15)
                
                table = Table(title="📈 TRENDING MARKETS", box=box.ROUNDED)
                table.add_column("Rank", style="yellow", width=4)
                table.add_column("Market", style="cyan", max_width=50)
                table.add_column("24h Vol", style="green", justify="right")
                table.add_column("Change", style="magenta", justify="right")
                
                for m in results[:15]:
                    change_color = "green" if m.volume_change_pct > 0 else "red"
                    table.add_row(
                        f"#{m.rank}",
                        m.question[:50] + "..." if len(m.question) > 50 else m.question,
                        f"${m.volume_24h:,.0f}",
                        f"[{change_color}]{m.volume_change_pct:+.0%}[/{change_color}]"
                    )
                
                console.print(table)
                
            elif choice == "2":
                progress.update(task, description="Finding markets closing soon...")
                hours = FloatPrompt.ask("Hours threshold", default=24.0)
                results = await discovery.find_closing_soon(hours_threshold=hours)
                
                table = Table(title="⏰ CLOSING SOON", box=box.ROUNDED)
                table.add_column("Hours", style="yellow", width=6)
                table.add_column("Market", style="cyan", max_width=45)
                table.add_column("YES", style="green", justify="right")
                table.add_column("Volume", style="blue", justify="right")
                table.add_column("Risk", style="red")
                
                for m in results[:15]:
                    risk = "⚠️ HIGH" if m.is_risky else "✓ OK"
                    table.add_row(
                        f"{m.hours_remaining:.1f}h",
                        m.question[:45] + "..." if len(m.question) > 45 else m.question,
                        f"{m.yes_price:.1%}",
                        f"${m.volume:,.0f}",
                        risk
                    )
                
                console.print(table)
                
            elif choice == "3":
                progress.update(task, description="Finding price dislocations...")
                results = await discovery.find_price_dislocations()
                
                table = Table(title="💰 PRICE DISLOCATIONS (Wide Spreads)", box=box.ROUNDED)
                table.add_column("Score", style="yellow", width=6)
                table.add_column("Market", style="cyan", max_width=40)
                table.add_column("Spread", style="green", justify="right")
                table.add_column("Liquidity", style="blue", justify="right")
                table.add_column("Est Edge", style="magenta", justify="right")
                
                for m in results[:15]:
                    table.add_row(
                        f"{m.score:.0f}",
                        m.question[:40] + "..." if len(m.question) > 40 else m.question,
                        f"{m.spread:.1%}",
                        f"${m.liquidity:,.0f}",
                        f"{m.estimated_edge:.1%}"
                    )
                
                console.print(table)
                
            elif choice == "4":
                progress.update(task, description="Finding new markets...")
                results = await discovery.find_new_markets()
                
                table = Table(title="🆕 NEW MARKETS", box=box.ROUNDED)
                table.add_column("Score", style="yellow", width=6)
                table.add_column("Market", style="cyan", max_width=45)
                table.add_column("Volume", style="green", justify="right")
                table.add_column("Category", style="blue")
                
                for m in results[:15]:
                    table.add_row(
                        f"{m.score:.0f}",
                        m.question[:45] + "..." if len(m.question) > 45 else m.question,
                        f"${m.volume_24h:,.0f}",
                        m.category.value
                    )
                
                console.print(table)
                
            elif choice == "5":
                progress.update(task, description="Running full discovery scan...")
                min_score = FloatPrompt.ask("Minimum score", default=50.0)
                results = await discovery.discover_all_opportunities(min_score=min_score)
                
                # Print formatted report
                discovery.print_opportunities_report()
                
            elif choice == "6":
                progress.update(task, description="Searching...")
                query = Prompt.ask("Search query")
                min_vol = FloatPrompt.ask("Min volume ($)", default=0.0)
                
                results = await discovery.search_markets(
                    query=query,
                    min_volume=min_vol,
                    limit=20
                )
                
                table = Table(title=f"🔎 Search: '{query}'", box=box.ROUNDED)
                table.add_column("Market", style="cyan", max_width=50)
                table.add_column("YES", style="green", justify="right")
                table.add_column("Volume", style="blue", justify="right")
                
                import json
                for m in results:
                    outcome_prices = []
                    if m.get("outcomePrices"):
                        raw = m["outcomePrices"]
                        if isinstance(raw, str) and raw.startswith("["):
                            outcome_prices = [float(p) for p in json.loads(raw)]
                    
                    yes_price = outcome_prices[0] if outcome_prices else 0.5
                    
                    table.add_row(
                        m.get("question", "")[:50],
                        f"{yes_price:.1%}",
                        f"${float(m.get('volumeNum', 0) or 0):,.0f}"
                    )
                
                console.print(table)
    
    Prompt.ask("\n[dim]Press Enter to continue[/dim]")


async def realtime_monitor_menu():
    """Real-time price monitoring menu"""
    show_header()
    
    console.print(Panel.fit(
        "[bold cyan]📡 REAL-TIME MONITOR[/bold cyan]\n"
        "[dim]Live price feeds and whale alerts[/dim]",
        border_style="cyan"
    ))
    
    console.print("[yellow]Note: This feature connects to Polymarket WebSocket for live data[/yellow]\n")
    
    options = Table(box=None, show_header=False, padding=(0, 2))
    options.add_column()
    options.add_column()
    
    options.add_row("[1]", "👁️  Watch specific markets (enter IDs)")
    options.add_row("[2]", "🔥 Watch trending markets")
    options.add_row("[3]", "🐋 Whale trade alerts only")
    options.add_row("[4]", "⬅️  Back to main menu")
    
    console.print(options)
    
    choice = Prompt.ask("\nSelect option", choices=["1", "2", "3", "4"], default="2")
    
    if choice == "4":
        return
    
    duration = FloatPrompt.ask("Duration (seconds)", default=60.0)
    
    from src.websocket_feed import WebSocketFeed, RealTimeMonitor
    from src.market_discovery import MarketDiscovery
    
    token_ids = []
    
    if choice == "1":
        ids = Prompt.ask("Enter token IDs (comma-separated)")
        token_ids = [t.strip() for t in ids.split(",")]
    
    elif choice == "2":
        console.print("\n[dim]Fetching trending markets...[/dim]")
        async with MarketDiscovery() as discovery:
            trending = await discovery.find_trending_markets(limit=5)
            # Get token IDs from trending markets
            for t in trending:
                markets = await discovery.search_markets(query=t.question[:30], limit=1)
                if markets:
                    import json
                    clob_ids = markets[0].get("clobTokenIds", [])
                    if isinstance(clob_ids, str):
                        clob_ids = json.loads(clob_ids) if clob_ids.startswith("[") else clob_ids.split(",")
                    if clob_ids:
                        token_ids.append(clob_ids[0])
            
            console.print(f"[green]Watching {len(token_ids)} trending markets[/green]\n")
    
    if not token_ids and choice != "3":
        console.print("[red]No markets to watch![/red]")
        Prompt.ask("\n[dim]Press Enter to continue[/dim]")
        return
    
    console.print(f"\n[green]Starting real-time monitoring for {duration:.0f} seconds...[/green]")
    console.print("[dim]Press Ctrl+C to stop early[/dim]\n")
    
    try:
        async with WebSocketFeed() as feed:
            # Setup callbacks for live display
            def on_price(update):
                emoji = "📈" if update.direction == "UP" else "📉" if update.direction == "DOWN" else "➖"
                console.print(
                    f"{emoji} [{datetime.now().strftime('%H:%M:%S')}] "
                    f"Price: {update.price:.4f} ({update.change_pct:+.2%})"
                )
            
            def on_trade(trade):
                if trade.is_large_trade or choice == "3":
                    console.print(
                        f"🐋 [bold yellow]WHALE {trade.side}:[/bold yellow] "
                        f"${trade.value:,.0f} @ {trade.price:.4f}"
                    )
            
            def on_alert(alert):
                color = "red" if alert.severity == "HIGH" else "yellow"
                console.print(f"[{color}]🚨 {alert.alert_type}: {alert.message}[/{color}]")
            
            feed.on_price_update(on_price)
            feed.on_trade(on_trade)
            feed.on_alert(on_alert)
            
            if token_ids:
                await feed.subscribe(token_ids)
            
            await feed.listen(duration=duration)
            
            # Show summary
            console.print(f"\n[cyan]Received {feed.messages_received} messages[/cyan]")
            
            whale_trades = feed.get_whale_trades()
            if whale_trades:
                console.print(f"[yellow]🐋 {len(whale_trades)} whale trades detected[/yellow]")
    
    except KeyboardInterrupt:
        console.print("\n[yellow]Monitoring stopped[/yellow]")
    except Exception as e:
        console.print(f"\n[red]Error: {e}[/red]")
    
    Prompt.ask("\n[dim]Press Enter to continue[/dim]")


async def ai_recommendations_menu():
    """AI-powered market recommendations"""
    show_header()
    
    config = load_env_config()
    ai_enabled = config.get('ENABLE_AI', 'true').lower() == 'true'
    has_key = config.get('OPENAI_API_KEY') and config['OPENAI_API_KEY'] != 'your_openai_key'
    
    console.print(Panel.fit(
        "[bold cyan]🤖 AI RECOMMENDATIONS[/bold cyan]\n"
        "[dim]GPT-powered BUY/SELL/HOLD signals[/dim]",
        border_style="cyan"
    ))
    
    if not has_key:
        console.print("[red]❌ OpenAI API key not configured![/red]")
        console.print("[dim]Add OPENAI_API_KEY to your .env file[/dim]")
        Prompt.ask("\n[dim]Press Enter to continue[/dim]")
        return
    
    if not ai_enabled:
        console.print("[yellow]⚠️ AI analysis is currently disabled[/yellow]")
        if not Confirm.ask("Enable AI for this scan?", default=True):
            return
    
    max_markets = IntPrompt.ask("Markets to analyze", default=10)
    
    console.print(f"\n[yellow]Analyzing top {max_markets} markets with AI...[/yellow]")
    console.print("[dim]This may take 30-60 seconds and use OpenAI credits[/dim]\n")
    
    from src.signal_sweep import SignalSweep
    from src.ai_analyzer import OpenAIAnalyzer, Recommendation
    
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        console=console
    ) as progress:
        task = progress.add_task("Fetching markets...", total=None)
        
        async with SignalSweep() as sweep:
            signals = await sweep.generate_signals()
            progress.update(task, description="Running AI analysis...")
            
            async with OpenAIAnalyzer() as ai:
                recommendations = await ai.batch_recommendations(signals, max_markets=max_markets)
    
    if not recommendations:
        console.print("[yellow]No actionable recommendations found[/yellow]")
    else:
        table = Table(title="🤖 AI RECOMMENDATIONS", box=box.ROUNDED)
        table.add_column("Signal", style="bold", width=12)
        table.add_column("Market", style="cyan", max_width=40)
        table.add_column("Conf", justify="right")
        table.add_column("Risk", width=8)
        table.add_column("Target", justify="right")
        
        for rec in recommendations:
            signal_map = {
                Recommendation.STRONG_BUY: "[bold green]🚀 STRONG BUY[/bold green]",
                Recommendation.BUY: "[green]📈 BUY[/green]",
                Recommendation.SELL: "[red]📉 SELL[/red]",
                Recommendation.STRONG_SELL: "[bold red]🔻 STRONG SELL[/bold red]",
            }
            
            risk_map = {
                "VERY_LOW": "[green]Very Low[/green]",
                "LOW": "[green]Low[/green]",
                "MEDIUM": "[yellow]Medium[/yellow]",
                "HIGH": "[red]High[/red]",
                "VERY_HIGH": "[bold red]V.High[/bold red]",
            }
            
            table.add_row(
                signal_map.get(rec.recommendation, "?"),
                rec.reasoning[:40] + "...",
                f"{rec.confidence:.0%}",
                risk_map.get(rec.risk_level.value, "?"),
                f"{rec.target_price:.1%}" if rec.target_price else "N/A"
            )
        
        console.print(table)
        
        console.print(f"\n[dim]Analyzed {max_markets} markets, {len(recommendations)} actionable signals[/dim]")
    
    Prompt.ask("\n[dim]Press Enter to continue[/dim]")


async def main_menu():
    """Main interactive menu"""
    while True:
        show_header()
        
        config = load_env_config()
        wallet = config.get('POLYMARKET_FUNDER_ADDRESS', 'Not configured')
        
        # Status panel
        console.print(Panel.fit(
            f"[bold]👛 Your Wallet:[/bold] {get_wallet_display(wallet)}",
            border_style="blue"
        ))
        
        # Main menu options
        console.print("\n[bold cyan]MAIN MENU[/bold cyan]\n")
        
        menu = Table(box=None, show_header=False, padding=(0, 2))
        menu.add_column(width=5)
        menu.add_column()
        
        menu.add_row("[1]", "🚀 Start Trading Bot (Paper Mode)")
        menu.add_row("[2]", "🔥 Start Trading Bot (LIVE Mode)")
        menu.add_row("[3]", "👥 Copy Trading")
        menu.add_row("[4]", "🔍 Market Discovery (find opportunities)")
        menu.add_row("[5]", "📡 Real-Time Monitor (live prices)")
        menu.add_row("[6]", "🤖 AI Recommendations")
        menu.add_row("[7]", "👤 Scan for Profitable Traders")
        menu.add_row("[8]", "💼 View Portfolio & Positions")
        menu.add_row("[9]", "📊 Risk Report")
        menu.add_row("[10]", "🏥 Health Check")
        menu.add_row("[11]", "⚙️  Settings")
        menu.add_row("[12]", "📖 Help")
        menu.add_row("[0]", "🚪 Exit")
        
        console.print(menu)
        
        choice = Prompt.ask("\n[bold]Select option[/bold]", choices=["0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12"], default="1")
        
        if choice == "0":
            console.print("\n[cyan]Goodbye! Happy trading! 🚀[/cyan]\n")
            break
            
        elif choice == "1":
            # Paper trading
            bankroll = FloatPrompt.ask("\n💰 Starting bankroll ($)", default=1000.0)
            await run_trading_bot("paper", bankroll, False, "PERCENTAGE", [])
            Prompt.ask("\n[dim]Press Enter to continue[/dim]")
            
        elif choice == "2":
            # Live trading
            console.print("\n[red bold]⚠️  WARNING: LIVE MODE USES REAL MONEY![/red bold]")
            if Confirm.ask("Are you absolutely sure?", default=False):
                bankroll = FloatPrompt.ask("💰 Starting bankroll ($)", default=100.0)
                await run_trading_bot("live", bankroll, False, "PERCENTAGE", [])
            Prompt.ask("\n[dim]Press Enter to continue[/dim]")
            
        elif choice == "3":
            await copy_trading_menu()
            
        elif choice == "4":
            await market_discovery_menu()
            
        elif choice == "5":
            await realtime_monitor_menu()
            
        elif choice == "6":
            await ai_recommendations_menu()
            
        elif choice == "7":
            await scan_traders_menu()
            
        elif choice == "8":
            show_header()
            await show_portfolio_status()
            Prompt.ask("\n[dim]Press Enter to continue[/dim]")
            
        elif choice == "9":
            show_header()
            console.print("\n[cyan]📊 Generating Risk Report...[/cyan]\n")
            os.system('python run_bot.py --risk-report')
            Prompt.ask("\n[dim]Press Enter to continue[/dim]")
            
        elif choice == "10":
            show_header()
            await health_check()
            Prompt.ask("\n[dim]Press Enter to continue[/dim]")
            
        elif choice == "11":
            await settings_menu()
            
        elif choice == "12":
            show_header()
            help_text = """
[bold cyan]📖 HELP[/bold cyan]

[bold]What is this?[/bold]
An AI-powered trading bot for Polymarket prediction markets.
Inspired by the viral "ilovecircle" bot ($2.2M in 2 months).
Enhanced with features from Polymarket MCP Server.

[bold]Trading Modes:[/bold]
• [green]Paper Mode[/green] - Simulated trading with fake money (safe!)
• [red]Live Mode[/red] - Real trading with real money (careful!)

[bold]NEW Features (v0.5):[/bold]
• 🔍 Market Discovery - Find trending, closing soon, and mispriced markets
• 📡 Real-Time Monitor - Live WebSocket price feeds and whale alerts
• 🤖 AI Recommendations - GPT-powered BUY/SELL/HOLD signals
• ⚡ Smart Execution - Better slippage handling and order optimization

[bold]Copy Trading Strategies:[/bold]
• PERCENTAGE - Copy X% of what the trader trades
• FIXED - Use a fixed $ amount per copy trade
• ADAPTIVE - Smart sizing based on trade size

[bold]Tips:[/bold]
• Always start with Paper Mode
• Use Market Discovery to find opportunities
• Scan for traders before copy trading
• Check the risk report regularly
• Never trade more than you can afford to lose

[bold]Commands (alternative to menu):[/bold]
• python run_bot.py --mode paper
• python run_bot.py --copy-trading --follow 0x...
• python scan_traders.py --min-roi 15
• python run_bot.py --risk-report
"""
            console.print(Panel(help_text, border_style="cyan"))
            Prompt.ask("\n[dim]Press Enter to continue[/dim]")


def main():
    """Entry point"""
    try:
        asyncio.run(main_menu())
    except KeyboardInterrupt:
        console.print("\n[cyan]Goodbye![/cyan]")
    except Exception as e:
        console.print(f"\n[red]Error: {e}[/red]")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    main()
