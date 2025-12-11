# Changelog

## [Unreleased] - 2025-12-11
### Fixed
- Winners/losers/flat logic in position summary now uses a threshold to avoid floating-point noise and correctly classifies flat positions.
- Top Losers display now only shows true negative P&L positions.
- Scan interval now correctly loads from .env and respects SCAN_INTERVAL_MINUTES.
- Confidence calculation for trading decisions is less aggressive, preventing the bot from getting stuck with no trades.
- Persisted total_pnl and fixed nan/null handling in DB.
- Division by zero in _paper_trade is now guarded.

### Changed
- Logging level can be set via .env (LOG_LEVEL).
- Position summary now shows Flat positions.

### Added
- Meta table for persistent total_pnl.
- Confidence floor for trading decisions.
