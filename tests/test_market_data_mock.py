import asyncio
import json

import websockets
from websockets.asyncio.server import serve

from backend.market_data import DerivMarketData


def test_deriv_market_data_handshake_history_and_tick_stream():
    async def run():
        received = asyncio.Event()
        got = []

        async def on_tick(symbol, price, epoch):
            got.append((symbol, price, epoch))
            received.set()

        async def on_event(event):
            return None

        async def handler(ws):
            async for raw in ws:
                request = json.loads(raw)
                if "active_symbols" in request:
                    await ws.send(json.dumps({"active_symbols": [
                        {"underlying_symbol": "R_10", "underlying_symbol_name": "Volatility 10 Index", "market": "synthetic_index", "submarket": "random_index"}
                    ]}))
                elif "ticks_history" in request:
                    await ws.send(json.dumps({"history": {"times": list(range(100, 140)), "prices": [100 + i / 100 for i in range(40)]}}))
                elif "ticks" in request:
                    await ws.send(json.dumps({"msg_type": "tick", "echo_req": {"ticks": "R_10", "subscribe": 1}, "subscription": {"id": "sub-1"}, "tick": {"quote": 101.25, "epoch": 200, "pip_size": 2}}))
                elif "ping" in request:
                    await ws.send(json.dumps({"ping": "pong"}))

        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            service = DerivMarketData(
                app_id="test", base_url=f"ws://127.0.0.1:{port}", on_tick=on_tick,
                on_event=on_event, selected_symbols=["R_10"], reconnect_max=2,
            )
            await service.start()
            await asyncio.wait_for(received.wait(), timeout=3)
            assert got[0][0] == "R_10"
            assert got[0][1] == 101.25
            assert service.available_symbols[0]["display_name"] == "Volatility 10 Index"
            assert len(service.history("R_10")) >= 40
            await service.stop()

    asyncio.run(run())
