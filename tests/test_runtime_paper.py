import asyncio
from pathlib import Path
from types import SimpleNamespace

from backend.database import Database
from backend.runtime import Runtime, DEFAULT_CONFIG
from backend.services import EventHub


def test_paper_trade_reserves_stake_and_settles_simulated_win(tmp_path: Path):
    async def run():
        db = Database(str(tmp_path / 'paper.sqlite3'))
        await db.initialize()
        settings = SimpleNamespace(deriv_app_id='1089', deriv_ws_url='wss://example.invalid/ws', reconnect_max_seconds=2)
        runtime = Runtime(db, EventHub(), settings)
        runtime.config = {**DEFAULT_CONFIG, 'paper_enabled': True, 'duration_ticks': 2, 'paper_balance': 10.0, 'stake': 1.0}
        signal_id = await db.add_signal({
            'created_at': '2026-01-01T00:00:00+00:00', 'symbol': 'R_10', 'strategy': 'trend',
            'direction': 'CALL', 'confidence': 0.7, 'price': 100.0, 'reason': 'unit test'
        })
        trade = await runtime.open_paper_trade(signal_id)
        assert runtime.config['paper_balance'] == 9.0
        try:
            await runtime.open_paper_trade(signal_id)
            raise AssertionError('duplicate signal entry should be rejected')
        except ValueError as exc:
            assert 'already been opened' in str(exc)
        # A second signal while the first simulated position is still open also
        # exercises the daily-P/L query with a NULL closed_at value.
        second_signal_id = await db.add_signal({
            'created_at': '2026-01-01T00:00:01+00:00', 'symbol': 'R_10', 'strategy': 'breakout',
            'direction': 'CALL', 'confidence': 0.75, 'price': 100.0, 'reason': 'second unit test'
        })
        await runtime.open_paper_trade(second_signal_id)
        assert runtime.config['paper_balance'] == 8.0
        await runtime.process_tick('R_10', 100.5, 200)
        await runtime.process_tick('R_10', 101.0, 201)
        rows = await db.recent_paper_trades(10)
        assert all(row['status'] == 'CLOSED' for row in rows)
        assert all(row['outcome'] == 'WIN' for row in rows)
        assert all(row['pnl'] == 0.8 for row in rows)
        assert runtime.config['paper_balance'] == 11.6
        assert not runtime.open_trades
        await db.close()
    asyncio.run(run())


def test_concurrent_paper_entries_cannot_overdraw_virtual_balance(tmp_path: Path):
    async def run():
        db = Database(str(tmp_path / 'paper-concurrent.sqlite3'))
        await db.initialize()
        settings = SimpleNamespace(deriv_app_id='1089', deriv_ws_url='wss://example.invalid/ws', reconnect_max_seconds=2)
        runtime = Runtime(db, EventHub(), settings)
        runtime.config = {**DEFAULT_CONFIG, 'paper_enabled': True, 'paper_balance': 1.0, 'stake': 1.0}
        ids = []
        for index in range(2):
            ids.append(await db.add_signal({
                'created_at': f'2026-01-01T00:00:0{index}+00:00', 'symbol': 'R_10', 'strategy': 'trend',
                'direction': 'CALL', 'confidence': 0.7, 'price': 100.0, 'reason': 'concurrency test'
            }))
        results = await asyncio.gather(*(runtime.open_paper_trade(i) for i in ids), return_exceptions=True)
        assert sum(isinstance(result, dict) for result in results) == 1
        assert sum(isinstance(result, ValueError) for result in results) == 1
        assert runtime.config['paper_balance'] == 0.0
        assert len(runtime.open_trades) == 1
        await db.close()
    asyncio.run(run())
