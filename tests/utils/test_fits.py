from __future__ import annotations

from datetime import UTC, datetime

import pytest
from astropy.io import fits

from pyobs.utils.fits import FilenameFormatter, time_from_header


def test_format_exptime_renders_whole_seconds_without_trailing_zero() -> None:
    hdr = fits.Header({"EXPTIME": 600.0})
    formatter = FilenameFormatter("{EXPTIME|exptime}")

    assert formatter(hdr) == "600"


def test_format_exptime_keeps_fractional_seconds() -> None:
    hdr = fits.Header({"EXPTIME": 0.333})
    formatter = FilenameFormatter("{EXPTIME|exptime}")

    assert formatter(hdr) == "0.333"


def test_format_exptime_missing_key_renders_placeholder_instead_of_raising() -> None:
    # a legacy dark master combined from raw frames with no EXPTIME at all -- format_filename()
    # must still succeed so the master can be stored, not raise KeyError
    hdr = fits.Header({})
    formatter = FilenameFormatter("{EXPTIME|exptime}")

    assert formatter(hdr) == "unknown"


def test_time_from_header() -> None:
    hdr = fits.Header({"DATE-OBS": "2024-03-09T03:05:09.1234567"})
    assert time_from_header(hdr) == datetime(2024, 3, 9, 3, 5, 9, 123456, tzinfo=UTC)


def test_time_from_header_date_and_time_obs() -> None:
    hdr = {"DATE-OBS": "2024-03-09", "TIME-OBS": "03:05:09.5"}
    assert time_from_header(hdr) == datetime(2024, 3, 9, 3, 5, 9, 500000, tzinfo=UTC)


def test_time_from_header_keywords_and_missing() -> None:
    assert time_from_header({"DATE": "2024-03-09"}) is None
    assert time_from_header({"DATE-OBS": " "}) is None
    assert time_from_header({"DATE_OBS": "2024-03-09T03:05:09"}) == datetime(2024, 3, 9, 3, 5, 9, tzinfo=UTC)
    assert time_from_header({"DATE": "2024-03-09T03:05:09"}, keywords=("DATE",)) is not None


def test_time_from_header_local_timezone() -> None:
    hdr = {"DATE-OBS": "2024-03-09T05:05:09"}
    assert time_from_header(hdr, timezone="Africa/Johannesburg") == datetime(2024, 3, 9, 3, 5, 9, tzinfo=UTC)


def test_time_from_header_garbage() -> None:
    with pytest.raises(ValueError):
        time_from_header({"DATE-OBS": "yesterday"})


@pytest.mark.parametrize(
    "image_type, exptime, expected",
    [("dark", 60.0, "-60"), ("DARK", 7.5, "-7p5"), ("dark", None, "-unknown"), ("skyflat", 0.5, ""), ("bias", 0.0, "")],
)
def test_format_darktime(image_type: str, exptime: float | None, expected: str) -> None:
    hdr = fits.Header({"IMAGETYP": image_type})
    if exptime is not None:
        hdr["EXPTIME"] = exptime

    assert FilenameFormatter("x{EXPTIME|darktime}")(hdr) == "x" + expected
