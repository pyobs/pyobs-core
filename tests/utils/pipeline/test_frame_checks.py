from __future__ import annotations

import numpy as np

from pyobs.images import Image
from pyobs.utils.pipeline.frame_checks import frame_level, group_outliers, outside_limits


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
