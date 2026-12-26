from __future__ import annotations

from abc import ABCMeta, abstractmethod
from typing import TYPE_CHECKING, Any

from pyobs.utils.enums import ImageType
from pyobs.utils.serialization import PolymorphicBaseModel
from pyobs.utils.time import Time

if TYPE_CHECKING:
    from pyobs.images import Image


class FrameInfo:
    """Base class for frame infos."""

    def __init__(self) -> None:
        self.id: str | int | None = None
        self.filename: str | None = None
        self.filter_name: str | None = None
        self.binning: int | None = None
        self.dateobs: str | None = None
        self.exptime: float | None = None
        self.invalid_reason: str = ""
        """Why the frame was marked invalid. A listed (i.e. valid) frame with a reason was reviewed by a human."""


class Archive(PolymorphicBaseModel, metaclass=ABCMeta):
    """Base class for image archives."""

    model_config = {"arbitrary_types_allowed": True}

    @abstractmethod
    async def list_options(
        self,
        start: Time | None = None,
        end: Time | None = None,
        night: str | None = None,
        site: str | None = None,
        telescope: str | None = None,
        instrument: str | None = None,
        image_type: ImageType | None = None,
        binning: str | None = None,
        filter_name: str | None = None,
        rlevel: int | None = None,
        obsnum: str | None = None,
        exptime: float | None = None,
    ) -> dict[str, list[Any]]: ...

    @abstractmethod
    async def list_frames(
        self,
        start: Time | None = None,
        end: Time | None = None,
        night: str | None = None,
        site: str | None = None,
        telescope: str | None = None,
        instrument: str | None = None,
        image_type: ImageType | None = None,
        binning: str | None = None,
        filter_name: str | None = None,
        rlevel: int | None = None,
        obsnum: str | None = None,
        exptime: float | None = None,
    ) -> list[FrameInfo]: ...

    @abstractmethod
    async def download_frames(self, frames: list[FrameInfo]) -> list[Image]: ...

    async def download_headers(self, infos: list[Any]) -> list[dict[str, Any]]:
        """Returns the FITS headers of the given frames, without their data."""
        raise NotImplementedError

    async def upload_frames(self, frames: list[Image]) -> None:
        raise NotImplementedError

    async def set_invalid(self, info: FrameInfo, reason: str) -> bool:
        """Marks a frame invalid, so that it is left out of the archive's listings.

        Args:
            info: Frame to mark.
            reason: Why it is bad.

        Returns:
            True if the frame was marked, False if this archive has no such flag.

        Raises:
            ArchiveError: If the archive could not be asked to mark it.
        """
        return False


__all__ = ["FrameInfo", "Archive"]
