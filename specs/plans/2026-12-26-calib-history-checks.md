# Plan: compare master calibrations with other nights

Status: proposed (2026-12-26). Issue: none yet.

Repos: pyobs-core, pyobs-pipeline (pyobs-archive: one small fix, see D1).

Phase 3 of [2026-12-20-archive-frame-valid-flag.md](2026-12-20-archive-frame-valid-flag.md), replaces the outline there.
Builds on phase 2, [2026-12-26-auto-check-raw-calibs.md](2026-12-26-auto-check-raw-calibs.md) (pyobs-core 2.55.0,
pyobs-pipeline 2.3.0).

Facts are marked **[v]** (verified in code or by a test run, 2026-12-26), **[m]** (measured on MONET/N by Tim's session,
not rechecked here) or **[i]** (inferred).

## Summary

- **First fix the dark master filenames.** On MONET/N the darks of different exposure times overwrite each other, so
  there is no usable history and an invalid flag on a dark master does not survive a rerun.
- Then compare the median level of each new master bias and dark with the masters of the nearest other nights. Fixed
  limit in ADU per instrument, no limit means no check.
- A deviating master is always reported. Marking it invalid is one switch, see question 1.
- Flats: no check yet. A replay has to show first which metric finds the open filter wheel.

## Test case

The nine good 1x1 60s darks of Dec 21 give a master at 25.7 ADU **[m]**. Phase 2 cannot catch it, since the whole series
is raised. Master darks are bias subtracted **[v]**. The other nights below are raw `DATAMEAN` minus 17 (1x1) or 80
(2x2) ADU of bias, so estimates from means **[i]**:

| Master dark (ADU) | Dec 21 | Dec 23 | Dec 25 | All good nights |
| --- | --- | --- | --- | --- |
| 1x1 60s | **25.7** | 1 | 5 | |
| 1x1 300s | | | | 36..40 |
| 2x2 10s | | | | -5..0 |
| 2x2 300s | | | | 59..67 |

## What changes compared to the outline

| Outline | Problem | Now |
| --- | --- | --- |
| Dark current, 50 % | 1 and 5 ADU are both good nights and differ by a factor 5 | difference in ADU |
| Previous nights only | Dec 21 was the first night, so it could never be checked, not even on a rerun | nearest nights on both sides |
| At least 5 nights, 180 days | a new camera is unchecked for weeks | at least 3 nights, 30 days |
| Metrics from the raws | the bad thing is the master | median of the master |
| `L1QC`, `reference_since`, accept button, stop after 3 nights | much code for a rare case | a master set valid by a human is a reference (D4) |
| Flat count rate and shape | not known to find the known bad case | replay first (D6) |
| Read noise of bias pairs | no known bad case | dropped |

## Decisions

### D1. Dark master filenames (do this first)

`_create_master_darks` makes one master per exposure time, longest first, and names each from `filenames_calib` **[v]**.
The default pattern contains `EXPTIME`, the names on MONET/N (`monetn1m2-gf01-20261221-dark-1x1`) do not. Test run with
such a pattern, five 60s and five 300s darks **[v]**: two masters are created, one file remains, the 60s one. The
archive also keeps one row per name **[v]**. So on MONET/N only the shortest exposure time of a night survives per
binning. Consequences:

- 300s science finds an exact master only from a night without shorter darks. Otherwise it fails or, with
  `allow_unmatched_dark_scale`, gets a scaled shorter one **[v]** (code; what happens on MONET/N was not checked).
- On a rerun the 300s master is uploaded over an invalid 60s one. Its inputs differ and are valid, so
  `revalidate_rebuilt` sets the row valid again and clears the reason, and the 60s master then inherits that **[v]**
  (read, not run).

Removing the pattern from the configuration is **not** the fix. The default has two problems of its own **[v]**:

- The archive cuts the name at the first dot (`FNAME.split('.')[0]` in `Frame.ingest`). A flat named
  `...-skyflat-0.5-1x1-r.fits` becomes `...-skyflat-0`, without binning and filter, so flats overwrite each other.
- The exposure time of a master flat is that of its first raw. Leaving out that raw changes the name, and the old master
  stays.

Fix:

- New `FilenameFormatter` function `darktime`, similar to `filter`: `-60` for darks, `-7p5` for 7.5s, empty for other
  types. Default pattern: `...-{IMAGETYP}{EXPTIME|darktime}-{XBINNING}x{YBINNING}{FILTER|filter}.fits`. Bias and flat
  names on MONET/N do not change.
- `Reduction` logs an error if two masters of one run get the same name.
- pyobs-archive: strip only `.fits` and `.fits.fz` from `FNAME`.

Where the MONET/N pattern comes from (`filenames_calib` in `period_config`, or `FILENAME_FORMATTER` of the archive,
which overrides it **[v]**) has to be looked up there.

**Old masters**: after the rename, old and new master of a night have the same `DATE-OBS` and exposure time.
`find_master` then takes the first in the list, i.e. the lower id, the **old** one **[v]**. So old dark masters must be
marked invalid when nights are rerun (on sites with the default pattern: bias and flat masters, too).

### D2. Metric: median of the master, stored as `L1LEVEL`

`np.median` of the master in ADU, written into its header for bias and dark, whether or not it is checked. The master is
in memory, so this is free. `DATAMEAN` cannot be used: a master inherits it, like `SUNALT` and `DET-TSET`, from its
first raw **[v]** (test run).

Masters without `L1LEVEL` are ignored, there is no fallback that downloads them. Rerun the last nights to fill the
history.

### D3. Reference and limit

- Candidates: valid masters of the same type, instrument and binning within 30 days before or after, for darks also the
  same exposure time (1 %). 30 days is what `Reduction` uses to find a bias for darks and flats **[v]**.
- Skipped: the night itself (`DAY-OBS`), and masters with a different image size, `DET-GAIN`, `DET-RON` or, for darks,
  `DET-TSET`.
- Reference: median of the nearest 10 nights. With fewer than 3 nights: not checked, and reported as such.
- `level_history_limits: {"gf01": 10}`: deviating if more than 10 ADU from the reference. Good nights differ by up to 8
  ADU **[m]**, so about 5 from their median. Dec 21 is off by 21 to 25 **[i]**.
- No robust sigma as in phase 2: with 3 to 10 values it is too noisy, and it would loosen the limit when the history is
  bad.

In the normal morning run only earlier nights exist. On a rerun the later ones help, which is the only way to check Dec
21. It needs one more good night with 1x1 60s darks, since only Dec 23 and 25 exist so far.

Darks follow the science exposure times of the night if `match_science_exptimes` is used **[v]**, so rare ones will
often have no reference.

### D4. Accepting a real change

A master passes if it is within the limit of the reference **or** of the nearest master reviewed by a human (valid with
a reason, as in phase 2). So after a real change, "Mark valid" on one flagged master in the archive accepts the new
level for all later nights. The archive UI keeps the reason **[v]**, no new UI or option is needed. Reviewed masters are
never flagged.

- Masters flagged before that click stay invalid until marked valid, too. Then rerun those nights.
- If nobody reacts, the old masters leave the 30 day window. With fewer than 3 left, the check stops by itself.
- Without invalidation, deviating masters count as reference, so the median follows a real change after a few nights.
- Side effect: accepting a one-off also accepts its level. For those, leave the master invalid.

### D5. Invalidation

Switch `flag_deviating_masters`, default false. If true, in `_store_master_calib`, before any science frame is
calibrated:

1. Upload as today. `upload_frames` returns no id **[v]**, so list the night's masters and pick the one with this name.
2. Not listed: it is already invalid (same inputs as before). Report that.
3. Deviating and not reviewed: `set_invalid`, reason `auto: history level 26 ADU, reference 3 ADU (3 nights)`.
4. Only a valid master goes into `_master_frames`. Today the bias is cached before it is stored **[v]**, so a rerun uses
   a bias for darks and flats even if a human has marked it invalid. Step 2 fixes that, so it runs for every master, not
   only checked ones.

Science then uses the nearest valid master, of any age unless `max_days_*` is set in the `Calibration` step **[v]**.
Raws are not flagged. The master is flagged rather than not uploaded, since otherwise an older one of the same name
stays valid and there is nothing to review.

- If flagging fails, the master is used, since `Calibration` looks it up in the archive. Warn and report "not flagged".
- The master is valid for a moment between steps 1 and 3. A module that fetches it then keeps it in its cache until
  restarted **[v]**. Unlikely, accepted.
- References come from `archive`, as in `find_master`; the flag goes to the output archive. With a local `output` it is
  only reported.
- An error in the check never fails the master: log it and report "not checked".

### D6. Flats: replay first

Counts say nothing, exposure times are automatic (27800..28340 ADU in 0.5..3s **[m]**). Candidates, to be tried on the
open wheel nights:

1. **Ratio between filters**: count rate against `SUNALT`, same twilight. With an open wheel all filters should give the
   same rate **[i]**. Clouds and mirror cleaning cancel to first order **[i]**. Needs only headers of raws.
2. Rate against `SUNALT` compared with other nights. Affected by clouds, and by cleaning (13 to 14 % on about Dec 22
   **[m]**).
3. Shape: RMS of flat / reference flat, binned 32x32. Needs master downloads, one or more per filter and binning.

Only if one of them separates the bad nights clearly, write a plan for it.

**Added 2026-12-27: local changes, e.g. new dust.** Independent of the above. Each master flat is divided by the latest
earlier one of the same filter and binning, large scales are removed, and the strongest change is reported with its
position (`flat_history_limits`, percent per instrument). Report only, since dust does not make a flat bad. The corners
are given separately: on MONET/N the edge of the vignetting moved by up to 10 % between Dec 21 and 25, while the rest
changed by at most 0.2 % **[m]**.

## Cost

Per checked master one list query and up to 10 header requests, no image downloads. For about 7 bias and dark masters
per night on MONET/N **[i]** that is below 100 small requests. The server opens one file per header request **[v]**.
List each type and binning once per run.

## Reruns

- Same inputs: an invalid master stays invalid, a reviewed one stays reviewed **[v]**.
- Other inputs, all valid: the archive sets an invalid master valid again **[v]**, then the check runs again and flags
  it if it still deviates.
- Phase 2 runs first, so the level is that of the cleaned master.
- A night checked with few references is not rechecked later. Rerun it if needed.

## Replay tool

`scripts/replay_calib_history.py`, read only: archive config from a YAML file (the token is never printed), site,
instrument, date range.

- Bias and dark: from raw headers, median `DATAMEAN` per night, binning and exposure time, darks minus the bias of that
  night. Works without `L1LEVEL` and in spite of the overwritten masters. Prints level, reference, `DET-TEMP` and what
  would be flagged, using the same check function.
- Flats: table of rate per filter against `SUNALT`.

## Steps

pyobs-core, first release:

- [ ] `darktime`, new default pattern, error on equal names. Changelog: dark, bias and flat names change for sites on
  the default pattern.
- [ ] `L1LEVEL`; cache only valid masters (D5, steps 1, 2 and 4).
- [ ] `history_check()` in `frame_checks.py`, a plain function on levels.
- [ ] Replay script, uses it.

pyobs-core, second release:

- [ ] `download_headers` on `Archive`. `PyobsArchive` has it, but a failed request is not raised as `ArchiveError`
  **[v]**.
- [ ] `level_history_limits`, `flag_deviating_masters`; `MasterCalibCreated` gets `level` and `check` (text), default
  `None`.
- [ ] Tests, check: Dec 21 case, too few nights, limit edges, reviewed master as second reference.
- [ ] Tests, `Reduction`: own night and other `DET-TSET` or exposure time not used; report only changes nothing; invalid
  bias not used for darks and flats; already invalid; reviewed; `ArchiveError` in lookup, headers and flagging; local
  output.

pyobs-archive: [ ] name fix with test.

pyobs-pipeline: [ ] raise the pin, show level and check on the period page, mark periods with rejected frames or
deviating masters in the period list (otherwise nobody sees a report), help text, tests.

## Rollout

1. Release pyobs-core (first part) and pyobs-pipeline. Set the new pattern on MONET/N. Check MONET/S and IAG50cm for the
   same problem.
2. Rerun Dec 21 to now, mark the old dark masters invalid. Check that 60s and 300s masters both exist.
3. Run the replay for all three telescopes, choose limits.
4. Release the second part. Only then set `level_history_limits`: older versions raise a `TypeError` on unknown
   parameters **[v]**. For a rollback, remove it first.
5. Rerun Dec 21 once a third reference night exists. Expected: the 1x1 60s master is reported, or invalidated.

## Open questions

1. **Invalidate or report only?** You chose to invalidate at once in phase 2. Recommended here: report only as code
   default, then switch invalidation on for MONET/N as soon as the replay flags Dec 21 and nothing else. The difference:
   in phase 2 the other frames of the same night prove that a frame is bad. Here a real change looks the same as a bad
   series, and rejects every night until you click. In return, reports only help if someone reads them.
2. Are 3 reference nights and 10 ADU fine to start with on `gf01`? Both rest on three to five nights.
3. Which nights and which camera had the open filter wheel? Without them D6 cannot be decided.
4. Has 300s science on MONET/N been failing or been scaled from short darks? If so, D1 is urgent and should not wait for
   the rest.
5. Do you know of a cause for the raised darks of Dec 21 (light, or a warm sensor)? If it was `DET-TEMP`, comparing that
   is a more direct check.
6. Should exposure times without a reference be compared with longer darks scaled down? 300s predicts about 8 ADU at
   60s, measured are 1 and 5 **[i]**. Recommended: only if the replay shows many unchecked darks.
