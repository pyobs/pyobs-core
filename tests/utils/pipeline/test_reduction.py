from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest
from pytest_mock import MockerFixture

from pyobs.images import Image
from pyobs.images.processors.calibration import Calibration
from pyobs.robotic.utils.archive import Archive, FrameInfo
from pyobs.robotic.utils.archive.local_archive import LocalArchive
from pyobs.utils.enums import ImageType
from pyobs.utils.exceptions import ArchiveError
from pyobs.utils.pipeline import (
    MasterCalibCreated,
    Pipeline,
    ProgressEvent,
    RawFrameRejected,
    Reduction,
    ScienceFrameProcessed,
)
from pyobs.utils.time import Time


def write_fits(path: Path, **header: object) -> None:
    image = Image(data=np.zeros((2, 2)))
    for key, value in header.items():
        image.header[key] = value
    image.writeto(str(path))


def make_frame_headers(
    date_obs: str = "2024-01-01T03:00:00.000",
    day_obs: str = "2024-01-01",
    binning: tuple[int, int] = (1, 1),
    filter_name: str = "clear",
    image_type: str = "object",
    instrument: str = "cam1",
    site: str = "siteA",
    telescope: str = "tel1",
    rlevel: int = 0,
    fname: str = "raw.fits",
    exptime: float = 30.0,
) -> dict[str, object]:
    return {
        "DATE-OBS": date_obs,
        "DAY-OBS": day_obs,
        "XBINNING": binning[0],
        "YBINNING": binning[1],
        "FILTER": filter_name,
        "IMAGETYP": image_type,
        "INSTRUME": instrument,
        "SITEID": site,
        "TELID": telescope,
        "RLEVEL": rlevel,
        "FNAME": fname,
        "EXPTIME": exptime,
    }


# ── output routing ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_output_routes_to_different_archive_than_input(tmp_path: Path) -> None:
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    in_dir.mkdir()
    out_dir.mkdir()
    write_fits(in_dir / "raw.fits", **make_frame_headers(fname="raw.fits"))

    archive_in = LocalArchive(root=str(in_dir))
    archive_out = LocalArchive(root=str(out_dir))
    pipeline = Pipeline(steps=[])

    reduction = Reduction(
        archive=archive_in, pipeline=pipeline, output=archive_out, create_calibs=False, calib_science=True
    )
    await reduction("siteA", "2024-01-01")

    # calibrated frame landed in the output archive, not back into the input archive
    assert (out_dir / "raw.fits").exists()
    assert sorted(p.name for p in in_dir.glob("*.fits")) == ["raw.fits"]


@pytest.mark.asyncio
async def test_output_local_path_auto_creates_directory_and_writes_there(tmp_path: Path) -> None:
    in_dir = tmp_path / "in"
    in_dir.mkdir()
    write_fits(in_dir / "raw.fits", **make_frame_headers(fname="raw.fits"))
    out_dir = tmp_path / "does" / "not" / "exist" / "yet"

    archive = LocalArchive(root=str(in_dir))
    pipeline = Pipeline(steps=[])

    reduction = Reduction(
        archive=archive, pipeline=pipeline, output=str(out_dir), create_calibs=False, calib_science=True
    )

    # directory should already exist after construction, before any write happens
    assert out_dir.is_dir()

    await reduction("siteA", "2024-01-01")

    assert (out_dir / "raw.fits").exists()
    # nothing new was written back into the input archive's directory
    assert sorted(p.name for p in in_dir.glob("*.fits")) == ["raw.fits"]


# ── unexpected kwargs ────────────────────────────────────────────────────────


def test_unexpected_kwarg_raises_type_error(tmp_path: Path) -> None:
    archive = LocalArchive(root=str(tmp_path))
    pipeline = Pipeline(steps=[])

    with pytest.raises(TypeError):
        Reduction(archive=archive, pipeline=pipeline, worker_procs=4)  # type: ignore[call-arg]


# ── calibration fault isolation ─────────────────────────────────────────────


class _FlakyCalibArchive(Archive):
    """Stub archive whose calibration-frame listing fails for one instrument only."""

    fail_instrument: str = "cam2"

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
    ) -> dict[str, list[Any]]:
        return {"instruments": ["cam1", "cam2"], "binnings": ["1x1"], "filters": ["clear"]}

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
    ) -> list[FrameInfo]:
        if image_type == ImageType.OBJECT:
            info = FrameInfo()
            info.filename = f"{instrument}.fits"
            return [info]

        # calibration-frame lookup: blow up for one instrument, return too few for the other
        if instrument == self.fail_instrument:
            raise RuntimeError("boom: archive unreachable for this instrument")
        return []

    async def download_frames(self, frames: list[FrameInfo]) -> list[Image]:
        images = []
        for frame in frames:
            image = Image(data=np.zeros((2, 2)))
            if frame.filename is not None:
                image.header["FNAME"] = frame.filename
            images.append(image)
        return images


@pytest.mark.asyncio
async def test_calibration_failure_for_one_combination_does_not_abort_others(tmp_path: Path) -> None:
    archive = _FlakyCalibArchive()
    output = LocalArchive(root=str(tmp_path))
    pipeline = Pipeline(steps=[])

    reduction = Reduction(archive=archive, pipeline=pipeline, output=output, create_calibs=True, calib_science=True)

    # should not raise, despite cam2's calibration-frame lookup blowing up
    result = await reduction("siteA", "2024-01-01")

    # science calibration still ran (and uploaded) for both instruments
    assert (tmp_path / "cam1.fits").exists()
    assert (tmp_path / "cam2.fits").exists()

    # cam2's blown-up calibration-frame lookups are visible in the result, not silently eaten
    assert result.calibs_failed > 0
    assert result.frames_calibrated == 2
    assert result.frames_failed == 0


# ── progress callback ───────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_progress_callback_reports_calibs_and_cumulative_science_frames(tmp_path: Path) -> None:
    in_dir = tmp_path / "in"
    in_dir.mkdir()
    for i in range(3):
        write_fits(in_dir / f"bias{i}.fits", **make_frame_headers(image_type="bias", fname=f"bias{i}.fits"))
        write_fits(in_dir / f"dark{i}.fits", **make_frame_headers(image_type="dark", fname=f"dark{i}.fits"))
    for i in range(3):
        write_fits(in_dir / f"flat{i}.fits", **make_frame_headers(image_type="skyflat", fname=f"flat{i}.fits"))
    write_fits(in_dir / "obj0.fits", **make_frame_headers(fname="obj0.fits"))
    write_fits(in_dir / "obj1.fits", **make_frame_headers(fname="obj1.fits"))

    archive = LocalArchive(root=str(in_dir))
    output = LocalArchive(root=str(tmp_path / "out"))
    pipeline = Pipeline(steps=[])

    events: list[ProgressEvent] = []
    reduction = Reduction(
        archive=archive,
        pipeline=pipeline,
        output=output,
        min_flats=1,
        progress_callback=events.append,
    )
    result = await reduction("siteA", "2024-01-01")

    calib_events = [e for e in events if isinstance(e, MasterCalibCreated)]
    frame_events = [e for e in events if isinstance(e, ScienceFrameProcessed)]

    assert {e.image_type for e in calib_events} == {ImageType.BIAS, ImageType.DARK, ImageType.SKYFLAT}

    # cumulative index/total across the whole night, not per-batch
    assert [e.index for e in frame_events] == [1, 2]
    assert all(e.total == 2 for e in frame_events)
    assert all(e.status == "ok" for e in frame_events)

    assert result.frames_calibrated == 2
    assert result.frames_failed == 0
    assert result.calibs_failed == 0


# ── result counts ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_result_counts_science_frame_failures_without_aborting_others(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    in_dir = tmp_path / "in"
    in_dir.mkdir()
    write_fits(in_dir / "obj0.fits", **make_frame_headers(fname="obj0.fits"))
    write_fits(in_dir / "obj1.fits", **make_frame_headers(fname="obj1.fits"))

    archive = LocalArchive(root=str(in_dir))
    output = LocalArchive(root=str(tmp_path / "out"))
    pipeline = Pipeline(steps=[])

    events: list[ProgressEvent] = []
    reduction = Reduction(
        archive=archive,
        pipeline=pipeline,
        output=output,
        create_calibs=False,
        progress_callback=events.append,
    )

    real_calibrate = pipeline.calibrate

    async def flaky_calibrate(image: Image) -> Image:
        if image.header["FNAME"] == "obj0.fits":
            raise RuntimeError("boom: calibration blew up for this frame")
        return await real_calibrate(image)

    mocker.patch.object(pipeline, "calibrate", side_effect=flaky_calibrate)

    result = await reduction("siteA", "2024-01-01")

    # the other frame still got calibrated and uploaded despite obj0's failure
    assert (tmp_path / "out" / "obj1.fits").exists()
    assert not (tmp_path / "out" / "obj0.fits").exists()

    assert result.frames_calibrated == 1
    assert result.frames_failed == 1
    assert result.calibs_failed == 0

    frame_events = [e for e in events if isinstance(e, ScienceFrameProcessed)]
    assert [e.status for e in frame_events] == ["error", "ok"]


# ── per-exptime dark masters ────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_create_master_darks_groups_by_exptime(tmp_path: Path) -> None:
    in_dir = tmp_path / "in"
    in_dir.mkdir()
    for i in range(3):
        write_fits(in_dir / f"bias{i}.fits", **make_frame_headers(image_type="bias", fname=f"bias{i}.fits"))
    for i in range(3):
        write_fits(
            in_dir / f"dark30_{i}.fits",
            **make_frame_headers(image_type="dark", fname=f"dark30_{i}.fits", exptime=30.0),
        )
    for i in range(3):
        write_fits(
            in_dir / f"dark600_{i}.fits",
            **make_frame_headers(image_type="dark", fname=f"dark600_{i}.fits", exptime=600.0),
        )

    archive = LocalArchive(root=str(in_dir))
    output = LocalArchive(root=str(tmp_path / "out"))
    pipeline = Pipeline(steps=[])

    events: list[ProgressEvent] = []
    reduction = Reduction(
        archive=archive, pipeline=pipeline, output=output, calib_science=False, progress_callback=events.append
    )
    await reduction._create_master_calib("2024-01-01", "cam1", ImageType.BIAS, "1x1")
    masters = await reduction._create_master_darks("2024-01-01", "cam1", "1x1")

    assert sorted(m.header["EXPTIME"] for m in masters) == [30.0, 600.0]
    # longest exptime first, matching DarkBiasScript's own series order
    assert [m.header["EXPTIME"] for m in masters] == [600.0, 30.0]

    dark_events = [e for e in events if isinstance(e, MasterCalibCreated) and e.image_type == ImageType.DARK]
    assert sorted(e.exptime for e in dark_events) == [30.0, 600.0]

    # two distinct master files landed in the output archive, one per exptime
    dark_files = sorted(p.name for p in (tmp_path / "out").glob("*-dark-*"))
    assert len(dark_files) == 2
    assert dark_files[0] != dark_files[1]


@pytest.mark.asyncio
async def test_create_master_darks_skips_under_populated_group_individually(tmp_path: Path) -> None:
    in_dir = tmp_path / "in"
    in_dir.mkdir()
    for i in range(3):
        write_fits(in_dir / f"bias{i}.fits", **make_frame_headers(image_type="bias", fname=f"bias{i}.fits"))
    # enough at 30s, too few at 600s
    for i in range(3):
        write_fits(
            in_dir / f"dark30_{i}.fits",
            **make_frame_headers(image_type="dark", fname=f"dark30_{i}.fits", exptime=30.0),
        )
    for i in range(2):
        write_fits(
            in_dir / f"dark600_{i}.fits",
            **make_frame_headers(image_type="dark", fname=f"dark600_{i}.fits", exptime=600.0),
        )

    archive = LocalArchive(root=str(in_dir))
    output = LocalArchive(root=str(tmp_path / "out"))
    pipeline = Pipeline(steps=[])

    reduction = Reduction(archive=archive, pipeline=pipeline, output=output, calib_science=False)
    await reduction._create_master_calib("2024-01-01", "cam1", ImageType.BIAS, "1x1")
    masters = await reduction._create_master_darks("2024-01-01", "cam1", "1x1")

    assert [m.header["EXPTIME"] for m in masters] == [30.0]


@pytest.mark.asyncio
async def test_create_master_darks_min_darks_per_group_lowers_threshold(tmp_path: Path) -> None:
    in_dir = tmp_path / "in"
    in_dir.mkdir()
    for i in range(3):
        write_fits(in_dir / f"bias{i}.fits", **make_frame_headers(image_type="bias", fname=f"bias{i}.fits"))
    # only 2 frames at 600s -- skipped under the default threshold of 3
    for i in range(2):
        write_fits(
            in_dir / f"dark600_{i}.fits",
            **make_frame_headers(image_type="dark", fname=f"dark600_{i}.fits", exptime=600.0),
        )

    archive = LocalArchive(root=str(in_dir))
    output = LocalArchive(root=str(tmp_path / "out"))
    pipeline = Pipeline(steps=[])

    reduction = Reduction(archive=archive, pipeline=pipeline, output=output, calib_science=False, min_darks_per_group=2)
    await reduction._create_master_calib("2024-01-01", "cam1", ImageType.BIAS, "1x1")
    masters = await reduction._create_master_darks("2024-01-01", "cam1", "1x1")

    assert [m.header["EXPTIME"] for m in masters] == [600.0]


@pytest.mark.asyncio
async def test_create_master_darks_no_bias_skips_all_groups(tmp_path: Path) -> None:
    in_dir = tmp_path / "in"
    in_dir.mkdir()
    for i in range(3):
        write_fits(
            in_dir / f"dark30_{i}.fits",
            **make_frame_headers(image_type="dark", fname=f"dark30_{i}.fits", exptime=30.0),
        )

    archive = LocalArchive(root=str(in_dir))
    output = LocalArchive(root=str(tmp_path / "out"))
    pipeline = Pipeline(steps=[])

    reduction = Reduction(archive=archive, pipeline=pipeline, output=output, calib_science=False)
    masters = await reduction._create_master_darks("2024-01-01", "cam1", "1x1")

    assert masters == []


@pytest.mark.asyncio
async def test_create_master_darks_legacy_fallback_when_all_darks_lack_exptime(tmp_path: Path) -> None:
    in_dir = tmp_path / "in"
    in_dir.mkdir()
    for i in range(3):
        write_fits(in_dir / f"bias{i}.fits", **make_frame_headers(image_type="bias", fname=f"bias{i}.fits"))
    for i in range(3):
        headers = make_frame_headers(image_type="dark", fname=f"dark{i}.fits")
        del headers["EXPTIME"]
        write_fits(in_dir / f"dark{i}.fits", **headers)

    archive = LocalArchive(root=str(in_dir))
    output = LocalArchive(root=str(tmp_path / "out"))
    pipeline = Pipeline(steps=[])

    events: list[ProgressEvent] = []
    reduction = Reduction(
        archive=archive, pipeline=pipeline, output=output, calib_science=False, progress_callback=events.append
    )
    await reduction._create_master_calib("2024-01-01", "cam1", ImageType.BIAS, "1x1")
    masters = await reduction._create_master_darks("2024-01-01", "cam1", "1x1")

    # one combined master, not zero -- and it's not tagged with a made-up exptime
    assert len(masters) == 1
    assert "EXPTIME" not in masters[0].header

    dark_events = [e for e in events if isinstance(e, MasterCalibCreated) and e.image_type == ImageType.DARK]
    assert len(dark_events) == 1
    assert dark_events[0].exptime is None

    # filename formatting didn't blow up despite the missing EXPTIME
    dark_files = list((tmp_path / "out").glob("*-dark-*"))
    assert len(dark_files) == 1
    assert "unknown" in dark_files[0].name


@pytest.mark.asyncio
async def test_create_master_darks_no_dark_frames_returns_empty(tmp_path: Path) -> None:
    in_dir = tmp_path / "in"
    in_dir.mkdir()
    for i in range(3):
        write_fits(in_dir / f"bias{i}.fits", **make_frame_headers(image_type="bias", fname=f"bias{i}.fits"))

    archive = LocalArchive(root=str(in_dir))
    output = LocalArchive(root=str(tmp_path / "out"))
    pipeline = Pipeline(steps=[])

    reduction = Reduction(archive=archive, pipeline=pipeline, output=output, calib_science=False)
    masters = await reduction._create_master_darks("2024-01-01", "cam1", "1x1")

    assert masters == []


@pytest.mark.asyncio
async def test_progress_callback_error_in_callback_does_not_abort_reduction(tmp_path: Path) -> None:
    in_dir = tmp_path / "in"
    in_dir.mkdir()
    write_fits(in_dir / "obj0.fits", **make_frame_headers(fname="obj0.fits"))

    archive = LocalArchive(root=str(in_dir))
    output = LocalArchive(root=str(tmp_path / "out"))
    pipeline = Pipeline(steps=[])

    def broken_callback(event: ProgressEvent) -> None:
        raise RuntimeError("boom")

    reduction = Reduction(
        archive=archive,
        pipeline=pipeline,
        output=output,
        create_calibs=False,
        progress_callback=broken_callback,
    )
    await reduction("siteA", "2024-01-01")

    assert (tmp_path / "out" / "obj0.fits").exists()


# ── storing uncertainty and mask ─────────────────────────────────────────────


def _image_with_uncert_and_mask(fname: str) -> Image:
    image = Image(
        data=np.ones((4, 4), dtype=np.float32),
        mask=np.zeros((4, 4), dtype=bool),
        uncertainty=np.ones((4, 4), dtype=np.float32),
    )
    image.header.update(make_frame_headers(fname=fname))
    return image


def _extension_names(path: Path) -> list[str]:
    from astropy.io import fits

    with fits.open(path) as hdus:
        return [hdu.name for hdu in hdus]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "store_uncertainty,store_mask,expected",
    [(False, False, []), (True, False, ["UNCERT"]), (False, True, ["MASK"]), (True, True, ["MASK", "UNCERT"])],
)
async def test_master_calib_storage_strips_uncert_and_mask(
    tmp_path: Path, store_uncertainty: bool, store_mask: bool, expected: list[str]
) -> None:
    archive = LocalArchive(root=str(tmp_path / "in"))
    reduction = Reduction(
        archive=archive,
        pipeline=Pipeline(steps=[]),
        output=str(tmp_path / "out"),
        store_uncertainty=store_uncertainty,
        store_mask=store_mask,
    )
    master = _image_with_uncert_and_mask("master.fits")

    await reduction._store_master_calib(master, ImageType.BIAS, "cam1", "1x1", None, None)

    written = next((tmp_path / "out").glob("*.fits"))
    assert sorted(set(_extension_names(written)) - {"PRIMARY"}) == expected
    # the cached/original master is untouched
    assert master.safe_uncertainty is not None
    assert master.safe_mask is not None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "store_uncertainty,store_mask,expected",
    [(False, False, []), (True, True, ["MASK", "UNCERT"])],
)
async def test_calibrated_frame_storage_strips_uncert_and_mask(
    mocker: MockerFixture, tmp_path: Path, store_uncertainty: bool, store_mask: bool, expected: list[str]
) -> None:
    in_dir = tmp_path / "in"
    in_dir.mkdir()
    write_fits(in_dir / "raw.fits", **make_frame_headers(fname="raw.fits"))
    pipeline = Pipeline(steps=[])
    calibrated = _image_with_uncert_and_mask("raw.fits")
    mocker.patch.object(pipeline, "calibrate", return_value=calibrated)

    reduction = Reduction(
        archive=LocalArchive(root=str(in_dir)),
        pipeline=pipeline,
        output=str(tmp_path / "out"),
        create_calibs=False,
        store_uncertainty=store_uncertainty,
        store_mask=store_mask,
    )
    await reduction("siteA", "2024-01-01")

    written = tmp_path / "out" / "raw.fits"
    assert sorted(set(_extension_names(written)) - {"PRIMARY"}) == expected
    # the image returned by the pipeline is not modified
    assert calibrated.safe_uncertainty is not None
    assert calibrated.safe_mask is not None


@pytest.mark.asyncio
async def test_store_uncertainty_is_passed_to_master_creation(tmp_path: Path, mocker: MockerFixture) -> None:
    pipeline = Pipeline(steps=[])
    create = mocker.patch.object(pipeline, "create_master_bias", return_value=_image_with_uncert_and_mask("b.fits"))
    archive = mocker.MagicMock(spec=Archive)
    archive.list_frames = mocker.AsyncMock(return_value=[FrameInfo(), FrameInfo(), FrameInfo()])
    archive.download_frames = mocker.AsyncMock(return_value=[Image(data=np.zeros((2, 2)))] * 3)
    archive.upload_frames = mocker.AsyncMock()

    for flag in (False, True):
        reduction = Reduction(archive=archive, pipeline=pipeline, output=str(tmp_path), store_uncertainty=flag)
        await reduction._create_master_calib("2024-01-01", "cam1", ImageType.BIAS, "1x1")
        assert create.call_args.kwargs["keep_uncertainty"] is flag


# ── uncalibrated frames ─────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_frame_without_calibration_frames_is_not_stored(tmp_path: Path) -> None:
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    in_dir.mkdir()
    out_dir.mkdir()
    write_fits(in_dir / "raw.fits", **make_frame_headers(fname="raw.fits"))

    archive = LocalArchive(root=str(in_dir))
    pipeline = Pipeline(steps=[Calibration(archive)])
    reduction = Reduction(archive=archive, pipeline=pipeline, output=str(out_dir), create_calibs=False)
    result = await reduction("siteA", "2024-01-01")

    assert (result.frames_calibrated, result.frames_failed) == (0, 1)
    assert list(out_dir.iterdir()) == []


# ── raw frame level checks ──────────────────────────────────────────────────


class _FlaggingArchive(LocalArchive):
    """LocalArchive that records set_invalid() calls."""

    fail: bool = False
    reviewed: str = ""
    unreadable: str = ""
    flagged: list[tuple[str, str]] = []

    async def list_frames(self, *args: Any, **kwargs: Any) -> list[FrameInfo]:
        infos = await super().list_frames(*args, **kwargs)
        for info in infos:
            if self.reviewed and self.reviewed in str(info.filename):
                info.invalid_reason = "looks fine"
        return sorted(infos, key=lambda i: str(i.filename))

    async def download_frames(self, frames: list[FrameInfo]) -> list[Image]:
        return await super().download_frames(
            [f for f in frames if not (self.unreadable and self.unreadable in str(f.filename))]
        )

    async def set_invalid(self, info: FrameInfo, reason: str) -> bool:
        if self.fail:
            raise ArchiveError("HTTP 403")
        self.flagged.append((Path(str(info.filename)).name, reason))
        return True


def write_level(path: Path, level: float, image_type: str) -> None:
    image = Image(data=np.full((2, 2), level))
    for key, value in make_frame_headers(image_type=image_type, fname=path.name).items():
        image.header[key] = value
    image.writeto(str(path))


async def run_darks(
    tmp_path: Path, levels: list[float], **kwargs: Any
) -> tuple[_FlaggingArchive, list[Image], list[RawFrameRejected]]:
    in_dir = tmp_path / "in"
    in_dir.mkdir()
    for i in range(3):
        write_level(in_dir / f"bias{i}.fits", 17, "bias")
    for i, level in enumerate(levels):
        write_level(in_dir / f"dark{i}.fits", level, "dark")

    archive_kwargs = {k: kwargs.pop(k) for k in ("fail", "reviewed", "unreadable") if k in kwargs}
    archive = _FlaggingArchive(root=str(in_dir), flagged=[], **archive_kwargs)
    events: list[ProgressEvent] = []
    reduction = Reduction(
        archive=archive,
        pipeline=Pipeline(steps=[]),
        output=str(tmp_path / "out"),
        calib_science=False,
        progress_callback=events.append,
        **kwargs,
    )
    await reduction._create_master_calib("2024-01-01", "cam1", ImageType.BIAS, "1x1")
    masters = await reduction._create_master_darks("2024-01-01", "cam1", "1x1")
    return archive, masters, [e for e in events if isinstance(e, RawFrameRejected)]


@pytest.mark.asyncio
async def test_bad_dark_is_left_out_and_flagged(tmp_path: Path) -> None:
    archive, masters, events = await run_darks(tmp_path, [47, 8079, 47, 47])

    assert archive.flagged == [("dark1.fits", "auto: dark level 8079 ADU, group median 47 ADU")]
    assert np.median(masters[0].data) == 30  # 47 - bias
    assert [(e.dropped, e.flagged) for e in events] == [(True, True)]


@pytest.mark.asyncio
async def test_unreadable_frame_does_not_shift_flagging(tmp_path: Path) -> None:
    archive, _, _ = await run_darks(tmp_path, [47, 47, 8079, 47, 47], unreadable="dark1.fits")

    assert [name for name, _ in archive.flagged] == ["dark2.fits"]


@pytest.mark.asyncio
async def test_reviewed_frame_is_kept(tmp_path: Path) -> None:
    archive, _, events = await run_darks(tmp_path, [47, 8079, 47, 47], reviewed="dark1.fits")

    assert archive.flagged == []
    assert events == []


@pytest.mark.asyncio
async def test_report_only_keeps_the_frame(tmp_path: Path) -> None:
    archive, masters, events = await run_darks(tmp_path, [47, 8079, 47, 47], flag_invalid_frames=False)

    assert archive.flagged == []
    assert "dark1" in [masters[0].header[f"L1AVG{i:03d}"] for i in range(1, 5)]
    assert np.median(masters[0].data) == 30  # its pixels are clipped
    assert [(e.dropped, e.flagged) for e in events] == [(False, False)]


@pytest.mark.asyncio
async def test_frame_is_dropped_even_if_it_cannot_be_flagged(tmp_path: Path) -> None:
    _, masters, events = await run_darks(tmp_path, [47, 8079, 47, 47], fail=True)

    assert np.median(masters[0].data) == 30
    assert [(e.dropped, e.flagged) for e in events] == [(True, False)]


@pytest.mark.asyncio
async def test_too_few_frames_left_gives_no_master_and_warns(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    _, masters, _ = await run_darks(tmp_path, [47, 8079, 47])

    assert masters == []
    assert "mark it invalid by hand" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("limits, flagged", [({"cam1": [5000, 50000]}, ["flat0.fits"]), (None, [])])
async def test_flat_limits(tmp_path: Path, limits: dict[str, list[float]] | None, flagged: list[str]) -> None:
    for i, level in enumerate([100, 28000, 28100, 28200]):
        write_level(tmp_path / f"flat{i}.fits", level, "skyflat")
    archive = _FlaggingArchive(root=str(tmp_path), flagged=[])
    reduction = Reduction(archive=archive, pipeline=Pipeline(steps=[]), flat_limits=limits)
    infos = await archive.list_frames(night="2024-01-01", image_type=ImageType.SKYFLAT, rlevel=0)

    images, dropped = await reduction._download_checked(infos, ImageType.SKYFLAT, "cam1", "1x1", "clear")

    assert [name for name, _ in archive.flagged] == flagged
    assert (len(images), dropped) == (4 - len(flagged), len(flagged))


def test_flat_limits_must_be_ordered(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        Reduction(archive=LocalArchive(root=str(tmp_path)), pipeline=Pipeline(steps=[]), flat_limits={"cam1": [5, 1]})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "pattern, files, collides",
    [(None, 2, False), ("{IMAGETYP}-{XBINNING}x{YBINNING}.fits", 1, True)],
)
async def test_dark_masters_of_two_exptimes(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, pattern: str | None, files: int, collides: bool
) -> None:
    in_dir = tmp_path / "in"
    in_dir.mkdir()
    for i in range(3):
        write_fits(in_dir / f"bias{i}.fits", **make_frame_headers(image_type="bias", fname=f"bias{i}.fits"))
        for exptime in (60.0, 300.0):
            name = f"dark{exptime:.0f}_{i}.fits"
            write_fits(in_dir / name, **make_frame_headers(image_type="dark", fname=name, exptime=exptime))

    kwargs = {} if pattern is None else {"filenames_calib": pattern}
    reduction = Reduction(
        archive=LocalArchive(root=str(in_dir)),
        pipeline=Pipeline(steps=[]),
        output=str(tmp_path / "out"),
        calib_science=False,
        **kwargs,
    )
    await reduction._create_master_calib("2024-01-01", "cam1", ImageType.BIAS, "1x1")
    await reduction._create_master_darks("2024-01-01", "cam1", "1x1")

    assert len(list((tmp_path / "out").glob("*dark*"))) == files
    assert ("overwrites the first" in caplog.text) is collides


# ── comparison of masters with other nights ─────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("limits, expected", [({"cam1": 10.0}, True), (None, False)])
async def test_master_level_is_stored_and_compared(
    tmp_path: Path, limits: dict[str, float] | None, expected: bool
) -> None:
    in_dir = tmp_path / "in"
    in_dir.mkdir()
    for i in range(3):
        image = Image(data=np.full((2, 2), 47.0))
        headers = make_frame_headers(image_type="bias", fname=f"bias{i}.fits")
        for key, value in headers.items():
            image.header[key] = value
        image.writeto(str(in_dir / f"bias{i}.fits"))
    # master biases of three other nights, at 17 ADU
    for day in (2, 3, 4):
        name = f"master{day}.fits"
        headers = make_frame_headers(
            image_type="bias", fname=name, rlevel=1, date_obs=f"2024-01-0{day}T03:00:00.000", day_obs=f"2024-01-0{day}"
        )
        write_fits(in_dir / name, **headers, L1LEVEL=17.0)

    events: list[ProgressEvent] = []
    reduction = Reduction(
        archive=LocalArchive(root=str(in_dir)),
        pipeline=Pipeline(steps=[]),
        output=str(tmp_path / "out"),
        level_history_limits=limits,
        progress_callback=events.append,
    )
    master = await reduction._create_master_calib("2024-01-01", "cam1", ImageType.BIAS, "1x1")

    assert master is not None and master.header["L1LEVEL"] == 47.0
    event = events[0]
    assert isinstance(event, MasterCalibCreated)
    assert (event.level, event.deviates) == (47.0, expected)
    assert (event.check is None) is (limits is None)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "days, limits, check, deviates",
    [
        # Jan 4 has the same dust, Jan 3 has not; Jan 5 is the flat's own night, Jan 6 a later one
        ([3, 4, 5, 6], {"cam1": 0.5}, "master4.fits: ok", False),
        ([3, 5, 6], {"cam1": 0.5}, "master3.fits: DEVIATES", True),
        ([5, 6], {"cam1": 0.5}, "no earlier flat", False),
        ([3], None, None, False),
    ],
)
async def test_master_flat_is_compared_with_latest_earlier_one(
    tmp_path: Path, days: list[int], limits: dict[str, float] | None, check: str | None, deviates: bool
) -> None:
    clean, dusty = np.ones((256, 256)), np.ones((256, 256))
    dusty[100:120, 60:80] = 0.97

    def frame(data: np.ndarray, day: int, hour: int, **kwargs: Any) -> Image:
        image = Image(data=data)
        headers = make_frame_headers(
            image_type="skyflat", date_obs=f"2024-01-0{day}T0{hour}:00:00.000", day_obs=f"2024-01-0{day}", **kwargs
        )
        for key, value in headers.items():
            image.header[key] = value
        return image

    in_dir = tmp_path / "in"
    in_dir.mkdir()
    for day in days:
        name = f"master{day}.fits"
        frame(clean if day == 3 else dusty, day, 1, fname=name, rlevel=1).writeto(str(in_dir / name))

    events: list[ProgressEvent] = []
    reduction = Reduction(
        archive=LocalArchive(root=str(in_dir)),
        pipeline=Pipeline(steps=[]),
        output=str(tmp_path / "out"),
        flat_history_limits=limits,
        progress_callback=events.append,
    )
    master = frame(dusty, 5, 3, fname="new.fits")
    await reduction._store_master_calib(master, ImageType.SKYFLAT, "cam1", "1x1", master.header["FILTER"], None)

    event = events[0]
    assert isinstance(event, MasterCalibCreated)
    assert event.deviates is deviates
    assert event.check is None if check is None else check in str(event.check)
