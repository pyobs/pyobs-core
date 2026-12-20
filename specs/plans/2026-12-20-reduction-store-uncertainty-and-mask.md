# Plan: Reduction flags `store_uncertainty` and `store_mask`

Status: proposed (2026-12-20). Issue: none yet.

Repos: pyobs-core (pyobs-pipeline: follow-up note only).

Facts are marked **[v]** (verified in code or by a test run, 2026-12-20) or **[i]** (inferred or reported, not checked).

## Summary

`Reduction(store_uncertainty: bool = False, store_mask: bool = False)`. Off (default): `UNCERT` / `MASK` respectively are
removed from every file `Reduction` stores (masters and calibrated science frames). `store_uncertainty` on: stored
again, including the master's stack scatter that #1211 dropped. `store_mask` on: the `MASK` extension is kept. Stripping happens only at store time, so pipeline steps (photometry) still see
the uncertainty.

## Context

- 2026-12-20 morning run on `mc`: masters uploaded, all 27 calibrated 1x1 frames failed with HTTP 413 (~150 MB
  uncompressed: float32 data + float32 UNCERT + uint8 MASK, nginx limit was 100M). Tim raised the limit to 300M. **[i]**
- `76f963c0` (#1211) hard-codes `combined.uncertainty = None` in `Pipeline._combine_calib_images`
  (`pyobs/utils/pipeline/pipeline.py:92`). **[v]**

## Findings

- **Calibrated frames get UNCERT from `ccdproc.ccd_process(error=True)`** **[v]**
  (`pyobs/images/processors/calibration/_ccddata_calibrator.py`); `Image.writeto` (`pyobs/images/image.py:389-398`)
  writes `MASK` (as uint8) and `UNCERT` whenever the arrays are set.
- **Calibrated frames also get a MASK, and it comes from the masters** **[v]**. Test run with a synthetic frame: no
  master gives mask `None`; a master flat or bias (which carries an all-False bool `MASK` out of `ccdproc.combine`)
  gives a bool mask on the result via ccdproc arithmetic. `bad_pixel_mask=None` is passed, so the raw frame is not the
  source. So today's 1x1 calibrated file has data + UNCERT + MASK.
- **A master's MASK carries no information** **[v]**. Test run: stack of 5 frames with one 1e5 outlier, sigma-clipped:
  the master mask is all False (`sum == 0`). ccdproc only masks pixels rejected in all frames. Sigma-clipped single
  values are not recorded. Dropping the master MASK loses nothing. Dropping the stack-scatter UNCERT loses only the
  scatter.
- **Master `UNCERT` is not read by anything today, but it would be if stored** **[v/i]**. `Calibration` converts masters
  with `to_ccddata()`, and ccdproc propagates a master's uncertainty into the science uncertainty (quadrature). The
  scatter is `np.ma.std` of the stack (`combine_uncertainty_function=np.ma.std`), not the error of the mean, so it
  overstates by ~sqrt(N) and would inflate the science `UNCERT`, mainly in the read-noise term. The plan therefore
  stores the error of the mean instead (design point 2).
- **Masters are cached in memory and reused for calibration in the same run** **[v]**
  (`ReductionBase._master_frames`, `reduction.py:179,196,274`). The strip step must not modify the cached object.
- **Photometry reads the uncertainty** **[v]** (`_sep_aperture_photometry.py` passes `err=image.safe_uncertainty`), so
  nothing may be stripped inside `Calibration`.
- **Where the uploads are** **[v]**: `Reduction._store_master_calib` (`reduction.py:100-125`, local `writeto` or
  `upload_frames`) and `Reduction._calib_data` (`reduction.py:315-322`).
- **Config path needs no pyobs-pipeline code change** **[v]**: `period_config` keys go straight into the `Reduction`
  config (`reduction/tasks.py::build_reduction_config`), and `Pipeline` only gets `steps`. Putting the flag on
  `Pipeline` would not reach it.
- **Image API** **[v]**: `Image.mask` and `Image.uncertainty` have setters accepting `None`; `safe_mask` and
  `safe_uncertainty` are the non-raising getters. `Image.copy()` does not copy the data array but copies mask and
  uncertainty.

## Design

1. `Pipeline._combine_calib_images(..., keep_uncertainty: bool = False)`: only `combined.uncertainty = None` when
   `keep_uncertainty` is False. Update the comment (point to the flag).
2. Master uncertainty is the error of the mean, not the stack scatter: replace `np.ma.std` by a function returning
   `np.ma.std(arr, axis) / np.sqrt(arr.count(axis))` (`count` = unclipped, unmasked frames per pixel, so sigma-clipped
   pixels use their real N). For `method="median"` (flats) multiply by 1.253 (asymptotic error of a median of normal
   data) **[i]**, or document it as the mean's error; decide when implementing, the difference is a constant factor.
   The existing normalisation division (`combined.divide(median)`) already scales the uncertainty. Only built when
   `keep_uncertainty` is True (skips the std computation otherwise, saves time and memory).
3. `Pipeline.create_master_bias/dark/flat(..., keep_uncertainty: bool = False)`, passed through
   `_combine_calib_images_async`. Default False keeps `Pipeline` callers unchanged.
4. `Reduction.__init__(..., store_uncertainty: bool = False, store_mask: bool = False)` + docstring entries (what is stripped, that
   steps still see it, the upload size and the nginx dependency).
5. `Reduction` passes `keep_uncertainty=self._store_uncertainty` to the three `create_master_*` calls
   (`reduction.py:166,187,267`).
6. Private `Reduction._prepare_for_storage(image) -> Image`: returns `image` unchanged if both flags are on, else
   `image.copy()` with `uncertainty = None` if `store_uncertainty` is off and `mask = None` if `store_mask` is off. Copy (not in-place) because masters stay cached and are
   used for calibration. The copy costs one mask/uncertainty array copy per frame (tens of ms), negligible.
   Called in `_store_master_calib` before both the local write and the upload, and in `_calib_data` before both. Local
   output is stripped as well, so the flags mean the same everywhere.
7. No change to `Calibration`, `Image.writeto` or the archive classes.

### Decisions on the points raised

1. **Information loss, old masters.** Master MASK: no loss (see findings). Master UNCERT: only the stack scatter, which
   nothing used since #1211. An old master that still has UNCERT/MASK (pre-#1211) is read by `Calibration` as before,
   whatever the flag; the flag only controls what is written. With the flag off, the old master's uncertainty still
   propagates into the science UNCERT in memory, then is stripped (harmless, no change). With the flag on, a master
   without UNCERT just yields no scatter term. Recommendation: no special handling.
2. **Archive limit 100 MB with flag on.** A 4096x4096 master is ~151 MB and a calibrated 1x1 frame ~150 MB uncompressed,
   so both fail with 413 again. Recommendation: document in the docstring that the flag needs the archive's nginx
   `client_max_body_size` above ~160M (the production `mc` limit is 300M **[i]**, not checked from here). No
   automatic size check, no fallback (a failed upload is already logged and counted per frame).
3. **Docs.** `Reduction` docstring; `CHANGELOG.md` (new entry under Added, and a note under Changed that the default now
   strips UNCERT/MASK from calibrated frames); `docs/source/api/utils/pipeline.rst` only if it lists parameters (it
   uses autoclass, so probably nothing). `specs/design/combinestack.md` is about a different step (stack cubes), no
   change. No ADR (no real alternative that was rejected beyond Pipeline-vs-Reduction, covered above). Follow-up in
   pyobs-pipeline (not done here): add `store_uncertainty` and `store_mask` to the `period_config` help text in
   `reduction/forms.py:120`.
4. **Rollout.** pyobs-core minor release (new parameter, default behaviour of calibrated frames changes: files get
   smaller), released by Tim. Then rebuild the pyobs-pipeline worker image on `mc`. Until then the 300M limit carries
   the 150 MB frames. No `period_config` change needed unless flag on is wanted.

## Tests

Existing tests: `tests/utils/pipeline/test_pipeline.py:166-190` (`..._has_no_uncertainty`,
`..._file_has_no_uncert_extension`) keep passing for the default; add `keep_uncertainty=True` variants asserting
`safe_uncertainty is not None` and `UNCERT` in the written file.

New, `tests/utils/pipeline/test_reduction.py` (fake archive/pipeline as in the existing tests there):

- Default: stored master has no `UNCERT`/`MASK`; stored calibrated frame has neither, even though the pipeline result
  had both set. Check via a local `output` directory and the extension list, and via a fake archive for the upload path.
- Each flag on alone: only its extension is present; both on: both present, in master and calibrated frame.
- Strip does not mutate the cached master (`_master_frames` entry still has its mask) and does not mutate the frame the
  pipeline returned.
- `store_uncertainty` is passed to `create_master_bias/dark/flat` as `keep_uncertainty`; `store_mask` does not affect the combine.
- Master uncertainty with `keep_uncertainty=True`: for N identical-noise frames, `UNCERT` is about sigma/sqrt(N) (not
  sigma), a sigma-clipped pixel uses its reduced N, and `keep_uncertainty=False` still yields `None`.
- `Pipeline.calibrate` itself still returns an image with uncertainty (steps rely on it).

Checks: `uv run ruff check`, `uv run black --check`, `uv run pyrefly check`, `uv run pytest tests/utils/pipeline`.

## Production verification

After the new image is on `mc` and a night is re-run:

- `fitsverify`/`astropy.io.fits.info()` on one `-e01` file: expect `PRIMARY` only (plus `CAT` if the pipeline has
  photometry), no `MASK`, no `UNCERT`.
- Size: a 1x1 calibrated frame should be ~64 MB uncompressed and ~10-15 MB as fpack (vs ~150 MB / ~22 MB **[i]**,
  from today's run); masters ~84 MB uncompressed (4096x4096 float32 plus header).
- No 413 in the worker log with the nginx limit unchanged at 100M, once Tim wants to drop it back (his call).
- With flag on (optional): `UNCERT` and `MASK` present, upload succeeds at 300M.

## Open questions for Tim

Decided by Tim (2026-12-20): two flags (`store_uncertainty`, `store_mask`); strip for local `output` too; return the
nginx limit to 100M after deployment; minor release (2.46.0).

Nothing open. The sqrt(N) correction of the master uncertainty is part of this plan (design point 2).
