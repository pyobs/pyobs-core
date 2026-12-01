# Plan: `NewBitmapEvent` for non-FITS camera images, and cloudcover without `DirectoryWatcher`

Status: proposed (2026-12-01). Replaces the FITS conversion plan of the same day (dropped). Design doc to write in
step 2: `../design/newbitmapevent.md`.

Repos: pyobs-core (steps 1-3), pyobs-allsky-cloudcover (4, 5, 7), SAAO ROTSE host (6), pyobs-gui (8, optional).

Facts are marked **[v]** (verified in code, 2026-12-01) or **[i]** (inferred, not checked).

## Summary

`ImageWatcherCamera` copies JPEG/PNG/TIFF files unchanged to its destinations, like any non-FITS file today **[v]**,
and announces them with a new `NewBitmapEvent`. The event carries `obs_time` (UTC), which the watcher takes from the
file name, and optionally `image_type`. `NewImageEvent` keeps meaning FITS. Cloudcover
accepts both events from `image_sender`, decodes bitmaps with its own `camera/reader.py`, and uses the event's
`obs_time` when it has one. Pixels reach cloudcover exactly as before, so the SAAO world model stays valid. Then
the `DirectoryWatcher` removal can be finished and SAAO migrated.

## Alternatives considered

- **Convert to FITS in `ImageWatcher`** (previous plan): rejected. Changes the hardened `_process_file`, a 12 MP
  JPEG becomes ~36 MB of FITS, and it needs row-order and header conventions for data that was never FITS.
- **`FileWrittenEvent` plus a suffix filter in cloudcover, no core change**: rejected. `FileWrittenEvent` means
  "archived", not "new frame", carries no `obs_time`, and every consumer would need its own suffix and timestamp
  logic.

## Order and why

Core first: cloudcover can't subscribe to `NewBitmapEvent` before a core release has it, so step 3 gates 4 onwards.
`parse_time` moves first (1) because the watcher needs it for filename timestamps. The cloudcover removal stays on a
branch until SAAO has run on the new path (6), so a released way to read indi-allsky JPEGs exists at all times.

## Findings

- **Event mechanics** **[v]**:
  - Events register by class name (`event.py`). Wire payload is `to_json()` with a `data` dict; the receiver calls
    `cls.from_dict(data)`.
  - The disco#info schema comes from the `__init__` signature (`serializer.py:_event_schema_to_xml`): `Time` maps to
    `datetime`, `float` to `float64`, `X | None` to `optional<X>`, `StrEnum` to `enum(...)`.
  - Existing time-carrying events (`GoodWeatherEvent`, `TaskStartedEvent`) take `Time | None` and store `eta.isot`
    in `data`.
  - `NewImageEvent`/`NewSpectrumEvent` subclass `NewDataEvent` (`newdata.py`). A `NewDataEvent` handler also
    receives subclasses; sender registration is exact-class only (`2026-10-29-newdataevent.md`).
- **Schema with `TYPE_CHECKING` imports** **[i]**: `GoodWeatherEvent` imports `Time` only under `TYPE_CHECKING`
  with `from __future__ import annotations`; `get_type_hints` would then raise and `_event_schema_to_xml` returns
  an empty schema (it catches the exception). No test covers an event schema with a `Time` field **[v grep]**.
  `NewBitmapEvent` imports `Time` at runtime, and a test asserts `obs_time` appears as `optional<datetime>`.
- **`NewImageEvent` consumers assume FITS** **[v]**: `ImageWriter`, `Pipeline`, `Seeing`, the `Save` processor
  (sender), pyobs-gui `DataDisplayWidget` and `CloudCoverWidget`. So `NewBitmapEvent` must not subclass
  `NewImageEvent`.
- **`ImageWatcherCamera`** **[v]**:
  - `process_extra(filename)` runs after each destination write. The source is still in `watchpath` then (removal
    comes after all destinations), so mtime and EXIF are available.
  - `current_file.data` holds the bytes, `current_file.hdu_list` is `None` for non-FITS names,
    `current_file.out_filename` is the destination.
  - Only FITS images set `_last_image`, which `grab_data` returns.
  - A send failure is only logged, never fails the file.
- **Pass-through keeps names** **[v]**: non-templated destinations use the source basename (flatten) or the relative
  path. Templated destinations are skipped for non-FITS (`fits_file is None`) and fall through to the plain branches.
  So a bitmap keeps its `.jpg` name, and cloudcover's own `timestamp.source: filename` fallback still matches.
- **Cloudcover today** **[v]**:
  - `process_new_image` accepts only `NewImageEvent` from `image_sender`.
  - `_load` uses `vfs.read_image` (FITS only) and leaves `raw.mtime` as `None`.
  - `CameraProfile.obs_time` applies `cfg.timezone` to zone-less header and filename times, then adds `offset`.
  - `reader.read_image(path)` needs a local path (`Path.stat`). `_read_pil` turns modes other than
    `L`/`RGB`/`I;16*`/`I` into 8-bit RGB, including 48-bit PNG/TIFF. Existing limitation, stays in cloudcover;
    OpenCV is a cloudcover dependency **[v]** if it needs fixing.
- **Deployments**: `pyobs-iagvt` and `pyobs-iag50` `allskycam.yaml` use `pattern: "*.fits"` **[v iagvt; i iag50]**,
  so announcing bitmaps changes nothing there.
- **Hardening plans** are in `specs/plans/` (`2026-08-20-*`, `2026-09-02-*`, `2026-09-17-*`) **[v]**. Core is at
  `2.33.1` in `pyproject.toml` **[v]**, so the next release is 2.34.0.

## Core (pyobs-core)

### 1. `parse_time` into core

- [x] `pyobs/utils/time.py`: `parse_time(value, timezone=None, time=None) -> datetime` (from cloudcover
  `obs_time.py`) and `time_from_filename(name, fmt, timezone) -> datetime` (strptime-then-zone logic from
  `CameraProfile.obs_time`). Both return aware UTC.
- [x] `pyobs/utils/fits.py`: `time_from_header(header, keywords=("DATE-OBS", "DATE_OBS"), timezone=None)`, so
  cloudcover can drop `obs_time.py` completely (MIGRATE item 5). Check for an import cycle between `fits.py` and
  `time.py`.
- Tests: port cloudcover `tests/unit/test_obs_time.py` into `tests/utils/test_time.py` and `tests/utils/test_fits.py`.
  Add filename cases: format mismatch raises `ValueError`, local zone across DST, zone-less value without a timezone
  is UTC.
- Done when: functions exist and are tested, no existing caller changes.
- Risk: low.

### 2. `NewBitmapEvent` and announcing bitmaps in `ImageWatcherCamera`

Short design doc `specs/design/newbitmapevent.md`, plus lines in `specs/design/index.md` and `specs/plans/index.md`.
Covers: what "bitmap" means, event fields and wire format, why not a `NewImageEvent` subclass, watcher config
options, why `_process_file` isn't touched.

- [x] `pyobs/events/newbitmap.py`: `NewBitmapEvent(Event)`, `version = 1`, `__module__ = "pyobs.events"`.
  - `__init__(self, filename: str, image_type: ImageType | None = None, obs_time: Time | None = None,
    exptime: float | None = None, **kwargs)`.
  - `data`: `{"filename", "image_type", "obs_time": obs_time.utc.isot or None, "exptime"}`.
  - `from_dict` builds `cls(...)`, not the hard-coded class (the bug noted in the NewDataEvent plan), and ignores
    unknown keys.
  - Properties `filename`, `obs_time` (`Time`), `image_type`, `exptime`. Exported in `pyobs/events/__init__.py`.
  - Subclasses `Event`, not `NewDataEvent`: a `NewDataEvent` handler also receives subclasses **[v]**, and pyobs-gui's
    `DataDisplayWidget` treats new data as FITS **[v]**, so bitmaps would hit FITS-only code. Move under
    `NewDataEvent` once the GUI shows bitmaps (step 8); that change is cheap, undoing a broken GUI isn't.
  - `exptime` stays in the event (optional, for later sources and for modules writing bitmaps), but the watcher
    doesn't fill it in this plan.
- [x] `imagewatchercamera.py`:
  - New kwargs `bitmap_suffixes: list[str] = [".jpg", ".jpeg", ".png", ".tif", ".tiff"]` and
    `bitmap_timestamp: dict | None = None` with keys `source` (`filename|none`, default `none`),
    `filename_format`, `timezone`. Other sources (EXIF, mtime) only when a camera needs them. Parsed into a
    small frozen dataclass, `ValueError` on bad values in `__init__`, like `destinations` **[v]**. No pydantic in `pyobs/modules` **[v]**.
  - `bitmap_image_type: ImageType | None = None`.
  - `open()` registers `NewBitmapEvent` as sent.
  - `process_extra`: if `current.hdu_list is None` and the lower-case basename suffix is in `bitmap_suffixes`, work
    out `obs_time` once per file (cached like `_inspected`) and send
    `NewBitmapEvent(current.out_filename, ...)` for every destination. Never touch `_last_image`, `grab_data` or
    `NewImageEvent`.
  - Timestamp source `filename`: `time_from_filename(basename, ...)`. `none`: no `obs_time`.
  - Any timestamp failure logs a warning (once per reason) and sends `obs_time=None`. Never fails or retries the
    file, matching the existing "event problems are only logged" rule **[v]**.
- [x] `ImageWatcher` itself: unchanged, except possibly `remove_empty_dirs` (open point 2, decided in the design
  doc). If added: constructor flag, default `True` (today's behaviour), checked in `_process_file` before
  `_cleanup_empty_parents`.
- Tests:
  - Events: `NewBitmapEvent` `to_json`/`EventFactory.from_dict` round trip with and without `obs_time`, `obs_time`
    comes back as UTC, disco#info schema lists `obs_time` as `optional<datetime>` and `exptime` as
    `optional<float64>`; not delivered to a `NewDataEvent` handler.
  - `tests/modules/image/test_imagewatchercamera.py`:
    - JPEG copied byte-identical and announced with `NewBitmapEvent`, no `NewImageEvent`, no `grab_data` result
    - `filename` and `none` sources; unknown source raises `ValueError` at construction
    - format mismatch gives `obs_time=None` and a warning, file still removed
    - suffix not in the list: copied, not announced
    - multiple destinations: one event each
    - FITS behaves as before (existing tests unchanged)
  - `test_imagewatcher.py`: unchanged, plus `remove_empty_dirs=False` if added.
- Docstrings: `ImageWatcherCamera` (bitmaps, timestamp config, full-path `pattern` example `*/raw_ccd1_*.jpg`),
  `NewBitmapEvent`.
- Done when: design doc accepted, tests pass, `ruff`/`black`/`pyrefly` clean, configs without the new kwargs behave
  as before.
- Risks:
  - Existing `ImageWatcherCamera` configs whose `pattern` matches JPEGs start sending `NewBitmapEvent`. Harmless (no
    subscribers yet); `bitmap_suffixes: []` turns it off.
  - Event schema with `Time` (see Findings).

### 3. Core release

- [x] Changelog, release 2.34.0 with `do-python-release`.
- Done when: tag and package published.

### Not now: `vfs.read_bitmap`/`write_bitmap`

No consumer needs them yet; cloudcover reads bytes with `vfs.open_file` and decodes them itself. When a second
consumer appears (GUI, `Kiosk`, a module writing previews), add:

- `VirtualFileSystem.read_bitmap(filename) -> Image`: core `Image`, `(H, W)` mono or `(3, H, W)` colour, as decoded
  (no flip), uint8/uint16. Header from PNG `tEXt` chunks whose keys are FITS keywords (`DATE-OBS`, `EXPTIME`,
  `IMAGETYP`).
- `write_bitmap(filename, image)`: always PNG, header cards as `tEXt` chunks.

That gives pyobs a canonical bitmap format with metadata, without making bitmaps FITS.

## Cloudcover (pyobs-allsky-cloudcover)

### 4. Branch, bitmap input, core helpers

- [x] Move the uncommitted work on `develop` to `remove-directory-watcher`: `application.py`, `cli.py`, `config.py`,
  deleted `ingest/`, `pyproject.toml` without `asyncinotify`, `uv.lock`, ported tests **[v git status]**. Leave
  `target/` and the untracked `tests/unit/cloud_info_calculator/test_zenith_mask.py` out unless they belong to it.
- [x] `pyproject.toml`: `pyobs-core>=2.34,<3`, `uv lock`.
- [x] `camera/reader.py`: `decode_image(data: bytes, name: str, mtime: float | None = None) -> RawImage`, dispatching
  on the suffix like `read_image`, `io.BytesIO` for PIL and FITS. `read_image(path)` becomes a thin wrapper. Add
  `RawImage.obs_time: datetime | None = None`.
- [x] `application.py`:
  - Register `NewBitmapEvent` with the same handler, accepted from `image_sender`.
  - `_latest` holds `(filename, kind, obs_time)`.
  - `_load`: `vfs.read_image` for FITS; for bitmaps read bytes with `vfs.open_file`, `decode_image` in
    `asyncio.to_thread`.
  - Set `raw.obs_time` from the event (`event.obs_time.to_datetime(timezone=UTC)`).
- [x] `camera/profile.py` `obs_time`: if `raw.obs_time` is set, return `raw.obs_time + offset`, no `timezone`
  applied, so an event's UTC time is never shifted. Otherwise the existing logic, now calling the core helpers.
- [x] Delete `obs_time.py` and `tests/unit/test_obs_time.py`, switch `simulation/cli.py` **[v users]**.
  Done: `simulation/cli.py` kept its own two-line `parse_time` (an argparse helper, not the removed module).
- Tests:
  - `decode_image` matches `read_image` for PNG/JPEG/TIFF/FITS.
  - Profile: event `obs_time` plus `offset` with `timezone: Africa/Johannesburg` configured, result still UTC-correct.
  - `NewBitmapEvent` from another sender is ignored.
  - Integration: `test_end_to_end.py` bitmap case: `budget-8bit` preset written as JPEG, announced with
    `NewBitmapEvent` over `LocalComm`; assert a result and the `obs_time`.
  - Optional: a real core `ImageWatcherCamera` (`poll: true`, since cloudcover no longer depends on
    `asyncinotify`).
- Done when: branch exists, tests pass against core 2.34.0, `develop` untouched.
- **Done** with step 5 in one PR (pyobs-allsky-cloudcover#21), since the end-to-end tests load the examples. The
  end-to-end bitmap case uses a lossless PNG: JPEG destroys the simulator's Bayer mosaic. Found on the way:
  astropy doesn't decompress gzip from a file object, `_read_fits` does it now.

### 5. Finish the removal: examples, docs, MIGRATE_TO_CORE.md

- [x] Remove `watch:` from all five examples and `example.yaml` **[v present]**. `test_end_to_end.py` loads the
  examples and `Application` rejects `watch` **[v]**, so the end-to-end tests fail until this is done
  **[i, not run]**. Add `image_sender: allskycam` and a companion `ImageWatcherCamera` config
  (`examples/<name>.camera.yaml`) for each.
- [x] Every example says that `ImageWatcher` always deletes its inputs (all examples except SAAO have `after: keep`
  **[v]**): the capture software must write or export into a spool directory, never its own archive.
- [x] `rpi-cm3-wide-indi-allsky.camera.yaml`:
  - `watchpath` indi-allsky's `export`, `pattern: "*/raw_ccd1_*.jpg"`
  - `bitmap_timestamp: {source: filename, filename_format: raw_ccd1_%Y%m%d_%H%M%S.jpg, timezone: Africa/Johannesburg}`
  - `remove_empty_dirs: false` (if added)
  - small `wait_time`, a destination (open point 6)

  The cloudcover `camera.timestamp` stays as is (filename, local zone, `offset: 22.5`), as fallback only.
- [x] Docs: `docs/source/index.rst:76`, `calibration.rst:15`, `migration.rst:10` **[v]**. 2.0 text: `watch` removed,
  use `ImageWatcherCamera`; JPEG/PNG/TIFF arrive as `NewBitmapEvent`, and the event's `obs_time` takes precedence
  over `camera.timestamp` (`offset` still applies).
- [x] `MIGRATE_TO_CORE.md`: section 2 done (A' plus `NewBitmapEvent`; gap 1 and "Hidden files" resolved via the event
  and the pattern; backlog stays open). Section 5 done. "What is left": drop items 1 and 4.
- Done when: `grep -rn "watch:"` finds nothing outside history, docs build, tests pass.

### 6. SAAO migration (ROTSE mast)

The live config is on the host, not in this workspace **[i]**. Nobody here has access; the install waits for someone
who has.

- [x] Configs prepared: cloudcover `deploy/saao/` (`9b6618a`), with a README holding the steps below in detail.
  XMPP between `allskycam` and `cloudcover`, an `HttpFileCache` (10 frames) as destination, all three modules on
  the Pi (question 4). The core modules run from a separate venv with `pyobs-core==2.35.0`, `pandas` and
  `asyncinotify` (enough to import them **[v x86_64]**, not `[full]`). `config.yaml` is the repo example, to be
  merged with the live config.
- [ ] Before: note installed cloudcover commit and core version, copy the live config to `config.yaml.watch-bak`,
  keep the last nights' results/log for comparison.
- [ ] Install: cloudcover `develop` (pulls core 2.35.0), the separate venv, configs and user units from
  `deploy/saao/`. Needs an XMPP server and the accounts `allskycam` and `cloudcover`.
- [ ] Check during one night:
  - event `obs_time` equals the JPEG name minus 2 h, cloudcover `obs_time` that plus 22.5 s
  - results comparable to earlier nights
  - no indi-allsky write errors under `export/`, nothing stuck there
  - disk and memory flat
- [ ] Rollback: stop both modules, reinstall the noted versions, restore `config.yaml.watch-bak`. JPEGs left in
  `export/` are picked up by the old watcher (newest only, `process_existing`) **[v old code]**.
- ~~After a good night: merge `remove-directory-watcher` into `develop`.~~ Merged before the migration (cloudcover
  #21); `develop` has no `watch:` any more, so the mast can't take cloudcover updates until this step is done.

### 7. Cloudcover release

- [ ] 2.0.0 (or a further `.devN`) with `do-python-release` after step 6. Release notes name the `watch` removal and
  `NewBitmapEvent` support.

## Optional

### 8. GUI shows bitmaps (pyobs-gui)

- [ ] `DataDisplayWidget` and/or the camera widget: on `NewBitmapEvent`, load the bytes and show them with `QImage`
  (QFitsWidget is FITS only). Own plan in pyobs-gui `specs/`.
- [ ] Then move `NewBitmapEvent` under `NewDataEvent` in core, so generic data handlers get bitmaps too.

### 9. iagvt/iag50 `allsky2fits.py`

- [ ] Read it on the hosts. If it only wraps JPEGs, the Allsky flow can drop JPEGs into the spool and
  `allskycam.yaml` adds `.jpg` to `pattern`. If it writes raw data (Bayer, 12-16 bit), keep it: raw FITS is better
  for photometry. Low priority.

### 10. DNG/raw

Deferred. Needs core `Debayer` and Bayer header handling (MIGRATE item 4) and a `rawpy` extra, and isn't a bitmap.
Revisit with `read_bitmap` or as FITS from a capture-side converter.

## Open points, with proposals

1. **Temp and hidden files.** Core matches `pattern` on the full path **[v]**. Proposal: no core change; configs use a
   basename-anchored pattern (`*/raw_ccd1_*.jpg`), which excludes dotfile temp names. Whether indi-allsky writes
   temp files into `export/` is unknown **[i]**.
2. **Empty-parent cleanup against indi-allsky.** A frame every ~45-60 s and a small `wait_time` leave the hour
   directory empty after nearly every frame; `_cleanup_empty_parents` then removes it and its empty parents up to
   `watchpath` **[v]**. If indi-allsky creates the tree and then writes, a removal in between makes its write fail
   **[i]**. Proposal: `remove_empty_dirs` flag (default `True`), `false` at SAAO. The old watcher never removed
   directories **[v]**. Old empty dirs left to indi-allsky expiry or `tmpfiles.d`.
3. **Backlog on startup.** Every file is copied and announced **[v]**, cloudcover analyses only the newest
   **[v `submit_image`]**. With pass-through this is cheap: ~600 JPEGs of a few MB after a night of downtime **[i]**.
   Proposal: no change; "newest only on start" (MIGRATE option B) gets its own design if needed.
4. **Timestamp ownership.** The watcher sets `obs_time` (exposure start, UTC), cloudcover adds its `offset`. The
   watcher has no `offset`, so nothing is double-counted. `exptime` stays empty from the watcher; with an EXIF
   source later, cloudcover could use `exptime/2` instead of a fixed `offset`.
5. **Comm at SAAO.** Two modules now talk: XMPP if available, or a `MultiModule` with `LocalComm` and a shared VFS in
   one process (`MultiModule` exists **[v]**).
6. **Destination at SAAO.** JPEGs are a few MB, so `HttpFileCache` defaults (`cache_size=25`, `max_file_size=100`)
   **[v]** come to ~100 MB RAM **[i]**. Acceptable. Alternative: `LocalFile` on tmpfs with age cleanup.
7. **16-bit colour PNG/TIFF.** Pass-through keeps the file intact; cloudcover's Pillow decode reduces it to 8 bit
   **[v]**. Existing behaviour; fix in cloudcover with OpenCV if a 16-bit colour camera shows up.

## Decided

- `NewBitmapEvent` subclasses `Event`, not `NewDataEvent`, until the GUI shows bitmaps.
- Watcher timestamp sources: `filename` and `none` only. EXIF and mtime when a camera needs them.
- Bitmaps are announced by default when the suffix matches (question 1).
- `remove_empty_dirs` flag in `ImageWatcher`, default `True` (question 2).
- `bitmap_image_type` as a watcher config value, default `None` (question 3).

## Questions for Tim

1. Announce bitmaps by default when the suffix matches (proposed), or only when bitmap options are configured?
2. Is the `remove_empty_dirs` flag in `ImageWatcher` acceptable, as the only change to the hardened module?
3. `image_type` for bitmaps as a watcher config value (`bitmap_image_type`), or left empty?
4. ~~SAAO: XMPP or `MultiModule`/`LocalComm`? Cloudcover on the same machine as indi-allsky? `HttpFileCache` or tmpfs?~~
   XMPP and `HttpFileCache`; all on the Pi is assumed, not confirmed.
5. indi-allsky: temp files in `export/`? EXIF (`DateTimeOriginal`, `ExposureTime`)? Does it expire `export/`?
6. `read_bitmap`/`write_bitmap` deferred until a second consumer exists?
7. Step 9 (`allsky2fits.py`) wanted at all?

## Critical files

- `pyobs/modules/image/imagewatchercamera.py`
- `pyobs/events/newimage.py` (pattern for new `pyobs/events/newbitmap.py`), `pyobs/events/__init__.py`
- `pyobs/utils/time.py`
- cloudcover `pyobs_cloudcover/application.py`, `camera/reader.py`, `camera/profile.py`
