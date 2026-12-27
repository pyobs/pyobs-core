from __future__ import annotations

import asyncio
import io
import json
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import aiohttp
import numpy as np
import PIL.Image
import pytest
from aiohttp.test_utils import TestClient, TestServer

from pyobs.comm.dummy import DummyComm
from pyobs.events import BadWeatherEvent, NewImageEvent
from pyobs.images import Image
from pyobs.modules.image import LatestImageServer
from pyobs.utils.enums import ImageType


class FakeVfs:
    """Files in memory. `gate` holds back downloads."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.read: list[str] = []
        self.gate = asyncio.Event()
        self.gate.set()

    def open_file(self, filename: str, mode: str) -> Any:
        @asynccontextmanager
        async def _open() -> AsyncIterator[Any]:
            self.read.append(filename)
            await self.gate.wait()
            if filename not in self.files:
                raise FileNotFoundError(filename)

            class File:
                async def read(_self) -> bytes:
                    return self.files[filename]

            yield File()

        return _open()

    def add(self, filename: str, **header: Any) -> None:
        image = Image(np.random.default_rng(1).normal(1000, 10, (100, 200)).astype(np.float32))
        values = {"DATE-OBS": "2026-12-27T03:14:07.12", "OBJECT": "M51", "FILTER": "V", "EXPTIME": 60}
        for key, value in (values | {k.replace("_", "-"): v for k, v in header.items()}).items():
            if value is not None:
                image.header[key] = value
        self.files[filename] = image.to_bytes()


def make_server(vfs: FakeVfs, **kwargs: Any) -> LatestImageServer:
    server = LatestImageServer(comm=DummyComm(), **kwargs)
    server._vfs = vfs  # type: ignore[assignment]
    return server


@asynccontextmanager
async def running(server: LatestImageServer) -> AsyncIterator[TestClient[Any, Any]]:
    """The worker and an HTTP client, without opening the module."""
    worker = asyncio.create_task(server._worker())
    try:
        async with TestClient(TestServer(server._app)) as client:
            yield client
    finally:
        worker.cancel()


async def announce(
    server: LatestImageServer, filename: str, image_type: ImageType | None = ImageType.OBJECT, sender: str = "camera"
) -> bool:
    return await server.process_new_image_event(NewImageEvent(filename, image_type), sender)


async def wait_for(condition: Any) -> None:
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.01)


async def show(server: LatestImageServer, vfs: FakeVfs, filename: str, **header: Any) -> str:
    """Announces an image, waits until it is the latest one and returns its id."""
    before = server._images[0] if server._images else None
    vfs.add(filename, **header)
    assert await announce(server, filename)
    await wait_for(lambda: server._images and server._images[0] is not before)
    return server._images[0].id


@pytest.mark.asyncio
async def test_404_before_the_first_image() -> None:
    async with running(make_server(FakeVfs())) as client:
        for path in ["/latest.json", "/latest.jpg", "/abc.jpg", "/other"]:
            response = await client.get(path)
            assert response.status == 404


@pytest.mark.asyncio
async def test_description_and_image() -> None:
    vfs = FakeVfs()
    server = make_server(vfs, size=100)
    async with running(server) as client:
        image_id = await show(server, vfs, "/cache/secret-name.fits")

        response = await client.get("/latest.json")
        assert response.status == 200
        assert response.headers["Cache-Control"] == "no-cache"
        assert response.headers["Access-Control-Allow-Origin"] == "*"
        text = await response.text()
        assert json.loads(text) == {
            "id": image_id,
            "type": "object",
            "time": "2026-12-27T03:14:07.120Z",
            "object": "M51",
            "filter": "V",
            "exposure": 60.0,
        }
        assert "secret-name" not in text

        by_id = await client.get(f"/{image_id}.jpg")
        assert by_id.content_type == "image/jpeg"
        assert "immutable" in by_id.headers["Cache-Control"]
        latest = await client.get("/latest.jpg")
        assert latest.headers["Cache-Control"] == "no-cache"
        jpeg = await latest.read()
        assert jpeg == await by_id.read()
        assert PIL.Image.open(io.BytesIO(jpeg)).size == (100, 50)


@pytest.mark.asyncio
async def test_the_last_two_images_are_kept() -> None:
    vfs = FakeVfs()
    server = make_server(vfs)
    async with running(server) as client:
        ids = [await show(server, vfs, f"/cache/{i}.fits") for i in range(3)]
        assert len(set(ids)) == 3
        assert [(await client.get(f"/{i}.jpg")).status for i in ids] == [404, 200, 200]
        assert (await (await client.get("/latest.json")).json())["id"] == ids[2]


@pytest.mark.asyncio
async def test_same_filename_with_a_new_exposure_gets_a_new_id() -> None:
    vfs = FakeVfs()
    server = make_server(vfs)
    async with running(server):
        first = await show(server, vfs, "/cache/image.fits")
        again = await show(server, vfs, "/cache/image.fits")
        assert again == first
        assert len(server._images) == 1
        assert await show(server, vfs, "/cache/image.fits", DATE_OBS="2026-12-27T03:20:00") != first


@pytest.mark.asyncio
async def test_only_the_newest_waiting_image_is_rendered() -> None:
    vfs = FakeVfs()
    server = make_server(vfs)
    for i in range(4):
        vfs.add(f"/cache/{i}.fits", OBJECT=f"M{i}")
    async with running(server):
        vfs.gate.clear()
        await announce(server, "/cache/0.fits")
        await wait_for(lambda: vfs.read)
        for i in range(1, 4):
            await announce(server, f"/cache/{i}.fits")
        vfs.gate.set()
        await wait_for(lambda: server._images and server._images[0].info["object"] == "M3")
    assert vfs.read == ["/cache/0.fits", "/cache/3.fits"]


@pytest.mark.asyncio
async def test_sources() -> None:
    assert await announce(make_server(FakeVfs()), "/a.fits", sender="any")
    for sources in ["camera", ["camera", "other"]]:
        server = make_server(FakeVfs(), sources=sources)
        assert await announce(server, "/a.fits")
        assert not await announce(server, "/a.fits", sender="guider")
    assert not await server.process_new_image_event(BadWeatherEvent(), "camera")


@pytest.mark.asyncio
async def test_image_types() -> None:
    server = make_server(FakeVfs())
    assert not await announce(server, "/a.fits", ImageType.BIAS)
    # and it doesn't take the place of a waiting one
    assert await announce(server, "/b.fits")
    assert not await announce(server, "/c.fits", ImageType.BIAS)
    assert server._pending is not None and server._pending.filename == "/b.fits"

    assert await announce(make_server(FakeVfs(), image_types=["object", "focus"]), "/a.fits", ImageType.FOCUS)
    assert await announce(make_server(FakeVfs(), image_types=None), "/a.fits", ImageType.BIAS)


@pytest.mark.asyncio
async def test_type_from_the_header_if_the_event_has_none() -> None:
    vfs = FakeVfs()
    server = make_server(vfs)
    vfs.add("/bias.fits", IMAGETYP="bias")
    vfs.add("/none.fits")
    vfs.add("/object.fits", IMAGETYP="object")
    async with running(server):
        for name in ["/bias.fits", "/none.fits"]:
            assert await announce(server, name, None)
            await wait_for(lambda: vfs.read and vfs.read[-1] == name)
            await asyncio.sleep(0.2)
            assert server._images == []
        await announce(server, "/object.fits", None)
        await wait_for(lambda: server._images)
        assert server._images[0].info["type"] == "object"


@pytest.mark.asyncio
async def test_unknown_type_is_shown_if_all_are_wanted() -> None:
    vfs = FakeVfs()
    server = make_server(vfs, image_types=None)
    vfs.add("/a.fits", IMAGETYP="something")
    async with running(server):
        await announce(server, "/a.fits", None)
        await wait_for(lambda: server._images)
        assert server._images[0].info["type"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("date_obs", [None, "not a date"])
async def test_missing_headers(date_obs: str | None) -> None:
    vfs = FakeVfs()
    server = make_server(vfs)
    async with running(server):
        await show(server, vfs, "/a.fits", DATE_OBS=date_obs, OBJECT="", FILTER=None, EXPTIME="long")
    info = server._images[0].info
    assert (info["object"], info["filter"], info["exposure"]) == (None, None, None)
    # when it was announced
    assert info["time"].startswith("20") and info["time"].endswith("Z")


@pytest.mark.asyncio
async def test_errors_keep_the_last_image(caplog: pytest.LogCaptureFixture) -> None:
    vfs = FakeVfs()
    server = make_server(vfs)
    async with running(server):
        first = await show(server, vfs, "/a.fits")
        await announce(server, "/missing.fits")
        await wait_for(lambda: "Could not download" in caplog.text)
        vfs.files["/broken.fits"] = b"no fits"
        await announce(server, "/broken.fits")
        await wait_for(lambda: "Could not render" in caplog.text)
        assert server._images[0].id == first
        # and it goes on
        assert await show(server, vfs, "/b.fits") != first


@pytest.mark.asyncio
async def test_rendering_runs_in_a_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    threads: list[int] = []
    original = Image.from_bytes

    def from_bytes(data: bytes) -> Image:
        threads.append(threading.get_ident())
        return original(data)

    monkeypatch.setattr(Image, "from_bytes", from_bytes)
    vfs = FakeVfs()
    server = make_server(vfs)
    async with running(server):
        await show(server, vfs, "/a.fits")
    assert threads and threading.get_ident() not in threads


@pytest.mark.asyncio
async def test_open_and_close() -> None:
    server = make_server(FakeVfs(), host="127.0.0.1", port=0)
    await server.open()
    try:
        host, port = server._runner.addresses[0][:2]
        async with aiohttp.ClientSession() as session:
            async with session.get(f"http://{host}:{port}/latest.json") as response:
                assert response.status == 404
    finally:
        await server.close()
    with pytest.raises(OSError):
        await asyncio.open_connection(host, port)


@pytest.mark.parametrize("kwargs", [{"image_types": "nonsense"}, {"size": 0}, {"quality": 100}])
def test_invalid_config(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        LatestImageServer(comm=DummyComm(), **kwargs)
