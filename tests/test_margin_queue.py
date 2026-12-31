import asyncio

from app import upstox


def test_margin_queue_finishes_after_the_request_stops_waiting():
    upstox.reset_margin_cache()

    async def slow_fetch(token, batch):
        await asyncio.sleep(0.02)
        return {key: 1.0 for key, _ in batch}

    async def run():
        items = [(f"k{i}", 1) for i in range(100)]
        first, loading = await upstox.queued_sell_margins("t", items, slow_fetch, wait=0.03)
        assert loading and len(first) < 100
        await upstox._MARGIN_TASK
        done, loading = await upstox.queued_sell_margins("t", items, slow_fetch, wait=0.03)
        assert len(done) == 100 and not loading

    asyncio.run(run())
    upstox.reset_margin_cache()
