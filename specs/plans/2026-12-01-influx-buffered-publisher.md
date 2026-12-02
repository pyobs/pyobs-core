# Plan: `InfluxPublisher` and `BufferedPublisher` in core, cloudcover measurement log on top of them

Status: done (2026-12-02), except the manual outage check in step 8. Core 2.36.0, cloudcover 2.0.0. Design doc: `../design/influx-buffered-publisher.md`.

Repos: pyobs-core (steps 1 to 5), pyobs-allsky-cloudcover (6 to 8), pytel-dev (config, part of step 7).

Source: `pyobs-allsky-cloudcover/MIGRATE_TO_CORE.md`, section 3 and "What is left" item 1.

Facts are marked **[v]** (verified in code, 2026-12-01, core paths read from `develop`) or **[i]** (inferred, not
checked).

## Summary

Core gets two publishers. `InfluxPublisher` writes one InfluxDB point per call, with the kwargs as fields.
`BufferedPublisher` wraps any publisher: a call only puts the point in a queue, a background task writes it,
retries with exponential backoff and drops the oldest point when the queue is full. That is cloudcover's
`MeasurementLogger`, moved. The point time comes from a reserved `time=` kwarg (option A). Cloudcover then gets a
`publisher:` option (a pyobs object config, like `Seeing`), calls it once per image with
`time=state.obs_time.isot, **state_fields(state)`, and deletes `measurement_log/`. Core releases first (2.36.0),
then cloudcover moves its pin.

A blocker turned up on the way: importing `pyobs.utils.publisher` currently needs pandas, which only the `full`
extra installs, and cloudcover doesn't have pandas. Step 1 fixes that first.

## Findings

- **Publisher package** **[v]**:
  - `Publisher(Object)` has one abstract `async __call__(**kwargs)` (`pyobs/utils/publisher/publisher.py:7-15`).
  - Exported: `Publisher`, `CsvPublisher`, `LogPublisher`, `MultiPublisher` (`__init__.py:1-8`).
  - `HttpPublisher` is commented out entirely (`http.py`, also `__init__.py:6`), so it doesn't exist at runtime
    and needs no `time` handling.
- **pandas at import time** **[v]**:
  - `csv.py:4` has `import pandas as pd` at module level, and `__init__.py:1` imports `csv`. Any
    `from pyobs.utils.publisher import ...` therefore imports pandas.
  - pandas is only in the `full` extra (`pyproject.toml:34-36`), not in base deps (`:9-25`).
  - Cloudcover's `uv.lock` has no `pandas` package but does have `influxdb-client` (1.50.0, from its `influx`
    extra).
  - Result: `class: pyobs.utils.publisher.BufferedPublisher` in a cloudcover config would fail with
    `ImportError: pandas` **[i, follows from the above; not run]**.
  - Core CI runs `uv sync --all-extras` (`.github/workflows/pytest.yml:23`), so it can't catch this.
  - The lazy-import pattern already exists in `vfs.py:13-14` (`TYPE_CHECKING`) and `vfs.py:231` (local import).
- **What callers pass** **[v]**:
  - `Seeing`: `time=Time.now().isot, seeing=...` (`seeing.py:114`), publisher built with `add_child_object`
    (`:43`).
  - `Acquisition`: `datetime=result.time.isot, ra, dec, alt, az, offset_*` (`acquisition.py:262-271`), with
    `CsvPublisher(log_file)` constructed directly (`:93`).
  - `FlatField`: `datetime=..., solalt, exptime, counts, filter, binning` (`flatfield.py:137-139`), direct
    construction (`:77`).
  - `ApplyOffsets`: `datetime=Time.now().isot, ...` (`applyoffsets.py:107`), direct (`:40`).
  - `FocusModel`: `datetime=Time.now().isot, ...` (`focusmodel.py:405`), via `get_object`, not
    `add_child_object` (`:168`), and reads the file back with `.data()` (`:429`).
  - Outside core: pyobs-brot (`brottelescope.py:410,466`) and pyobs-monti (`montitelescope.py:53`) build
    `CsvPublisher` directly.
  - No `Publisher` subclasses outside core were found under `~/code/pyobs`.
  - So only `Seeing` uses `time`; everything else uses a `datetime` column name.
- **How other publishers would treat `time`** **[v]**:
  - `CsvPublisher` turns all kwargs into one row (`csv.py:34`), so `time` stays a column.
  - `LogPublisher` prints `k=v` for every kwarg (`log.py:30`).
  - `MultiPublisher` forwards the kwargs unchanged (`multi.py:35-37`).
  - Option A needs no change to any of these.
- **Object lifecycle** **[v]**:
  - `add_background_task` must be called before `open()` (`object.py:393-411`).
  - `open()` starts the autostart tasks, then opens the children (`:413-427`).
  - `close()` closes the children, then cancels the tasks without awaiting them (`:439-451`).
  - `add_child_object` → `get_object` injects `comm`, `vfs`, `timezone` and `observer`, and registers the object
    as a child once (`_owned`) (`:485-529`, `:614-638`).
  - `MultiPublisher` already nests publishers this way (`multi.py:23-25`).
  - `Module.close` calls `Object.close` before closing comm (`module.py:447-452`).
  - `BackgroundTask` quits the parent if the function returns more than 3 times within 10 s with `restart=True`
    (`background_task.py:49-58`), so the worker must never return or raise.
- **Cloudcover today** **[v]**:
  - `MeasurementLogger` (`measurement_log/measurment_logger.py:13-82`): deque, `submit` never blocks, `run`
    writes via `asyncio.to_thread`, backoff from `retry_min` doubling to `retry_max`, drop-oldest at `max_queue`.
    When a write succeeds, it pops the head only if the head is still that point (`:81`).
  - `Influx` (`logger_strategies/influx.py:10-28`): `Point(measurement).time(obs_time)`, `float(value)` for every
    non-None field, synchronous `write_api` per call, `timeout` in seconds converted to ms.
  - Config is `measurement_log: {logger: {type: influx|memory|none, url, bucket, org, token, timeout,
    measurement}}`, validated with `extra="forbid"` (`config.py:16-37`), then dumped to a dict for
    `MeasurementLogFactory` (`application.py:96-97`).
  - The worker is a background task (`application.py:110`). Each result is submitted with
    `measurement.obs_time` (an aware datetime) (`:251`).
  - `state_fields` returns 5 floats or None (`cloud_cover.py:80-88`). `state.obs_time` is a `Time`
    (`cloud_cover.py:77`).
  - Unknown top-level keys: `Application` passes `**kwargs` to `Module`, and `Object.__init__` raises on leftovers
    (`object.py:368-389`). `watch` already gets its own `ValueError` with a migration hint
    (`application.py:66-70`).
- **Cloudcover configs with `measurement_log`** **[v]**:
  - `example.yaml:68-78`
  - `examples/{rpi-hq,zwo-asi224mc,zwo-asi178mm,budget-8bit}.yaml` (influx)
  - `examples/rpi-cm3-wide-indi-allsky.yaml:102` (none)
  - `deploy/saao/config.yaml:108` (none)
  - `pytel-dev/configs/cloudcover.yaml:40` (none)
  - Docs: `docs/source/index.rst:64,87-97`, `docs/source/migration.rst:56-59`, `Readme.md:9`.
  - Tests: `tests/unit/{test_config,test_application,test_overlay}.py`, `tests/unit/measurment_log/`,
    `tests/integration/test_end_to_end.py` (incl. `test_real_influxdb`, `:124-161`).
- **Influx in core** **[v]**: `influxdb-client` is in `full` (`pyproject.toml:40`). `pyobs/utils/influxdb.py:9`
  imports it at module level and is a `logging.Handler`, not reusable here. pyrefly has no ignore entry for
  `influxdb_client` (`pyrefly.toml`), and `influxdb.py` type-checks today **[i]**.
- **Versions** **[v]**: core `pyproject.toml` is at 2.35.0, `CHANGELOG.md` has an empty `[Unreleased]`, so the
  next release is 2.36.0. Cloudcover pins `pyobs-core>=2.35,<3`.

## Decision: timestamp

Recommendation: **option A**, `time=` as a reserved kwarg that only `InfluxPublisher` interprets.

- **Why A:**
  - `Seeing` already passes `time` **[v]**.
  - The other publishers need no change and keep `time` as a column/log entry **[v]**.
  - No subclass signatures change.
  - Existing CSV files keep their columns.
- **Option B** (`async __call__(self, time: Time | None = None, **kwargs)` on the base class):
  - Every subclass signature changes, and `CsvPublisher` would have to write `time` back as a column to keep the
    files the same. That is more churn for the same result.
  - Nothing outside core subclasses `Publisher` **[v]**, so B is also cheap; it just has no extra benefit right
    now.
- **Rules for `InfluxPublisher`:**
  - `time` is removed from the fields and used as the point time.
  - Accepted: `Time`, `datetime` (naive is treated as UTC) or `str` (parsed with `Time(value, scale="utc")`,
    which covers Seeing's `isot`).
  - Missing `time` gives server time (the `Point` has no time). Unparseable `time` raises `ValueError`.
  - The key is fixed to `time`. The `datetime=` callers (`Acquisition`, `FlatField`, `FocusModel`,
    `ApplyOffsets`) only write CSV today; a configurable key can come when one of them needs Influx.
- **Not changed:** the `datetime=` callers stay as they are. Renaming their column would change existing CSV
  files and the pyobs-brot/monti pointing logs.

## Order and why

1. Fix the pandas import first, because cloudcover can't load any publisher class without it.
2. Then `InfluxPublisher`, then `BufferedPublisher`.
3. Release core 2.36.0.
4. Switch cloudcover; it can't import the new classes before the release.
5. Run the real-InfluxDB integration test once before tagging cloudcover. Nothing in either repo has ever written
   to a real InfluxDB **[v: MIGRATE section 3]**.

## Core (pyobs-core)

### 1. `pyobs.utils.publisher` importable without pandas

- [x] `csv.py`: move `import pandas as pd` under `TYPE_CHECKING` and into `__call__`/`data()` as local imports
  (pattern from `vfs.py:13-14,231`). Keep `from __future__ import annotations` so the `pd.DataFrame` return hint
  still works.
- [x] Test `tests/utils/publisher/test_csv.py` (not `test_imports.py`; it also has a first `CsvPublisher`
  behaviour test, there was none): in a subprocess, set `sys.modules["pandas"] = None`, then import
  `pyobs.utils.publisher` and every exported class. Step 3 adds `influxdb_client` to the blocked modules. This is
  the only check of "works with base deps", because CI installs all extras **[v]**.
- Done when: the test passes and `CsvPublisher` behaves as before (existing acquisition/flatfield tests).
- Risk: low.

### 2. Design doc

- [x] `specs/design/influx-buffered-publisher.md`:
  - The timestamp decision above.
  - Field type rules (step 3).
  - Queue semantics, permanent vs. transient errors, close/flush (step 4).
  - What is lost on restart: the queue is in memory, same as cloudcover today.
  - Why cloudcover doesn't wrap automatically (open question 2).
- [x] Lines in `specs/design/index.md` and `specs/plans/index.md`.
- Done when: accepted.

### 3. `InfluxPublisher`

- [x] `pyobs/utils/publisher/influx.py`: `InfluxPublisher(Publisher)` with `__init__(url, org, bucket, token,
  measurement, timeout=10.0, **kwargs)`.
  - Import `influxdb_client` inside `__init__`. On `ImportError`, raise with the hint "needs influxdb-client
    (`pyobs-core[full]` or `pip install influxdb-client`)". The module must not import it at top level (step 1
    test).
  - Build `InfluxDBClient(url, token, org, timeout=int(timeout * 1000))` in `__init__` (it doesn't connect
    **[i]**). `close()` closes the client, then calls `super().close()`.
  - `__call__`: build the `Point` (measurement, time per the decision above, fields), then
    `await asyncio.to_thread(write)` with a synchronous `write_api`, as cloudcover does (`influx.py:27-28`).
    Raises on failure; buffering is `BufferedPublisher`'s job.
  - **Field types:**
    - `None` is skipped.
    - `bool` stays bool.
    - Other `numbers.Real` (incl. numpy) become `float`.
    - `str` stays str.
    - Anything else raises `TypeError` before any I/O.
  - Floats for all numbers avoid InfluxDB's per-field type conflicts (an `int` point after `float` ones is
    rejected) and match cloudcover (`influx.py:25`).
  - No fields left after filtering: log at debug level and return without writing.
- [x] Export it in `__init__.py`. Importing `influx.py` is safe after the lazy import.
- Tests `tests/utils/publisher/test_influx.py` (`pytest.importorskip("influxdb_client")`, mock `WriteApi.write` as
  cloudcover's `tests/unit/measurment_log/test_influx.py` does):
  - point time from `str`, `Time`, aware and naive `datetime`; no `time` means no point time
  - `time` not written as a field; None skipped; int becomes float; bool and str kept; a list raises `TypeError`
  - measurement name; `timeout` converted to ms
  - nested in `MultiPublisher` via config dict
- Done when: tests pass, ruff/black/pyrefly clean.
- Risk: influxdb-client stubs are partial. If pyrefly complains, use a local `# type: ignore` on the client calls
  rather than an ignore entry in `pyrefly.toml`.

### 4. `BufferedPublisher`

- [x] `pyobs/utils/publisher/buffered.py`: `BufferedPublisher(Publisher)` with `__init__(publisher: Publisher |
  dict, max_queue=10000, retry_min=2.0, retry_max=300.0, flush_timeout=5.0, **kwargs)`.
  - Check `max_queue >= 1` and `0 < retry_min <= retry_max`, else `ValueError`.
  - `self._publisher = self.add_child_object(publisher, Publisher)`, as `MultiPublisher` does. The inner
    publisher gets `vfs`/`comm` injected and is opened and closed with this one **[v]**.
  - `self.add_background_task(self._worker, restart=True)` in `__init__` **[v requirement, object.py:398]**.
  - `__call__(**kwargs)`: append a copy of the kwargs dict to a `collections.deque`. If full, drop the oldest and
    log a warning. Set an `asyncio.Event`. Never awaits I/O and never raises.
    - If `not self.opened`, log a warning once: "not opened, points queue but aren't written". This catches
      direct construction like the `CsvPublisher(log_file)` call sites **[v]**, which are never opened.
  - `_worker`: the loop from `measurment_logger.py:53-82`, but awaiting `self._publisher(**item)` directly. The
    inner publisher does its own threading (step 3).
    - Pop the head only if it is still the same dict (`is`).
    - Catch `Exception`, never return, so `BackgroundTask` doesn't quit the module
      **[v background_task.py:49-58]**.
    - Log "works again" after a recovery.
  - **Permanent errors:** `TypeError`/`ValueError` from the inner publisher drop that point with an error log
    instead of retrying. Otherwise one bad point blocks the queue until 10000 newer ones push it out (cloudcover
    has this today **[v]**). See open question 3 for InfluxDB 4xx.
  - `close()`:
    - If the queue isn't empty and the last write succeeded, wait up to `flush_timeout` for an internal "drained"
      event. On timeout, log how many points are lost.
    - Then stop the worker (`self._stop_background_tasks()`).
    - Then call `super().close()`, which closes the inner publisher. The worker is stopped first so it doesn't
      write through an already-closed client (`Object.close` order: children first **[v]**).
  - Read-only `pending` and `failures` for tests and status.
- [x] Export it. `docs/source/api/utils/publisher.rst`: add both classes, plus a config example:
  `publisher: {class: pyobs.utils.publisher.BufferedPublisher, publisher: {class:
  pyobs.utils.publisher.InfluxPublisher, url: ..., ...}}`
- Tests `tests/utils/publisher/test_buffered.py`, with a fake inner `Publisher` (records calls, can fail N times,
  can block):
  - port cloudcover's three `test_measurement_logger.py` cases: retry/backoff, drop-oldest at `max_queue`, slow
    writer doesn't block `__call__`
  - `TypeError` point dropped, later points still written
  - `close()` flushes within `flush_timeout`; `close()` with a failing inner publisher returns after about
    `flush_timeout`, not after the backoff
  - warning when called while not opened
  - built from a config dict through `Module.add_child_object`, opened and closed with the module
  - `Seeing` with `BufferedPublisher(fake)`: one point with `time` and `seeing`. No `Seeing` code change is needed
    **[v seeing.py:43]**.
- Done when: tests pass, ruff/black/pyrefly clean.
- Risk: timing-based tests. Use small `retry_min`, and wait on `pending == 0` with a timeout instead of fixed
  sleeps.

### 5. Changelog and core release

- [x] `CHANGELOG.md` `[Unreleased]`, Added: `InfluxPublisher`, `BufferedPublisher` (plan and design links). Fixed:
  `pyobs.utils.publisher` importable without pandas.
- [x] Release 2.36.0 with `do-python-release`.
- Done when: tag and PyPI package published.

## Cloudcover (pyobs-allsky-cloudcover)

### 6. `publisher` option, `measurement_log/` removed

- [x] `application.py`:
  - Replace `measurement_log: dict | None` with `publisher: Publisher | dict[str, Any] | None = None`, then
    `self._publisher = self.add_child_object(publisher, Publisher) if publisher is not None else None`.
  - Remove the `MeasurementLogger`/`MeasurementLogFactory` imports and the `run` background task
    (`:20-21,96-97,110`).
  - If `"measurement_log" in kwargs`, raise a `ValueError` with the replacement config, same style as `watch`
    (`:66-70`). No automatic translation (open question 1).
- [x] Result path (`:251`):
  - `await self._publisher(time=state.obs_time.isot, **state_fields(state))` inside `try/except Exception` that
    logs and goes on. The result counts either way, as for the overlay product **[v :263-270]**.
  - With a `BufferedPublisher` the call returns at once. A bare `InfluxPublisher` would delay the next frame by up
    to its `timeout`; documented, not prevented.
- [x] Delete `pyobs_cloudcover/measurement_log/` (incl. stale `__pycache__`), `config.py`
  `LoggerConfig`/`MeasurementLogConfig`, and the mypy override for `...logger_strategies.influx` in
  `pyproject.toml`.
- [x] Keep the `influx` extra (`influxdb-client>=1.49.0`) so users don't need `pyobs-core[full]`. Update its comment
  to mention `InfluxPublisher`.
- [x] Pin `pyobs-core>=2.36,<3`, `uv lock`.
- [x] Tests:
  - A `RecordingPublisher(Publisher)` in `tests/conftest.py` replaces `MemoryLog`, passed as an instance
    (`publisher=RecordingPublisher()`; `add_child_object` accepts objects **[v]**). Update
    `test_application.py:28,117-130`, `test_overlay.py:168`, `test_config.py:9-49` and
    `test_end_to_end.py:19,44,73,172`.
  - `test_config`: `measurement_log` raises with the hint. A `publisher` dict with an unknown class fails at
    startup.
  - Point time equals the frame's `obs_time`, not now.
  - Delete `tests/unit/measurment_log/` (moved to core in steps 3 and 4).
  - `test_real_influxdb`: config becomes `publisher: {class: BufferedPublisher, publisher: {class:
    InfluxPublisher, ...}}`. Additionally assert the point's `_time` equals the simulated frame time.
- Deviations: the point time is `obs_time` as a `datetime`, not `.isot` (`InfluxPublisher` takes both). The extra is
  `influx = ["pyobs-core[influx]>=2.36"]`, not `influxdb-client` directly. The test doubles (`MemoryPublisher`,
  `FailingPublisher`) are in `tests/memory_publisher.py`, not `conftest.py`. Not done: a test that a `publisher`
  dict with an unknown class fails, and the `_time` assertion in `test_real_influxdb`.
- Done when: `pytest`, `ruff`, `mypy` clean; no `measurement_log` left outside `migration.rst` and
  `MIGRATE_TO_CORE.md`.

### 7. Configs and docs

- [x] `example.yaml`, `examples/{rpi-hq,zwo-asi224mc,zwo-asi178mm,budget-8bit}.yaml`: `publisher:` with
  `BufferedPublisher` around `InfluxPublisher` (`measurement: cloudcover` written out, since the core class has no
  cloudcover default).
- [x] `examples/rpi-cm3-wide-indi-allsky.yaml`, `deploy/saao/config.yaml`, `pytel-dev/configs/cloudcover.yaml`:
  delete the `measurement_log: {logger: {type: none}}` block. These run on old versions or aren't installed yet
  **[v MIGRATE item 2]**, but they would be rejected after the update.
- [x] `docs/source/index.rst` (outline, the "one point per image" paragraph, extra), `Readme.md:9`, and
  `migration.rst` item 7: old block → new block, and `type: none` → leave `publisher` out.
- [x] `MIGRATE_TO_CORE.md`: item 3 done, item 7 "logger config still dumped" done, "What is left" item 1 struck.
- Not done: `test_config` still loads only `example.yaml`, not `examples/*.yaml`.
- Done when: every example config loads in `test_config` (it already loads `example.yaml` **[v]**; extend it to
  `examples/*.yaml` if not covered).

### 8. Real InfluxDB once, then cloudcover release

- [x] Run `uv run --group integration pytest -m integration -k real_influxdb` on a machine with Docker. It has
  never run before, so fix the test itself first if needed (testcontainers API, credentials). It passed unchanged,
  run with `uv run --with 'testcontainers[influxdb]'` (testcontainers is not in the dev group).
- [ ] Also once by hand: stop the container mid-run and restart it. Check that the queued points arrive and that
  the log shows one warning per backoff step plus "works again".
- [x] Tag cloudcover (2.0.0, the first 2.x release; the version was `2.0.0.dev0`).
- Done when: test green, outage check done, release out. Open: the outage check.

## Risks

- **pandas import** (step 1): without it, the cloudcover switch fails at startup, and core CI can't see it.
- **Points lost on restart or long outages:** the queue is memory only. At 1 frame/min, 10000 points is about a
  week. Same as today.
- **Poison point:** a point InfluxDB always rejects blocks the queue unless classed as permanent (step 4, open
  question 3).
- **Unbuffered `InfluxPublisher`:** each call can take up to `timeout` and raises on failure. `Seeing` would log
  an exception per image. Docs must recommend the wrapper.
- **Config break:** every cloudcover config with `measurement_log` must change (7 files in 2 repos **[v]**).

## Open questions

1. **Translate the old `measurement_log` config automatically?** Proposal: no. Raise with the new block in the
   message, as for `watch`. Cloudcover is `2.0.0.dev0` **[v]** and all configs are known (step 7).
2. **Decided: no.** **Should cloudcover wrap its publisher in `BufferedPublisher` itself?** Proposal: no, keep the
   config explicit and the examples always buffered. Cloudcover catches and logs publisher errors (step 6). Revisit
   if someone runs it unbuffered by accident.
3. **Decided: yes.** **InfluxDB 4xx (e.g. 400 field type conflict) is permanent, but 401/5xx/connection errors
   aren't.** Proposal: `InfluxPublisher` turns an `ApiException` with status 400 or 422 into `ValueError`, so
   `BufferedPublisher` drops the point; everything else is retried. Synchronous writes raise
   `influxdb_client.rest.ApiException` with `.status` (1.50.0) **[v]**.
4. **Decided: yes.** **Core extra just for Influx** (`influx = ["influxdb-client>=1.49.0"]`)? Proposal: yes, small
   and keeps `full` optional for such users; the error hint then names `pyobs-core[influx]`. Cloudcover keeps its own
   extra either way.
5. **`Seeing` uses `Time.now()`, not the image's `DATE-OBS`** **[v seeing.py:114]**. Proposal: separate small change
   after this plan, using `time_from_header` from 2.34.0.

## Left out on purpose

- `time_key` (configurable name of the time kwarg) and static `tags` in `InfluxPublisher`: cloudcover needs
  neither, and both are optional keys that can be added later without breaking configs.

## Critical files

- `pyobs/utils/publisher/csv.py`
- `pyobs/utils/publisher/__init__.py` (new `influx.py`, `buffered.py` next to it)
- `pyobs/object.py` (lifecycle: `add_background_task`, `open`, `close`, `add_child_object`)
- cloudcover `pyobs_cloudcover/application.py`
- cloudcover `pyobs_cloudcover/measurement_log/measurment_logger.py` (logic to port, then delete)
