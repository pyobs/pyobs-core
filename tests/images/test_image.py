import io
from copy import copy

import astropy.nddata
import astropy.table
import numpy as np
import PIL.Image
import pytest
from astropy.io import fits
from astropy.io.fits import table_to_hdu

import pyobs
from pyobs.images import Image

pytest_plugins = ("pytest_mock",)


def assert_array_equal_or_none(check_value, value):
    if check_value is None:
        assert value is None
    else:
        np.testing.assert_array_equal(value, check_value)


def assert_equal_image_params(image, data=None, mask=None, uncertainty=None, catalog=None, raw=None, meta={}):
    assert_array_equal_or_none(data, image.safe_data)
    assert_array_equal_or_none(mask, image.safe_mask)
    assert_array_equal_or_none(uncertainty, image.safe_uncertainty)

    if catalog is None:
        assert image.safe_catalog is None
    else:
        assert_array_equal_or_none(catalog.as_array(), image.catalog.as_array())
    assert_array_equal_or_none(raw, image.safe_raw)
    assert image.meta == meta


def assert_equal_image(image, other):
    assert_equal_image_params(
        image,
        other.safe_data,
        other.safe_mask,
        other.safe_uncertainty,
        other.safe_catalog,
        other.safe_raw,
        other.meta,
    )


@pytest.fixture()
def mock_image():
    return np.ones((4, 4))


def test_init_default():
    image = Image()

    assert_equal_image_params(image)
    assert image.header == fits.Header()


def test_init_values(mock_image):
    header = fits.Header()
    header["test"] = 1
    mask = np.zeros((4, 4))
    uncertainties = np.zeros((4, 4))
    catalog = astropy.table.Table(np.array([1]))
    raw = copy(mock_image)
    meta = {"test": 1}

    image = Image(mock_image, header, mask, uncertainties, catalog, raw, meta)

    assert_equal_image_params(image, mock_image, mask, uncertainties, catalog, raw, meta)

    assert isinstance(image.header, fits.Header)
    assert image.header["test"] == 1
    assert image.header["NAXIS1"] == 4
    assert image.header["NAXIS2"] == 4


def test_from_bytes(mocker, mock_image):
    hdu = fits.PrimaryHDU(mock_image)
    hdul = fits.HDUList([hdu])

    mocker.patch("pyobs.images.Image._from_hdu_list", return_value=Image(mock_image))

    byte_fits = io.BytesIO()
    hdul.writeto(fileobj=byte_fits)

    image = Image.from_bytes(byte_fits.getvalue())

    pyobs.images.Image._from_hdu_list.assert_called_once()
    np.testing.assert_array_equal(image.data, mock_image)


def test_from_file(mocker, mock_image):
    hdu = fits.PrimaryHDU(mock_image)
    hdul = fits.HDUList([hdu])

    mocker.patch("pyobs.images.Image._from_hdu_list", return_value=Image(mock_image))
    mocker.patch("astropy.io.fits.open", return_value=hdul)

    image = Image.from_file("test.fits")

    astropy.io.fits.open.assert_called_once_with("test.fits", memmap=False, lazy_load_hdus=False)
    pyobs.images.Image._from_hdu_list.assert_called_once_with(hdul)
    np.testing.assert_array_equal(image.data, mock_image)


def test_from_ccddata_w_values(mock_image):
    header = fits.Header()
    header["test"] = 1
    mask = np.zeros((4, 4))
    uncertainties = np.zeros((4, 4))
    ccd_data = astropy.nddata.CCDData(data=mock_image, header=header, mask=mask, uncertainty=uncertainties, unit="adu")

    image = Image.from_ccddata(ccd_data)

    assert_equal_image_params(image, mock_image, mask, uncertainties)
    assert image.header["test"] == 1


def test_from_ccddata_non_values(mock_image):
    header = fits.Header()
    header["test"] = 1

    ccd_data = astropy.nddata.CCDData(data=mock_image, header=header, unit="adu")

    image = Image.from_ccddata(ccd_data)
    assert_equal_image_params(image, mock_image)


def test_from_ndarray_builds_header_and_preserves_dtype():
    data = np.arange(6, dtype="<u2").reshape(2, 3)
    meta = {
        "NAXIS1": 3,
        "NAXIS2": 2,
        "DTYPE": "<u2",
        "DATE-OBS": "2026-08-11T22:04:11.123456",
        "IMAGETYP": "object",
    }

    image = Image.from_ndarray(data, meta)

    np.testing.assert_array_equal(image.data, data)
    assert image.data.dtype == np.dtype("<u2")
    assert image.header["DATE-OBS"] == "2026-08-11T22:04:11.123456"
    assert image.header["IMAGETYP"] == "object"
    assert image.header["NAXIS1"] == 3
    assert image.header["NAXIS2"] == 2


def test_from_ndarray_skips_dtype_key():
    data = np.zeros((2, 2), dtype=np.float32)
    meta = {"DTYPE": "<f4", "DATE-OBS": "2026-01-01T00:00:00"}

    image = Image.from_ndarray(data, meta)

    assert "DTYPE" not in image.header
    assert image.header["DATE-OBS"] == "2026-01-01T00:00:00"


def test__from_hdu_list_no_hdu():
    hdu = fits.PrimaryHDU(None)
    img_hdu = fits.ImageHDU(None)
    hdul = fits.HDUList([hdu])

    with pytest.raises(ValueError):
        Image._from_hdu_list(hdul)

    with pytest.raises(ValueError):
        Image._from_hdu_list(fits.HDUList())

    img_hdu.name = "NOT_SCI"

    with pytest.raises(ValueError):
        Image._from_hdu_list(fits.HDUList(img_hdu))

    hdu.name = "SCI"

    with pytest.raises(ValueError):
        Image._from_hdu_list(hdul)


def test__from_hdu_list_w_optionals(mock_image):
    hdu = fits.PrimaryHDU(mock_image)

    mask = fits.ImageHDU(np.zeros((4, 4)).astype(np.uint8))
    mask.name = "MASK"
    uncert = fits.ImageHDU(np.zeros((4, 4)).astype(np.uint8))
    uncert.name = "UNCERT"
    cat = table_to_hdu(astropy.table.Table(np.array([1])))
    cat.name = "CAT"
    raw = fits.ImageHDU(copy(mock_image).astype(np.uint8))
    raw.name = "RAW"

    hdul = fits.HDUList([hdu, mask, uncert, cat, raw])

    image = Image._from_hdu_list(hdul)

    np.testing.assert_array_equal(hdul["MASK"].data, image.mask)
    np.testing.assert_array_equal(hdul["UNCERT"].data, image.uncertainty)
    np.testing.assert_array_equal(hdul["CAT"].data, image.catalog.as_array())
    np.testing.assert_array_equal(mock_image, image.raw)


def test__from_hdu_list_non_optionals(mock_image):
    hdu = fits.PrimaryHDU(mock_image)
    hdul = fits.HDUList([hdu])

    image = Image._from_hdu_list(hdul)

    assert_equal_image_params(image, mock_image)
    assert image.header == hdu.header


def test_unit_w_value():
    header = fits.Header({"BUNIT": "TEST"})

    image = Image(header=header)
    assert image.unit == "test"


def test_unit_non_value():
    header = fits.Header({})

    image = Image(header=header)
    assert image.unit == "adu"


def test__deepcopy__(mocker):
    image = Image()
    mocker.patch("pyobs.images.Image.copy", return_value=image)

    assert image.__deepcopy__() == image
    pyobs.images.Image.copy.assert_called_once()


def test_copy(mock_image):
    header = fits.Header()
    header["test"] = 1
    mask = np.zeros((4, 4))
    uncertainties = np.zeros((4, 4))
    catalog = astropy.table.Table(np.array([1]))
    raw = copy(mock_image)
    meta = {"test": 1}

    original_image = Image(mock_image, header, mask, uncertainties, catalog, raw, meta)
    image = original_image.copy()

    assert_equal_image(image, original_image)

    assert isinstance(image.header, fits.Header)
    assert image.header["test"] == 1


def test__truediv__invalid(mock_image):
    other_image = Image()
    image = Image(mock_image)

    with pytest.raises(ValueError):
        image / other_image

    with pytest.raises(ValueError):
        other_image / other_image

    with pytest.raises(ValueError):
        other_image / image


def test__truediv__valid(mock_image):
    image = Image(mock_image * 4)
    other_image = Image(mock_image * 2)

    div_image = image / other_image

    np.testing.assert_array_equal(div_image.data, mock_image * 2)


def test_writeto_non_value(mock_image):
    """
    Testing against from bytes.
    Header value is not tested, because a valid header is needed.
    """
    byte_fits = io.BytesIO()
    original_image = Image(mock_image)
    original_image.writeto(byte_fits)

    image = Image.from_bytes(byte_fits.getvalue())

    assert_equal_image(image, original_image)


def test_writeto_w_value(mock_image):
    mask = np.zeros((4, 4))
    uncertainties = np.zeros((4, 4))
    catalog = astropy.table.Table(np.array([1]))
    raw = copy(mock_image)

    byte_fits = io.BytesIO()
    original_image = Image(mock_image, mask=mask, uncertainty=uncertainties, catalog=catalog, raw=raw)
    original_image.writeto(byte_fits)

    image = Image.from_bytes(byte_fits.getvalue())

    assert_equal_image(image, original_image)


def test_to_bytes(mock_image):
    mask = np.zeros((4, 4))
    uncertainties = np.zeros((4, 4))
    catalog = astropy.table.Table(np.array([1]))
    raw = copy(mock_image)

    original_image = Image(mock_image, mask=mask, uncertainty=uncertainties, catalog=catalog, raw=raw)
    byte_fits = original_image.to_bytes()

    image = Image.from_bytes(byte_fits)
    assert_equal_image(image, original_image)


def test_write_catalog_value(mocker):
    # patch where it's used (pyobs.images.image imports table_to_hdu by name),
    # not where it's defined -- astropy.io.fits.convenience.table_to_hdu would
    # never actually be called through that already-bound reference
    mock_table_to_hdu = mocker.patch("pyobs.images.image.table_to_hdu")
    catalog = astropy.table.Table(np.array([1]))
    image = Image(catalog=catalog)

    image.write_catalog("test.fits")

    mock_table_to_hdu.assert_called_once_with(catalog)
    mock_table_to_hdu.return_value.writeto.assert_called_once_with("test.fits")


def test_write_catalog_non_value(mocker):
    mock_table_to_hdu = mocker.patch("pyobs.images.image.table_to_hdu")

    image = Image()
    image.write_catalog("test.fits")

    mock_table_to_hdu.assert_not_called()


def test_to_ccddata(mock_image):
    mask = np.zeros((4, 4))
    uncertainties = np.zeros((4, 4))

    original_image = Image(mock_image, mask=mask, uncertainty=uncertainties)
    ccd_data = original_image.to_ccddata()
    image = Image.from_ccddata(ccd_data)

    assert_equal_image(image, original_image)


def test_trim_no_trimsec(mock_image):
    original_image = Image(mock_image)
    image = original_image.trim()

    assert_equal_image(image, original_image)


def test_trim_with_trimsec():
    data = np.arange(16, dtype=float).reshape(4, 4)
    mask = np.arange(16, dtype=float).reshape(4, 4)
    uncertainty = np.arange(16, dtype=float).reshape(4, 4)
    header = fits.Header()
    header["TRIMSEC"] = "[2:4,2:4]"
    header["DATASEC"] = "[2:4,2:4]"
    header["BIASSEC"] = "[1:1,1:4]"
    header["CRPIX1"] = 3.0
    header["CRPIX2"] = 3.0

    image = Image(data, header, mask, uncertainty).trim()

    np.testing.assert_array_equal(image.data, data[1:4, 1:4])
    np.testing.assert_array_equal(image.mask, mask[1:4, 1:4])
    np.testing.assert_array_equal(image.uncertainty, uncertainty[1:4, 1:4])

    assert "TRIMSEC" not in image.header
    assert "DATASEC" not in image.header
    assert "BIASSEC" not in image.header
    assert image.header["CRPIX1"] == 2.0
    assert image.header["CRPIX2"] == 2.0
    assert image.header["NAXIS1"] == 3
    assert image.header["NAXIS2"] == 3


def test_trim_without_crpix():
    data = np.arange(16, dtype=float).reshape(4, 4)
    header = fits.Header()
    header["TRIMSEC"] = "[2:4,2:4]"

    image = Image(data, header).trim()

    assert "CRPIX1" not in image.header
    assert "CRPIX2" not in image.header


def test_trim_idempotent():
    data = np.arange(16, dtype=float).reshape(4, 4)
    header = fits.Header()
    header["TRIMSEC"] = "[2:4,2:4]"

    once = Image(data, header).trim()
    twice = once.trim()

    np.testing.assert_array_equal(once.data, twice.data)
    assert "TRIMSEC" not in twice.header


def test_trim_preserves_raw_and_meta(mock_image):
    raw = copy(mock_image)
    meta = {"test": 1}

    original_image = Image(mock_image, raw=raw, meta=meta)
    image = original_image.trim()

    np.testing.assert_array_equal(image.raw, raw)
    assert image.meta == meta


def test_trim_invalid_trimsec(mock_image):
    header = fits.Header()
    header["TRIMSEC"] = "INVALID"

    image = Image(mock_image, header)

    with pytest.raises(ValueError):
        image.trim()


def test_trim_with_catalog_raises(mock_image):
    catalog = astropy.table.Table(np.array([1]))
    image = Image(mock_image, catalog=catalog)

    with pytest.raises(ValueError):
        image.trim()


def test_format_filename():
    def formatter(_):
        return 1

    image = Image()

    assert "1" == image.format_filename(formatter)
    assert image.header["FNAME"] == 1


def test_pixel_scale():
    header = fits.Header()

    image = Image(header=header)
    assert image.pixel_scale is None

    image.header["CD1_1"] = 1.0
    assert image.pixel_scale == 3600.0

    image.header["CDELT1"] = 1.0
    assert image.pixel_scale == 3600.0


def test_to_jpeg_no_data():
    image = Image()

    with pytest.raises(ValueError):
        image.to_jpeg()


def test_to_jpeg_w_data(mocker, mock_image):
    image = Image(mock_image)

    spy = mocker.spy(PIL.Image, "fromarray")

    jpeg_image = image.to_jpeg()
    assert isinstance(jpeg_image, bytes)

    data = (0 * mock_image).astype(np.uint8)

    np.testing.assert_array_equal(spy.spy_return, data)


def test_to_jpeg_w_vmin(mocker, mock_image):
    image = Image(mock_image)

    spy = mocker.spy(PIL.Image, "fromarray")

    jpeg_image = image.to_jpeg(0.5, 1.5)
    assert isinstance(jpeg_image, bytes)

    data = (255 / 2 * mock_image + 0.5).astype(np.uint8)

    np.testing.assert_array_equal(spy.spy_return, data)


def test_to_jpeg_color():
    data = np.zeros((3, 60, 80), dtype=np.uint16)
    data[0, 30:] = 1000
    jpeg_image = Image(data).to_jpeg()

    im = PIL.Image.open(io.BytesIO(jpeg_image))
    assert im.format == "JPEG"
    arr = np.asarray(im)
    assert arr.shape == (60, 80, 3)


def test_to_jpeg_nan(recwarn):
    data = np.linspace(0.0, 100.0, 400, dtype=np.float32).reshape(20, 20)
    data[0, 0] = np.nan
    data[0, 1] = np.inf
    jpeg_image = Image(data).to_jpeg()

    im = PIL.Image.open(io.BytesIO(jpeg_image))
    assert im.format == "JPEG"
    assert np.asarray(im).shape == (20, 20)
    assert not [w for w in recwarn if issubclass(w.category, RuntimeWarning)]


def test_to_jpeg_full_size():
    data = np.zeros((900, 1000), dtype=np.uint16)
    jpeg_image = Image(data).to_jpeg()

    im = PIL.Image.open(io.BytesIO(jpeg_image))
    assert im.size == (1000, 900)


def test_set_meta():
    image = Image()
    data: int = 1

    image.set_meta(data)
    assert image.meta[int] == 1


def test_has_meta():
    image = Image()

    assert image.has_meta(int) is False

    image.meta[int] = 1
    assert image.has_meta(int) is True


def test_get_meta_valid():
    image = Image()
    image.meta[int] = 1

    assert image.get_meta(int) == 1


def test_get_meta_invalid():
    image = Image()

    with pytest.raises(ValueError):
        image.get_meta(int)


def test_get_meta_wrong_type():
    image = Image()
    image.meta[int] = 1.0

    with pytest.raises(ValueError):
        image.get_meta(int)


def test_get_meta_safe():
    image = Image()

    assert image.get_meta_safe(int, 0) == 0

    image.meta[int] = 1
    assert image.get_meta_safe(int, 0) == 1


def test_naxis_2d():
    data = np.ones((20, 30))
    image = Image(data)

    assert image.header["NAXIS1"] == 30
    assert image.header["NAXIS2"] == 20
    assert "NAXIS3" not in image.header


def test_naxis_3d():
    data = np.ones((5, 20, 30))
    image = Image(data)

    assert image.header["NAXIS1"] == 30
    assert image.header["NAXIS2"] == 20
    assert image.header["NAXIS3"] == 5


def test_writeto_header_without_naxis_cards():
    # Image() appends NAXISn to the end of a given header without NAXIS cards (#922)
    header = fits.Header({"FOO": 1})
    original_image = Image(np.ones((3, 4), dtype=np.float32), header=header)

    image = Image.from_bytes(original_image.to_bytes())

    assert image.header["NAXIS1"] == 4
    assert image.header["NAXIS2"] == 3
    assert image.header["FOO"] == 1


def test_writeto_stale_naxis3_after_collapsing_cube():
    # the data setter doesn't touch the header, so NAXIS3 of a cube survives collapsing it (#922)
    original_image = Image(np.ones((3, 4, 5), dtype=np.float32))
    original_image.data = original_image.data.mean(axis=0)

    image = Image.from_bytes(original_image.to_bytes())

    assert image.data.shape == (4, 5)
    assert "NAXIS3" not in image.header
    assert original_image.header["NAXIS3"] == 3  # in-memory header left alone


def test_is_color_cube_without_ctype3():
    data = np.ones((3, 20, 30))
    image = Image(data)

    assert image.is_color is True


def test_is_color_cube_with_ctype3_frame():
    data = np.ones((3, 20, 30))
    header = fits.Header({"CTYPE3": "FRAME"})
    image = Image(data, header)

    assert image.is_color is False


def test_frames_default_none():
    image = Image()
    assert image.safe_frames is None

    with pytest.raises(Exception):
        _ = image.frames


def test_frames_roundtrip_writeto_from_bytes():
    data = np.ones((3, 4, 4))
    frames = astropy.table.Table({"FRAME": [0, 1, 2], "DATE-OBS": ["a", "b", "c"], "EXPTIME": [1.0, 1.0, 1.0]})

    original_image = Image(data, frames=frames)
    byte_fits = io.BytesIO()
    original_image.writeto(byte_fits)

    image = Image.from_bytes(byte_fits.getvalue())

    np.testing.assert_array_equal(frames.as_array(), image.frames.as_array())


def test_frames_kept_in_copy():
    frames = astropy.table.Table({"FRAME": [0]})
    original_image = Image(np.ones((1, 4, 4)), frames=frames)

    image = original_image.copy()

    np.testing.assert_array_equal(frames.as_array(), image.frames.as_array())
