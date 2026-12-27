import asyncio

import pytest
from aiohttp import web

from pyobs.images.processors.astrometry._dotnet_request import _DotNetRequest


@pytest.mark.asyncio
async def test_generate_request_error_msg():
    request = _DotNetRequest({})
    request._response_data = {}
    assert request._generate_request_error_msg() == "Could not connect to astrometry service."

    request._response_data = {"error": "Could not find WCS file."}
    assert request._generate_request_error_msg() == "Could not determine WCS."

    request._response_data = {"error": "Test"}
    assert request._generate_request_error_msg() == "Received error from astrometry service: Test"


@pytest.mark.asyncio
@pytest.mark.parametrize("slow_answers,succeeds", [(0, True), (1, True), (2, False)])
async def test_send_tries_again_once_after_timeout(slow_answers, succeeds):
    calls = 0

    async def handler(_request):
        nonlocal calls
        calls += 1
        if calls <= slow_answers:
            await asyncio.sleep(1)
        return web.json_response({"CRVAL1": 1.0})

    app = web.Application()
    app.router.add_post("/", handler)
    runner = web.AppRunner(app, shutdown_timeout=0)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    url = f"http://127.0.0.1:{runner.addresses[0][1]}/"

    request = _DotNetRequest({})
    try:
        if succeeds:
            await request.send(url, 0.2)
            assert request.response_data == {"CRVAL1": 1.0}
        else:
            with pytest.raises(TimeoutError):
                await request.send(url, 0.2)
    finally:
        await runner.cleanup()

    assert calls == min(slow_answers + 1, 2)
