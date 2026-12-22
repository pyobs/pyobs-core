# Plan: run the on-demand scheduler in its own process

Status: **implemented, released in 2.53.0** (2026-12-22), comparison of one night on MONET/N still open
Repos: pyobs-core

Supersedes step 4 of [2026-08-05-scheduler-archive-prefetch-for-process-isolation.md](2026-08-05-scheduler-archive-prefetch-for-process-isolation.md).

Facts are marked **[v]** (verified in code or measured, 2026-12-22) or **[i]** (inferred, not checked).

## Problem

The `scheduler` module on MONET/N logs "Event loop stalled" in most schedule runs: 46 times between 2026-12-21 18:00
and 2026-12-22 01:20 UTC, against once each for seven other modules [v]. A typical stall is one block of 0.5 to 1 s. The
"recovered after 2.7s total" in the log includes about 2 s of check intervals [v].

It is not a blocking call. `trace_stalls` (2.52.0) gave 135 stack dumps for one run of 4 minutes [v]:

- The event loop was in an SSL read in 83 dumps, in `_read_ready__get_buffer` in 15 and in `select` in 15.
- The `pyobs-scheduler` thread was nearly always inside astropy, called from a constraint or merit.

So the loop waits for the GIL, which the worker thread of `run_cpu_bound` holds. Reproduced locally with astropy
transforms in a thread next to an asyncio loop [v]:

| switch interval | max. loop lag | transforms/s |
|---|---|---|
| 5 ms (default) | 6.6 s | 427 |
| 1 ms | 23 to 32 ms | 384 to 415 |
| 0.5 ms | 20 to 50 ms | 390 to 412 |

The probable reason for lags far above 5 ms: numpy releases the GIL and takes it back all the time, which restarts the
waiting thread's timeout [i].

The plan from 2026-08-05 dropped its process step because a stress test on 2026-08-15 found no GIL contention. The
dumps from MONET/N contradict that.

## Decisions

1. **One process per schedule run**, like `AstroplanScheduler`. A process pool per evaluation (the old step 4) would
   send all tasks and the history again for every time step, and lose the `DataProvider` cache and the resolved dynamic
   targets, which are both changed during evaluation.
2. **Blocks are streamed back one by one.** The first task has to reach the portal quickly (4 to 10 s on MONET/N, a full
   run takes about 4 min [v]).
3. **One shared helper** for both schedulers (Tim, 2026-12-22).
4. **`spawn`, set explicitly.** Fork from a process with threads can deadlock, copies the numpy random state (the same
   `RandomMerit` values in every run), and is no longer the default on Linux from Python 3.14. It also hides pickling
   problems. Cost: 0.8 to 0.9 s start and import and 110 MB per run, measured on a desktop [v], more on MONET/N [i].
5. **A task that cannot be pickled is skipped**, with an error naming the task and the reason (Tim, 2026-12-22).
6. **A new update kills the running calculation** immediately (Tim, 2026-12-22).

Rejected: `sys.setswitchinterval(0.0005)`. One line and it works in the test above, but it costs 4 to 9% and only
reduces the contention. It remains an option as a quick fix if this plan takes long.

## Design

### 1. Pickling: drop live objects (`pyobs/utils/serialization.py`)

Models carry `_comm` and `_vfs`, so tasks from a real archive cannot be pickled today. `BaseModel.__getstate__` returns
the state with both set to None. It covers all nested models, and the originals and `model_copy()` keep theirs [v].

Every built-in constraint, merit and target, `Observer`, `InstrumentCapabilities`, `Observation` and `DataProvider`
already survive a pickle round trip without comm and vfs [v].

### 2. Shared helper (`pyobs/robotic/scheduler/_process.py`)

```python
async def run_in_process(func, *args, abort: asyncio.Event) -> AsyncIterator[Any]
```

- `func(*args, emit)` is a module-level function, `emit(item)` sends one item to the parent.
- Messages: `("item", x)`, `("log", record fields)`, `("error", traceback)`, `("done", None)`.
- The parent polls every 0.1 s as `AstroplanScheduler` does now, including the check for a process that died without
  sending anything (`RuntimeError` with the exit code).
- The `finally` block kills and joins the process if it still runs. That covers abort, an exception, and a caller that
  leaves the `async for` early. The process is a daemon, so it also ends with the module.
- A new queue for every run, since a killed process can leave a broken one behind.

The child is a new interpreter, so it needs from the parent:

- **IERS settings** (`auto_download`, `auto_max_age`, `iers_degraded_accuracy`). Without them, the child could download
  tables or fail on old predictions, even with `iers_offline`.
- **Logging.** No handlers exist in the child. Records are sent through the queue and logged in the parent, so they get
  the module name.
- **The RuntimeWarning filter** of `application.py`, which turns them into errors. Kept the same, so that a run behaves
  as before.

### 3. `OnDemandScheduler`

- `schedule()` stays the public interface: prefetch and freeze as now, then start the process.
- Tasks are pickled one at a time in the parent, so a bad one can be skipped and named. The child gets the bytes, and
  reports tasks it cannot load the same way.
- Observations in the prefetched history are sent with the task ID instead of the full task.
- The child runs the existing `schedule_in_interval()` and `evolve()`, and evaluates constraints and merits directly.
- An item is `(task index, start, end, priority, target)`. The parent builds the `Observation` with its own task object.
  The index avoids problems with missing or duplicate IDs.
- The calculation moves to module level or to a class without comm and archive, since the scheduler itself cannot be
  pickled.
- `_executor.py` (`run_cpu_bound`) is removed.

### 4. Pickers

`CsvPicker` reads its file through the VFS on first use, which the child does not have. `Picker` gets an
`async def prepare(self) -> None`, by default without effect. `CsvPicker` loads its file there, and `schedule()` calls it
for all dynamic targets before pickling. If it fails, the task is skipped with an error.

### 5. Abort (`pyobs/modules/robotic/scheduler.py`)

`_need_update` is only checked when a block arrives. All places that set it for a new run (`_trigger_reschedule`, `run()`
and `_update_schedule()` once it has decided) also call `self._scheduler.abort()`. The check after the loop stays: it
covers an update that comes in just before `schedule()` clears the abort event.

Also `close()` has to abort, so that a restart does not wait for a running calculation.

### 6. `AstroplanScheduler`

Uses the helper and moves to `spawn`. Its results still come at the end, since astroplan has no intermediate ones.

### 7. Module name in stall traces

The thread of `trace_stalls` does not inherit the context, so the dumps are logged as `()`. It has to run in a copy of the
context (`contextvars.copy_context().run`).

## Changes during implementation

- **IERS and leap second tables are sent to the child** (4.7 MB, 15 ms) instead of only the settings, and downloads are
  always off there. With only the settings, the child loaded the tables again in every run and downloaded them when they
  were outdated, which took 14 s in a test [v].
- **A pipe instead of a queue**, and the signature is `func(emit, *args)`. `func` can be async.
- **The child builds its own scheduler** from the class and its settings, and calls the new
  `OnDemandScheduler.calculate()`. The wrong `__module__` of the class had to go, since it prevented pickling.
- **`Scheduler._schedule_worker` no longer swallows `CancelledError`.** Its background task then started it again, and
  the module hung for 35 s on shutdown during a run. Because of that, `close()` needs no abort of its own: the cancel
  closes the iterator, which kills the process.
- **`_update_schedule()` no longer resets `_need_update`** if only unimportant tasks have changed. That could drop an
  update requested by something else in the meantime.

Measured on a desktop, 7 tasks and 20 blocks, second run in the same process [v]:

| | first block | full run |
|---|---|---|
| thread (2.52.0) | 0.3 s | 7.8 s |
| process | 1.4 to 1.6 s | 6.1 to 6.4 s |

The schedules are identical.

## Risks

- **Third-party constraints, merits and pickers** that use `comm` or `vfs` during evaluation work today and fail in the
  child. This has to be in the changelog.
- **Scripts:** `estimate_duration()` runs in the child, so scripts are created there without comm and vfs. The built-in
  ones do not use them for the estimate [v], but creating one with a nested object (`DarkBiasScript.archive`) has to be
  tested.
- **`DarkBiasScript` with `match_science_exptimes`** estimates from a cache that lives in the process and is filled by
  `can_run()`. That runs in Mastermind, so the scheduler module should already use the fallback today [i]. To be checked.
- **Frequent updates:** if updates come faster than a full run, only the first block is ever submitted. That is already
  the case today, but the kill makes it stricter.
- **Load:** a run uses one core as before, but the event loop now runs in parallel. MONET/N has 4 cores at a load of 6 to
  9 [v].

## Tests

- Pickle round trip for every constraint, merit, target and picker, found through the subclasses, so that new ones are
  covered. Also a full task with comm and vfs objects that cannot be pickled.
- Same schedule as the current code for fixed inputs: several tasks with priorities, airmass, moon distance, a transit,
  per-night limits, `FollowMerit` and a dynamic target with a single candidate.
- The first block arrives before the run has ended.
- Abort kills the process and the next run works. Leaving the `async for` early leaves no process behind.
- Error in the child, and a child that exits silently.
- A task that cannot be pickled is skipped, the others are scheduled.
- IERS settings and log messages arrive.
- `Scheduler`: an update during a run aborts it and starts a new one.
- Loop lag: with a busy child, the loop stays below 0.5 s.
- `test_executor.py` goes away, `test_follow_periods.py` calls the merits directly.

## Steps

- [x] 1. `BaseModel.__getstate__` and pickle tests
- [x] 2. `_process.py` with tests
- [x] 3. `AstroplanScheduler` on the helper
- [x] 4. `Picker.prepare()`
- [x] 5. Reference schedule from the current code as test data, then `OnDemandScheduler` on the helper
- [x] 6. Abort in the `Scheduler` module
- [x] 7. Module name in stall traces
- [x] 8. Update the plan from 2026-08-05 and `steering/scheduler-cpu-bound-merit-evaluation-stalls-event-loop.md`: GIL
      contention is confirmed
- [x] 9. Release and install on MONET/N. First run there: no stalls, first task after 4 s, full run 3 min 53 s
- [ ] 10. Compare one night on MONET/N

Done when a night on MONET/N shows no stalls during schedule runs, the first task still arrives within about 10 s, and a
full run does not take longer than now.

## Found on the way

`CsvPicker._load()` copies the RA column before it multiplies it by 15 for `ra_unit: hour`. The constraints are therefore
checked at the wrong RA, while the returned target is correct [v, by reading]. Separate fix.
