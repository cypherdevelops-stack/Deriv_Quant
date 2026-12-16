import asyncio
import json
import logging
import random
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Awaitable, Callable
from urllib.parse import urlencode

import websockets

logger = logging.getLogger("deriv_quant.market_data")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class DerivMarketData:
    """Public Deriv market-data client. No account token or trade permission is used."""

    def __init__(self, app_id: str, base_url: str, on_tick: Callable[[str, float, int], Awaitable[None]],
                 on_event: Callable[[dict], Awaitable[None]], selected_symbols: list[str], reconnect_max: int = 30):
        self.app_id = app_id
        self.base_url = base_url
        self.on_tick = on_tick
        self.on_event = on_event
        self.selected_symbols = list(selected_symbols)
        self.reconnect_max = reconnect_max
        self.connected = False
        self.connection_state = "stopped"
        self.last_error: str | None = None
        self.last_tick_at: str | None = None
        self.tick_count = 0
        self.available_symbols: list[dict] = []
        self.histories: dict[str, deque] = defaultdict(lambda: deque(maxlen=2500))
        self.subscription_symbols: dict[str, str] = {}
        self._task: asyncio.Task | None = None
        self._ws = None
        self._stop = asyncio.Event()
        self._reconfigure = asyncio.Event()

    @property
    def ws_url(self) -> str:
        # The current public options endpoint needs no app ID. Keep the legacy
        # v3 URL configurable for deployments that explicitly choose it.
        if self.base_url.rstrip("/").endswith("/trading/v1/options/ws/public"):
            return self.base_url
        joiner = "&" if "?" in self.base_url else "?"
        return f"{self.base_url}{joiner}{urlencode({'app_id': self.app_id})}"

    async def start(self):
        if self._task and not self._task.done():
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._run(), name="deriv-market-data")

    async def stop(self):
        self._stop.set()
        if self._ws:
            try:
                await self._ws.close()
            except Exception:
                pass
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        self.connected = False
        self.connection_state = "stopped"

    async def set_selected_symbols(self, symbols: list[str]):
        cleaned = list(dict.fromkeys(s for s in symbols if isinstance(s, str) and s.strip()))
        self.selected_symbols = cleaned[:15]
        self.histories.clear()
        self._reconfigure.set()
        if self._ws:
            try:
                await self._ws.close()
            except Exception:
                pass

    def history(self, symbol: str) -> list[dict]:
        return list(self.histories.get(symbol, []))

    def snapshot(self) -> dict:
        return {
            "connected": self.connected,
            "connection_state": self.connection_state,
            "last_error": self.last_error,
            "last_tick_at": self.last_tick_at,
            "tick_count": self.tick_count,
            "selected_symbols": self.selected_symbols,
            "available_symbol_count": len(self.available_symbols),
            "app_id": self.app_id,
        }

    def markets(self) -> list[dict]:
        result = []
        names = {item.get("symbol"): item for item in self.available_symbols}
        for symbol in self.selected_symbols:
            history = self.histories.get(symbol)
            last = history[-1] if history else None
            previous = history[-2] if history and len(history) > 1 else None
            change = ((last["price"] - previous["price"]) / previous["price"] * 100) if last and previous and previous["price"] else 0.0
            meta = names.get(symbol, {})
            result.append({
                "symbol": symbol,
                "name": meta.get("display_name") or meta.get("symbol") or symbol,
                "price": last["price"] if last else None,
                "epoch": last["epoch"] if last else None,
                "change_pct": round(change, 5),
                "ticks_buffered": len(history) if history else 0,
            })
        return result

    @staticmethod
    def is_synthetic(item: dict) -> bool:
        market = str(item.get("market", "")).lower()
        market_name = str(item.get("market_display_name", "")).lower()
        submarket = str(item.get("submarket", "")).lower()
        submarket_name = str(item.get("submarket_display_name", "")).lower()
        return market == "synthetic_index" or "synthetic" in market_name or any(
            key in (submarket + " " + submarket_name) for key in ("volatility", "crash", "boom", "step", "range", "drift")
        )

    async def _request(self, ws, payload: dict, expected_key: str, timeout: float = 25) -> dict:
        await ws.send(json.dumps(payload))
        while True:
            raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
            data = json.loads(raw)
            if data.get("error"):
                raise RuntimeError(data["error"].get("message", "Deriv API error"))
            if data.get("errors"):
                first = data["errors"][0] if isinstance(data["errors"], list) and data["errors"] else {}
                raise RuntimeError(first.get("message", "Deriv API error"))
            if expected_key in data:
                return data

    async def _heartbeat(self, ws):
        # Deriv documents an application-level ping to keep idle WebSocket sessions alive.
        while not self._stop.is_set():
            await asyncio.sleep(50)
            try:
                await ws.send(json.dumps({"ping": 1}))
            except Exception:
                return

    async def _run(self):
        delay = 1
        while not self._stop.is_set():
            try:
                self.connection_state = "connecting"
                await self.on_event({"type": "connection", "status": "connecting", "message": "Connecting to Deriv public market data"})
                async with websockets.connect(self.ws_url, ping_interval=20, ping_timeout=20, open_timeout=20, close_timeout=5) as ws:
                    self._ws = ws
                    self.subscription_symbols.clear()
                    self.connected = True
                    self.connection_state = "connected"
                    self.last_error = None
                    delay = 1
                    await self.on_event({"type": "connection", "status": "connected", "message": "Connected to Deriv public market data"})
                    symbols_response = await self._request(ws, {"active_symbols": "brief"}, "active_symbols")
                    symbols = symbols_response.get("active_symbols", [])
                    normalized = []
                    for source in symbols:
                        item = dict(source)
                        item["symbol"] = item.get("symbol") or item.get("underlying_symbol")
                        item["display_name"] = item.get("display_name") or item.get("underlying_symbol_name") or item.get("symbol")
                        if item.get("symbol"):
                            normalized.append(item)
                    self.available_symbols = [s for s in normalized if self.is_synthetic(s)]
                    available = {s.get("symbol") for s in self.available_symbols}
                    selected = [s for s in self.selected_symbols if s in available]
                    if not selected and self.available_symbols:
                        selected = [s.get("symbol") for s in self.available_symbols[:5] if s.get("symbol")]
                        self.selected_symbols = selected
                    if not selected:
                        raise RuntimeError("No selected synthetic symbols were returned by active_symbols. Check the Deriv API response or selected symbols.")
                    await self.on_event({"type": "symbols", "count": len(self.available_symbols), "selected": selected})
                    for symbol in selected:
                        try:
                            history_response = await self._request(ws, {
                                "ticks_history": symbol, "count": 350, "end": "latest", "style": "ticks"
                            }, "history", timeout=25)
                            history = history_response.get("history", {})
                            prices, times = history.get("prices", []), history.get("times", [])
                            self.histories[symbol].clear()
                            for epoch, price in zip(times, prices):
                                self.histories[symbol].append({"epoch": int(epoch), "price": float(price)})
                        except Exception as exc:
                            logger.warning("Could not load initial history for %s: %s", symbol, exc)
                        await ws.send(json.dumps({"ticks": symbol, "subscribe": 1}))
                    self.connection_state = "streaming"
                    await self.on_event({"type": "connection", "status": "streaming", "message": f"Streaming {len(selected)} selected synthetic markets"})
                    heartbeat = asyncio.create_task(self._heartbeat(ws))
                    try:
                        async for raw in ws:
                            if self._stop.is_set():
                                break
                            data = json.loads(raw)
                            if data.get("error") or data.get("errors"):
                                err = data.get("error") or (data.get("errors") or [{}])[0]
                                self.last_error = err.get("message", "Deriv stream error")
                                await self.on_event({"type": "feed_error", "message": self.last_error})
                                continue
                            tick = data.get("tick")
                            if tick:
                                subscription_id = (data.get("subscription") or {}).get("id")
                                echo_symbol = (data.get("echo_req") or {}).get("ticks")
                                symbol = tick.get("symbol") or (echo_symbol if isinstance(echo_symbol, str) else None) or self.subscription_symbols.get(subscription_id)
                                if subscription_id and symbol:
                                    self.subscription_symbols[subscription_id] = symbol
                                quote = tick.get("quote")
                                epoch = tick.get("epoch")
                                if symbol and quote is not None and epoch is not None:
                                    price = float(quote)
                                    stamp = int(epoch)
                                    history = self.histories[symbol]
                                    if not history or stamp >= history[-1]["epoch"]:
                                        history.append({"epoch": stamp, "price": price})
                                    self.last_tick_at = utc_now()
                                    self.tick_count += 1
                                    await self.on_tick(symbol, price, stamp)
                    finally:
                        heartbeat.cancel()
                        await asyncio.gather(heartbeat, return_exceptions=True)
                    self._ws = None
                    self.connected = False
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.last_error = str(exc)
                logger.warning("Market data connection failed: %s", exc)
                await self.on_event({"type": "connection", "status": "reconnecting", "message": str(exc)})
            finally:
                self._ws = None
                self.connected = False
            if not self._stop.is_set():
                self.connection_state = "reconnecting"
                await asyncio.sleep(delay + random.uniform(0, min(1.0, delay / 3)))
                delay = min(delay * 2, self.reconnect_max)
        self.connection_state = "stopped"

    async def fetch_history(self, symbol: str, count: int = 3000) -> list[dict]:
        if count < 100 or count > 10000:
            raise ValueError("History count must be between 100 and 10,000")
        async with websockets.connect(self.ws_url, ping_interval=20, ping_timeout=20, open_timeout=20) as ws:
            response = await self._request(ws, {
                "ticks_history": symbol, "count": count, "end": "latest", "style": "ticks"
            }, "history", timeout=35)
            history = response.get("history", {})
            return [{"epoch": int(epoch), "price": float(price)} for epoch, price in zip(history.get("times", []), history.get("prices", []))]
