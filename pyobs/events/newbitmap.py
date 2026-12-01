from __future__ import annotations

from typing import Any, TypedDict

from pyobs.events.event import Event
from pyobs.utils.enums import ImageType

# imported at runtime, not only for type checking: the disco#info event schema is built from the type hints of
# __init__, which can't be resolved otherwise
from pyobs.utils.time import Time


class DataType(TypedDict):
    filename: str
    image_type: str | None
    obs_time: str | None
    exptime: float | None


class NewBitmapEvent(Event):
    """Event to be sent on a new bitmap image, i.e. a non-FITS image like JPEG, PNG or TIFF.

    The file is passed on as it is, so ``filename`` points to a bitmap file, not to FITS. Unlike FITS, a bitmap
    carries no reliable header, so the observation time and exposure time are part of the event instead.

    Deliberately not a :class:`~pyobs.events.NewDataEvent`: handlers of that also receive its subclasses, and
    existing ones (e.g. in the GUI) assume FITS.
    """

    __module__ = "pyobs.events"

    def __init__(
        self,
        filename: str,
        image_type: ImageType | None = None,
        obs_time: Time | None = None,
        exptime: float | None = None,
        **kwargs: Any,
    ):
        """Initializes a new NewBitmapEvent.

        Args:
            filename: Name of new bitmap file.
            image_type: Type of image.
            obs_time: Start of exposure, if known.
            exptime: Exposure time in seconds, if known.
        """
        Event.__init__(self)
        self.data: DataType = {
            "filename": filename,
            "image_type": image_type.value if image_type is not None else None,
            "obs_time": obs_time.utc.isot if obs_time is not None else None,
            "exptime": float(exptime) if exptime is not None else None,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Event:
        if "filename" not in d or not isinstance(d["filename"], str):
            raise ValueError("Invalid type for filename.")

        image_type: ImageType | None = None
        if isinstance(d.get("image_type"), str):
            image_type = ImageType(d["image_type"])

        obs_time: Time | None = None
        if isinstance(d.get("obs_time"), str):
            obs_time = Time(d["obs_time"], scale="utc")

        exptime: float | None = None
        if isinstance(d.get("exptime"), int | float) and not isinstance(d.get("exptime"), bool):
            exptime = float(d["exptime"])

        return cls(d["filename"], image_type=image_type, obs_time=obs_time, exptime=exptime)

    @property
    def filename(self) -> str:
        return self.data["filename"]

    @property
    def image_type(self) -> ImageType | None:
        value = self.data["image_type"]
        return ImageType(value) if value is not None else None

    @property
    def obs_time(self) -> Time | None:
        value = self.data["obs_time"]
        return Time(value, scale="utc") if value is not None else None

    @property
    def exptime(self) -> float | None:
        return self.data["exptime"]


__all__ = ["NewBitmapEvent"]
