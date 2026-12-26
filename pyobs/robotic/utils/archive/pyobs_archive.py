import io
import logging
import urllib.parse
from typing import Any, NotRequired, TypedDict, cast

import aiohttp
from pydantic import PrivateAttr

from pyobs.images import Image
from pyobs.utils.enums import ImageType
from pyobs.utils.exceptions import ArchiveError
from pyobs.utils.exptime_grouping import exptimes_close
from pyobs.utils.time import Time

from .archive import Archive, FrameInfo

log = logging.getLogger(__name__)


async def _get_json(
    session: aiohttp.ClientSession,
    url: str,
    params: dict[str, Any],
    headers: dict[str, str],
    timeout: aiohttp.ClientTimeout,
) -> Any:
    """GETs `url` and returns its decoded JSON, raising ArchiveError for every way the archive
    can fail to answer.

    A non-200 raises with the status and URL only -- never the response body, which for a failing
    archive/nginx is a whole HTML error page that would otherwise end up verbatim (newlines and
    all) in the caller's log line. Connection-level failures (unreachable host, TLS, timeout) are
    wrapped into the same ArchiveError, so callers need a single `except ArchiveError` for "the
    archive didn't answer" instead of also knowing aiohttp's exception hierarchy.
    """
    try:
        async with session.get(url, params=params, headers=headers, timeout=timeout) as response:
            if response.status != 200:
                raise ArchiveError(f"Could not query frames from {url}: HTTP {response.status}")
            return await response.json()
    except (aiohttp.ClientError, TimeoutError) as e:
        raise ArchiveError(f"Could not reach archive at {url}: {e}") from e


class PyobsArchiveFrameInfoDict(TypedDict):
    id: int
    basename: str
    DATE_OBS: str
    FILTER: str
    binning: str
    url: str
    EXPTIME: NotRequired[float]
    invalid_reason: NotRequired[str]


class PyobsArchiveFrameInfo(FrameInfo):
    """Frame info for pyobs archive."""

    def __init__(self, info: PyobsArchiveFrameInfoDict):
        FrameInfo.__init__(self)
        self.info = info
        self.id = self.info["id"]
        self.filename = self.info["basename"]
        self.dateobs = Time(self.info["DATE_OBS"])  # type: ignore[assignment]
        self.filter_name = self.info["FILTER"]
        self.binning = int(self.info["binning"][0])
        self.url = self.info["url"]
        self.exptime = self.info.get("EXPTIME")
        # not sent by archives without the valid flag
        self.invalid_reason = self.info.get("invalid_reason") or ""


class PyobsArchive(Archive):
    """Connector class to running pyobs-archive instance."""

    url: str
    token: str
    proxies: dict[str, str] | None = None

    _headers: dict[str, str] = PrivateAttr()
    _timeout: aiohttp.ClientTimeout = PrivateAttr()

    model_config = {"arbitrary_types_allowed": True}

    def model_post_init(self, __context: Any) -> None:
        self._headers = {"Authorization": "Token " + self.token}
        self._timeout = aiohttp.ClientTimeout(total=30)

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
    ) -> dict[str, list[Any]]:
        url = urllib.parse.urljoin(self.url, "frames/aggregate/")
        params = self._build_query(
            start,
            end,
            night,
            site,
            telescope,
            instrument,
            image_type,
            binning,
            filter_name,
            rlevel,
            obsnum=obsnum,
            exptime=exptime,
        )
        async with aiohttp.ClientSession() as session:
            data = await _get_json(session, url, params, self._headers, self._timeout)
            return cast(dict[str, list[Any]], data)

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
    ) -> list[FrameInfo]:
        url = urllib.parse.urljoin(self.url, "frames/")
        params = self._build_query(
            start,
            end,
            night,
            site,
            telescope,
            instrument,
            image_type,
            binning,
            filter_name,
            rlevel,
            obsnum=obsnum,
            exptime=exptime,
        )
        frames: list[FrameInfo] = []
        params["offset"] = 0
        params["limit"] = 1000
        async with aiohttp.ClientSession() as session:
            while True:
                res = await _get_json(session, url, params, self._headers, self._timeout)
                new_frames = [PyobsArchiveFrameInfo(frame) for frame in res["results"]]
                frames.extend(new_frames)
                if len(frames) >= res["count"]:
                    if exptime is not None:
                        # Server-side EXPTIME filtering may not exist or may be exact-only;
                        # re-filter client-side to apply the tolerance regardless. This only
                        # recovers near-matches the server itself returned -- an exact-only
                        # server has already dropped them before we get here, so it still
                        # matters that the server side supports (or ignores) EXPTIME. Harmless
                        # today since science_exptimes_for_night() never passes exptime= to
                        # list_frames().
                        frames = [f for f in frames if f.exptime is not None and exptimes_close(f.exptime, exptime)]
                    return frames
                params["offset"] += len(new_frames)

    @staticmethod
    def _build_query(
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
    ) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if start is not None:
            params["start"] = start.isot
        if end is not None:
            params["end"] = end.isot
        if night is not None:
            params["night"] = night
        if site is not None:
            params["SITE"] = site
        if telescope is not None:
            params["TELESCOPE"] = telescope
        if instrument is not None:
            params["INSTRUMENT"] = instrument
        if image_type is not None:
            params["IMAGETYPE"] = image_type
        if binning is not None:
            params["binning"] = binning
        if filter_name is not None:
            params["FILTER"] = filter_name
        if rlevel is not None:
            params["RLEVEL"] = rlevel
        if obsnum is not None:
            params["OBSNUM"] = obsnum
        if exptime is not None:
            params["EXPTIME"] = exptime
        return params

    async def download_frames(self, infos: list[FrameInfo]) -> list[Image]:
        images = []
        for info in infos:
            if not isinstance(info, PyobsArchiveFrameInfo):
                log.warning("Incorrect type for frame info.")
                continue
            url = urllib.parse.urljoin(self.url, info.url)
            async with aiohttp.ClientSession() as session:
                async with session.get(url, headers=self._headers, timeout=self._timeout) as response:
                    if response.status != 200:
                        log.exception("Error downloading file %s.", info.filename)
                    try:
                        image = Image.from_bytes(await response.read())
                        images.append(image)
                    except OSError:
                        log.exception("Error downloading file %s.", info.filename)
        return images

    async def download_headers(self, infos: list[PyobsArchiveFrameInfo]) -> list[dict[str, Any]]:
        headers = []
        for info in infos:
            url = urllib.parse.urljoin(self.url, info.url).replace("download", "headers")
            async with aiohttp.ClientSession() as session:
                async with session.get(url, headers=self._headers, timeout=self._timeout) as response:
                    if response.status != 200:
                        log.error("Could not fetch headers for %s.", info.filename)
                    try:
                        results = (await response.json())["results"]
                        headers.append(dict((d["key"], d["value"]) for d in results))
                    except KeyError:
                        log.error("Could not fetch headers for %s.", info.filename)
                        headers.append({})
        return headers

    async def set_invalid(self, info: FrameInfo, reason: str) -> bool:
        url = urllib.parse.urljoin(self.url, "frames/validity/")
        # the archive stores at most 100 characters
        data = {"ids": [info.id], "valid": False, "reason": reason[:100]}
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(url, json=data, headers=self._headers, timeout=self._timeout) as response:
                    if response.status != 200:
                        raise ArchiveError(f"Could not set frame invalid at {url}: HTTP {response.status}")
        except (aiohttp.ClientError, TimeoutError) as e:
            raise ArchiveError(f"Could not reach archive at {url}: {e}") from e
        return True

    async def upload_frames(self, images: list[Image]) -> None:
        url = urllib.parse.urljoin(self.url, "frames/create/")
        async with aiohttp.ClientSession() as session:
            data = aiohttp.FormData()
            async with session.get(self.url, headers=self._headers) as response:
                # the cookie name depends on the server's CSRF_COOKIE_NAME setting
                # (pyobs apps use project-specific names like archive_csrftoken, portal_csrftoken)
                token = next(
                    (cookie.value for name, cookie in response.cookies.items() if name.endswith("csrftoken")),
                    None,
                )
                if token is None:
                    raise ValueError("No CSRF token cookie found in response from archive.")
                data.add_field("csrfmiddlewaretoken", token)
            for i, img in enumerate(images, 1):
                filename = img.header["FNAME"]
                with io.BytesIO() as bio:
                    img.writeto(bio)
                    data.add_field(f"file{i}", bio.getvalue(), filename=filename)
            async with session.post(url, data=data, timeout=self._timeout, headers=self._headers) as response:
                if response.status != 200:
                    raise ValueError(f"Cannot write file, received status_code {response.status}.")
                json = await response.json()
                if "created" not in json or json["created"] == 0:
                    if "errors" in json:
                        raise ValueError("Could not create file in archive: " + str(json["errors"]))
                    else:
                        raise ValueError("Could not create file in archive.")


__all__ = ["PyobsArchiveFrameInfo", "PyobsArchive"]
