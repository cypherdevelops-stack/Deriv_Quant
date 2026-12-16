from datetime import datetime, timezone
import asyncio
from sqlalchemy.exc import IntegrityError

from backend.market_data import DerivMarketData, utc_now
from backend.strategies import evaluate, STRATEGY_INFO

DEFAULT_CONFIG = {
    "selected_symbols": ["R_10", "R_25", "R_50", "R_75", "R_100"],
    "enabled_strategies": ["trend", "mean_reversion", "breakout"],
    "paper_enabled": False,
    "auto_paper": False,
    "stake": 1.0,
    "payout_rate": 0.80,
    "duration_ticks": 20,
    "max_open_positions": 5,
    "daily_loss_limit": 20.0,
    "paper_balance": 1000.0,
}


class Runtime:
    def __init__(self, db, hub, settings):
        self.db = db
        self.hub = hub
        self.settings = settings
        self.config = dict(DEFAULT_CONFIG)
        self.run_status = "starting"
        self.paused = False
        self.emergency_stop = False
        self.started_at = utc_now()
        self.engine_counts = {key: 0 for key in STRATEGY_INFO}
        self.last_signal_at: dict[tuple[str, str], int] = {}
        self.open_trades: list[dict] = []
        self._paper_lock = asyncio.Lock()
        self.market_data = DerivMarketData(
            app_id=settings.deriv_app_id,
            base_url=settings.deriv_ws_url,
            on_tick=self.process_tick,
            on_event=self.publish,
            selected_symbols=self.config["selected_symbols"],
            reconnect_max=settings.reconnect_max_seconds,
        )
        self._candles: dict[str, dict] = {}
        self._candle_queue: asyncio.Queue[tuple[str, datetime, dict]] = asyncio.Queue()
        self._candle_writer_task: asyncio.Task | None = None

    async def start(self):
        saved = await self.db.get_setting("runtime_config", {})
        self.config.update(saved or {})
        self.config["auto_paper"] = bool(self.config.get("auto_paper", False))
        self.open_trades = await self.db.open_paper_trades()
        await self.market_data.set_selected_symbols(self.config["selected_symbols"])
        for symbol in self.config["selected_symbols"]:
            candles = await self.db.recent_candles(symbol, 500)
            if candles:
                bucket_ts = datetime.fromisoformat(candles[-1]["bucket_ts"])
                if bucket_ts.tzinfo is None:
                    bucket_ts = bucket_ts.replace(tzinfo=timezone.utc)
                self._candles[symbol] = {
                    "bucket": bucket_ts,
                    "open": candles[-1]["open"], "high": candles[-1]["high"],
                    "low": candles[-1]["low"], "close": candles[-1]["close"], "tick_count": candles[-1]["tick_count"],
                }
                self.market_data.histories[symbol].extend(
                    {"epoch": int(datetime.fromisoformat(item["bucket_ts"]).replace(tzinfo=timezone.utc).timestamp()), "price": float(item["close"])}
                    for item in candles
                )
        self._candle_writer_task = asyncio.create_task(self._write_candles(), name="deriv-candle-writer")
        await self.market_data.start()
        self.run_status = "running"
        await self.log_event("system", {"message": "Deriv Quant started in live-data / paper-only mode"})

    async def stop(self):
        await self.market_data.stop()
        if self._candle_writer_task:
            await self._candle_queue.join()
            self._candle_writer_task.cancel()
            await asyncio.gather(self._candle_writer_task, return_exceptions=True)
            self._candle_writer_task = None
        self.run_status = "stopped"

    async def publish(self, event: dict):
        if event.get("type") == "symbols" and event.get("selected"):
            self.config["selected_symbols"] = list(event["selected"])
            await self.db.set_setting("runtime_config", self.config)
        payload = {"at": utc_now(), **event}
        try:
            await self.db.add_event(payload.get("type", "system"), {k: v for k, v in payload.items() if k not in ("at", "type")}, payload["at"])
        except Exception:
            pass
        await self.hub.publish(payload)

    async def log_event(self, event_type: str, data: dict):
        await self.publish({"type": event_type, **data})

    async def process_tick(self, symbol: str, price: float, epoch: int):
        stamp = datetime.fromtimestamp(epoch, tz=timezone.utc)
        bucket = stamp.replace(second=0, microsecond=0)
        candle = self._candles.get(symbol)
        if candle and candle["bucket"] != bucket:
            await self.db.upsert_candle(symbol, candle["bucket"], candle)
            candle = None
        if candle is None:
            candle = {"bucket": bucket, "open": price, "high": price, "low": price, "close": price, "tick_count": 1}
        else:
            candle["high"] = max(candle["high"], price)
            candle["low"] = min(candle["low"], price)
            candle["close"] = price
            candle["tick_count"] += 1
        self._candles[symbol] = candle
        self._candle_queue.put_nowait((symbol, bucket, {key: value for key, value in candle.items() if key != "bucket"}))

        # First progress and settle simulated positions. Serialize this with manual
        # entries and account resets so concurrent API requests cannot overdraw the
        # virtual balance or exceed the configured position limit.
        async with self._paper_lock:
            for trade in list(self.open_trades):
                if trade["symbol"] != symbol:
                    continue
                trade["ticks_elapsed"] = int(trade.get("ticks_elapsed", 0)) + 1
                if trade["ticks_elapsed"] >= int(trade["duration_ticks"]):
                    if trade["direction"] == "CALL":
                        outcome = "WIN" if price > trade["entry_price"] else "LOSS" if price < trade["entry_price"] else "DRAW"
                    else:
                        outcome = "WIN" if price < trade["entry_price"] else "LOSS" if price > trade["entry_price"] else "DRAW"
                    pnl = trade["stake"] * trade["payout_rate"] if outcome == "WIN" else -trade["stake"] if outcome == "LOSS" else 0.0
                    await self.db.settle_trade(trade["id"], utc_now(), price, outcome, round(pnl, 2))
                    if outcome == "WIN":
                        self.config["paper_balance"] = round(float(self.config["paper_balance"]) + trade["stake"] * (1 + trade["payout_rate"]), 2)
                    elif outcome == "DRAW":
                        self.config["paper_balance"] = round(float(self.config["paper_balance"]) + trade["stake"], 2)
                    await self.db.set_setting("runtime_config", self.config)
                    self.open_trades.remove(trade)
                    await self.log_event("paper_settled", {"trade_id": trade["id"], "symbol": symbol, "outcome": outcome, "pnl": round(pnl, 2)})
                else:
                    await self.db.update_trade_progress(trade["id"], trade["ticks_elapsed"])

        if self.paused or self.emergency_stop:
            return
        if symbol not in self.config["selected_symbols"]:
            return
        prices = [item["price"] for item in self.market_data.history(symbol)]
        if len(prices) < 35:
            return
        for strategy in self.config["enabled_strategies"]:
            signal = evaluate(strategy, prices)
            if not signal:
                continue
            key = (symbol, strategy)
            previous = self.last_signal_at.get(key, 0)
            if epoch - previous < 45:
                continue
            self.last_signal_at[key] = epoch
            item = {
                "created_at": utc_now(), "symbol": symbol, "strategy": strategy,
                "direction": signal.direction, "confidence": signal.confidence,
                "price": price, "reason": signal.reason,
            }
            signal_id = await self.db.add_signal(item)
            self.engine_counts[strategy] += 1
            await self.publish({"type": "signal", "id": signal_id, **item})
            if self.config["paper_enabled"] and self.config["auto_paper"]:
                try:
                    await self.open_paper_trade(signal_id)
                except ValueError as exc:
                    await self.log_event("paper_skipped", {"signal_id": signal_id, "message": str(exc)})

    async def update_config(self, values: dict) -> dict:
        old_symbols = list(self.config["selected_symbols"])
        updated = {**self.config, **values}
        updated["selected_symbols"] = list(dict.fromkeys(updated["selected_symbols"]))[:15]
        updated["enabled_strategies"] = [s for s in updated["enabled_strategies"] if s in STRATEGY_INFO]
        if not updated["paper_enabled"]:
            updated["auto_paper"] = False
        self.config = updated
        await self.db.set_setting("runtime_config", self.config)
        if old_symbols != self.config["selected_symbols"]:
            await self.market_data.set_selected_symbols(self.config["selected_symbols"])
        await self.log_event("settings", {"message": "Application settings updated"})
        return self.config

    async def open_paper_trade(self, signal_id: int) -> dict:
        async with self._paper_lock:
            return await self._open_paper_trade_locked(signal_id)

    async def _open_paper_trade_locked(self, signal_id: int) -> dict:
        if not self.config["paper_enabled"]:
            raise ValueError("Enable the paper simulator before opening simulated positions")
        if self.emergency_stop or self.paused:
            raise ValueError("System is paused or emergency-stopped")
        signal = await self.db.get_signal(signal_id)
        if not signal:
            raise ValueError("Signal not found")
        if await self.db.has_paper_trade(signal_id):
            raise ValueError("A paper position has already been opened for this signal")
        if len(self.open_trades) >= self.config["max_open_positions"]:
            raise ValueError("Maximum open paper positions reached")
        stake = float(self.config["stake"])
        if self.config["paper_balance"] < stake:
            raise ValueError("Insufficient paper balance")
        utc_today = datetime.now(timezone.utc).date().isoformat()
        today_pnl = await self.db.paper_pnl_since(f"{utc_today}T00:00:00+00:00")
        if today_pnl <= -abs(float(self.config["daily_loss_limit"])):
            raise ValueError("Configured daily paper loss limit has been reached")
        trade = {
            "signal_id": signal_id, "opened_at": utc_now(), "symbol": signal["symbol"],
            "strategy": signal["strategy"], "direction": signal["direction"],
            "entry_price": float(signal["price"]), "stake": stake,
            "payout_rate": float(self.config["payout_rate"]),
            "duration_ticks": int(self.config["duration_ticks"]), "ticks_elapsed": 0,
        }
        try:
            trade_id = await self.db.create_paper_trade(trade)
        except IntegrityError as exc:
            raise ValueError("A paper position has already been opened for this signal") from exc
        trade["id"] = trade_id
        trade["status"] = "OPEN"
        self.open_trades.append(trade)
        self.config["paper_balance"] = round(float(self.config["paper_balance"]) - stake, 2)
        await self.db.set_setting("runtime_config", self.config)
        await self.log_event("paper_opened", {"trade_id": trade_id, "signal_id": signal_id, "symbol": signal["symbol"], "direction": signal["direction"], "stake": stake})
        return trade

    async def reset_paper_account(self, balance: float):
        async with self._paper_lock:
            if self.open_trades:
                raise ValueError("Close all open simulated positions before resetting the paper account")
            self.config["paper_balance"] = round(float(balance), 2)
            await self.db.set_setting("runtime_config", self.config)
        await self.log_event("paper_reset", {"message": "Paper account balance reset", "balance": balance})

    async def backtest(self, symbol: str, strategy: str, count: int = 3000) -> dict:
        if strategy not in STRATEGY_INFO:
            raise ValueError("Unknown strategy")
        history = await self.market_data.fetch_history(symbol, count)
        prices = [x["price"] for x in history]
        duration = int(self.config["duration_ticks"])
        stake = float(self.config["stake"])
        payout = float(self.config["payout_rate"])
        trades = []
        cooldown = max(duration, 12)
        last_index = -cooldown
        for index in range(35, max(35, len(prices) - duration), 1):
            if index - last_index < cooldown:
                continue
            signal = evaluate(strategy, prices[: index + 1])
            if not signal:
                continue
            entry, exit_price = prices[index], prices[index + duration]
            won = (exit_price > entry) if signal.direction == "CALL" else (exit_price < entry)
            draw = exit_price == entry
            pnl = 0.0 if draw else stake * payout if won else -stake
            trades.append({"direction": signal.direction, "entry": entry, "exit": exit_price, "outcome": "DRAW" if draw else "WIN" if won else "LOSS", "pnl": round(pnl, 2)})
            last_index = index
        wins = sum(1 for t in trades if t["outcome"] == "WIN")
        losses = sum(1 for t in trades if t["outcome"] == "LOSS")
        pnl = round(sum(t["pnl"] for t in trades), 2)
        gross_win = sum(t["pnl"] for t in trades if t["pnl"] > 0)
        gross_loss = abs(sum(t["pnl"] for t in trades if t["pnl"] < 0))
        return {
            "symbol": symbol, "strategy": strategy, "strategy_name": STRATEGY_INFO[strategy]["name"],
            "history_ticks": len(prices), "trades": len(trades), "wins": wins, "losses": losses,
            "draws": len(trades) - wins - losses,
            "win_rate": round(wins / max(wins + losses, 1) * 100, 2),
            "estimated_pnl": pnl, "profit_factor": round(gross_win / gross_loss, 3) if gross_loss else None,
            "sample_trades": trades[-30:],
            "methodology": "Historical tick replay using the selected strategy heuristic, configured simulated stake/payout, and configured tick duration. This is not an executable contract backtest and excludes live contract pricing, slippage, and other real-world conditions.",
        }

    async def status(self) -> dict:
        stats = await self.db.paper_stats()
        feed = self.market_data.snapshot()
        return {
            "application": "Deriv Quant", "version": "0.2.0", "status": self.run_status,
            "paused": self.paused, "emergency_stop": self.emergency_stop,
            "execution_mode": "paper_only", "real_trading_enabled": False,
            "started_at": self.started_at, "feed": feed,
            "config": self.config,
            "strategies": [{"id": key, **value, "enabled": key in self.config["enabled_strategies"], "signals": self.engine_counts.get(key, 0)} for key, value in STRATEGY_INFO.items()],
            "paper": {**stats, "balance": self.config["paper_balance"]},
        }

    async def _write_candles(self):
        while True:
            first = await self._candle_queue.get()
            updates = {(first[0], first[1]): first[2]}
            try:
                await asyncio.sleep(0.15)
                while True:
                    try:
                        symbol, bucket, values = self._candle_queue.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                    updates[(symbol, bucket)] = values
                    self._candle_queue.task_done()
                for (symbol, bucket), values in updates.items():
                    await self.db.upsert_candle(symbol, bucket, values)
            finally:
                self._candle_queue.task_done()
