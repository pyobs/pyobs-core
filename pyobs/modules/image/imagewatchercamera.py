import asyncio
import logging
import os
import zoneinfo
from dataclasses import dataclass
from typing import Any

from astropy.io import fits

from pyobs.events import NewBitmapEvent, NewImageEvent
from pyobs.interfaces import ICamera
from pyobs.modules.image.imagewatcher import ImageWatcher
from pyobs.utils import exceptions as exc
from pyobs.utils.enums import ImageType
from pyobs.utils.time import Time, time_from_filename

log = logging.getLogger(__name__)

DEFAULT_BITMAP_SUFFIXES = [".jpg", ".jpeg", ".png", ".tif", ".tiff"]


@dataclass(frozen=True)
class BitmapTimestamp:
    """Where the observation time of a bitmap comes from."""

    source: str = "none"
    filename_format: str | None = None
    timezone: str | None = None

    @classmethod
    def from_config(cls, config: dict[str, Any] | None) -> "BitmapTimestamp":
        """Create from the ``bitmap_timestamp`` config value.

        Raises:
            ValueError: If the config is invalid.
        """
        if config is None:
            return cls()
        if not isinstance(config, dict):
            raise ValueError("bitmap_timestamp must be a mapping.")
        unknown = set(config) - {"source", "filename_format", "timezone"}
        if unknown:
            raise ValueError(f"Unknown keys in bitmap_timestamp: {', '.join(sorted(unknown))}.")

        ts = cls(**config)
        if ts.source not in ("filename", "none"):
            raise ValueError(f"Invalid bitmap_timestamp source {ts.source!r}, must be 'filename' or 'none'.")
        if ts.source == "filename" and not ts.filename_format:
            raise ValueError("bitmap_timestamp source 'filename' needs a filename_format.")
        if ts.timezone is not None and ts.timezone.upper() != "UTC":
            try:
                zoneinfo.ZoneInfo(ts.timezone)
            except (zoneinfo.ZoneInfoNotFoundError, ValueError):
                raise ValueError(f"Unknown time zone {ts.timezone!r} in bitmap_timestamp.") from None
        return ts


class ImageWatcherCamera(ImageWatcher, ICamera):
    """An :class:`~pyobs.modules.image.ImageWatcher` that publishes the FITS images it finds like a camera.

    Works like :class:`~pyobs.modules.image.ImageWatcher` (copy new files from ``watchpath`` to all
    ``destinations``, send a :class:`~pyobs.events.FileWrittenEvent` for each, delete the file unless ``keep``
    is set), and in addition
    sends a :class:`~pyobs.events.NewImageEvent` for every destination a file was written to, if that file is
    really a FITS image: its name has a FITS suffix, its content parses as FITS, and it contains an HDU with image
    data of at least two dimensions. Other files are still copied, just not announced as images. The event's
    ``image_type`` is taken from ``IMAGETYP`` in that HDU's header (or the primary header), and left empty if
    missing or not a valid :class:`~pyobs.utils.enums.ImageType`.

    Use it to publish images from a camera that pyobs doesn't control itself, e.g. an allsky camera run by other
    software that writes FITS files into a directory.

    It implements :class:`~pyobs.interfaces.ICamera`, so the GUI shows its images. Since the camera isn't
    controlled by pyobs, :meth:`grab_data` doesn't take an exposure: it returns the most recently published image,
    or waits up to ``grab_timeout`` seconds for the next one if there is none yet. With more than one destination,
    that's the filename at the first destination.

    Bitmaps (by default files ending in ``.jpg``, ``.jpeg``, ``.png``, ``.tif`` or ``.tiff``, see
    ``bitmap_suffixes``) are copied unchanged and announced with a :class:`~pyobs.events.NewBitmapEvent` for every
    destination instead. They are no FITS images, so they never show up in :meth:`grab_data` and never cause a
    :class:`~pyobs.events.NewImageEvent`. A bitmap has no reliable header, so its observation time can be taken from
    its file name, e.g. for indi-allsky::

        pattern: "*/raw_ccd1_*.jpg"
        bitmap_timestamp:
          source: filename
          filename_format: "raw_ccd1_%Y%m%d_%H%M%S.jpg"
          timezone: Africa/Johannesburg

    ``pattern`` is checked against the full path, so anchor it at a ``/`` to skip hidden temp files. If the
    timestamp can't be found, a warning is logged and the event is sent without ``obs_time``.
    """

    __module__ = "pyobs.modules.image"

    def __init__(
        self,
        grab_timeout: float = 300.0,
        bitmap_suffixes: list[str] | None = None,
        bitmap_timestamp: dict[str, Any] | None = None,
        bitmap_image_type: ImageType | None = None,
        **kwargs: Any,
    ):
        """Create a new image watcher camera.

        Args:
            grab_timeout: Seconds :meth:`grab_data` waits for an image if none was published since start.
            bitmap_suffixes: File name suffixes of bitmaps, which are announced with a NewBitmapEvent. Case is
                ignored. Default: ``.jpg``, ``.jpeg``, ``.png``, ``.tif``, ``.tiff``. Empty list for none.
            bitmap_timestamp: Where the observation time of a bitmap comes from, with keys ``source`` (``filename``
                or ``none``, default ``none``), ``filename_format`` (a :func:`~datetime.datetime.strptime` format of
                the whole file name, needed for ``filename``) and ``timezone`` (of the time in the name, unless the
                format contains ``%z``; default UTC).
            bitmap_image_type: Image type for all bitmaps, if known.
            kwargs: Passed on to :class:`~pyobs.modules.image.ImageWatcher`.

        Raises:
            ValueError: If the bitmap config is invalid.
        """
        ImageWatcher.__init__(self, **kwargs)
        self._grab_timeout = grab_timeout

        # bitmaps
        suffixes = DEFAULT_BITMAP_SUFFIXES if bitmap_suffixes is None else bitmap_suffixes
        self._bitmap_suffixes = tuple(s.lower() if s.startswith(".") else "." + s.lower() for s in suffixes)
        self._bitmap_timestamp = BitmapTimestamp.from_config(bitmap_timestamp)
        self._bitmap_image_type = ImageType(bitmap_image_type) if bitmap_image_type is not None else None

        # observation time for the bitmap currently processed, so multiple destinations only parse it once
        self._bitmap_inspected: tuple[str, bytes | str, Time | None] | None = None
        self._bitmap_warned = False

        # inspection result for the file currently processed, so multiple destinations only inspect it once
        self._inspected: tuple[str, fits.HDUList, bool, ImageType | None] | None = None

        # most recently published image (first destination) and its type, and an event for waiting for it
        self._last_image: str | None = None
        self._last_image_type: ImageType | None = None
        self._new_image = asyncio.Event()

    async def open(self) -> None:
        """Open module."""
        await ImageWatcher.open(self)
        if self._comm is not None:
            await self.comm.register_event(NewImageEvent)
            await self.comm.register_event(NewBitmapEvent)

    async def process_extra(self, filename: str) -> bool:
        """Send a NewImageEvent for the destination just written, if the file is a FITS image, or a NewBitmapEvent,
        if it is a bitmap.

        Called by :class:`~pyobs.modules.image.ImageWatcher` after every destination. Always returns the base
        class' result: a file that's no image, or a failure to send the event, never fails or retries the file.

        Args:
            filename: Input name of original file.

        Returns:
            Whether processing was successful.
        """
        current = self.current_file
        if current is not None and current.hdu_list is not None and current.out_filename is not None:
            # inspect once per file, not per destination
            if self._inspected is None or self._inspected[0] != filename or self._inspected[1] is not current.hdu_list:
                is_image, image_type = await asyncio.to_thread(self._inspect_image, current.hdu_list)
                if not is_image:
                    log.warning("%s contains no image data, not sending NewImageEvent.", filename)
                first = True
                self._inspected = (filename, current.hdu_list, is_image, image_type)
            else:
                first = False
                _, _, is_image, image_type = self._inspected

            if is_image:
                # remember image at first destination for grab_data
                if first:
                    self._last_image = current.out_filename
                    self._last_image_type = image_type
                    self._new_image.set()
                    self._new_image.clear()
                await self._send_new_image(current.out_filename, image_type)

        elif current is not None and current.out_filename is not None and self._is_bitmap(filename):
            # get observation time once per file, not per destination
            if (
                self._bitmap_inspected is None
                or self._bitmap_inspected[0] != filename
                or self._bitmap_inspected[1] is not current.data
            ):
                self._bitmap_inspected = (filename, current.data, self._bitmap_obs_time(filename))
            await self._send_new_bitmap(current.out_filename, self._bitmap_inspected[2])

        return await ImageWatcher.process_extra(self, filename)

    def _is_bitmap(self, filename: str) -> bool:
        """Whether the file name has one of the bitmap suffixes."""
        return len(self._bitmap_suffixes) > 0 and os.path.basename(filename).lower().endswith(self._bitmap_suffixes)

    def _bitmap_obs_time(self, filename: str) -> Time | None:
        """Observation time of a bitmap, or None if not configured or not found.

        The first failure is logged as a warning, later ones only at debug level, since with a wrong format every
        file fails.
        """
        ts = self._bitmap_timestamp
        if ts.source != "filename" or ts.filename_format is None:
            return None
        try:
            return Time(time_from_filename(filename, ts.filename_format, ts.timezone))
        except ValueError as e:
            log.log(
                logging.DEBUG if self._bitmap_warned else logging.WARNING,
                "No observation time for %s, sending NewBitmapEvent without it: %s",
                filename,
                e,
            )
            self._bitmap_warned = True
            return None

    async def grab_data(self, broadcast: bool = True, **kwargs: Any) -> str:
        """Return the most recently published image, waiting for one if there is none yet.

        No exposure is taken, the camera isn't controlled by pyobs.

        Args:
            broadcast: Send a NewImageEvent for the image again.

        Returns:
            Name of the image.

        Raises:
            GrabImageError: If no image was published within ``grab_timeout`` seconds.
        """
        if self._last_image is None:
            try:
                await asyncio.wait_for(self._new_image.wait(), timeout=self._grab_timeout)
            except TimeoutError:
                raise exc.GrabImageError(f"No image received within {self._grab_timeout} seconds.") from None
        filename = self._last_image
        if filename is None:
            raise exc.GrabImageError("No image available.")

        if broadcast:
            await self._send_new_image(filename, self._last_image_type)
        return filename

    @staticmethod
    def _inspect_image(hdu_list: fits.HDUList) -> tuple[bool, ImageType | None]:
        """Check whether a parsed FITS file holds an image and get its image type.

        Args:
            hdu_list: Parsed FITS file.

        Returns:
            Whether an HDU with image data of at least two dimensions exists, and the ``IMAGETYP`` from that
            HDU's header or the primary header, if valid.
        """
        for hdu in hdu_list:
            if not hdu.is_image:
                continue
            try:
                data = hdu.data
            except Exception:
                continue
            if data is None or data.ndim < 2:
                continue

            # image type from this HDU, falling back to primary header
            value = hdu.header.get("IMAGETYP", hdu_list[0].header.get("IMAGETYP"))
            try:
                image_type = ImageType(str(value).lower()) if value is not None else None
            except ValueError:
                image_type = None
            return True, image_type
        return False, None

    async def _send_new_image(self, filename: str, image_type: ImageType | None) -> None:
        """Send a NewImageEvent. Like ``_send_file_written``, a failure is only logged.

        Args:
            filename: Name of the written file.
            image_type: Type of image, if known.
        """
        if self._comm is None:
            return
        try:
            await self.comm.send_event(NewImageEvent(filename, image_type=image_type))
        except Exception as e:
            log.warning("Could not send NewImageEvent for %s: %s", filename, e)

    async def _send_new_bitmap(self, filename: str, obs_time: Time | None) -> None:
        """Send a NewBitmapEvent. Like ``_send_file_written``, a failure is only logged.

        Args:
            filename: Name of the written file.
            obs_time: Observation time, if known.
        """
        if self._comm is None:
            return
        try:
            await self.comm.send_event(NewBitmapEvent(filename, image_type=self._bitmap_image_type, obs_time=obs_time))
        except Exception as e:
            log.warning("Could not send NewBitmapEvent for %s: %s", filename, e)


__all__ = ["ImageWatcherCamera"]
