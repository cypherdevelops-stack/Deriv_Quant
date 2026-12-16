# Deriv Quant — Synthetic Market Lab

**Release:** 0.2.0 · **Runtime:** Python / FastAPI · **UI:** HTML, CSS and JavaScript  
**Operating mode:** Live public market data + strategy signals + paper simulation  
**Real-money execution:** Not implemented; no order-placement capability is included.

Deriv Quant is a local-first synthetic-indices monitoring and research application. It connects to Deriv's public market-data WebSocket, discovers synthetic symbols, subscribes to selected tick streams, calculates three independent technical signal models, stores signals and simulated positions in SQLite, and provides a historical tick-replay tool.

This is a substantial working research model, but it is **not a turnkey real-money trading bot**. The market data is live when the Deriv public feed is reachable. The positions, payout assumptions, and performance figures are simulated. There is no account authentication with Deriv and no code for buying, selling, or managing broker contracts.

> **Risk notice:** Synthetic indices and binary options are high-risk products. A strategy signal or historical simulation result does not predict future results. This application is software for experimentation, not financial advice or a recommendation to trade.

---

## 1. What is implemented

| Area | Included in 0.2.0 | Notes |
|---|---|---|
| Web dashboard | Yes | Responsive light UI; live connection state; market table; simple canvas price plot |
| Deriv market data | Yes | Public WebSocket; active symbol discovery; initial tick history; streaming subscriptions |
| Reconnection | Yes | Reconnect loop with exponential backoff and jitter |
| Market buffer | Yes | Recent ticks buffered in memory per selected symbol |
| Strategy engines | Yes | Trend continuation, mean reversion, and range breakout, independently enabled/disabled |
| Signal log | Yes | Saved to SQLite with timestamp, market, direction, confidence, quote and reason |
| Paper simulator | Yes | Manual entries or optional auto-entry from new signals; tick-duration settlement |
| Paper risk limits | Yes | Stake cap, max concurrent positions, daily loss limit, balance check |
| Backtesting | Yes | Requests recent historical ticks and replays selected strategy heuristics |
| Persistent storage | Yes | SQLite persists settings, events, signals and paper positions |
| Dashboard updates | Yes | HTTP API plus WebSocket event broadcast |
| Login for hosted use | Yes | Optional password login; required when bound remotely |
| Docker | Yes | Dockerfile included |
| Render blueprint | Yes | Includes persistent disk and secret environment variable prompts |
| Real account trading | **No** | Deliberately not implemented |

### Known limitations

- The built-in strategies are transparent heuristic examples, not proven profitable systems.
- The backtester is a simple tick-replay approximation. It uses the app's assumed payout rate and configured tick duration. It does not use actual historical contract quotes, entry prices, contract settlement prices, spread, slippage, or all broker-specific terms.
- Signals are calculated from buffered tick quotes. The dashboard currently provides a simple line plot rather than a full indicator/charting workstation.
- Market tick buffers are in memory and repopulate after an application restart. The durable database stores signals and paper trades, not every tick.
- The configured current public options WebSocket is unauthenticated for market data; it does not require a Deriv account token. This app does not authenticate a trading account. The legacy v3 endpoint remains configurable and uses an app ID.
- A public host must have outbound WebSocket access to Deriv's endpoint.
- The default app ID `1089` is commonly shown in Deriv's example client as a test app ID. Register your own app ID for a deployment intended for regular use.

---

## 2. What happens when it starts

1. FastAPI initializes the local SQLite database and restores saved app settings and open paper positions.
2. The Deriv market-data client opens a secure WebSocket connection.
3. The client requests active symbols and filters the list for synthetic-index markets.
4. It loads a recent tick-history buffer for the selected symbols.
5. It subscribes to streaming ticks for those symbols.
6. Each tick updates the market buffer and selected market's latest quote.
7. When enough history exists, each enabled strategy evaluates its own rules. Signals are rate-limited per strategy and symbol to reduce repeated output.
8. If paper mode and auto-paper mode are enabled, new signals can open simulated positions. Otherwise, signals are recorded without opening positions.
9. Each subsequent tick for a paper position's market advances its duration. At expiry, the simulator compares exit quote to entry quote and records a simulated win, loss, or draw.
10. The dashboard receives events and periodically refreshes persisted history and summary metrics.

If Deriv is unreachable, the web dashboard and local API can still start. The feed status will remain disconnected/reconnecting until the public WebSocket is reachable.

---

## 3. Quick start — Windows

### Requirements

- Windows 10 or 11.
- Python 3.10 or newer (64-bit recommended).
- Internet access for installing dependencies and receiving public market data.
- A modern browser.

### One-step startup

1. Download and extract the ZIP file.
2. Open the extracted `deriv_quant_starter` folder.
3. Double-click `run_windows.bat`.
4. Let it create `.venv` and install the packages.
5. When Uvicorn reports that it is running, open **http://127.0.0.1:8000**.
6. Keep the terminal window open while using the app.

The first start needs internet access to install FastAPI, Uvicorn and the WebSocket package. Thereafter, dependencies remain in the project's `.venv` folder.

### Manual Windows startup

Open PowerShell in the project folder:

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
Copy-Item .env.example .env
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

If PowerShell does not permit activation, use Command Prompt:

```bat
.venv\Scripts\activate.bat
```

### macOS / Linux startup

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
cp .env.example .env
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

### Stop the app

Press `Ctrl+C` in the terminal running Uvicorn. The shutdown handler closes the market-data connection and the SQLite database.

---

## 4. Hosting

### Option A — Render

The included `render.yaml` is a starting blueprint. It configures:

- A Python web service.
- Uvicorn bound to `0.0.0.0` on Render's `$PORT`.
- `/api/health` as the health check.
- A 1 GB persistent disk mounted at `/var/data` for the SQLite database.
- `APP_PASSWORD` as a secret you supply in Render.
- A generated `SESSION_SECRET`.
- Secure cookies for HTTPS.

Suggested deployment sequence:

1. Put this project in a Git repository you control.
2. Create a new Blueprint deployment in Render and select that repository.
3. When prompted, supply a strong `APP_PASSWORD` (at least 14 characters). Use a unique password.
4. Allow Render to generate `SESSION_SECRET`.
5. Deploy and open the generated service URL.
6. Sign in using username `admin` and the password you supplied.

**Persistent storage note:** Render's persistent disk requires a paid web-service plan. A free instance with only its ephemeral filesystem may lose the SQLite database after a restart, redeploy, or instance replacement. Do not use ephemeral storage if you care about retaining signals, settings, and paper results. Render pricing and plan rules can change; check the plan shown in your Render dashboard before deploying.

### Render Free preview (not continuous operation)

An alternate `render-free.yaml` is included for a no-persistent-disk preview. In Render, select this YAML file as the Blueprint path if you only want to test the hosted UI and market connection. Supply the requested `APP_PASSWORD` and let Render generate `SESSION_SECRET`.

This is **not suitable for unattended monitoring**: Render Free web services use an ephemeral filesystem, can spin down after inactivity, and cannot attach persistent disks. The SQLite database (settings, event history, signals and paper ledger) can be lost on restart/spin-down, and the feed is not continuously monitored while the service is asleep. Use the paid `render.yaml` blueprint or another always-on host with durable storage when you need continuous operation. See Render's current [Free instance limitations](https://render.com/docs/free) and [persistent disk documentation](https://render.com/docs/disks).

### Option B — Docker

Build the image:

```bash
docker build -t deriv-quant .
```

The Dockerfile listens on the container interface (`0.0.0.0`), so the app requires a password and session secret even when you publish it only on your own computer. Start it with:

```bash
docker run --rm -p 8000:8000 \
  -e APP_HOST=0.0.0.0 \
  -e APP_PASSWORD='use-a-long-unique-password' \
  -e SESSION_SECRET='replace-with-a-random-secret-of-at-least-32-characters' \
  -e COOKIE_SECURE=false \
  -v deriv-quant-data:/app/data \
  deriv-quant
```

Open `http://127.0.0.1:8000` and sign in with username `admin` plus the password supplied above. For a public HTTPS reverse proxy, set `COOKIE_SECURE=true`. The example above uses `false` because it is a plain local Docker port mapping. Do not expose that plain-HTTP configuration directly to the internet.

### Option C — VPS or other Python host

Install Python 3.10+, install dependencies, configure environment variables, then run:

```bash
uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000}
```

For remote hosting, set `APP_HOST=0.0.0.0`, `APP_PASSWORD`, and `SESSION_SECRET`. Put the service behind HTTPS. For persistent paper records, point `DATABASE_PATH` to a durable mounted volume and back it up.

### Important deployment warning

This app includes password protection for its API when `APP_PASSWORD` is configured. The service refuses to start on a non-local interface if the password or session secret is missing/too weak. The root HTML and static assets are intentionally served before login so the browser can display the sign-in overlay; data/control endpoints and the WebSocket require a valid session.

Do not remove this protection or expose the application through a public URL without HTTPS and a unique password. If your hosting platform supplies an identity-aware access proxy, that can be used as an additional protection layer, not as a reason to ignore secret management.

---

## 5. Configuration

The app reads environment variables and, when present, a simple `.env` file in the project root. Environment variables already set by the host take precedence over `.env` values.

| Variable | Default | Purpose |
|---|---|---|
| `APP_HOST` | `127.0.0.1` | Listener interface. Keep loopback for local-only use. |
| `APP_PORT` | `8000` | Local port default. `PORT` takes precedence when provided by the host. |
| `PORT` | unset | Platform-provided service port. |
| `LOG_LEVEL` | `INFO` | Logging level. |
| `DATABASE_PATH` | `data/deriv_quant.sqlite3` | SQLite database location. |
| `DERIV_APP_ID` | `1089` | Used only when explicitly selecting the legacy v3 WebSocket endpoint. |
| `DERIV_WS_URL` | `wss://api.derivws.com/trading/v1/options/ws/public` | Current public market-data WebSocket endpoint. |
| `RECONNECT_MAX_SECONDS` | `30` | Maximum reconnect backoff delay. |
| `APP_USERNAME` | `admin` | Hosted dashboard login username. |
| `APP_PASSWORD` | empty | When set, API and WebSocket require login. Must be at least 14 characters for remote binding. |
| `SESSION_SECRET` | empty | HMAC signing secret; required and at least 32 characters for remote binding. |
| `COOKIE_SECURE` | `false` | Set to `true` behind HTTPS so the login cookie is Secure. |
| `EMAIL_BACKEND` | `smtp` | Leave blank or use `smtp`; this project uses Python's built-in SMTP client, not Django. |
| `EMAIL_HOST` / `SMTP_HOST` | empty | SMTP server hostname, for example `smtp.gmail.com`. |
| `EMAIL_PORT` / `SMTP_PORT` | `587` | SMTP port. Port 587 uses STARTTLS by default. |
| `EMAIL_HOST_USER` | empty | SMTP account username / sender address. |
| `EMAIL_HOST_PASSWORD` | empty | SMTP password or provider app password. Keep this secret and do not commit it. |
| `EMAIL_USE_TLS` | `true` | Use STARTTLS; set `false` only if your mail provider requires SSL on port 465 (`EMAIL_USE_SSL=true`). |
| `DEFAULT_FROM_EMAIL` | `EMAIL_HOST_USER` | Optional sender address. |
| `PUBLIC_BASE_URL` | request URL | Optional canonical HTTPS origin used to construct activation and reset links behind a proxy. |

A starter `.env.example` is included. For local use, `APP_HOST=127.0.0.1` and an empty `APP_PASSWORD` keep the app local and without a login prompt. For cloud hosting, configure a strong password and secret through your host's secret manager rather than committing them to Git.

### Email verification and password resets

SMTP is implemented with Python's standard-library SMTP client; `EMAIL_BACKEND` is not a Django import path, so it may be left blank or set to `smtp`. New signups remain inactive until the emailed activation link is opened. Password-reset emails contain a 15-minute link. Links use the incoming request's host and scheme; set `PUBLIC_BASE_URL` to your public HTTPS origin if the app is behind a reverse proxy.

For Gmail, use `smtp.gmail.com`, port `587`, and STARTTLS (`EMAIL_USE_TLS=true`). Put your full Gmail address in `EMAIL_HOST_USER`. Google normally requires two-step verification and an **App Password** for SMTP; create one in your Google Account's App Passwords page and put that value in `EMAIL_HOST_PASSWORD` (remove spaces if Google groups it visually). Your current blank password setting means Gmail delivery cannot succeed until that app password is supplied. Do not use your regular Gmail password or publish the app password.

To generate a session secret locally:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

---

## 6. Dashboard guide

### Market overview

Shows the Deriv feed connection state, number of selected markets, generated signal count, and paper balance.

### Market watch

Displays latest buffered tick quote, recent tick-to-tick percentage change and number of buffered ticks. Select a market name to draw its recent tick-price line in the chart panel.

A quote only appears after the feed sends data for that symbol. The chart is a lightweight recent-tick plot, not a full candlestick terminal.

### Recent signals

Each row records:

- Timestamp.
- Synthetic symbol.
- Strategy engine.
- `CALL` or `PUT` directional bias.
- Heuristic confidence score.
- Reference quote.
- A button to open a paper position, when paper simulation is enabled.

The confidence value is a rule-based score, **not a calibrated probability of winning**.

### Paper simulator

The simulator can be enabled separately. Auto-paper mode is off by default and can only be enabled after paper simulation is enabled.

A simulated position uses:

- Signal direction and signal-time reference quote.
- Configured virtual stake.
- Configured assumed payout percentage.
- Configured duration in future ticks of the same market.

At expiry:

- `CALL` is considered a win if the exit quote is above the entry quote.
- `PUT` is considered a win if the exit quote is below the entry quote.
- An equal exit quote is a draw.
- Win P/L is stake × assumed payout rate; loss P/L is −stake; draw P/L is zero.

The stake is reserved from the virtual balance on entry. A winning simulation receives the reserved stake plus the assumed profit, a losing one receives no stake back, and a draw returns the stake.

This is a deliberately simplified simulator. Deriv contract prices and contract payout values can vary and are not queried by this application.

### Backtesting

Choose a selected market, strategy, and history count. The backend requests recent historical ticks and replays the strategy across the history. It reports trade count, win rate, simulated net P/L, profit factor, and a small trade sample.

Treat backtest output as a research diagnostic only. It is not evidence of future profitability and is not equivalent to a broker-executed test.

### Settings and risk limits

- **Markets:** Choose up to 15 discovered synthetic symbols.
- **Enabled strategies:** Select at least one active strategy.
- **Stake:** Virtual amount reserved per simulated position (0.1–100).
- **Assumed payout:** Simulation-only percentage (10–95%).
- **Duration:** Number of future ticks used to settle a simulation (5–1,000).
- **Max open positions:** Upper bound on concurrent open simulations (1–20).
- **Daily loss limit:** The app refuses new paper entries after the configured net closed P/L for the current host-local date reaches the negative limit.

Settings are stored in SQLite. The selected market subscription is refreshed when selected symbols change.

### System controls

- **Pause:** Stops generation of new signals. Existing paper positions continue to settle as ticks arrive.
- **Resume:** Restarts signal evaluation unless emergency stop is engaged.
- **Emergency stop:** Engages a persistent-until-restart stop state, pauses signal evaluation, and turns off auto-paper entries. Existing simulated positions continue to settle; it does not close broker contracts because no broker execution exists.

---

## 7. Strategy descriptions

These strategies are intentionally simple, deterministic examples that can be replaced or tuned during research. They are evaluated independently for each selected symbol.

### Trend continuation

- Computes short and longer exponential moving averages over the buffered tick sequence.
- Uses an 8-tick price change as a momentum filter.
- Uses RSI as a rough momentum filter.
- Generates directional bias when EMA alignment, short momentum and RSI agree.

### Mean reversion

- Calculates the mean and population standard deviation of a 30-tick window.
- Measures current quote deviation from that mean.
- Uses RSI to filter extreme observations.
- Generates a counter-trend bias when quote deviation and RSI exceed configured rule thresholds.

### Range breakout

- Finds the high and low of the previous 30 ticks.
- Generates directional bias when the newest quote breaks above or below that range.

Signals are rate-limited by strategy and symbol to reduce noisy repeated entries. This is not an optimized parameterization. Any research should use out-of-sample periods, walk-forward analysis, realistic assumptions, and independent verification.

---

## 8. API reference

Interactive OpenAPI docs: `http://127.0.0.1:8000/docs`  
Alternative docs: `http://127.0.0.1:8000/redoc`

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/health` | Public health check; reports real trading unavailable. |
| `POST` | `/api/auth/login` | Create optional dashboard session cookie. |
| `POST` | `/api/auth/logout` | Clear dashboard session cookie. |
| `GET` | `/api/status` | Feed, system, strategy, config and paper summary. |
| `GET` | `/api/markets` | Latest market snapshots for selected symbols. |
| `GET` | `/api/symbols` | Discovered synthetic symbol metadata. |
| `GET` | `/api/markets/{symbol}/history` | Buffered tick history for a selected symbol. |
| `GET` | `/api/signals?limit=100` | Recent persisted signals. |
| `GET` | `/api/paper-trades?limit=100` | Recent simulated positions. |
| `GET` | `/api/events?limit=100` | Recent application activity. |
| `GET` | `/api/settings` | Current settings. |
| `PUT` | `/api/settings` | Update symbols, engines and paper risk parameters. |
| `POST` | `/api/system/pause` | Pause new signals. |
| `POST` | `/api/system/resume` | Resume signal generation. |
| `POST` | `/api/system/emergency-stop` | Halt new signals and automatic paper entries until restart. |
| `POST` | `/api/paper/open` | Open a simulation for a stored signal. |
| `POST` | `/api/paper/reset` | Reset the paper balance (requires no open simulations). |
| `POST` | `/api/backtest` | Request recent historical ticks and run a simple replay. |
| `WS` | `/ws` | Dashboard event stream; requires hosted session when password protection is enabled. |

### Example calls

```bash
curl http://127.0.0.1:8000/api/health
curl http://127.0.0.1:8000/api/status
curl http://127.0.0.1:8000/api/markets
curl http://127.0.0.1:8000/api/signals?limit=20
```

For authenticated hosted deployments, first sign in through the browser or POST to `/api/auth/login` and retain the returned `dq_session` cookie.

---

## 9. Project layout

```text
deriv_quant_starter/
├── backend/
│   ├── __init__.py
│   ├── config.py          # Environment and .env configuration
│   ├── database.py        # SQLite persistence using Python standard library
│   ├── main.py            # FastAPI routes, auth, lifespan and WebSocket
│   ├── market_data.py     # Deriv public WebSocket, symbol discovery, history, ticks
│   ├── runtime.py         # System lifecycle, signals, paper accounting, backtest
│   ├── services.py        # Bounded in-process dashboard event hub
│   └── strategies.py      # EMA, RSI and three signal engines
├── frontend/
│   ├── index.html
│   └── static/
│       ├── css/style.css
│       └── js/app.js
├── tests/
│   ├── test_api_smoke.py
│   ├── test_auth.py
│   ├── test_database.py
│   ├── test_market_data_mock.py
│   ├── test_runtime_paper.py
│   ├── test_safety_design.py
│   └── test_strategies.py
├── data/                  # Created at runtime; SQLite database is ignored by Git
├── .dockerignore
├── .env.example
├── .gitignore
├── CHECK_INSTALL.bat
├── Dockerfile
├── Procfile
├── README.md
├── render-free.yaml        # Optional preview-only Render Free deployment
├── render.yaml             # Persistent-disk Render deployment
├── requirements-dev.txt
├── requirements.txt
└── run_windows.bat
```

---

## 10. Data and persistence

SQLite tables:

- `app_settings`: persisted runtime settings and virtual paper balance.
- `events`: connection changes, signals, simulator and system events.
- `signals`: strategy signal history.
- `paper_trades`: open and closed simulated positions and settlement results.

The database enables WAL mode and creates its schema on startup. Back up the database file or the persistent directory containing it before upgrading or moving hosts.

Market tick buffers are not persisted in this release. They reload from Deriv's public history endpoint on reconnect/startup.

---

## 11. Testing and checks

Install dependencies:

```bash
python -m pip install -r requirements.txt
```

Install development test tools and run tests:

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

Run the Python syntax check:

```bash
python -m compileall -q backend
```

The tests cover password-protected API access and system controls, signed-session validation, SQLite persistence, a mocked Deriv WebSocket handshake/history/tick stream, paper-position opening and settlement, hard-disabled real execution, and strategy helper behavior. The WebSocket test uses a local mock server; it does not establish that the live Deriv endpoint is reachable from your hosting provider. Tests do not establish strategy profitability or production-grade reliability.

`CHECK_INSTALL.bat` runs the syntax and test checks after the Windows virtual environment has been created.

---

## 12. Troubleshooting

### Dashboard opens but the feed says reconnecting

- Confirm the hosting provider permits outbound secure WebSocket connections.
- Confirm `DERIV_WS_URL` is `wss://api.derivws.com/trading/v1/options/ws/public` or another supported Deriv WebSocket endpoint. If using the legacy v3 endpoint, confirm `DERIV_APP_ID` is valid.
- Check application logs for the actual WebSocket error.
- Wait for the reconnect loop, which backs off up to the configured maximum.
- Confirm Deriv public market-data service is reachable from the host.

### No synthetic symbols appear

- Wait for the `active_symbols` request to complete.
- Check logs for Deriv API errors.
- Confirm the market metadata response contains synthetic-index entries.
- If Deriv changes its API schema or endpoint behavior, update `backend/market_data.py` to match the current official API documentation.

### Quotes show, but no signals appear

- Each strategy needs a minimum tick buffer before evaluating.
- Confirm at least one strategy is enabled.
- Strategies may not find a rule condition on the current market sequence.
- The signal cooldown prevents repeated same-strategy/same-symbol events for a short period.

### Backtest request fails

- Confirm the feed is connected and the selected symbol is a valid active synthetic index.
- Try a lower history count.
- Review the API response or server log for the Deriv error.

### Hosted app refuses to start

When `APP_HOST` is not local loopback, set `APP_PASSWORD` (at least 14 characters) and `SESSION_SECRET` (at least 32 characters). For HTTPS hosting, set `COOKIE_SECURE=true`.

### Database resets after deploy/restart

The database is on ephemeral storage. Configure a persistent volume and set `DATABASE_PATH` to a path inside that volume. On Render, the included blueprint mounts `/var/data`.

### Port is already in use locally

```powershell
$env:PORT = "8010"
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8010
```

Open `http://127.0.0.1:8010`.

---

## 13. Safety and operational boundaries

- This release has no Deriv account token field and does not authenticate a trading account.
- It has no `buy`, `sell`, `proposal`, `contract`, or broker order execution flow.
- `real_trading_enabled` is always reported as `false`.
- Paper simulation must be enabled separately; auto-paper is off by default.
- Paper payout is an input assumption, not an observed Deriv payout.
- Emergency stop pauses signal generation and new auto-paper entries. It does not cancel a real broker position.
- Hosted control endpoints require a signed login session when a password is configured; remote binding refuses to start without the required secrets.
- Use HTTPS for remote access and durable storage for saved data.

Before adding any broker execution in a future version, the project needs a separate risk-control design, secure account authentication, duplicate-order prevention, stale-data rejection, precise contract reconciliation, audit logging, and a thoroughly tested demo-only execution phase. No live execution feature should be inferred from this release.

---

## 14. Development roadmap

### Implemented foundation

- [x] Local-first FastAPI service and responsive dashboard.
- [x] Public Deriv symbol discovery and streaming tick subscription.
- [x] Initial tick-history preload and reconnect handling.
- [x] Three independent signal engines.
- [x] SQLite persistence for settings, signals, events and simulated trades.
- [x] Paper position open/settlement lifecycle and risk guards.
- [x] Tick-history replay backtest endpoint and dashboard.
- [x] Optional hosted login and deployment templates.

### Next meaningful improvements

- [ ] Build proper candle aggregation and configurable chart timeframes.
- [ ] Add more robust indicator tests and walk-forward backtesting.
- [ ] Persist normalized candle bars and allow historical local replay.
- [ ] Add strategy-level cooldown, thresholds and per-symbol configuration.
- [ ] Add equity curve, drawdown, daily/weekly statistics and downloadable CSV reports.
- [ ] Add systemd/health monitoring and alert delivery.
- [ ] Add a demo-account connection and contract proposal inspection as a separate, explicitly gated feature after API review.

---

## 15. Deriv API references

The market-data integration follows Deriv's current public WebSocket and data endpoint documentation. Check the official documentation again before changing endpoints or extending the integration:

- Public WebSocket endpoint: https://developers.deriv.com/docs/options/ws-public/
- Active-symbol field changes: https://developers.deriv.com/comparison/active-symbols/
- Tick stream response fields: https://developers.deriv.com/comparison/ticks/
- Tick history request/response: https://developers.deriv.com/comparison/ticks-history/

## 16. Disclaimer

Deriv Quant is an experimental software tool. It does not provide financial advice, investment advice, or guaranteed performance. Trading synthetic indices and binary options involves substantial risk. The included strategy examples and backtest are simplified and can produce misleading results. Use this build for observation, research and paper simulation only.

**Current release state: live public data when reachable · strategy signals · paper simulator · historical replay · no real-money orders.**
