from __future__ import annotations

import numpy as np
import pytest

from pyobs.images import Image
from pyobs.utils.pipeline.frame_checks import (
    HistoryReference,
    compare_flats,
    compare_with_history,
    frame_level,
    group_outliers,
    outside_limits,
)


def test_frame_level_is_median() -> None:
    assert frame_level(Image(data=np.array([[1, 2], [3, 1000]]))) == 2.5


def test_outlier_in_constant_group() -> None:
    assert group_outliers([47] * 9 + [8079]) == [False] * 9 + [True]


def test_min_offset_keeps_small_deviations() -> None:
    # robust sigma is 0, so only the 20 ADU decide
    assert group_outliers([47] * 7 + [34, 67, 68, 26]) == [False] * 9 + [True, True]


def test_noisy_group_uses_sigma() -> None:
    # robust sigma is about 44 ADU, so 100 ADU off is normal here
    assert not any(group_outliers([0, 30, 60, 90, 160]))


def test_three_frames_and_even_split() -> None:
    assert group_outliers([47, 47, 500]) == [False, False, True]
    assert group_outliers([47, 47, 500, 500]) == [False] * 4


def test_outside_limits() -> None:
    assert outside_limits([4999, 5000, 28000, 50000, 50001], 5000, 50000) == [True, False, False, False, True]


# ── comparison with other nights ────────────────────────────────────────────


def refs(*levels: float, exptime: float | None = None) -> list[HistoryReference]:
    return [HistoryReference(f"2026-12-{23 + i}", level, exptime) for i, level in enumerate(levels)]


def test_raised_series_deviates() -> None:
    result = compare_with_history(25.7, "2026-12-21", refs(1, 5, 3, exptime=60.0), 10, exptime=60.0)

    assert result.deviates
    assert (result.reference, result.nights, result.scaled) == (3, 3, False)


@pytest.mark.parametrize("level, deviates", [(13.0, False), (13.1, True), (-7.1, True)])
def test_limit_is_inclusive_on_both_sides(level: float, deviates: bool) -> None:
    assert compare_with_history(level, "2026-12-21", refs(3, 3, 3), 10).deviates is deviates


def test_too_few_nights_and_own_night_is_not_used() -> None:
    references = refs(3, 3) + [HistoryReference("2026-12-21", 25.7)]

    result = compare_with_history(25.7, "2026-12-21", references, 10)

    assert result.reference is None and not result.deviates and result.nights == 2


def test_longer_darks_are_scaled_down() -> None:
    result = compare_with_history(25.7, "2026-12-21", refs(40, 40, 40, exptime=300.0), 10, exptime=60.0)

    assert (result.reference, result.scaled, result.deviates) == (8, True, True)


def test_shorter_darks_are_not_scaled_up() -> None:
    result = compare_with_history(40, "2026-12-21", refs(1, 1, 1, exptime=60.0), 10, exptime=300.0)

    assert result.reference is None


def test_reviewed_master_accepts_new_level() -> None:
    references = refs(3, 3, 3) + [HistoryReference("2026-12-22", 26, reviewed=True)]

    assert not compare_with_history(25.7, "2026-12-21", references, 10).deviates


# ── comparison of flats ─────────────────────────────────────────────────────


def flat_with(depth: float = 0.0, x: int = 700, y: int = 300, gradient: float = 0.0, seed: int = 0) -> np.ndarray:
    """1024x1024 flat with 1 % noise, an optional dust ring of the given depth in percent, and a gradient."""
    yy, xx = np.indices((1024, 1024))
    data = 1 + np.random.default_rng(seed).normal(0, 0.01, (1024, 1024)) + gradient * xx / 1024
    data[np.abs(np.hypot(xx - x, yy - y) - 30) < 10] *= 1 - depth / 100
    return data


def test_new_dust_is_found_at_its_position() -> None:
    result = compare_flats(flat_with(2.0, seed=1), flat_with(), 0.5, "old.fits")

    assert result.deviates and -2.1 < result.change < -1.0
    assert 20 < np.hypot(result.x - 700, result.y - 300) < 40
    assert "old.fits: DEVIATES" in str(result)


def test_same_dust_and_other_gradient_is_no_change() -> None:
    result = compare_flats(flat_with(2.0, gradient=0.1, seed=1), 3 * flat_with(2.0), 0.7)

    assert not result.deviates


def test_dust_that_is_gone_is_found_too() -> None:
    assert compare_flats(flat_with(seed=1), flat_with(2.0), 0.7).change > 0.7


def test_change_in_corner_is_reported_separately() -> None:
    result = compare_flats(flat_with(5.0, x=50, y=50, seed=1), flat_with(), 0.7)

    assert not result.deviates and result.corner_change < -2


def test_dead_pixels_and_uneven_shapes() -> None:
    new, old = flat_with(seed=1)[:1021, :777], flat_with()[:1021, :777]
    old[100:140, 100:140] = 0
    new[5, :] = np.nan

    assert np.isfinite(compare_flats(new, old, 0.7).change)


def test_flats_of_different_shape_raise() -> None:
    with pytest.raises(ValueError):
        compare_flats(np.ones((64, 64)), np.ones((32, 32)), 0.5)
