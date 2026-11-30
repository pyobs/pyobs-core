import asyncio
import logging
from typing import Any

from astropy.io import fits

from pyobs.events import NewImageEvent
from pyobs.interfaces import ICamera
from pyobs.modules.image.imagewatcher import ImageWatcher
from pyobs.utils import exceptions as exc
from pyobs.utils.enums import ImageType

log = logging.getLogger(__name__)


class ImageWatcherCamera(ImageWatcher, ICamera):
    """An :class:`~pyobs.modules.image.ImageWatcher` that publishes the FITS images it finds like a camera.

    Works like :class:`~pyobs.modules.image.ImageWatcher` (copy new files from ``watchpath`` to all
    ``destinations``, send a :class:`~pyobs.events.FileWrittenEvent` for each, delete the file), and in addition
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
    """

    __module__ = "pyobs.modules.image"

    def __init__(self, grab_timeout: float = 300.0, **kwargs: Any):
        """Create a new image watcher camera.

        Args:
            grab_timeout: Seconds :meth:`grab_data` waits for an image if none was published since start.
            kwargs: Passed on to :class:`~pyobs.modules.image.ImageWatcher`.
        """
        ImageWatcher.__init__(self, **kwargs)
        self._grab_timeout = grab_timeout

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

    async def process_extra(self, filename: str) -> bool:
        """Send a NewImageEvent for the destination just written, if the file is a FITS image.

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

        return await ImageWatcher.process_extra(self, filename)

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


__all__ = ["ImageWatcherCamera"]
