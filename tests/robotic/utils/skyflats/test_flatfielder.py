"""Tests for FlatFielder (specs/plans/2026-12-18-flatfielder-improvements.md).

Most tests pin the behavior as it is today, so the later phases can change it on purpose. Tests marked
``xfail(strict=True)`` describe the behavior a later phase should deliver; the marker is removed in that phase.
"""

from __future__ import annotations

import numpy as np
import pytest
from astropy.io import fits

from pyobs.images import Image
from pyobs.interfaces import WindowCapabilities
from pyobs.robotic.utils.skyflats import FlatFielder
from pyobs.utils import exceptions as exc
from pyobs.utils.enums import ImageType
from tests.robotic.utils.skyflats.sim import Sim, Sky, make_sim

State = FlatFielder.State

DUSK_RATE = -0.2 / 60.0  # degrees per second
DAWN_RATE = 0.2 / 60.0


def dusk(dip: tuple[float, float, float] | None = None) -> Sky:
    return Sky(h0=-2.0, rate=DUSK_RATE, dip=dip)


def dawn() -> Sky:
    return Sky(h0=-6.5, rate=DAWN_RATE)


def is_subsequence(wanted: list[State], states: list[State]) -> bool:
    it = iter(states)
    return all(any(s == w for s in it) for w in wanted)


# ── normal runs ─────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_dusk_run_goes_through_all_states(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())

    states = await sim.run(count=3)

    assert is_subsequence([State.WAITING, State.TESTING, State.RUNNING, State.FINISHED], states)
    assert states[-1] == State.FINISHED
    assert sim.ff.image_count == 3


@pytest.mark.asyncio
async def test_dawn_run_goes_through_all_states(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dawn())

    states = await sim.run(count=3)

    assert is_subsequence([State.WAITING, State.TESTING, State.RUNNING, State.FINISHED], states)
    assert sim.ff.image_count == 3


@pytest.mark.asyncio
async def test_running_frames_are_broadcast_and_test_frames_are_not(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())

    await sim.run(count=3)

    assert len(sim.test_frames) > 0
    assert len(sim.flat_frames) >= 3
    # the flat frames hold the full window, the test frames the test window
    assert all(f.window is not None for f in sim.camera.frames if f.image_type is not None)


@pytest.mark.asyncio
async def test_running_exposure_times_stay_inside_min_max(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())

    await sim.run(count=5)

    assert all(0.5 <= f.exptime <= 5.0 for f in sim.flat_frames)


@pytest.mark.asyncio
async def test_running_frames_reach_target_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())

    await sim.run(count=5)

    # allowed_offset_frac is 0.2 by default
    assert all(abs(f.median - 30000.0) / 30000.0 < 0.2 for f in sim.flat_frames[-3:])


@pytest.mark.asyncio
async def test_bias_is_taken_before_the_flats(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())

    await sim.run(count=2)

    assert sim.ff._bias_level == sim.camera.bias
    assert sim.camera.frames[0].exptime == 0.0


# ── wrong model ─────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_model_five_times_too_long_still_converges(monkeypatch: pytest.MonkeyPatch) -> None:
    # observed on MONET/N: the copied model predicted 3 to 4 times too long
    sim = make_sim(monkeypatch, dusk(), model_scale=5.0)

    states = await sim.run(count=3)

    assert states[-1] == State.FINISHED
    assert sim.ff.image_count == 3


@pytest.mark.asyncio
async def test_model_five_times_too_short_still_converges(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk(), model_scale=0.2)

    states = await sim.run(count=3)

    assert states[-1] == State.FINISHED
    assert sim.ff.image_count == 3


@pytest.mark.asyncio
async def test_cloud_dip_during_testing_is_followed(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk(dip=(200.0, 400.0, 2.0)))

    states = await sim.run(count=3)

    assert states[-1] == State.FINISHED
    assert sim.ff.image_count == 3


@pytest.mark.asyncio
async def test_testing_phase_needs_few_frames_when_model_is_far_off(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk(), model_scale=5.0)

    await sim.run(count=3)

    assert len(sim.test_frames) <= 12


# ── missed window ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_dusk_start_too_late_finishes_without_exposing(monkeypatch: pytest.MonkeyPatch) -> None:
    # sky is already far too dark: optimal exposure time is above 2 * max_exptime
    sim = make_sim(monkeypatch, Sky(h0=-8.0, rate=DUSK_RATE))

    states = await sim.run(count=3)

    assert states == [State.FINISHED]
    assert sim.camera.frames == []


@pytest.mark.asyncio
async def test_dawn_start_too_late_finishes_without_exposing(monkeypatch: pytest.MonkeyPatch) -> None:
    # sky is already far too bright: optimal exposure time is below 0.5 * min_exptime
    sim = make_sim(monkeypatch, Sky(h0=-1.0, rate=DAWN_RATE))

    states = await sim.run(count=3)

    assert states == [State.FINISHED]
    assert sim.camera.frames == []


@pytest.mark.asyncio
async def test_window_passing_during_running_finishes_run(monkeypatch: pytest.MonkeyPatch) -> None:
    # ask for far more flats than fit before the exposure time passes max_exptime at dusk
    sim = make_sim(monkeypatch, dusk())

    states = await sim.run(count=10_000)

    assert states[-1] == State.FINISHED
    assert 0 < sim.ff.image_count < 10_000


# ── bad frames and errors ───────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_saturated_test_frames_end_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())
    sim.camera.saturated = True

    states = await sim.run(count=3, max_steps=400)

    assert states[-1] == State.FINISHED
    assert sim.flat_frames == []


@pytest.mark.asyncio
async def test_camera_error_propagates_and_keeps_state(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())
    states = await sim.run(count=3, max_steps=3)  # INIT, WAITING...
    assert State.FINISHED not in states
    sim.camera.fail_on_frame = len(sim.camera.frames)

    with pytest.raises(exc.GrabImageError):
        await sim.run(count=3)

    assert sim.ff._state != State.FINISHED


@pytest.mark.asyncio
async def test_unreadable_image_is_not_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())
    await sim.run(count=3, max_steps=1)  # INIT
    sim.read_none = True

    result = await sim.ff._analyse_image("frame0000.fits")

    assert result is False
    assert sim.ff.image_count == 0


# ── _analyse_image and _calc_new_exptime ────────────────────────────────────


def calc(sim: Sim, exptime: float, median: float, bias: float = 0.0, target: float = 30000.0) -> float:
    sim.ff._exptime = exptime
    sim.ff._median = median
    sim.ff._bias_level = bias
    sim.ff._target_count = target
    sim.ff._calc_new_exptime()
    return sim.ff._exptime


def test_calc_new_exptime_scales_with_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())

    assert calc(sim, 1.0, 15000.0) == pytest.approx(2.0)
    assert calc(sim, 1.0, 60000.0) == pytest.approx(0.5)
    assert calc(sim, 1.0, 30000.0) == pytest.approx(1.0)


def test_calc_new_exptime_subtracts_bias(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())

    # (30000 - 1000) / (15000 - 1000)
    assert calc(sim, 1.0, 15000.0, bias=1000.0) == pytest.approx(29000.0 / 14000.0)


def test_calc_new_exptime_limits_factor_to_ten_and_a_tenth(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())

    assert calc(sim, 1.0, 100.0) == pytest.approx(10.0)
    assert calc(sim, 1.0, 65535.0, target=1000.0) == pytest.approx(0.1)


def test_calc_new_exptime_at_or_below_bias_increases_by_ten(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())

    assert calc(sim, 1.0, 500.0, bias=500.0) == pytest.approx(10.0)
    assert calc(sim, 1.0, 100.0, bias=500.0) == pytest.approx(10.0)


@pytest.mark.asyncio
async def test_too_few_counts_keep_the_exposure_time(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())
    await sim.run(count=3, max_steps=1)  # INIT
    await sim.camera.set_exposure_time(0.001)
    filename = await sim.camera.grab_data(broadcast=False)  # about bias level, far below min_counts
    sim.ff._exptime = 1.0
    sim.ff._min_counts = 5000

    result = await sim.ff._analyse_image(filename)

    assert result is False
    assert sim.ff._exptime == 1.0


@pytest.mark.asyncio
async def test_off_target_frame_is_rejected_but_exposure_time_is_updated(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())
    await sim.run(count=3, max_steps=1)  # INIT
    await sim.camera.set_exposure_time(0.5)
    await sim.camera.set_image_type(ImageType.SKYFLAT)
    filename = await sim.camera.grab_data(broadcast=False)
    sim.ff._exptime = 0.5

    result = await sim.ff._analyse_image(filename)

    assert result is False  # frame is far from the target
    assert sim.ff._exptime != 0.5  # but the next exposure time was calculated from it


# ── callback ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_callback_is_called_once_per_counted_flat(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())

    await sim.run(count=4)

    assert sim.callback.await_count == 4


@pytest.mark.asyncio
async def test_callback_gets_used_exposure_time_and_measured_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())

    await sim.run(count=4)

    for call, frame in zip(sim.callback.await_args_list, sim.flat_frames, strict=False):
        assert call.kwargs["exptime"] == pytest.approx(frame.exptime)
        assert call.kwargs["counts"] == pytest.approx(frame.median)


# ── abort ───────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_abort_sets_the_event_and_sleep_returns_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())
    await sim.run(count=3, max_steps=2)  # INIT, then still WAITING
    assert sim.ff._state == State.WAITING
    sleeps_before = len(sim.sleeps)

    await sim.ff.abort()
    await sim.ff("telescope", "camera", count=3)

    assert sim.ff._abort.is_set()
    assert len(sim.sleeps) == sleeps_before  # no sleep happened


@pytest.mark.asyncio
async def test_reset_clears_the_abort_event(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())
    await sim.ff.abort()

    await sim.ff.reset()

    assert not sim.ff._abort.is_set()


@pytest.mark.asyncio
async def test_reset_returns_to_init_and_clears_counters(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())
    await sim.run(count=2)

    await sim.ff.reset()

    assert sim.ff._state == State.INIT
    assert sim.ff.image_count == 0
    assert sim.ff.total_exptime == 0


# ── small bugs (issue 9) ────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_test_window_top_uses_height(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk(), test_frame=(10, 20, 50, 50))
    # non-square sensor: 4096 wide, 2048 high
    sim.camera.get_capabilities = lambda interface: WindowCapabilities(0, 0, 4096, 2048)  # type: ignore[method-assign]

    await sim.ff._set_window("camera", testing=True)

    assert sim.camera.window == (409, 409, 2048, 1024)  # top = 20 % of 2048


def test_median_of_counts_frame_uses_rows_for_top_and_columns_for_left() -> None:
    # 100 rows (y) x 200 columns (x); only the box at left 50 %, top 0 %, 50 % wide, 50 % high is bright
    data = np.zeros((100, 200))
    data[0:50, 100:200] = 1000.0
    image = Image(data=data, header=fits.Header())

    assert FlatFielder._get_image_median(image, (50, 0, 50, 50)) == 1000.0
    assert FlatFielder._get_image_median(image, (0, 50, 50, 50)) == 0.0


def test_median_without_frame_uses_whole_image() -> None:
    image = Image(data=np.arange(100.0).reshape(10, 10), header=fits.Header())

    assert FlatFielder._get_image_median(image, None) == 49.5


@pytest.mark.asyncio
async def test_min_counts_is_checked_above_the_bias(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())
    await sim.run(count=3, max_steps=1)  # INIT
    sim.camera.bias = 1000.0
    sim.camera.target = 1050.0  # 50 counts above bias at the optimal exposure time
    sim.ff._bias_level = 1000.0
    sim.ff._exptime = 0.1
    await sim.camera.set_exposure_time(0.1)
    await sim.camera.set_image_type(ImageType.SKYFLAT)
    filename = await sim.camera.grab_data(broadcast=False)

    result = await sim.ff._analyse_image(filename)

    # median is about 1010: above min_counts (100) in raw counts, but only about 10 above the bias
    assert sim.ff._median > 100
    assert result is False
    assert sim.ff._exptime == 0.1


@pytest.mark.asyncio
async def test_exposure_time_used_is_added_to_total(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())

    await sim.run(count=3)

    assert sim.ff.total_exptime == pytest.approx(sum(f.exptime for f in sim.flat_frames[-3:]), rel=0.05)


@pytest.mark.asyncio
async def test_callback_solalt_is_at_mid_exposure(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())

    await sim.run(count=4)

    call = sim.callback.await_args_list[0]
    frame = sim.flat_frames[0]
    assert call.kwargs["solalt"] == pytest.approx(sim.sky.altitude(frame.t_mid), abs=1e-6)


@pytest.mark.asyncio
async def test_default_counts_frame_is_the_centre_of_the_image(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())
    # bright centre box (25 to 75 %), dark border
    data = np.zeros((100, 100))
    data[25:75, 25:75] = 1000.0
    image = Image(data=data, header=fits.Header())

    assert sim.ff._counts_frame == (25, 25, 50, 50)
    assert FlatFielder._get_image_median(image, sim.ff._counts_frame) == 1000.0


# ── phase 2: saturation ─────────────────────────────────────────────────────


def image_with(median: float, **header: float) -> Image:
    return Image(data=np.full((8, 8), median, dtype=float), header=fits.Header(header))


def test_saturation_from_config(monkeypatch: pytest.MonkeyPatch) -> None:
    ff = make_sim(monkeypatch, dusk(), saturation=60000.0).ff

    assert ff._is_saturated(image_with(54000.0), 54000.0)
    assert not ff._is_saturated(image_with(53900.0), 53900.0)


def test_saturation_from_header(monkeypatch: pytest.MonkeyPatch) -> None:
    ff = make_sim(monkeypatch, dusk()).ff

    assert ff._is_saturated(image_with(60000.0, SATURATE=65535.0), 60000.0)
    assert not ff._is_saturated(image_with(50000.0, SATURATE=65535.0), 50000.0)


def test_saturation_config_wins_over_header(monkeypatch: pytest.MonkeyPatch) -> None:
    ff = make_sim(monkeypatch, dusk(), saturation=20000.0).ff

    assert ff._is_saturated(image_with(30000.0, SATURATE=65535.0), 30000.0)


def test_no_saturation_level_means_no_check(monkeypatch: pytest.MonkeyPatch) -> None:
    ff = make_sim(monkeypatch, dusk()).ff

    assert not ff._is_saturated(image_with(65535.0), 65535.0)


def test_calc_new_exptime_saturated_reduces_by_a_factor_of_ten(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())
    sim.ff._exptime = 2.0
    sim.ff._median = 62000.0
    sim.ff._bias_level = 100.0

    sim.ff._calc_new_exptime(saturated=True)

    assert sim.ff._exptime == pytest.approx(0.2)


@pytest.mark.asyncio
async def test_saturated_test_frames_shrink_the_exposure_time_by_ten_each(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk(), saturation=65535.0, adaptive_sleep="off")
    sim.camera.saturated = True

    await sim.run(count=3, max_steps=100)

    times = [f.exptime for f in sim.test_frames]
    assert len(times) >= 3
    assert times[1] == pytest.approx(times[0] * 0.1)
    assert times[2] == pytest.approx(times[1] * 0.1)


@pytest.mark.asyncio
async def test_clipped_frame_does_not_leave_the_next_frame_near_saturation(monkeypatch: pytest.MonkeyPatch) -> None:
    # model 50 times too long: the first frame clips at 65535 and says nothing about how bright the sky really is
    without = make_sim(monkeypatch, dusk(), model_scale=50.0)
    await without.run(count=3, max_steps=100)
    with_sat = make_sim(monkeypatch, dusk(), model_scale=50.0, saturation=65535.0)
    await with_sat.run(count=3, max_steps=100)

    assert without.test_frames[1].median > 0.9 * 65535.0
    assert with_sat.test_frames[1].median < 0.9 * 65535.0


# ── phase 2: feedforward ────────────────────────────────────────────────────


def mean_offset(sim: Sim) -> float:
    """Mean relative deviation of the stored flats from the target."""
    return float(np.mean([(f.median - 30000.0) / 30000.0 for f in sim.flat_frames]))


@pytest.mark.asyncio
async def test_without_feedforward_flats_undershoot_at_dusk(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())

    await sim.run(count=6)

    assert mean_offset(sim) < -0.003


@pytest.mark.asyncio
async def test_feedforward_removes_the_dusk_undershoot(monkeypatch: pytest.MonkeyPatch) -> None:
    off = make_sim(monkeypatch, dusk())
    await off.run(count=6)
    on = make_sim(monkeypatch, dusk(), feedforward=True)
    await on.run(count=6)

    assert abs(mean_offset(on)) < abs(mean_offset(off)) / 3.0


@pytest.mark.asyncio
async def test_feedforward_removes_the_dawn_overshoot(monkeypatch: pytest.MonkeyPatch) -> None:
    off = make_sim(monkeypatch, dawn())
    await off.run(count=6)
    on = make_sim(monkeypatch, dawn(), feedforward=True)
    await on.run(count=6)

    assert mean_offset(off) > 0.003
    assert abs(mean_offset(on)) < abs(mean_offset(off)) / 3.0


@pytest.mark.asyncio
async def test_feedforward_with_a_model_five_times_too_long_still_converges(monkeypatch: pytest.MonkeyPatch) -> None:
    # only the slope of the model enters, so the normalisation does not matter
    sim = make_sim(monkeypatch, dusk(), model_scale=5.0, feedforward=True)

    states = await sim.run(count=3)

    assert states[-1] == State.FINISHED
    assert all(abs(f.median - 30000.0) / 30000.0 < 0.2 for f in sim.flat_frames)


@pytest.mark.asyncio
async def test_feedforward_ratio_is_limited_to_a_factor_of_two(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk(), feedforward=True)
    mid = sim.clock.now()

    values = iter([1.0, 1000.0, 1.0, 0.001])
    monkeypatch.setattr(sim.ff, "_eval_function", lambda t: (0.0, next(values)))

    assert sim.ff._feedforward_ratio(mid, 1.0) == 2.0
    assert sim.ff._feedforward_ratio(mid, 1.0) == 0.5


@pytest.mark.asyncio
async def test_feedforward_ratio_is_one_for_bad_model_values(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk(), feedforward=True)
    mid = sim.clock.now()

    for bad in (0.0, -1.0, float("nan"), float("inf")):
        monkeypatch.setattr(sim.ff, "_eval_function", lambda t, bad=bad: (0.0, bad))
        assert sim.ff._feedforward_ratio(mid, 1.0) == 1.0


@pytest.mark.asyncio
async def test_feedforward_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())

    assert sim.ff._feedforward_ratio(sim.clock.now(), 1.0) == 1.0


@pytest.mark.asyncio
async def test_feedforward_includes_the_sleep_between_test_frames(monkeypatch: pytest.MonkeyPatch) -> None:
    # after the sleep the sky is darker, so the next test frame is closer to the target with the feedforward
    off = make_sim(monkeypatch, dusk())
    await off.run(count=3, max_steps=100)
    on = make_sim(monkeypatch, dusk(), feedforward=True)
    await on.run(count=3, max_steps=100)

    def deviation(sim: Sim) -> float:
        return abs(sim.test_frames[-1].median - 30000.0)

    assert deviation(on) < deviation(off) / 3.0


# ── phase 3: adaptive sleep and model-based exit ────────────────────────────


def in_window(sim: Sim) -> bool:
    return all(sim.ff._min_exptime <= f.exptime <= sim.ff._max_exptime for f in sim.flat_frames)


def test_adaptive_sleep_is_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError):
        make_sim(monkeypatch, dusk(), adaptive_sleep="always")


@pytest.mark.asyncio
async def test_model_five_times_too_long_needs_few_test_frames_and_sleeps_longer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sim = make_sim(monkeypatch, dusk(), model_scale=5.0)

    states = await sim.run(count=3)

    assert states[-1] == State.FINISHED
    assert len(sim.test_frames) <= 12
    assert max(sim.sleeps) > 10.0
    assert max(sim.sleeps) <= FlatFielder.MAX_SLEEP
    assert in_window(sim)


@pytest.mark.asyncio
async def test_adaptive_sleep_off_sleeps_ten_seconds_every_time(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk(), model_scale=5.0, adaptive_sleep="off")

    await sim.run(count=3)

    assert set(sim.sleeps) == {10.0}
    assert len(sim.test_frames) > 12


@pytest.mark.asyncio
async def test_adaptive_sleep_dusk_leaves_dawn_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dawn())

    await sim.run(count=3)

    assert set(sim.sleeps) == {10.0}


@pytest.mark.asyncio
async def test_adaptive_sleep_both_works_at_dawn(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dawn(), adaptive_sleep="both")

    states = await sim.run(count=3)

    assert states[-1] == State.FINISHED
    assert sim.ff.image_count == 3
    assert max(sim.sleeps) > 10.0
    assert in_window(sim)


@pytest.mark.asyncio
@pytest.mark.parametrize("scale", [5.0, 0.2])
@pytest.mark.parametrize("make_sky", [dusk, dawn])
async def test_wrong_model_ends_with_all_flats_in_the_window(
    monkeypatch: pytest.MonkeyPatch, scale: float, make_sky: object
) -> None:
    sim = make_sim(monkeypatch, make_sky(), model_scale=scale, adaptive_sleep="both")  # type: ignore[operator]

    states = await sim.run(count=3, max_steps=400)

    assert states[-1] == State.FINISHED
    assert in_window(sim)


@pytest.mark.asyncio
async def test_cloud_dip_does_not_make_it_sleep_through_the_window(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk(dip=(200.0, 400.0, 2.0)))

    states = await sim.run(count=3, max_steps=400)

    assert states[-1] == State.FINISHED
    assert sim.ff.image_count == 3
    assert in_window(sim)


@pytest.mark.asyncio
@pytest.mark.parametrize("make_sky", [dusk, dawn])
@pytest.mark.parametrize("mode", ["saturated", "dark"])
async def test_constant_bad_frames_end_the_run(monkeypatch: pytest.MonkeyPatch, make_sky: object, mode: str) -> None:
    sim = make_sim(monkeypatch, make_sky(), adaptive_sleep="both")  # type: ignore[operator]
    setattr(sim.camera, mode, True)

    states = await sim.run(count=3, max_steps=600)

    assert states[-1] == State.FINISHED
    assert sim.ff.image_count == 0
    assert in_window(sim)


@pytest.mark.asyncio
async def test_dark_frames_in_running_end_after_a_number_in_a_row(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())
    sim.camera.dark = True

    states = await sim.run(count=3, max_steps=600)

    assert states[-1] == State.FINISHED
    assert len(sim.flat_frames) == FlatFielder.MAX_BAD_FRAMES


@pytest.mark.asyncio
async def test_a_good_frame_resets_the_count_of_bad_frames(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())
    sim.ff._bad_frames = FlatFielder.MAX_BAD_FRAMES - 1

    states = await sim.run(count=3)

    assert states[-1] == State.FINISHED
    assert sim.ff.image_count == 3


@pytest.mark.asyncio
async def test_prior_is_calibrated_by_a_valid_frame_only(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk(), model_scale=5.0)
    mid = sim.clock.now()

    # valid frame at half the target: the optimal exposure time is about twice the one used
    sim.ff._median = 15100.0
    sim.ff._bias_level = 100.0
    sim.ff._update_prior(mid, 1.0)
    model = sim.ff._eval_function(mid)[1]
    assert sim.ff._k == pytest.approx(1.0 * (30000.0 - 100.0) / (15100.0 - 100.0) / model, rel=1e-6)

    # no signal: k stays
    before = sim.ff._k
    sim.ff._median = 100.0
    sim.ff._update_prior(mid, 1.0)
    assert sim.ff._k == before


@pytest.mark.asyncio
async def test_prior_is_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())
    sim.ff._bias_level = 0.0
    sim.ff._median = 1e9

    sim.ff._update_prior(sim.clock.now(), 1.0)

    assert sim.ff._k == FlatFielder.PRIOR_LIMITS[0]


@pytest.mark.asyncio
async def test_sleep_time_is_half_the_time_to_the_window_and_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())
    ff = sim.ff
    ff._twilight = FlatFielder.Twilight.DUSK

    # far before the window: capped
    assert ff._sleep_time() == FlatFielder.MAX_SLEEP

    # window predicted in about 60 s (exposure time rises by exp(0.9 * 0.2 / 60 * 60) = 1.2 per minute)
    ff._k = 0.5 / sim.sky.optimal_exptime(60.0)
    assert ff._sleep_time() == pytest.approx(30.0, abs=1.0)

    # inside the window already: minimum
    ff._k = 1000.0
    assert ff._sleep_time() == FlatFielder.SLEEP


@pytest.mark.asyncio
async def test_past_window_needs_the_margin(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk())
    ff = sim.ff
    ff._twilight = FlatFielder.Twilight.DUSK
    now_model = sim.sky.optimal_exptime(0.0)

    ff._k = 3.9 * ff._max_exptime / now_model
    assert not ff._past_window()
    ff._k = 4.1 * ff._max_exptime / now_model
    assert ff._past_window()


@pytest.mark.asyncio
async def test_past_window_at_dawn_is_below_a_quarter_of_min(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dawn(), adaptive_sleep="both")
    ff = sim.ff
    ff._twilight = FlatFielder.Twilight.DAWN
    now_model = sim.sky.optimal_exptime(0.0)

    ff._k = 0.26 * ff._min_exptime / now_model
    assert not ff._past_window()
    ff._k = 0.24 * ff._min_exptime / now_model
    assert ff._past_window()


@pytest.mark.asyncio
async def test_abort_ends_a_long_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = make_sim(monkeypatch, dusk(), model_scale=5.0)
    await sim.run(count=3, max_steps=3)
    await sim.ff.abort()
    slept = len(sim.sleeps)

    await sim.ff("telescope", "camera", count=3, binning=(1, 1))

    assert len(sim.sleeps) == slept
