# Plan: `valid` flag on archive frames

Status: phase 1 implemented, not released (2026-12-20); phases 2 and 3 proposed. Issue: none yet.

Implemented with the recommendation for every open question. In addition to what "phase 1 is an archive release only"
says below, `Reduction` no longer uploads uncalibrated science frames (question 2), which is a pyobs-core change.

Repos: pyobs-archive (phase 1), pyobs-core and pyobs-pipeline (phases 2 and 3 only).

Facts are marked **[v]** (verified in code, 2026-12-20) or **[i]** (inferred, not checked).

## Summary

Two fields on `Frame`: `valid` (default true) and `invalid_reason`. Staff set them in the web UI or by API. The list,
aggregate and zip-by-filter endpoints return only valid frames unless asked otherwise. Every calibration lookup in
pyobs-core goes through those list endpoints **[v]**, so **phase 1 is an archive release only**: no pyobs-core
release, no pyobs-pipeline image rebuild, and old clients are protected as soon as the archive is upgraded.

## Current state

- pyobs-archive `develop` (v2.1.6): no such flag on any local or remote branch **[v]**.
- `Frame.ingest()` reuses the row with the same `basename` and only sets FITS-derived fields, so a new field
  survives a re-upload without extra code **[v]** (`api/models.py`).
- The row is lost by `delete_view`, the `delete` command and `checkfiles` (missing file). A later upload of that
  name is valid again **[v]**.
- `Frame.related` is directed (`symmetrical=False`) and set at ingest from `L1AVGnnn`, `L1BIAS`, `L1DARK`,
  `L1FLAT`, `L1RAW` **[v]**. So the reverse relation answers "what was made from this frame". Links to frames that
  were not yet ingested are missing (only logged) **[v]**.
- Writing endpoints (`create`, `delete`) require `IsAdminUser`, i.e. `is_staff` **[v]**, so the pipeline's upload
  token is already a staff token.
- Master filenames are deterministic (`FILENAME` in `utils/pipeline/reduction.py`) **[v]**: a rebuilt master
  replaces the old row.
- pyobs-core#1221 (`store_uncertainty`, `store_mask`) is merged and released in 2.46.0, not in progress **[v]**.
  Phase 1 does not touch `reduction.py`.

## Decisions

### D1. Fields

`valid = BooleanField(default=True)`, `invalid_reason = CharField(max_length=100, blank=True, default='')`, one
migration. A reason is required to invalidate. Setting a frame valid again keeps the reason (or replaces it with a
new one), so a valid frame with a reason means "reviewed by a human" and the automatic checks leave it alone. No index (almost all rows are
valid). No who/when columns: write a log line with user, frame and reason. The pipeline prefixes its reasons with
`auto: `.

### D2. The list API hides invalid frames by default (differs from "add a filter")

`valid` query parameter in `filter_frames()`: `true` (default), `false`, `all`; anything else is a `ParseError`.
`filter_frames()` is shared by `frames_view`, `aggregate_view` and `zip_view_get` **[v]**.

Recommended because an opt-in filter only protects clients that are upgraded to send it. The running flatfield
scheduler (`ArchiveSkyflatPriorities`), the `Calibration` steps in live acquisition and guiding pipelines, and the
pipeline all keep using bad frames until each is released and redeployed. Cost: a script that wants everything must
pass `valid=all`.

Access by id (`frames/<id>/`, download, headers, preview, related) and zip-by-id are not filtered: they are
explicit, and provenance must stay visible.

### D3. Setting the flag

`POST frames/validity/` with `{"ids": [...], "valid": false, "reason": "..."}`, `IsAdminUser`. One endpoint for the
single frame and the bulk case. All or nothing: an unknown id fails the request. Returns the number changed.

No filter-based bulk form. In the UI, filter by night, filter and type, set the page size to 250 or 500, check all.

### D4. Web frontend

- Filter select "Valid": ALL (default in the UI), valid, invalid. It sends `valid=`, including to
  `frames/aggregate/` (`app.js` calls it without parameters today).
- Badge with the reason on invalid rows, also in the related table.
- Staff only: "Mark invalid" (asks for the reason) and "Mark valid" for the checked rows, plus both buttons in the
  opened frame row. The confirm dialog lists the names, since checked rows of related tables count too. Send
  `X-CSRFToken`.
- In the opened frame row: "Used in N frames" (reverse `related`), with a link to select them. This is how to find
  the masters that contain a bad raw flat, and the science frames made with a bad master.
- Also add `valid` to `list_filter` in the Django admin.

### D5. Re-upload keeps the flag, except for a rebuilt product

The agreed rule was "a re-upload keeps the flag". As written it breaks the repair: after flagging bad raw flats, a
rerun builds a good master under the same name, which stays invalid and is silently skipped.

Recommended rule in `update_frame()`:

- `RLEVEL == 0`: always keep.
- `RLEVEL > 0`: set valid (and clear the reason) only if all of these hold: every frame named in the new header was found, all of them are
  valid, and the set differs from the one linked before. Otherwise keep.

The same bad inputs never turn a master valid, and an old pipeline that still includes invalid raws cannot either.
A master that was bad only because of its bias (the bias is not recorded in a master's header **[v]**) stays
invalid and must be set valid by hand. That errs on the safe side.

Simpler alternative: always keep, and set rebuilt masters valid by hand. See question 1.

### D6. No automatic propagation

Flagging a raw does not flag the masters made from it, and flagging a master does not flag science frames. The
"Used in" list (D4) makes it a two-click decision. Already calibrated science frames stay valid and downloadable;
the frame view shows a warning, computed at read time, when a related frame is invalid. The fix is a pipeline rerun
of the night, which overwrites them under the same names.

## Read paths

| Consumer | Lists through | Phase 1 effect |
| --- | --- | --- |
| `Reduction._create_master_calib` / `_create_master_darks` (raws) | `list_frames` | invalid raws skipped |
| `ReductionBase._find_master`, `Pipeline.find_master` (masters) | `list_frames` | next nearest valid master |
| `Calibration`: bias, dark (exact, reference, fallback), flat, exptime list | `list_frames` | same |
| `Reduction` science frames (`_count_science_frames`, `list_options`) | both | invalid raws not calibrated |
| `science_exptimes_for_night` (dark exptimes) | both | invalid science ignored |
| `ArchiveSkyflatPriorities` | `list_frames` | invalid flats not counted |
| pyobs-portal observation data status | `frames/` | counts valid frames only |
| pyobs-web-client | via the portal endpoint | no change |
| pytel-dev scripts | `PyobsArchive` | no change needed |
| Archive frontend | `frames/`, `aggregate/` | sends `valid=ALL` (D4) |
| `LocalArchive` | files on disk | no flag, delete or move the file |

All **[v]** except pytel-dev and pyobs-web-client, which were only grepped. pyobs-gui showed no archive use **[i]**.

Caveat: `Calibration` caches masters in memory, keyed without any date **[v]** (`_calibration_cache.py`). Modules
that run it must be restarted after flagging a master.

## Compatibility

| | Old archive | New archive |
| --- | --- | --- |
| Old pyobs-core | as today | protected, invalid frames are not listed |
| New pyobs-core (phase 2) | `frames/validity/` answers 404: log a warning, still drop the frame from this run | full |

Extra JSON fields (`valid`, `invalid_reason` in `get_info()`) are ignored by old clients
(`PyobsArchiveFrameInfo` reads known keys only **[v]**). An old archive ignores a `valid` parameter.

## Permissions

Reading the flag and reason: anyone who may see the frame. Setting: `is_staff`. Project access control applies to
reading as before. The token the pipeline uploads with can then also flag frames; it can already delete them.

## Phase 1 steps (pyobs-archive)

- [x] `api/models.py`: fields, `get_info()`, D5 in `ingest()`; migration.
- [x] `api/views.py`, `api/urls.py`: `valid` filter, `frames/validity/`, reverse relation
      (`frames/<id>/used_in/`, filtered by project access like `related_view`).
- [x] `frontend/`: D4 (`app.js`, `index.html`, `views.py` passes `is_staff`).
- [x] `api/admin.py`, `docs/source/api.rst`, `CHANGELOG.md`.
- [x] Tests (`api/tests.py`, `api/test_ingest.py`):
  - default, `false`, `all`, bad value, for list, aggregate and zip
  - endpoint: staff, non-staff 403, missing reason, unknown id changes nothing, clearing the reason
  - by-id access to an invalid frame still works
  - re-upload of a raw keeps the flag; master with same inputs keeps it; new valid inputs clear it; new inputs
    with one invalid or one missing keep it
  - `used_in` respects project access
- [x] Manual check in the browser: bulk flag, badge, filter, session login.
- [ ] The same with a Keycloak login.
- [x] pyobs-core: `Calibration` sets `CalibrationFailed` meta, `Reduction` counts such a frame as failed and does not store
      it.

## Phase 2, later: automatic checks (pyobs-core, pyobs-pipeline)

Superseded by [2026-12-26-auto-check-raw-calibs.md](2026-12-26-auto-check-raw-calibs.md).

- `Archive.set_invalid(infos, reason)`; `PyobsArchive` posts to `frames/validity/`, `LocalArchive` does nothing.
  There is no way to set a frame valid from the pipeline.
  A valid frame that has a reason (D1) is never flagged again, so a rerun does not undo a human's decision.
- In `Reduction`, before combining raw bias, dark and flats, check each frame for saturation and too few counts
  (flats). Drop it from the run and flag it. Off by default (`flag_invalid_frames`), thresholds per instrument.
- Not recommended yet: "flux far from the night's other flats". Twilight brightness changes by large factors
  within one series, even per second of exposure **[i]**, and open-wheel flats with auto-adjusted exptimes look
  normal in counts. Detecting that case needs a reference across nights; decide after looking at real data.
- Tests in `tests/utils/pipeline/`: each check, flag off, 404 from an old archive, too few frames left.
- pyobs-pipeline: raise the `pyobs-core` pin in `pyproject.toml` and `uv.lock`, release (publishes the image),
  redeploy web, worker and beat; expose the option if it should be set in the UI.

## Phase 3, later: compare with previous nights (pyobs-core, pyobs-pipeline)

Superseded by [2026-12-26-calib-history-checks.md](2026-12-26-calib-history-checks.md).

Needs phases 1 and 2 and some weeks of data. Thresholds below are guesses **[i]**, to be set by replaying archived
nights. The nights with the open filter wheel are the known bad case the flat checks should find.

### Metrics

Computed from the raw frames when a master is built, and written into the master's header. No new database or
archive schema.

| Type | Metric | From | First threshold **[i]** |
| --- | --- | --- | --- |
| bias | level (median, ADU) | raws | more than 5 robust sigma of the reference and above a per-instrument floor |
| bias | read noise (std of a difference of two raws / sqrt(2), times `DET-GAIN`) | raw pairs | 20 % |
| dark | dark current ((dark - bias) / exptime, e-/s), long exptimes only | raws, bias | 50 % and above a floor |
| flat | count rate at a reference solar elevation (`SUNALT`), dusk and dawn separately | raws, bias | factor 2 |
| flat | shape: RMS of (normalised flat / reference flat - 1), binned 32x32 | master | 2 % |

The count rate is a weak indicator, since clouds and haze change it from night to night. The shape is the better
one, but whether an open-wheel flat differs enough from a g, r or i flat in shape is not known **[i]**. The replay
has to show it.

### Reference

- Per instrument, filter and binning: the median of the metrics (for the shape: the median flat) of the last 10
  nights before the reduced night, at most 180 days back.
- Only valid masters count (the list default, D2), so invalidating a master also removes it from the reference.
  Masters marked as deviating (`L1QC`) count only once a human has reviewed them.
- Nothing is compared with fewer than 5 reference nights.
- Automatic reset: masters count only if their window, `DET-GAIN`, `DET-RON` and, for bias and dark, `DET-TSET`
  match. Any change of these starts a new reference.
- Manual reset: changes that no header records (new optics, cleaning, new filter) get a `reference_since` date per
  instrument and filter.

### Flag, report, accept

- Default is report only: the master gets `L1QC = 'deviates'` with the metric and stays valid. The pipeline emits a
  progress event, which pyobs-pipeline shows on the period page.
- Invalidating is opt-in per instrument and metric. It flags the master only, not the raws, with reason
  `auto: history <metric>`.
- A real change must not reject every following night. After 3 consecutive deviating nights that agree with each
  other within the thresholds, the pipeline stops invalidating that key and reports "new reference?".
- Accept (button in pyobs-pipeline, staff): set those masters valid with reason `accepted: <what changed>` and set
  `reference_since` to the first of these nights. Reject: invalidate them, and their raws if needed.
- The pipeline never sets a frame valid (as in phase 2).

### Steps

- pyobs-core: metrics and check as a separate module in `utils/pipeline/`, called from `_create_master_calib` /
  `_create_master_darks`; `download_headers` on the `Archive` base class; `invalid_reason` in `FrameInfo`;
  `Reduction` parameters for mode (off, report, invalidate), thresholds and `reference_since`.
- A replay script that computes the metrics for past nights and prints what would have been flagged, without
  writing anything. Run it before choosing thresholds and before enabling invalidation.
- pyobs-pipeline: store mode, thresholds and `reference_since` per site and instrument, show reports, accept button.
- Tests: too few nights, only valid and reviewed masters in the reference, reset on header change and date,
  report-only changes no flag, stop after 3 agreeing nights, a reviewed master is not flagged on rerun.

## Rollout

1. Tim releases pyobs-archive (minor version); upgrade each instance and run `manage.py migrate`.
2. Flag the raw flats that were taken with the open filter wheel.
3. Open "Used in" for them and flag the masters listed. Check that the links exist (see caveat above).
4. Restart modules that run `Calibration`.
5. Rerun the reduction for those nights, then for nights whose science used a flagged master.
6. Phases 2 and 3 release later: pyobs-core, then pyobs-pipeline.

Before step 5: the reruns need a pyobs-pipeline image with the pyobs-core release that has the `Reduction` fix. If no
valid master lies within 30 days, older versions upload the unchanged image with `RLEVEL = 1` **[v]**, possibly over
the raw name **[i]**.

## Open questions

1. D5: auto-revalidate a rebuilt product when its inputs changed and are all valid (recommended), or always by hand?
2. Uncalibrated science frames being uploaded: fix first as a separate small pyobs-core change (recommended: count
   them as failed and do not upload), or accept for now and check the reruns by hand?
3. D2: fine that invalid frames disappear from API listings by default, including science frames?
4. Should invalid raw science frames really be skipped by the pipeline? Recommended yes, as D2 does. If you only
   care about calibration frames, the alternative is a default filter on `IMAGETYP` bias, dark, skyflat only.
5. Is the token in the pipeline and telescope configs a staff user you are happy to let flag frames?
6. Which archive instances need the upgrade?
7. Phase 3: report only at first, with invalidation enabled later per metric (recommended)?
8. Phase 3: are 5 reference nights, a window of 10 nights and 3 agreeing nights reasonable for how often you take
   flats, darks and biases per filter and binning?
9. Phase 3: is there any instrument change not listed under "Reference" that the headers do record?
