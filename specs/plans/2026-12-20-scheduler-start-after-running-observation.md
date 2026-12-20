# Plan: scheduler must start after the running observation, never in the past

Status: **implemented** (2026-12-20)
Repos: pyobs-core

Facts are marked **[v]** (verified in code, 2026-12-20) or **[i]** (inferred or reported, not checked).

## Problem

Found in the first-night tests of MONET/N (2026-12-20), config `trigger_on_every_update: true`,
`trigger_on_task_finished: true`, `trigger_on_task_started` default (False), safety time 60 s.

`Scheduler._schedule_worker` (`pyobs/modules/robotic/scheduler.py`, ~l. 318) has an inverted comparison:

```python
if running_obs is not None and running_obs.end < start:
    start = Time(running_obs.end)
```

1. **Overlap** [i]: observation 1327 (task monetn-test-001) was in_progress until 03:02:52. A replan at 02:34:38
   (task merit changed) gave start = 02:34:58. `running_obs.end` is later than start, so the condition is false and
   observation 1372 was planned 02:34:58 to 02:50:43, on top of the running one.
2. **Past start** [i]: a stale in_progress observation (1145, left behind when Mastermind was stopped by SIGTERM,
   end 02:22:55) made the condition true. Start jumped into the past and observations at 02:21:45 and 02:22:55 were
   planned. Mastermind skipped them ("Time since start of window (527.0) too long (>300.0)").
   `clear_schedule(start)` with a past start also cancels pending observations from that time.

The line dates from the backend refactor (ea95dd0e) [v].

## Findings

- **`running_obs.end` is the ETA** [v]. Mastermind sets `observation.start = now` and `observation.end = now +
  task.duration` when it sets IN_PROGRESS (`mastermind.py` ~l. 290-300) and `end = now` on completion/failure. A
  stale in_progress observation keeps a past ETA.
- **Finish race** [v]. Mastermind sends `TaskFinishedEvent` before it stores COMPLETED. A finish-triggered
  reschedule can briefly see the finished observation as in_progress with `end` = ETA (future if finished early).
- **`trigger_on_task_started`** [v] sets `_schedule_start` to the ETA, which equals the running end. Consistent
  with the fix. Other triggers use now or an event ETA. `_schedule_start` is never reset, the `now + safety` floor
  covers old values.
- **`end` is computed before the adjustment** [v]: `end = start + schedule_range` comes before the running-obs
  block, so a shifted start shortens the planning range.
- **`get_current_observation` per backend** [v]:
  - portal (`pyobs/robotic/storage/portal/observationarchive.py` ~l. 232), memory, filesystem: first in_progress
    observation, `time` ignored. With a stale and a real one at the same time (likely tonight: 1145 and 1327) the
    result depends on list order.
  - lco (`lco/observationarchive.py` -> `_schedulereader.get_task`): window containing `time`, not state based.
    Fine as is.
- **`clear_schedule(start)`** [v]: memory cancels pending with `end > start`, filesystem keeps `end <= start`,
  portal sends `after=start`. Server side semantics of `cancel_observations` not checked [i]. With
  start >= running end, pending observations overlapping the running one are cleared, as wanted.
- **Merits** [v]: `PerNightMerit` and `IntervalMerit` (`pyobs/robotic/scheduler/merits/`) count only COMPLETED.

## Decisions

- Start = `max(_schedule_start, now + safety_time, running_obs.end)`. A running observation whose end is in the
  past (stale, or overrun beyond its ETA) is ignored, never planned before `now + safety_time`.
- `end` is computed after the start adjustment.
- Backends portal, memory, filesystem return the in_progress observation with the latest `end`. LCO unchanged.
- Merits unchanged. Trade-off: an in_progress observation is not counted, so a task can be planned again right
  after its running run until that one is COMPLETED (e.g. `count=1` planned twice). Counting IN_PROGRESS would also
  need rules for aborted/failed runs. Out of scope.
- No guard against the finish race (see Risks).

## Steps

1. `scheduler.py`, `_schedule_worker`:
   ```python
   start = self._schedule_start
   if start - Time.now() < self._safety_time:
       start = Time.now() + TimeDelta(self._safety_time)
   running_obs = await self._schedule.get_current_observation(self._task_archive)
   if running_obs is not None and running_obs.end > start:
       log.info(...)  # start pushed to end of running observation
       start = Time(running_obs.end)
   end = start + TimeDelta(self._schedule_range)
   await self._schedule.clear_schedule(start)
   ```
   Comment: Mastermind overwrites `end` with the ETA, a past `end` means stale or overrun, so it is ignored.
2. Portal, memory, filesystem `get_current_observation`: of all in_progress observations return the one with the
   latest `end`.
3. Tests, `tests/modules/robotic/test_scheduler.py` (helpers `make_scheduler`, `make_obs`, `make_async_gen`):
   - Rewrite `test_schedule_worker_uses_running_observation_end_as_start` (~l. 605), it encodes the bug.
   - Running obs ends after `now + safety` -> start == running end (scenario 1). Assert on
     `clear_schedule.await_args.args[0]` and the start passed to `_scheduler.schedule`.
   - Stale running obs (end in the past) -> start ~= `now + safety`, not in the past (scenario 2).
   - `_schedule_start` far in the future, running obs ends earlier -> start stays `_schedule_start`.
   - `end` passed to the scheduler == start + `schedule_range` after the shift.
   - Backends: memory (`tests/robotic/storage/memory/test_memory_archives.py`), filesystem
     (`.../filesystem/test_yaml_archives.py`), portal (`.../portal/test_portal_archives.py`): stale + current
     in_progress -> the one with the later end.
4. `CHANGELOG.md`: top has no `[Unreleased]` section, add one with `### Fixed`: scheduler no longer plans over the
   running observation and ignores a stale in_progress observation instead of planning into the past.

## Verification

`uv run ruff check`, `uv run black --check`, `uv run pyrefly check`,
`uv run pytest tests/modules/robotic/test_scheduler.py tests/robotic/storage -q`. Real confirmation is the next
MONET/N night with `trigger_on_every_update: true`.

## Risks / follow-up

- **Finish race**: for a short moment after `TaskFinishedEvent` the finished observation can still be in_progress
  with a future ETA, so that one reschedule starts at the ETA instead of now. The next update fixes it. A guard
  (ignore running obs when `_current_task_id is None`) would lose protection after a scheduler restart mid-task.
- **Overrun beyond ETA**: running obs end in the past but the task still runs, the scheduler may plan at
  `now + safety`, Mastermind starts late or skips. `allowed_overrun` limits it.
- The stale in_progress observation itself is not cleaned up here, that belongs to the Mastermind
  shutdown/startup state handling (separate plan).
- Portal `cancel_observations?after=` semantics unchecked.
