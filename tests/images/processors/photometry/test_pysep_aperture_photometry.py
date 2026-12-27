import numpy as np
import pytest
from astropy.table import QTable

from pyobs.images import Image
from pyobs.images.processors.calibration._ccddata_calibrator import _CCDDataCalibrator
from pyobs.images.processors.photometry._sep_aperture_photometry import _SepAperturePhotometry


@pytest.fixture()
def test_catalog():
    catalog = QTable({"x": [40], "y": [40], "a": [10], "b": [5], "kronrad": [5]})
    return catalog


@pytest.mark.asyncio
async def test_call_const(test_catalog):
    const_test_image = Image(data=np.ones((100, 100)), catalog=test_catalog)
    photometry = _SepAperturePhotometry()
    const_test_image.header["CD1_1"] = 1 / (2.5 * 3600)

    photometry.set_data(const_test_image)
    photometry(5)

    # Test background is 1.0
    np.testing.assert_almost_equal(photometry.catalog["background"][0], 1.0, 14)

    # Test flux is 0.0
    assert abs(photometry.catalog["fluxaper5"][0] - 0.0) < 1e-13
    assert abs(photometry.catalog["fluxerr5"][0] - 0.0) < 1e-13


@pytest.mark.asyncio
async def test_call_single_peak(test_catalog):
    data = np.zeros((100, 100))
    data[39][39] = 100
    const_test_image = Image(data=data, catalog=test_catalog)
    photometry = _SepAperturePhotometry()
    const_test_image.header["CD1_1"] = 1 / (2.5 * 3600)
    photometry.set_data(const_test_image)
    photometry(5)

    # Test background is 0.0
    np.testing.assert_almost_equal(photometry.catalog["background"][0], 0.0, 14)

    # Test flux is 100.0
    assert abs(photometry.catalog["fluxaper5"][0] - 100.0) < 1e-13
    assert abs(photometry.catalog["fluxerr5"][0] - 0.0) < 1e-13


def test_flux_error_matches_scatter_of_calibrated_images():
    """The flux error must be the real scatter of the flux, for faint and bright stars, whatever the bias level."""
    gain, readnoise, bias_level, sky = 1.5, 8.0, 1000.0, 50.0
    rng = np.random.default_rng(1)
    pos = np.arange(25.0, 200.0, 25.0)
    x, y = (p.ravel() for p in np.meshgrid(pos, pos))
    bright = np.arange(len(x)) % 2 == 0
    yy, xx = np.mgrid[:200, :200] + 1.0
    stars = np.full((200, 200), sky)
    for xi, yi, flux in zip(x, y, np.where(bright, 50000.0, 1000.0)):
        stars += flux * np.exp(-((xx - xi) ** 2 + (yy - yi) ** 2) / 2 / 2.0**2) / (2 * np.pi * 2.0**2)

    def image(data):
        img = Image(data.astype(np.float32))
        img.header["DET-GAIN"], img.header["DET-RON"], img.header["EXPTIME"] = gain, readnoise, 10.0
        img.header["CD1_1"] = 1 / 3600
        return img

    fluxes, errors = [], []
    for _ in range(40):
        electrons = rng.poisson(stars) + rng.normal(0, readnoise, stars.shape)
        raw = image(np.round(electrons / gain + bias_level))
        calibrated = _CCDDataCalibrator(raw, bias=image(np.full(stars.shape, bias_level)))()
        calibrated.catalog = QTable(
            {"x": x, "y": y, "a": np.full(len(x), 2.0), "b": np.full(len(x), 2.0), "kronrad": np.full(len(x), 1.5)}
        )
        photometry = _SepAperturePhotometry()
        photometry.set_data(calibrated)
        photometry(12)
        fluxes.append(photometry.catalog["fluxaper12"])
        errors.append(photometry.catalog["fluxerr12"])

    scatter = np.std(fluxes, axis=0, ddof=1)
    error = np.mean(errors, axis=0)
    for stars_of_kind in (bright, ~bright):
        true = np.sqrt(np.mean(scatter[stars_of_kind] ** 2))
        assert np.mean(error[stars_of_kind]) == pytest.approx(true, rel=0.1)


@pytest.mark.parametrize("uncertainty,expected", [(None, 1.5), (np.ones((100, 100)), None)])
def test_gain_only_without_uncertainty(test_catalog, uncertainty, expected):
    image = Image(data=np.ones((100, 100)), catalog=test_catalog, uncertainty=uncertainty)
    image.header["DET-GAIN"] = 1.5

    photometry = _SepAperturePhotometry()
    photometry.set_data(image)

    assert photometry._gain == expected
