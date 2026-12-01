from __future__ import annotations

import asyncio
import io
import logging
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest
from astropy.io import fits

from pyobs.comm.dummy import DummyComm
from pyobs.events import FileWrittenEvent, NewBitmapEvent, NewImageEvent
from pyobs.interfaces import ICamera
from pyobs.modules.image import ImageWatcher, ImageWatcherCamera
from pyobs.utils.enums import ImageType
from pyobs.utils.exceptions import GrabImageError
from pyobs.vfs import VirtualFileSystem


def make_camera(destinations=None, grab_timeout: float = 300.0, **kwargs) -> ImageWatcherCamera:
    return ImageWatcherCamera(
        watchpath="/watch",
        destinations=destinations or ["/dest"],
        wait_time=0,
        grab_timeout=grab_timeout,
        comm=DummyComm(),
        vfs=MagicMock(spec=VirtualFileSystem),
        **kwargs,
    )


def make_image_fits_bytes(
    data: np.ndarray | None = None,
    imagetyp: str | None = "object",
    primary_imagetyp: str | None = None,
    image_in_primary: bool = False,
) -> bytes:
    if data is None:
        data = np.zeros((10, 10), dtype=np.uint16)
    if image_in_primary:
        hdul = fits.HDUList([fits.PrimaryHDU(data)])
        if imagetyp is not None:
            hdul[0].header["IMAGETYP"] = imagetyp
    else:
        primary = fits.PrimaryHDU()
        if primary_imagetyp is not None:
            primary.header["IMAGETYP"] = primary_imagetyp
        sci = fits.ImageHDU(data, name="SCI")
        if imagetyp is not None:
            sci.header["IMAGETYP"] = imagetyp
        hdul = fits.HDUList([primary, sci])
    buf = io.BytesIO()
    hdul.writeto(buf)
    return buf.getvalue()


def setup_io(camera: ImageWatcherCamera, data: bytes, send_event=None) -> None:
    read_ctx = MagicMock()
    read_ctx.__aenter__ = AsyncMock(return_value=MagicMock(read=AsyncMock(return_value=data)))
    read_ctx.__aexit__ = AsyncMock(return_value=False)
    write_ctx = MagicMock()
    write_ctx.__aenter__ = AsyncMock(return_value=MagicMock(write=AsyncMock()))
    write_ctx.__aexit__ = AsyncMock(return_value=False)
    camera._vfs.open_file = MagicMock(side_effect=lambda f, mode: read_ctx if mode == "rb" else write_ctx)
    camera._vfs.remove = AsyncMock(return_value=True)
    camera._comm.send_event = AsyncMock(side_effect=send_event)  # type: ignore[union-attr]


async def run_worker(camera: ImageWatcherCamera, seconds: float = 0.1) -> None:
    task = asyncio.create_task(camera._worker())
    await asyncio.sleep(seconds)
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass


async def run_camera(
    data: bytes, filename: str = "/watch/test.fits", destinations=None, **kwargs
) -> ImageWatcherCamera:
    camera = make_camera(destinations=destinations, **kwargs)
    setup_io(camera, data)
    camera._queue.put_nowait((filename, 0.0))
    await run_worker(camera)
    return camera


def sent_events(camera: ImageWatcherCamera, cls: type) -> list:
    return [
        c.args[0] for c in camera._comm.send_event.call_args_list if isinstance(c.args[0], cls)  # type: ignore[union-attr]
    ]


def test_is_image_watcher_and_camera() -> None:
    camera = make_camera()
    assert isinstance(camera, ImageWatcher)
    assert isinstance(camera, ICamera)


# ── NewImageEvent ────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_sends_new_image_event() -> None:
    camera = await run_camera(make_image_fits_bytes())

    events = sent_events(camera, NewImageEvent)
    assert len(events) == 1
    assert events[0].filename == "/dest/test.fits"
    assert events[0].image_type == ImageType.OBJECT
    # FileWrittenEvent is still sent as well
    assert [e.filename for e in sent_events(camera, FileWrittenEvent)] == ["/dest/test.fits"]


@pytest.mark.asyncio
async def test_plain_image_watcher_sends_no_new_image_event() -> None:
    watcher = ImageWatcher(
        watchpath="/watch", destinations=["/dest"], wait_time=0, comm=DummyComm(), vfs=MagicMock(spec=VirtualFileSystem)
    )
    setup_io(watcher, make_image_fits_bytes())  # type: ignore[arg-type]
    watcher._queue.put_nowait(("/watch/test.fits", 0.0))
    await run_worker(watcher)  # type: ignore[arg-type]

    assert sent_events(watcher, NewImageEvent) == []  # type: ignore[arg-type]
    assert len(sent_events(watcher, FileWrittenEvent)) == 1  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_one_event_per_destination() -> None:
    camera = await run_camera(make_image_fits_bytes(), destinations=["/a", "/b"])

    assert [e.filename for e in sent_events(camera, NewImageEvent)] == ["/a/test.fits", "/b/test.fits"]


@pytest.mark.asyncio
async def test_inspects_file_only_once_for_multiple_destinations(monkeypatch) -> None:
    calls: list[int] = []
    original = ImageWatcherCamera._inspect_image

    def counting(hdu_list):
        calls.append(1)
        return original(hdu_list)

    monkeypatch.setattr(ImageWatcherCamera, "_inspect_image", staticmethod(counting))
    await run_camera(make_image_fits_bytes(), destinations=["/a", "/b", "/c"])

    assert len(calls) == 1


@pytest.mark.asyncio
async def test_image_in_primary_hdu() -> None:
    camera = await run_camera(make_image_fits_bytes(image_in_primary=True))

    events = sent_events(camera, NewImageEvent)
    assert len(events) == 1
    assert events[0].image_type == ImageType.OBJECT


@pytest.mark.asyncio
async def test_imagetyp_from_primary_header() -> None:
    camera = await run_camera(make_image_fits_bytes(imagetyp=None, primary_imagetyp="dark"))

    assert sent_events(camera, NewImageEvent)[0].image_type == ImageType.DARK


@pytest.mark.parametrize("imagetyp", [None, "not-a-type"])
@pytest.mark.asyncio
async def test_missing_or_invalid_imagetyp(imagetyp) -> None:
    camera = await run_camera(make_image_fits_bytes(imagetyp=imagetyp))

    events = sent_events(camera, NewImageEvent)
    assert len(events) == 1
    assert events[0].image_type is None


@pytest.mark.asyncio
async def test_skips_non_fits_filename() -> None:
    # valid FITS content, but the name doesn't say FITS, so it's never parsed
    camera = await run_camera(make_image_fits_bytes(), filename="/watch/frame.png")

    assert sent_events(camera, NewImageEvent) == []
    assert [e.filename for e in sent_events(camera, FileWrittenEvent)] == ["/dest/frame.png"]


@pytest.mark.asyncio
async def test_skips_unparsable_fits() -> None:
    camera = await run_camera(b"definitely not fits")

    assert sent_events(camera, NewImageEvent) == []
    camera._vfs.remove.assert_called_once_with("/watch/test.fits")


@pytest.mark.asyncio
async def test_skips_fits_without_image_data(caplog) -> None:
    buf = io.BytesIO()
    fits.HDUList([fits.PrimaryHDU()]).writeto(buf)

    with caplog.at_level(logging.WARNING):
        camera = await run_camera(buf.getvalue())

    assert sent_events(camera, NewImageEvent) == []
    assert len(sent_events(camera, FileWrittenEvent)) == 1
    assert "contains no image data" in caplog.text


@pytest.mark.asyncio
async def test_skips_one_dimensional_data() -> None:
    camera = await run_camera(make_image_fits_bytes(data=np.zeros(10)))

    assert sent_events(camera, NewImageEvent) == []


@pytest.mark.asyncio
async def test_send_failure_does_not_requeue(caplog) -> None:
    camera = make_camera()

    async def send_event(event):
        if isinstance(event, NewImageEvent):
            raise RuntimeError("pubsub down")

    setup_io(camera, make_image_fits_bytes(), send_event=send_event)
    camera._queue.put_nowait(("/watch/test.fits", 0.0))
    with caplog.at_level(logging.WARNING):
        await run_worker(camera)

    camera._vfs.remove.assert_called_once_with("/watch/test.fits")
    assert camera._retry == {}
    assert "Could not send NewImageEvent" in caplog.text


@pytest.mark.asyncio
async def test_open_registers_new_image_event() -> None:
    camera = make_camera()
    camera._vfs.find = AsyncMock(return_value=[])
    camera._comm.register_event = AsyncMock()  # type: ignore[union-attr]

    await camera.open()

    registered = [c.args[0] for c in camera._comm.register_event.call_args_list]  # type: ignore[union-attr]
    assert NewImageEvent in registered
    assert NewBitmapEvent in registered
    assert FileWrittenEvent in registered


# ── grab_data ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_grab_data_returns_last_image_at_first_destination() -> None:
    camera = await run_camera(make_image_fits_bytes(), destinations=["/a", "/b"])

    assert await camera.grab_data(broadcast=False) == "/a/test.fits"


@pytest.mark.asyncio
async def test_grab_data_ignores_non_images() -> None:
    camera = await run_camera(make_image_fits_bytes())
    camera._queue.put_nowait(("/watch/other.txt", 0.0))
    await run_worker(camera)

    assert await camera.grab_data(broadcast=False) == "/dest/test.fits"


@pytest.mark.asyncio
async def test_grab_data_broadcast_resends_event() -> None:
    camera = await run_camera(make_image_fits_bytes(imagetyp="dark"))
    camera._comm.send_event.reset_mock()  # type: ignore[union-attr]

    await camera.grab_data(broadcast=True)

    events = sent_events(camera, NewImageEvent)
    assert len(events) == 1
    assert events[0].filename == "/dest/test.fits"
    assert events[0].image_type == ImageType.DARK


@pytest.mark.asyncio
async def test_grab_data_waits_for_next_image() -> None:
    camera = make_camera()
    setup_io(camera, make_image_fits_bytes())

    grab = asyncio.create_task(camera.grab_data(broadcast=False))
    await asyncio.sleep(0.05)
    assert not grab.done()

    camera._queue.put_nowait(("/watch/test.fits", 0.0))
    await run_worker(camera)

    assert await asyncio.wait_for(grab, timeout=1) == "/dest/test.fits"


@pytest.mark.asyncio
async def test_grab_data_times_out_without_image() -> None:
    camera = make_camera(grab_timeout=0.05)

    with pytest.raises(GrabImageError):
        await camera.grab_data(broadcast=False)


# ── NewBitmapEvent ───────────────────────────────────────────────────────────

JPEG = b"\xff\xd8\xff\xe0 not really a jpeg"
INDI_FORMAT = "raw_ccd1_%Y%m%d_%H%M%S.jpg"


@pytest.mark.asyncio
async def test_bitmap_copied_unchanged_and_announced() -> None:
    camera = await run_camera(JPEG, filename="/watch/2026/frame.jpg")

    written = [c.args[0] for c in camera._vfs.open_file.call_args_list if c.args[1] == "wb"]
    assert written == ["/dest/frame.jpg"]
    fd = await camera._vfs.open_file("/dest/frame.jpg", "wb").__aenter__()
    fd.write.assert_called_once_with(JPEG)

    events = sent_events(camera, NewBitmapEvent)
    assert len(events) == 1
    assert events[0].filename == "/dest/frame.jpg"
    assert events[0].obs_time is None
    assert events[0].image_type is None
    assert events[0].exptime is None
    assert sent_events(camera, NewImageEvent) == []
    assert [e.filename for e in sent_events(camera, FileWrittenEvent)] == ["/dest/frame.jpg"]
    camera._vfs.remove.assert_called_once_with("/watch/2026/frame.jpg")


@pytest.mark.asyncio
async def test_bitmap_not_returned_by_grab_data() -> None:
    camera = await run_camera(JPEG, filename="/watch/frame.jpg")

    assert camera._last_image is None
    camera._grab_timeout = 0.01
    with pytest.raises(GrabImageError):
        await camera.grab_data(broadcast=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["frame.JPG", "frame.png", "frame.TIFF", "frame.jpeg"])
async def test_bitmap_suffix_case_ignored(name) -> None:
    camera = await run_camera(JPEG, filename=f"/watch/{name}")
    assert [e.filename for e in sent_events(camera, NewBitmapEvent)] == [f"/dest/{name}"]


@pytest.mark.asyncio
async def test_suffix_not_in_list_copied_not_announced() -> None:
    camera = await run_camera(JPEG, filename="/watch/frame.bmp")

    assert sent_events(camera, NewBitmapEvent) == []
    assert [e.filename for e in sent_events(camera, FileWrittenEvent)] == ["/dest/frame.bmp"]


@pytest.mark.asyncio
async def test_custom_suffixes_without_dot() -> None:
    camera = await run_camera(JPEG, filename="/watch/frame.webp", bitmap_suffixes=["WEBP"])
    assert len(sent_events(camera, NewBitmapEvent)) == 1


@pytest.mark.asyncio
async def test_empty_suffix_list_turns_bitmaps_off() -> None:
    camera = await run_camera(JPEG, filename="/watch/frame.jpg", bitmap_suffixes=[])

    assert sent_events(camera, NewBitmapEvent) == []
    assert len(sent_events(camera, FileWrittenEvent)) == 1


@pytest.mark.asyncio
async def test_bitmap_obs_time_from_filename() -> None:
    camera = await run_camera(
        JPEG,
        filename="/watch/2026/12/01/20/raw_ccd1_20261201_221530.jpg",
        bitmap_timestamp={"source": "filename", "filename_format": INDI_FORMAT, "timezone": "Africa/Johannesburg"},
        bitmap_image_type="object",
    )

    events = sent_events(camera, NewBitmapEvent)
    assert len(events) == 1
    assert events[0].obs_time is not None
    assert events[0].obs_time.isot == "2026-12-01T20:15:30.000"
    assert events[0].image_type == ImageType.OBJECT


@pytest.mark.asyncio
async def test_bitmap_obs_time_none_source() -> None:
    camera = await run_camera(JPEG, filename="/watch/raw_ccd1_20261201_221530.jpg", bitmap_timestamp={"source": "none"})
    assert sent_events(camera, NewBitmapEvent)[0].obs_time is None


@pytest.mark.asyncio
async def test_bitmap_filename_mismatch_sends_without_obs_time(caplog) -> None:
    camera = make_camera(bitmap_timestamp={"source": "filename", "filename_format": INDI_FORMAT})
    setup_io(camera, JPEG)
    camera._queue.put_nowait(("/watch/other.jpg", 0.0))
    camera._queue.put_nowait(("/watch/another.jpg", 0.0))
    with caplog.at_level(logging.WARNING):
        await run_worker(camera)

    events = sent_events(camera, NewBitmapEvent)
    assert [e.filename for e in events] == ["/dest/other.jpg", "/dest/another.jpg"]
    assert all(e.obs_time is None for e in events)
    assert camera._retry == {}
    assert camera._vfs.remove.call_count == 2
    # warned only once, the second failure goes to debug
    assert caplog.text.count("No observation time") == 1


@pytest.mark.asyncio
async def test_bitmap_one_event_per_destination(monkeypatch) -> None:
    calls = []
    original = ImageWatcherCamera._bitmap_obs_time

    def counting(self, filename):
        calls.append(filename)
        return original(self, filename)

    monkeypatch.setattr(ImageWatcherCamera, "_bitmap_obs_time", counting)
    camera = await run_camera(
        JPEG,
        filename="/watch/raw_ccd1_20261201_221530.jpg",
        destinations=["/a", "/b"],
        bitmap_timestamp={"source": "filename", "filename_format": INDI_FORMAT},
    )

    events = sent_events(camera, NewBitmapEvent)
    assert [e.filename for e in events] == ["/a/raw_ccd1_20261201_221530.jpg", "/b/raw_ccd1_20261201_221530.jpg"]
    assert all(e.obs_time is not None and e.obs_time.isot == "2026-12-01T22:15:30.000" for e in events)
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_bitmap_send_failure_does_not_requeue(caplog) -> None:
    camera = make_camera()

    async def send_event(event):
        if isinstance(event, NewBitmapEvent):
            raise RuntimeError("pubsub down")

    setup_io(camera, JPEG, send_event=send_event)
    camera._queue.put_nowait(("/watch/frame.jpg", 0.0))
    with caplog.at_level(logging.WARNING):
        await run_worker(camera)

    camera._vfs.remove.assert_called_once_with("/watch/frame.jpg")
    assert camera._retry == {}
    assert "Could not send NewBitmapEvent" in caplog.text


@pytest.mark.asyncio
async def test_fits_sends_no_bitmap_event() -> None:
    camera = await run_camera(make_image_fits_bytes())
    assert sent_events(camera, NewBitmapEvent) == []
    assert len(sent_events(camera, NewImageEvent)) == 1


@pytest.mark.parametrize(
    "config",
    [
        {"source": "exif"},
        {"source": "filename"},
        {"source": "filename", "filename_format": INDI_FORMAT, "timezone": "Mars/Olympus"},
        {"source": "none", "format": INDI_FORMAT},
        "filename",
    ],
)
def test_invalid_bitmap_timestamp_raises(config) -> None:
    with pytest.raises(ValueError):
        make_camera(bitmap_timestamp=config)


def test_invalid_bitmap_image_type_raises() -> None:
    with pytest.raises(ValueError):
        make_camera(bitmap_image_type="sunset")
