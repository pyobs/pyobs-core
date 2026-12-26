# Plan: automatic checks on raw calibration frames

Status: pyobs-core part implemented (2026-12-26), not released; pyobs-pipeline part open. Issue: none yet.

Repos: pyobs-core, pyobs-pipeline (pyobs-archive: no change).

Phase 2 of [2026-12-20-archive-frame-valid-flag.md](2026-12-20-archive-frame-valid-flag.md). Replaces the saturation and
too-few-counts checks proposed there.

Facts are marked **[v]** (verified in code or by a test run, 2026-12-26), **[m]** (measured on MONET/N by Tim's session,
not rechecked here) or **[i]** (inferred).

## Summary

Before combining raw bias, dark and flat frames, `Reduction` checks the median level of each frame. A bad frame is left out
of the master and set invalid in the archive right away, with a reason starting with `auto: `.

- bias, dark: median more than 5 robust sigma **and** more than 20 ADU away from the median of its group.
- flat: median outside a window configured per instrument. No window, no check.
- A valid frame that has a reason was reviewed by a human and is never flagged.

## Why it matters: the combine does not reject such a frame

Bias and dark masters are an average with a 5 sigma clip **[v]** (`Pipeline._combine_calib_images`). The outlier inflates
the standard deviation it is compared with, so a single one can only be clipped in a stack of 27 or more. Test run with one
frame at 8079 and the rest at 47 ADU (noise 3 ADU) **[v]**:

| Frames | 10 | 20 | 26 | 27 | 40 |
| --- | --- | --- | --- | --- | --- |
| Master level (ADU) | 850 | 449 | 356 | 47 | 47 |

So a frame like `monetn1m2-gf01-20261221-1474-d00` ruins a master dark of 10 frames. It did: `monetn1m2-gf01-20261221-dark-1x1`
has a median of 863 ADU **[v]** (checked in the archive), and it calibrated the 1x1 science of Dec 21 and Dec 23. Flats are normalised and combined
by median **[v]**, so they tolerate single bad frames better. Changing the clipping is a separate topic, not part of this plan.

## Data (MONET/N, kl4040, `gf01`, 16 bit)

All **[m]**, and all means (`DATAMEAN`), not medians:

| Type | Level (ADU) |
| --- | --- |
| bias | 1x1 16..19, 2x2 79..82 |
| dark, Dec 23 and 25 | 1x1 60s 18 and 22, 300s 53..58; 2x2 10s 75..79, 15s 76, 300s 139..147 |
| dark, Dec 21 | 2x2 10s 79..80, 15s 82..83; 1x1 60s (n=10): min 34, median 47, one frame 8079 |
| sky flat, Dec 21 to 25 | 27800..28340 in all filters and binnings |

Maximum pixels are useless: 65535 occurs in most dark series and in good flats, and `DET-SATU` is 72000.

## Decisions

### D1. Bias and dark: compare with the group

Group: the frames that go into one master, i.e. same night, instrument, binning and, for darks, exposure time group. Level:
`np.median` of the trimmed image (the combine trims, too), in ADU, no bias subtraction. About 0.15 s per 4096x4096 frame
**[v]**, run in an executor.

`sigma = 1.4826 * MAD`. Flag if `|level - median| > max(5 * sigma, 20 ADU)`, which is the same as requiring both.

- **20 ADU**: good series spread by 3 ADU or less, so this is at least 6 times the normal spread. It also keeps the
  34 ADU frame of Dec 21 (13 below the median), probably the least affected of that series **[i]**. A frame that just passes shifts a
  master of 10 by at most 2 ADU.
- **5 sigma**: only matters for noisy or drifting series, where 20 ADU alone would reject normal frames.
- **sigma = 0** is normal here, since medians of integer data are mostly whole numbers. Then the 20 ADU decide.
- **Both directions**: too low is a readout problem rather than light, but just as wrong.
- **Small groups**: no special rule. By construction at least half of a group is within 1 MAD, so the check can never
  flag more than half. With 3 frames it flags one only if the other two agree; a 2:2 split flags none.
- If `5 * sigma > 20 ADU`, log a warning that the series is inconsistent, whether or not frames were flagged.
- Darks without `EXPTIME` (the legacy group in `_create_master_darks`) are not checked, as they may mix exposure times.

### D2. Flats: absolute window per instrument, no default

`flat_limits: {"gf01": [5000, 50000]}`. 28000 ADU is a factor 5.6 above the lower and 1.8 below the upper limit.

No built-in window: with immediate invalidation, 5000..50000 would flag every flat of a 12 bit camera. An
instrument without a window gets one log line per run. Unlike D1, this check can flag a whole series, which is intended.

### D3. One switch: `flag_invalid_frames`, default true

False means report only: frames are checked, logged and shown in the pipeline, but stay in the master and in the archive.
Worth having for three cases: a new camera without known levels, a replay of old nights, and test runs. The last one
matters because flags go to the **input** archive, where the raws are, even if `output` is a local directory. A separate "off" is not needed, since report only changes
nothing.

### D4. Frames reviewed by a human

The archive already returns `invalid_reason` in the frame list, and setting a frame valid keeps the reason **[v]**.
pyobs-core does not expose it: it is only in the raw `PyobsArchiveFrameInfo.info` dict **[v]**. Add
`FrameInfo.invalid_reason: str = ""`, filled with `info.get("invalid_reason") or ""` (an old archive does not send it).

Lists contain only valid frames, so a non-empty reason means "reviewed". Such frames are used and count for the group
median, but are never flagged. This also allows protecting a frame in advance: set it valid with a reason.

### D5. `Archive.set_invalid(info, reason) -> bool`

- `Archive`: not abstract, does nothing and returns False, so `LocalArchive` and other subclasses need no change.
- `PyobsArchive`: POST `{"ids": [id], "valid": false, "reason": reason}` to `frames/validity/`, returns True. Anything but
  a 200, a connection error or a timeout raises `ArchiveError` with status and URL only. No CSRF token needed, since the view is a
  DRF view and we use token authentication **[v]**.
- One frame per call, because the reason holds its numbers: `auto: dark level 8079 ADU, group median 47 ADU`,
  `auto: flat level 61000 ADU, outside 5000..50000 ADU`. The archive allows 100 characters **[v]**.

If the call fails (403 not staff, 404 old archive, network): warn, still drop the frame from the run, go on. The run is
not marked as failed, but the pipeline page shows "not flagged in archive". The next rerun tries again.

### D6. Mapping images to frame infos

`download_frames()` skips files it cannot read **[v]**, so its result cannot be zipped with the infos. Download one by one,
`download_frames([info])`, and keep `(info, image)` pairs. `PyobsArchive` already downloads one after the other with
a session each **[v]**, so this costs nothing. Matching by `FNAME` would not work for `LocalArchive`, whose
`filename` is a full path **[v]**.

## Where it goes in `reduction.py`

New method `_download_checked(infos, image_type, instrument, binning, filter_name, exptime) -> list[Image]`: download pairs
(D6), check (D1, D2), flag (D5), report progress, return the images to combine. The checks themselves are plain functions
on a list of levels in a new `utils/pipeline/frame_checks.py`. The method replaces `download_frames` in two places:

- `_create_master_calib` (bias, flat), before the `len(images) < 3` and `min_flats` tests.
- `_create_master_darks`, per exposure time group, before the `min_darks_per_group` test.

The existing tests then handle "too few left": no master, and the next nearest one within 30 days is used. Flags stay
set. Frames in groups that are skipped before the download are not checked, nor are darks if no master bias exists.

**Stale master**: on a rerun with too few frames left, the master from the earlier run stays in the archive, valid, and is
found again. The pipeline does not touch it (no propagation, D6 of the old plan), but logs a warning whenever frames were
dropped and no master was made: check "Used in" of those frames and invalidate the old master by hand.

## Reruns

- Flagged frames are no longer listed, so they are neither downloaded nor reported again.
- The statistics then come from the remaining frames, so a rerun could flag another one. The 20 ADU limit bounds this.
- A master rebuilt from fewer frames replaces the old one. If that was invalid, the archive sets it valid again, since its
  inputs changed and are all valid **[v]** (`revalidate_rebuilt`).
- Relaxing a limit does not bring frames back. Set them valid in the archive, which also protects them (D4).

## pyobs-pipeline

- New event `RawFrameRejected` in pyobs-core (image type, instrument, binning, filter, exptime, filename, reason,
  `dropped`, `flagged`), added to `ProgressEvent` and exported. The current pipeline ignores unknown events **[v]**.
- `_ProgressCollector`: new list `rejected` in the progress JSON. No migration, but old rows lack the key.
- `period_detail.html`: a "Rejected raw frames" list with reason, in the template and in the JS poller, both of which render the
  progress. Mark entries that were only reported or not flagged in the archive.
- `period_config` is passed to `Reduction` as is **[v]**, so the new parameters need no code, only the help text in
  `forms.py`, the comment in `models.py` and the docs.

## What this does not catch

- **The open filter wheel flats**: auto-adjusted exposure times give normal counts. The known older bad case stays
  undetected.
- **A series that is bad as a whole**, like the raised 1x1 darks of Dec 21: only the 8079 frame is flagged, the rest at
  about 47 instead of 18..22 ADU still becomes a master dark. Needs phase 3.
- A series where half or more of the frames are bad, or that drifts strongly (large sigma).
- Anything that hardly moves the median: stars or clouds in flats, gradients, partial saturation, stripes.

Possible false alarm: the lists do not separate gain or readout modes **[v]**. A few frames in another mode would be flagged as
outliers **[i]**. They do not belong in that master, but are not bad.

## Steps

pyobs-core:

- [ ] `FrameInfo.invalid_reason`, `Archive.set_invalid`, `PyobsArchive.set_invalid`.
- [ ] `frame_checks.py`, `RawFrameRejected`, `Reduction._download_checked`.
- [ ] `Reduction` parameters: `flag_invalid_frames=True`, `flat_limits=None`, `level_max_sigma=5.0`,
      `level_min_offset=20.0`; reject windows with low >= high. Docstring, `CHANGELOG.md`.
- [ ] Tests, checks: 8079 among 47s, sigma 0, 3 frames, 2:2 split, too low, just inside both limits, flat window, flat
      without window, darks without `EXPTIME`.
- [ ] Tests, `Reduction`: frame left out of the master and flagged; reviewed frame kept; report only changes nothing;
      `ArchiveError` still drops the frame; unreadable download in the middle flags the right frame; too few left gives no
      master and a warning; events.
- [ ] Tests, `PyobsArchive`: request body, 403, 404, timeout, list with and without `invalid_reason`.

pyobs-pipeline:

- [ ] Raise the pin (`pyproject.toml`, now `>=2.51.1`) and `uv.lock`; collector, template, help text, docs, changelog, tests
      (including a progress row without `rejected`).

## Rollout

1. Tim releases pyobs-core (minor), then pyobs-pipeline with the raised pin. Redeploy web, worker and beat.
2. Bias and dark checks are active from then on, for every site and camera that pipeline reduces.
3. Only now add `flat_limits` to `period_config`. An older `Reduction` raises a `TypeError` on unknown parameters **[v]**, so every
   run would fail. For a rollback, remove it first.
4. Rerun Dec 21. Expected: `...-1474-d00` is flagged and the 1x1 60s master is rebuilt from 9 frames. Then rerun Dec 23,
   whose 1x1 science used the bad master.

Recommended before step 1: run Dec 21 to 25 with the new code, `flag_invalid_frames: false`, a local `output` and `calib_science: false`.
This writes nothing to the archive and shows the medians, which so far are assumed to be close to the means.

## Open questions

1. Is the pipeline's archive account staff? Uploading masters already requires staff **[v]** (`create_view`), so yes if input
   and output archive use the same token. They are configured separately. If not, flagging fails with 403 (D5).
2. Limits in the UI? They already are, as JSON in the `period_config` field of the pipeline form **[v]**. Are dedicated form
   fields needed? Recommended: no, not at first.
3. Which other cameras does the pipeline reduce, and do 20 ADU suit them? Only `gf01` was measured. If one does not fit,
   make `level_min_offset` per instrument, or start that site with `flag_invalid_frames: false`.
4. Is 50000 ADU still in the linear range of the kl4040? Not checked.
