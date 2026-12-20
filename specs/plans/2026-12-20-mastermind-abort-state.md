# Plan: Mastermind leaves observations in_progress after shutdown or crash

Status: proposed (2026-12-20). Issue: none yet.

Repos: pyobs-core.

Facts are marked **[v]** (verified in code, 2026-12-20) or **[i]** (inferred or reported, not checked).

## Summary

First-night tests of MONET/N (2026-12-20): when the Mastermind module is stopped by SIGTERM (systemd) while a task
runs, the observation stays `in_progress` in the portal forever. A stale `in_progress` then confuses the scheduler
(separate bug, planned separately: inverted running-observation check in `scheduler.py`).

The plan has two parts, one PR (small): (1) on shutdown, write ABORTED for the running observation from
`Mastermind.close()`, before the archive is closed; (2) on startup, mark observations that are still `in_progress`
as ABORTED, which also covers crashes and kill -9, where no shutdown code runs.

## Findings

- **Run loop only catches `Exception`** **[v]** (`pyobs/modules/robotic/mastermind.py`, `_run_thread`). On SIGTERM the
  task is cancelled with `CancelledError` (a BaseException), so none of the ABORTED/FAILED/COMPLETED updates run.
  `observation.state = IN_PROGRESS` is written to the archive just before the task starts (~l.292).
- **A handler in the run loop is too late** **[v]**. Order on SIGTERM: `Application._signal_handler` -> `Module.quit()`
  -> `Application._main` finally -> `module.close()` -> `Object.close()` closes the child objects first (the portal
  archive closes its aiohttp session) and only then `_stop_background_tasks()` cancels `_run_thread`. This matches
  the log ("Closing module..." before "Task _run_thread was cancelled"). A `CancelledError` handler in `_run_thread`
  runs after the session is closed. The comm is closed last (`Module.close`), so events can still be sent in `close()`.
- **No timeout in the HTTP helper** **[v]**. `http_request_with_retries` (`pyobs/utils/http.py:82`) neither retries
  nor times out, so the caller needs its own `asyncio.timeout`.
- **`get_current_observation` differs per backend** **[v]**. Portal, memory and filesystem return the first
  IN_PROGRESS observation (portal: from the poll cache `_observations`, filled by the first poll, which includes
  state `in_progress`). LCO (`pyobs/robotic/storage/lco/observationarchive.py`) is schedule/time-based and can
  return a non-in-progress observation; its `get_observations` needs an `LcoTask`, so there is no generic "list all
  in_progress" call. Startup code must check `obs.state` itself.
- **Mastermind ignores stale observations at startup** **[v]**. Nothing in `open()` or `_run_thread` looks at them.
- **ABORTED vs CANCELED** **[v]**. ABORTED is what Mastermind already uses for window overruns. The LCO archive maps
  ABORTED to config state FAILED and CANCELED to NOT_ATTEMPTED (`lco/observationarchive.py:33`), so CANCELED would
  claim the task never ran.
- **Scheduler** **[v]**. `Scheduler._on_task_finished` resets its current task on `TaskFinishedEvent` and
  `TaskFailedEvent`.

## Decisions

1. State is **ABORTED**, not CANCELED (see findings). Trade-off: the portal may show it like a failure, which is
   accurate for an interrupted run.
2. Set `observation.end = Time.now()`. The start of the run overwrote `end` with the ETA, so without it a stopped run
   shows a future end time. Same as the overrun path.
3. Send `TaskFailedEvent` on shutdown, best effort, so the scheduler does not wait for a dead task. Not at startup
   (nobody waits for that task; the scheduler reads the portal state).
4. Shutdown writes are time-limited and never raise, so a dead portal cannot hang or fail the shutdown.

## Step 1: write ABORTED on shutdown

`pyobs/modules/robotic/mastermind.py`:

- [ ] Override `close()`: call `await self._abort_current_observation()` before `await Module.close(self)`.
- [ ] `_abort_current_observation()`: return if `self._observation` is None or not IN_PROGRESS. Otherwise, inside
      `asyncio.timeout(5)`: set `end = Time.now()` and `state = ABORTED`, `update_observation`, send
      `TaskFailedEvent`, `_clear_current_task()`. Catch `Exception` (includes `TimeoutError`), log, never raise.
      Each of the three I/O steps in its own try, so a failing event does not skip the clear and the archive write
      is not lost to a failing event.
- [ ] Optional: `except asyncio.CancelledError: raise` around `run_task` with a comment why the write is in
      `close()`. Only if it makes the reason clearer; no behavior change.
- [ ] Check that after cancellation the loop cannot reach the COMPLETED write (cancel propagates out, so no).

## Step 2: abort stale observations at startup

- [ ] `_abort_stale_observations()`, called in `_run_thread` right after the initial `sleep(5)` (the portal cache is
      filled by then, `open()` is too early).
- [ ] Loop: `obs = await get_current_observation(self._task_archive)`; stop if None or not IN_PROGRESS or its id was
      seen before; otherwise set ABORTED (set `end = now` only if `end` lies in the future), `update_observation`,
      `log.warning`. Cap at 10 rounds (the portal cache does not change right after the PUT, hence the seen-ids set).
- [ ] Whole sweep in `try/except Exception` with a log line, so a failing sweep never stops the run loop.

## Step 3: tests, changelog

`tests/modules/robotic/test_mastermind.py` (reuse `make_mastermind`, `_prepare`, `make_observation`, `_sent`):

- [ ] close() mid-task: observation ABORTED, `end` close to now, `update_observation` awaited once, one
      `TaskFailedEvent`, archive write happens before `Module.close` (call order via a manager mock).
- [ ] close() with no task running: no archive or event calls.
- [ ] close() with the archive raising, and with it hanging (patched short timeout): returns, `Module.close` still
      runs.
- [ ] close() with `send_event` raising: archive write done, no exception.
- [ ] Sweep: IN_PROGRESS gets ABORTED; PENDING or None gets no update; archive raising does not stop the loop; the
      same id returned again does not loop forever.
- [ ] Existing `_run_briefly` tests: `_prepare` sets `get_current_observation = AsyncMock(return_value=None)`, since
      the `ObservationArchive` MagicMock would otherwise return a MagicMock.
- [ ] `CHANGELOG.md`: `## [Unreleased]` / `### Fixed`: a running observation is marked ABORTED (with end time) and a
      `TaskFailedEvent` is sent when Mastermind is stopped; observations still `in_progress` from a crash or kill are
      marked ABORTED at startup.

## Verification

- `uv run ruff check pyobs tests`, `uv run black --check pyobs tests`, `uv run pyrefly check`
- `uv run pytest tests/modules/robotic tests/robotic/storage -q`
- Manual (dummy setup, memory or portal archive): start a task, SIGTERM the process, check the state is ABORTED;
  fake a stale `in_progress`, restart, check it is ABORTED after the first loop.

## Risks and open points

- The abort is written before the script's cancel cleanup (stop telescope) has finished, and the event says
  "failed" a moment before the telescope stops. Harmless for the portal state **[i]**.
- A MultiModule with several Mastermind children: each child's `close()` runs the hook **[i]**, not checked.
- kill -9 during the 5 s timeout is not covered, only the startup sweep catches it.
- If the portal cache is empty at the sweep (first poll slow), the stale entry is missed until the next restart.
  Could re-run the sweep once after the first poll **[i]**, not planned.
- Out of scope: the scheduler's inverted running-observation check (separate plan).
