from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
from dataclasses import dataclass
from typing import Any, NamedTuple

from aiohttp import web
from astropy.io import fits

from pyobs.events import Event, NewImageEvent
from pyobs.images import Image
from pyobs.modules import Module
from pyobs.utils.enums import ImageType
from pyobs.utils.preview import render_preview
from pyobs.utils.time import Time

log = logging.getLogger(__name__)

# images that can be asked for by id, more than one because a new one can come in after a client got the description
_KEEP = 2


class _Pending(NamedTuple):
    """An announced image that is still to be rendered."""

    filename: str
    image_type: ImageType | None
    sender: str
    received: Time


@dataclass(frozen=True)
class _Latest:
    """A rendered image with its description."""

    info: dict[str, Any]
    jpeg: bytes

    @property
    def id(self) -> str:
        return str(self.info["id"])


def _header_text(header: fits.Header, key: str) -> str | None:
    """Returns a header value as string, None if it is missing or empty."""
    value = header.get(key)
    if value is None or isinstance(value, fits.card.Undefined):
        return None
    return str(value).strip() or None


def _header_float(header: fits.Header, key: str) -> float | None:
    """Returns a header value as float, None if it is missing or no number."""
    try:
        return float(header[key])
    except (KeyError, TypeError, ValueError):
        return None


class LatestImageServer(Module):
    """Serves the latest image of one or more cameras as JPEG via HTTP, together with a short description.

    Every new image that is announced with a :class:`~pyobs.events.NewImageEvent` is rendered as a small JPEG. If images
    come in faster than they can be rendered, only the newest one is used. These addresses are served:

    - ``GET /latest.json``: description of the latest image, 404 if there is none yet::

        {"id": "3f9c1a7be204", "type": "object", "time": "2026-12-27T03:14:07.120Z",
         "object": "M51", "filter": "V", "exposure": 60.0}

      ``time`` is the start of the exposure in UTC. ``object``, ``filter`` and ``exposure`` are ``null`` if unknown.
    - ``GET /<id>.jpg``: the image with this ``id``. The last two are kept, so that the description of an image and the
      image itself belong together, even if a new one comes in between the two requests.
    - ``GET /latest.jpg``: the latest image.
    - ``GET /``: redirects to ``latest.jpg``.

    The latest image is stored in ``/pyobs/modules/<module name>/latestimage.json`` in the VFS and shown again after a
    restart, unless ``sources`` or ``image_types`` don't include it anymore.

    There is no login: whoever can reach the server can see the images. By default it only listens on localhost and is
    meant to run behind a reverse proxy, which does TLS and, if wanted, the login. See the documentation of
    :mod:`pyobs.modules.image` for examples.
    """

    __module__ = "pyobs.modules.image"

    def __init__(
        self,
        sources: str | list[str] | None = None,
        image_types: str | list[str] | None = "object",
        host: str = "localhost",
        port: int = 37080,
        size: int = 800,
        quality: int = 85,
        **kwargs: Any,
    ):
        """Creates a new server for the latest image.

        Args:
            sources: Module(s), e.g. cameras, to show images from, or None for all.
            image_types: Type(s) of images to show, or None for all.
            host: Host/interface to listen on, 0.0.0.0 for all.
            port: Port for HTTP server.
            size: Length of the longest side of the JPEG in pixels. Smaller images are not enlarged.
            quality: JPEG quality, 1 to 95.
        """
        Module.__init__(self, **kwargs)

        if size < 1:
            raise ValueError("Size must be at least 1.")
        if not 1 <= quality <= 95:
            raise ValueError("Quality must be between 1 and 95.")

        # store stuff
        self._sources = [sources] if isinstance(sources, str) else sources
        types = [image_types] if isinstance(image_types, str) else image_types
        self._image_types = None if types is None else {ImageType(t) for t in types}
        self._host = host
        self._port = port
        self._size = size
        self._quality = quality

        # only the newest image is of interest, so there is no queue
        self._pending: _Pending | None = None
        self._wakeup = asyncio.Event()
        self._images: list[_Latest] = []

        self.add_background_task(self._worker)

        # define web server
        self._app = web.Application()
        self._app.add_routes(
            [
                web.get("/", self.root_handler),
                web.get("/latest.json", self.info_handler),
                web.get("/latest.jpg", self.latest_handler),
                web.get("/{id}.jpg", self.image_handler),
            ]
        )
        # clients ask regularly, so don't log every request
        self._runner = web.AppRunner(self._app, access_log=None)

    async def open(self) -> None:
        """Open module."""
        await Module.open(self)

        # before subscribing, so that it can't replace a newer image
        await self._load()

        # start listening, even if there is no image yet, so that a proxy gets a 404 instead of no answer
        log.info("Starting HTTP server on %s:%d...", self._host, self._port)
        await self._runner.setup()
        await web.TCPSite(self._runner, self._host, self._port).start()

        # subscribe to new images
        if self._comm is not None:
            log.info("Subscribing to new image events...")
            await self.comm.register_event(NewImageEvent, self.process_new_image_event)

    async def close(self) -> None:
        """Close module."""
        await Module.close(self)
        await self._runner.cleanup()

    @property
    def _state_file(self) -> str:
        """VFS path of the stored image. Computed lazily, the module name depends on comm."""
        return f"/pyobs/modules/{self.name or 'latestimage'}/latestimage.json"

    async def _load(self) -> None:
        """Loads the image that was the latest one before a restart. Without a usable one, start without an image."""
        try:
            async with self.vfs.open_file(self._state_file, "rb") as f:
                state = json.loads(await f.read())
            info, source = dict(state["info"]), state["source"]
            latest = _Latest(info, base64.b64decode(state["jpeg"], validate=True))
            image_type = None if info["type"] is None else ImageType(info["type"])
            image_id, time = latest.id, info["time"]
        except FileNotFoundError:
            log.info("No stored image yet.")
            return
        except Exception as e:
            log.warning("Could not load stored image %s: %s", self._state_file, e)
            return

        # the config might have changed, and what isn't wanted anymore might not be meant to be seen
        if not self._is_source(source) or not self._is_wanted(image_type):
            log.info("Stored image is not from a configured source or type, ignoring it.")
            return
        self._images = [latest]
        log.info("Loaded stored image %s from %s.", image_id, time)

    async def _save(self, latest: _Latest, source: str) -> None:
        """Stores an image for the next start, in one file, so that image and description belong together.

        Args:
            latest: Image to store.
            source: Module that announced it.
        """
        state = {"source": source, "info": latest.info, "jpeg": base64.b64encode(latest.jpeg).decode("ascii")}
        try:
            await self.vfs.write_bytes(self._state_file, json.dumps(state).encode("utf-8"))
        except Exception as e:
            log.warning("Could not store image in %s: %s", self._state_file, e)

    def _is_source(self, sender: str) -> bool:
        """Whether images from this module are shown."""
        return self._sources is None or sender in self._sources

    def _is_wanted(self, image_type: ImageType | None) -> bool:
        """Whether images of this type are shown."""
        return self._image_types is None or image_type in self._image_types

    async def process_new_image_event(self, event: Event, sender: str) -> bool:
        """Remembers a new image for rendering.

        Args:
            event: New image event.
            sender: Who sent the event?

        Returns:
            Whether the image will be rendered, if no newer one comes in.
        """
        if not isinstance(event, NewImageEvent):
            return False
        if not self._is_source(sender):
            return False

        # without a type in the event, the header decides later
        if event.image_type is not None and not self._is_wanted(event.image_type):
            return False

        log.debug("Received new image event from %s.", sender)
        self._pending = _Pending(event.filename, event.image_type, sender, Time.now())
        self._wakeup.set()
        return True

    async def _worker(self) -> None:
        """Renders the newest image, whenever there is one."""
        while True:
            await self._wakeup.wait()
            self._wakeup.clear()
            pending, self._pending = self._pending, None
            if pending is None:
                continue

            # whatever goes wrong with one image, the last one stays
            try:
                await self._process(pending)
            except FileNotFoundError:
                log.error("Could not download image %s.", pending.filename)
            except Exception as e:
                log.error("Could not render image %s: %s", pending.filename, e)

    async def _process(self, pending: _Pending) -> None:
        """Downloads and renders an image.

        Args:
            pending: Image to process.
        """
        # not vfs.read_image(), which parses the file in the event loop
        async with self.vfs.open_file(pending.filename, "rb") as f:
            data = await f.read()
        if isinstance(data, str):
            data = data.encode("utf-8")

        latest = await asyncio.to_thread(self._render, data, pending)
        if latest is None:
            return
        self._images = [latest, *(i for i in self._images if i.id != latest.id)][:_KEEP]
        log.info("New latest image: %s.", pending.filename)
        await self._save(latest, pending.sender)

    def _render(self, data: bytes, pending: _Pending) -> _Latest | None:
        """Renders an image, runs in a thread.

        Args:
            data: Content of the FITS file.
            pending: Image to render.

        Returns:
            Rendered image, or None if images of this type are not shown.
        """
        image = Image.from_bytes(data)

        image_type = pending.image_type
        if image_type is None:
            text = _header_text(image.header, "IMAGETYP")
            image_type = ImageType(text) if text in list(ImageType) else None
            if not self._is_wanted(image_type):
                return None

        # start of exposure
        date_obs = _header_text(image.header, "DATE-OBS")
        try:
            time = Time(date_obs) if date_obs is not None else pending.received
        except ValueError:
            log.warning("Invalid DATE-OBS in %s, using the time it was announced.", pending.filename)
            time = pending.received
        isot = f"{time.utc.isot}Z"

        info = {
            # with the time, since a camera might always use the same filename
            "id": hashlib.sha256(f"{pending.filename}|{isot}".encode()).hexdigest()[:12],
            "type": None if image_type is None else image_type.value,
            "time": isot,
            "object": _header_text(image.header, "OBJECT"),
            "filter": _header_text(image.header, "FILTER"),
            "exposure": _header_float(image.header, "EXPTIME"),
        }
        return _Latest(info, render_preview(image, self._size, self._quality))

    async def root_handler(self, request: web.Request) -> web.Response:
        """Handles GET access to /.

        Args:
            request: Request to respond to.

        Returns:
            Redirect to the latest image.
        """
        # relative, since a proxy might serve this module below another path
        return web.Response(status=302, headers={"Location": "latest.jpg", **self._headers("no-cache")})

    async def info_handler(self, request: web.Request) -> web.Response:
        """Handles GET access to /latest.json.

        Args:
            request: Request to respond to.

        Returns:
            Description of the latest image.
        """
        if not self._images:
            return self._not_found()
        return web.json_response(self._images[0].info, headers=self._headers("no-cache"))

    async def latest_handler(self, request: web.Request) -> web.Response:
        """Handles GET access to /latest.jpg.

        Args:
            request: Request to respond to.

        Returns:
            The latest image.
        """
        if not self._images:
            return self._not_found()
        return web.Response(body=self._images[0].jpeg, content_type="image/jpeg", headers=self._headers("no-cache"))

    async def image_handler(self, request: web.Request) -> web.Response:
        """Handles GET access to /<id>.jpg.

        Args:
            request: Request to respond to.

        Returns:
            The image with this id.
        """
        for image in self._images:
            if image.id == request.match_info["id"]:
                # an id always gives the same image
                headers = self._headers("private, max-age=86400, immutable")
                return web.Response(body=image.jpeg, content_type="image/jpeg", headers=headers)
        return self._not_found()

    def _not_found(self) -> web.Response:
        """Response for an image that isn't there (yet). It might be later, so it must not be cached."""
        return web.Response(status=404, text="No image.", headers=self._headers("no-cache"))

    @staticmethod
    def _headers(cache_control: str) -> dict[str, str]:
        """Headers of all responses."""
        return {"Cache-Control": cache_control, "Access-Control-Allow-Origin": "*"}


__all__ = ["LatestImageServer"]
