import asyncio

import httpx

from app.upstox import fetch_ltp_batch


def test_ltp_batch_retries_once_after_timeout():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ReadTimeout("", request=request)
        return httpx.Response(200, json={"status": "success", "data": {"k": {"last_price": 5, "instrument_token": "k"}}})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            return await fetch_ltp_batch("t", ["k"], client=http)

    assert asyncio.run(run())["k"] == 5.0
    assert calls == 2
