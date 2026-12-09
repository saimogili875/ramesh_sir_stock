# Personal Nifty Options Dashboard

A local-first Nifty options analytics dashboard and trade journal built with **Python, FastAPI, SQLite (SQLAlchemy), Jinja2, vanilla JavaScript, and Chart.js**.

## Folder Structure

```text
.
├── app/
│   ├── __init__.py
│   ├── calc.py          # Pure option math (BE, cost, ROI %, intrinsic, time value, payoff)
│   ├── config.py        # Loads .env settings (LOT_SIZE, DATABASE_URL, Upstox keys)
│   ├── database.py      # SQLite engine and session setup
│   ├── main.py          # FastAPI routes, WebSocket stream, Upstox OAuth & fetch
│   ├── market_hours.py  # IST market hours check (Mon-Fri, 09:15-15:30 IST)
│   ├── models.py        # SQLAlchemy models (OptionRow, Trade, AppSetting)
│   ├── schemas.py       # Pydantic request/response schemas
│   └── upstox.py        # Upstox API v2 OAuth & option chain client
├── static/
│   ├── dashboard.js     # Dashboard table, filters, manual/CSV entry, WebSocket client
│   ├── style.css        # Dashboard & journal styling (ITM/ATM/OTM colors)
│   └── trades.js        # Trade journal & Chart.js payoff chart
├── templates/
│   ├── base.html
│   ├── dashboard.html
│   └── trades.html
├── tests/
│   ├── test_api.py
│   ├── test_calc.py
│   └── test_upstox.py
├── .env.example
└── requirements.txt
```

## Setup Steps

1. **Create and activate a virtual environment** (recommended):
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

2. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

3. **Configure environment variables**:
   ```bash
   cp .env.example .env
   ```
   Edit `.env` if you want to customize thresholds or connect Upstox:
   - `LOT_SIZE=65` (default Nifty lot size, configurable)
   - `BE_MIN_PCT=10` (minimum Break-Even distance % for `QUALIFIED`)
   - `ROI_MIN_PCT=6` (minimum ROI % at Target Nifty for `QUALIFIED`)
   - `DEFAULT_MOVE_PCT=15` (directional default % move on `/stocks` when Target Price is blank: CE up, PE down)
   - `SELL_SCENARIO=flat` (default SELL target scenario when Target Price is blank: `flat` = stays flat at spot, `adverse` = CE up / PE down by `DEFAULT_MOVE_PCT`)
   - `POLL_SECONDS=1` (shared background Upstox poll interval in seconds; never overlaps or multiplies across browser tabs)
   - `HOT_POLL_SECONDS=1` (poll interval for visible/selected/qualified F&O stocks on `/stocks`)
   - `WARM_SWEEP_SECONDS=10` (target full sweep time for all other NSE F&O stocks)
   - `STOCK_ATM_WINDOW=10` (number of strikes above and below ATM fetched per stock)
   - `MAX_CALLS_PER_30MIN=1500` (30-minute call budget; auto-throttles HOT tier when approached)
   - `UPSTOX_API_KEY=...`
   - `UPSTOX_API_SECRET=...`
   - `UPSTOX_REDIRECT_URI=http://127.0.0.1:8000/auth/callback`

   In your Upstox Developer App settings, set the Redirect URI to match `UPSTOX_REDIRECT_URI`.

4. **Run the app locally**:
   ```bash
   uvicorn app.main:app --reload
   ```
   Open `http://127.0.0.1:8000` in your browser.

## Classification Rules & Columns

The option chain table displays:
`Strike | CE/PE | LTP | BE | BE % | ROI % | Margin | Class`

- **BE %**: `abs(BE - nifty_spot) / nifty_spot * 100`
- **ROI %**: `(value_at_target - LTP) / LTP * 100` (requires **Target Nifty**)
- **Margin**: `LTP * lot_size` for `BUY`; Upstox SPAN margin (when available) or `—` for `SELL`
- **Class**:
  - `QUALIFIED`: `BE % >= BE_MIN_PCT` (default `10`) **and** `ROI % >= ROI_MIN_PCT` (default `6`)
  - `PARTIAL`: exactly one of the two conditions passes
  - `REJECTED`: neither condition passes
  - `NO DATA`: LTP, Nifty spot, or Target Nifty is missing

Rows are sorted `QUALIFIED` first, then `PARTIAL`, `REJECTED`, and `NO DATA`, and can be filtered with the `All | Qualified | Partial | Rejected` chips, `CE/PE` toggle, and `BUY/SELL` toggle.

## Using the Dashboard

- **Upstox Live Mode**: Click **Upstox Login** once per trading day to complete OAuth login. During market hours (9:15 AM – 3:30 PM IST, Mon–Fri), the dashboard fetches the Nifty option chain and pushes live updates over WebSocket every 5 seconds. When the token expires the next day (or if Upstox returns a 401), click **Re-login Upstox**.
- **Market Closed**: Outside market hours, the dashboard displays the last saved data with a **Market Closed** badge.
- **Manual / CSV Fallback**: Click **+ Manual / CSV** to add individual contracts, import a CSV (`expiry,strike,option_type,ltp,oi,nifty_spot`), or load sample data without needing Upstox credentials.
- **Trade Journal**: Open **Trade Journal** in the top navigation bar to log BUY/SELL option trades, track realized and unrealized P&L, and view a Chart.js expiry payoff chart for each position.

## Running Tests

```bash
python3 -m pytest -v
```
