from __future__ import annotations

import numpy as np
from scipy.optimize import curve_fit


def fit_hyperbola(
    x_arr: list[float], y_arr: list[float], y_err: list[float], absolute_sigma: bool = True
) -> tuple[float, float]:
    """Fit a hyperbola

    Args:
        x_arr: X data
        y_arr: Y data
        y_err: Y errors
        absolute_sigma: If True, y_err are absolute errors. If False, they are only relative weights and the
            covariance is scaled to the scatter around the fit.

    Returns:
        Minimum of hyperbola and its uncertainty
    """

    # initial guess
    ic = np.argmin(y_arr)
    ix = np.argmax(y_arr)
    b = y_arr[ic]
    c = x_arr[ic]
    x = x_arr[ix]
    slope = np.abs((y_arr[ic] - y_arr[ix]) / (c - x))
    a = b / slope

    # init
    p0 = [a, b, c]

    # fit
    #
    # With absolute_sigma=True, the variance only reflects the errors passed in via y_err. Use False if those
    # errors don't describe the real scatter of the points: curve_fit then rescales the covariance so that the
    # reduced chi-square equals 1.
    coeffs, cov = curve_fit(
        lambda xx, aa, bb, cc: bb * np.sqrt((xx - cc) ** 2 / aa**2 + 1.0),
        x_arr,
        y_arr,
        sigma=y_err,
        p0=p0,
        absolute_sigma=absolute_sigma,
    )

    # return result
    return coeffs[2], cov[2][2]
