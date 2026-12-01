# Plan: `ICloudCover` and the cloudcover module as its implementation

Status: steps 1 to 8 done (2026-11-30): core 2.33.0 released, cloudcover PRs #17 (state and query), #18 (HTTP server removed), #19 (field evaluators removed) merged. Open: step 9 (GUI), real-frame check of the defaults. Design: [`../design/icloudcover.md`](../design/icloudcover.md).

Repos: pyobs-core (steps 1 to 3), pyobs-allsky-cloudcover (steps 4 to 8), pyobs-gui (step 9, optional).

## Order and why

Core first: cloudcover can't import `ICloudCover` until a core release contains it, so step 3 (release)
gates steps 4 onwards. Cloudcover work is split so each step leaves the test suite green and can be
committed on its own. Removal (steps 5 to 7) comes after the new path works (4), so there is never a
period with no way to read results.

## Core (pyobs-core)

### 1. Interface

- [x] `pyobs/interfaces/ICloudCover.py`: `CloudCoverState` dataclass and `ICloudCover` as in the design doc
  (`state = CloudCoverState`, abstract `get_cloud_cover(alt, az, radius=0.0, **kwargs) -> float | None`).
  Copy the shape of `IWeather.py` (`__module__ = "pyobs.interfaces"`, `__all__`). Check whether `IWeather`
  derives from `IStartStop` for a reason that applies here; the design says it doesn't, so derive from
  `Interface` directly.
- [x] Export from `pyobs/interfaces/__init__.py` (import line and `__all__`, both `ICloudCover` and
  `CloudCoverState`).
- [x] `docs/source/api/interfaces.rst`: entry for `ICloudCover` and `CloudCoverState`, next to `IWeather`.
- [x] Check `Interface.has_own_state()` is true for it (`state` defined in the class body, not inherited).

### 2. Tests

- [x] `tests/interfaces/test_icloudcover.py`: registered in the interface registry, `has_own_state()` is
  true, the state dataclass serialises and deserialises (use whatever the comm layer's state round trip
  uses for `WeatherState`; look at `tests/comm` for the existing test), `None` fields survive the round trip.
- [x] Run `ruff`, `pyrefly` (not mypy) and the non-integration pytest suite.

### 3. Release

- [x] `CHANGELOG.md` entry (new interface, minor version bump).
- [x] Release with the `do-python-release` skill. Needs explicit confirmation from Tim; do not run `-y`
  without it, and do not commit or push without being asked.
- [ ] pyobs-gui and pyobs-web-client are unaffected by an interface they don't know: an unknown interface
  in discovery must not break them. Verify with `tests/interfaces/test_interface_registry.py` behaviour
  and by starting the GUI against a module that lists it (see step 9).

## Cloudcover (pyobs-allsky-cloudcover)

Assumes the pipelines refactor (pydantic options, `from_options`, `PipelinesConfig`) is committed.

### 4. State and query on the module

- [x] `pyproject.toml`: raise the `pyobs-core` lower bound to the release from step 3 and `uv lock`.
- [x] New `pyobs_cloudcover/cloud_cover.py` (or a method on `CoverageQueryExecutor`) with the logic, kept
  out of `Application`:
  - `fraction(info, alt, az, radius, min_coverage) -> float | None`: from `info.cloud_cover_query`
    (`SkyPixelQuery.query_radius` already returns the mean of known values, `None` if none). Add the usable
    fraction: share of grid points within the area that are not NaN, via `grid.within`. Return `None` if
    that share is below `min_coverage`. `radius = 0` is a single point: use `query_nearest_coordinate` and
    treat NaN as `None`. Validate `alt` in [-90, 90] and `radius >= 0`, raise `InvalidArgumentError`.
  - `build_state(info, zenith_radius, min_coverage) -> CloudCoverState`: `total` is the whole-sky call
    (alt 90, radius 90), `zenith` the call with `zenith_radius`, `sky_brightness` from the info,
    `extinction` and `limiting_magnitude` the means over the whole sky from `extinction_query` and
    `value_query` (only when `value_name == "limiting_magnitude"`), `pipeline` and `obs_time` from the info
    (`obs_time` converted to `pyobs.utils.time.Time`).
- [x] Config: `zenith_radius: float = 20.0` (0 < r <= 90) and `min_coverage: float = 0.5` (0 to 1) on
  `Application.__init__`, validated like `error_after_failures`; add to `example.yaml` and
  `docs/source/index.rst`.
- [x] `Application(Module, ICloudCover)`: `get_cloud_cover` reads the latest measurement from the executor
  (`None` if there is none yet, or it is stale, same `stale_after` rule as the health check).
- [x] `open()`: publish a placeholder `CloudCoverState()` with `comm.set_state(ICloudCover, ...)` before
  anything else can fail, so `Module.open()` doesn't log the missing-state error.
- [x] `analyse()`: after a result, `await self.comm.set_state(ICloudCover, build_state(...))`. A result
  with no data in a cap gives `None`, not an exception. Publishing failures are logged, not raised, like
  the rest of `analyse()`.
- [x] Tests: unit tests for `fraction` (clear, overcast, masked area gives `None`, radius 0, NaN point,
  invalid arguments) on a hand-built `SkyPixelQuery`; for `build_state` day (no extinction) and night
  (photometric mode); an `Application` test that the placeholder is published at `open()` and the state
  after one frame (reuse the simulated-night fixtures in `tests/integration`).

### 5. and 6. Remove the HTTP server (one PR)

Decided during implementation: not only `/query/*` but the whole server goes (2026-11-30). `/weather` had no
consumer and is superseded by the state, `/status` is covered by the module state (the frame counters stay in
`ModuleStatus` and the log), and the dashboard images have no consumer either.

- [x] Delete `web_api/` (server, renderers, placeholders, query executor), `ServerConfig`, the `server`
  option, `pipeline/schedule.py` (only used by the placeholders) and the `aiohttp`/`pytest-aiohttp`
  dependencies. `Application` keeps the latest result itself.
- [x] Delete their tests; the end-to-end test checks `get_cloud_cover` and the module status.
- [x] `server:` removed from `example.yaml` and `examples/`; a config that still has it fails at startup.
- [x] `docs/source/index.rst` and `migration.rst`: the server is gone, point to `ICloudCover`.

### 7. Remove the field evaluators

- [x] Delete `measurement_log/field_evaluators/`, `Measurement`, `FieldConfig`, `FieldEvaluatorFactory`,
  `MeasurementLoggerFactory`; `MeasurementLogConfig.measurements` goes away. `_run_pipeline` returns the result and the
  `CloudCoverState` built from it (in the analysis thread), `analyse()` logs and publishes that state.
- [x] The Influx logger (`logger_strategies/influx.py`, the retry queue in `measurment_logger.py`) now writes
  `CloudCoverState` fields: `total`, `zenith`, `sky_brightness`, `extinction`, `limiting_magnitude`, as one
  point per image (measurement `cloudcover`, option `logger.measurement`) with `obs_time` as the point time;
  fields without a value are skipped. Keep `MemoryLog` for tests. The core `InfluxPublisher` + `BufferedPublisher`
  (`MIGRATE_TO_CORE.md` item 3) stays a separate, later move; this step only removes the field-evaluator
  layer.
- [x] Update `example.yaml`, docs and tests (`test_config.py` expects a `measurements` block).

Dropped fields (sun and moon cover, change since the last image, zero point) are not on the state; `zenith` is
now within `zenith_radius` of the zenith, not above an altitude.

### 8. Cleanup

- [x] `MIGRATE_TO_CORE.md`: mark item 8 done, item 3 reduced, add a pointer to the design doc.
- [x] Add the cloudcover side to the cross-repo reference: a line in this repo's `specs/design/index.md`
  (already added) and in cloudcover's own docs if it has a specs index (it has none today).

## GUI (optional, pyobs-gui)

### 9. Status display

- [ ] A small widget or status line for `ICloudCover` state (total, zenith, extinction, age of `obs_time`),
  following `weatherwidget.py` and its registration in `mainwindow.py`. Own plan in pyobs-gui's `specs/`
  if it grows beyond a label.
- [ ] All-sky image with cloud, extinction and limiting-magnitude overlays: planned in
  pyobs-allsky-cloudcover's `MIGRATE_TO_CORE.md`, item 9 (overlay product in cloudcover, overlay layers in
  qfitswidget, `CloudCoverWidget` in pyobs-gui). The GUI gets the product via a `NewImageEvent` from cloudcover,
  so no core change.

## Not in this plan

- A "too cloudy" threshold in `Mastermind` or the scheduler. Needs its own design once there is real data.
- Moving cloud cover into `IWeather` or `pyobs-weather` sensors.
- Altitude caps in the state (design doc, alternatives considered).
- The `InfluxPublisher`/`BufferedPublisher` move into core.

## Risks and things to check first

- **`min_coverage` and `zenith_radius` defaults** are guesses. Run them over the simulated presets and, once
  available, real frames before relying on the `None` rule.
- **`SkyPixelQuery` NaN semantics.** The "usable" share must count NaN as unusable and count pixels, not
  area; grid points are not equal-area. Check how `SphericalAltAzGenerator` distributes points before
  trusting a share of grid points as a share of sky.
- **Core release gate.** Cloudcover can't merge steps 4 to 7 to its main branch before the core release.
  Develop on a branch against core `develop` installed in editable mode.
- **Wire change.** Once released, changing `CloudCoverState` fields is a wire change (see
  `interface_versioning.md`); get the field set right in step 1.
- **Staged changes.** The cloudcover pipelines refactor is still uncommitted; commit it first so steps 4
  to 7 have a clean base.
