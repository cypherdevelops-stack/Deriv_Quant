import asyncio
from pathlib import Path

from backend.database import Database


def test_database_persists_settings_events_signals_and_paper_trade(tmp_path: Path):
    async def run():
        db = Database(str(tmp_path / 'test.sqlite3'))
        await db.initialize()
        await db.set_setting('flag', {'enabled': True})
        assert await db.get_setting('flag') == {'enabled': True}
        await db.add_event('test', {'message': 'hello'}, '2026-01-01T00:00:00+00:00')
        assert (await db.recent_events(1))[0]['message'] == 'hello'
        signal_id = await db.add_signal({
            'created_at': '2026-01-01T00:00:00+00:00', 'symbol': 'R_10', 'strategy': 'trend',
            'direction': 'CALL', 'confidence': 0.7, 'price': 100.0, 'reason': 'test rule'
        })
        assert (await db.get_signal(signal_id))['symbol'] == 'R_10'
        trade_id = await db.create_paper_trade({
            'signal_id': signal_id, 'opened_at': '2026-01-01T00:00:00+00:00', 'symbol': 'R_10',
            'strategy': 'trend', 'direction': 'CALL', 'entry_price': 100.0, 'stake': 1.0,
            'payout_rate': 0.8, 'duration_ticks': 5
        })
        assert (await db.open_paper_trades())[0]['id'] == trade_id
        await db.settle_trade(trade_id, '2026-01-01T00:00:05+00:00', 101.0, 'WIN', 0.8)
        stats = await db.paper_stats()
        assert stats['wins'] == 1 and stats['pnl'] == 0.8
        assert stats['closed_count'] == 1 and stats['draws'] == 0
        assert await db.paper_pnl_since('2026-01-01T00:00:00+00:00') == 0.8
        await db.close()
    asyncio.run(run())
