# Plan: control socket and restart for modules

Status: steps 1 (#1157), 2 (#1158), 3 (#1159) and 4 (#1160) released in 2.37.0, the rest is proposed.
Repos: pyobs-core, pyobs-qhyccd, pyobs-asi, pyobs-fli, pyobs-flipro, pyobs-sbig

## Summary

Every module started by pyobsd gets a Unix socket in the run directory, with five commands: `status`, `stop`,
`restart`, `log_level` and `stacks`. `pyobsd` uses it. A restart replaces the program in the same process, and the
module knows that it is a restart, so a cooled camera can stay cold instead of warming up for half an hour. Drivers
can request the same restart themselves, without the socket.

Why:

- `pyobsd restart` on a cooled camera warms it up first (1 °C/min by default, about 30 min from -10 °C). SIGTERM
  cannot say that the module comes right back.
- A module whose event loop is blocked ignores SIGTERM, since the handler runs in the loop, and nothing shows where it
  is stuck.
- Debug logging needs a restart, which often clears the problem.

## Decisions

- **Unix socket, not TCP.** File permissions control the access, and there is no port to manage.
- **The socket never operates the instrument.** No general method calls: they would bypass the ACLs of the comm and be a
  second RPC system. Also no `start` (no process to ask), no `kill` (a hung module cannot be trusted to do it, stays
  with pyobsd) and no config reload (that is a restart).
  - Amended 2026-12-09: reading the state a module already published (`comm.set_state`) is allowed, since it operates
    nothing. Local access counts as admin, the comm ACLs don't apply to it. See
    `2026-12-09-module-state-via-control-socket.md`. Method calls stay out.
- **The socket runs in its own thread**, so it answers while the event loop is blocked.
- **Restart by `os.execv` in the same process**, not by exiting. PID-file mode has nothing that would start the module
  again, and systemd would wait 10 s and count it as a failure. SIGTERM, SIGKILL and `systemctl` keep working as today.
- **`pyobsd restart` keeps cameras cold** if the driver supports it, `--warmup` gives today's behaviour. Drivers without
  support warm up before the restart.
- **pyobsd is the only client in this plan.** pyobs-web-admin gets its own plan, see "pyobs-web-admin".

## Design

### Socket

- `pyobsd` passes `--control-socket <run_path>/<name>.sock` to `pyobs` in both modes (`_pyobs_args`), with the active
  name, like the PID file. Without the option, the socket goes next to the PID file (pyobs-web-admin starts `pyobs` itself
  in PID-file mode). Without a PID file there is no socket (GUI, `pyobs` by hand).
- Mode 0660, owned by the user and group of the module. A stale socket file is replaced, one that answers is an error.
- Socket paths are limited to 107 bytes on Linux. If the path is too long or the socket cannot be created, the module logs
  a warning and runs without it.
- One JSON object per line as request, one as reply, then the connection is closed:
  `{"command": "log_level", "level": "debug"}` -> `{"ok": true, ...}` or `{"ok": false, "error": "..."}`.
- The socket opens before the module does, so `status` and `stacks` also work on a module that hangs in `open()`. A hang
  while the config is loaded or the module is created is not covered.
- `stop`, `restart` and `log_level` are logged with the user ID of the caller (`SO_PEERCRED`).

### Commands

| command | options | effect |
|---|---|---|
| `status` | | PID, start time, package versions, whether a stop or restart is running and its deadline, for how long the event loop has been blocked, and per module: name, state, error text, comm connected |
| `stop` | | like SIGTERM, replies once the shutdown has started |
| `restart` | `warmup` (default false) | see "Restart", replies once the shutdown has started |
| `log_level` | `level`, `logger` (default: all), `minutes` (default 30) | changes the level, then goes back to the old one |
| `stacks` | | stack of every thread and asyncio task |

- **Blocked loop:** a callback in the loop updates a timestamp every second, the thread compares it with the clock.
- **`stop` and `restart` on a blocked loop:** the thread starts the watchdog (`shutdown.start_watchdog`) itself, so the
  process ends or restarts after `stop_timeout`. With SIGTERM, the watchdog is never started in that case.
- **`log_level`** has to change the level of a logger, or of the root logger without `logger`. Loggers with a fixed level
  (`slixmpp.util.sasl.client`) keep theirs.
- **`stacks`** contains file, line and function, never variable values, since those can contain passwords. For a waiting
  task, `Task.get_stack()` returns a single frame, so the chain of awaited coroutines has to be followed.
- **If a C library holds the GIL**, no Python thread runs and the socket does not answer. For that case,
  `faulthandler.register(SIGUSR1)` writes the thread stacks to `<run_path>/<name>.stacks`, in both modes. pyobsd gets the
  PID from the socket (`SO_PEERCRED`) and only sends the signal if the process has a handler for it, since SIGUSR1 would
  end it otherwise (e.g. a module with an older pyobs-core).

### Restart

`Module.request_restart(warmup=False)` starts it, the socket command does the same. It is not part of an interface, so it
cannot be called via comm. In a `MultiModule` it restarts the whole process.

1. Check that the config file still exists and parses, and that its class can be imported. If not, refuse, so that a typo
   does not leave a telescope without its camera. The check is the same command with `--check` in another process: after
   a package update, the running one still has the old packages loaded. It also finds broken packages and removed
   options of `pyobs`, but takes some seconds. It can't create the module, since some constructors open serial ports, so
   it only compares the names of the options with the constructors. Options that the module already runs with are fine,
   since some classes don't list all of theirs. Wrong values are not found.
2. Collect what the new process needs from the modules (`Module.get_restart_state()`, e.g. the cooling target).
3. Close the module as usual.
4. Flush the log handlers, mark all open files above stderr as close-on-exec, and call `os.execv` with the original
   command line and working directory. The collected state is passed in the environment variable
   `PYOBS_RESTART_STATE`. The new process removes it from its environment right away.
5. At the end of `startup()`, before it accepts calls, the module gets its state back
   (`Module.restore_restart_state()`).

Details:

- **Never send `STOPPING=1` on a restart.** systemd then treats the unit as stopping and sends SIGKILL after
  `TimeoutStopSec` (tested). The stop file of the PID-file mode is not written either. `status` reports "restarting".
- **PID-file mode:** the restart happens inside the `DaemonContext`, so the PID file stays. The new process must not
  daemonize again, only take over the PID file and release it at its end (tested: it counts as its own, since the PID is
  the same).
- **Open files:** SDKs may leave USB handles open, which would keep the camera busy. That is why they are closed on
  exec. stdin, stdout and stderr have to stay open, `DaemonContext` leaves them close-on-exec.
- **A shutdown that hangs:** the watchdog calls `os.execv` instead of `os._exit` (works from a thread, tested). A
  thread stuck in the kernel still blocks it, as it does SIGKILL.
- **A stop during a restart wins.** If the camera was already closed cold, the stop has to wait for the new process, which
  opens the camera and warms it up: SIGTERM is blocked before `os.execv` and stays pending until the new process can
  handle it. It then asks for up to 2 min to open the camera, until it knows how long the warm-up takes.
- **Downgrade:** a pyobs-core without `--check` lets the check fail, so the module needs a stop and start.
- **Uptime:** the start time of the process does not change, so `pyobsd status` takes it from the socket.
- **Old options:** the command line is reused, so changed pyobsd options (e.g. `log_level` in `/etc/pyobs.yaml`) only
  apply after a stop and start. `pyobsd restart` compares and warns. If the config file was renamed (module enabled or
  disabled), it does a normal stop and start.
- **No stop file and no `EXTEND_TIMEOUT_USEC` either.** If a stop comes during the warm-up, both follow then.

### Cooled cameras

- `CoolingRampMixin` gets the class attribute `_cooling_survives_restart = False`. If a driver sets it to True, `close()`
  skips the warm-up on a restart without `warmup`, and stops a running ramp.
- The restart state is what `set_cooling()` was last called with, also if the ramp is still running. The new process
  calls `set_cooling()` with it, after `full_reset()` set the values from the config.
- If the new process does not come up, the camera stays cold and nobody controls it, as after a crash today.

| driver | on restart today | to do besides the hardware test |
|---|---|---|
| pyobs-qhyccd | Kept 10 °C over a process restart in the lab. The new process reads target -100 and PWM 0, takes the cooler as off and writes PWM 0. | `_init_cooling_state` must not write PWM 0 if the restart state says that the cooler is on. `reset_on_open` (not committed yet) switches the cooler off, so it has to be skipped on a restart, unless the driver requested it because of a hang. Test again if the way the camera is closed changes. |
| pyobs-asi | Target and cooler state can be read back. | |
| pyobs-flipro | A setpoint below the off temperature counts as "on" after a restart. | |
| pyobs-fli | The setpoint cannot be read back. | Relies on the restart state. |
| pyobs-sbig | `open()` always cools to the configured setpoint. | The restart state has to replace it, not follow it. |

Hardware test, for each driver: cool to a few degrees below ambient, restart, and compare the sensor temperature before,
during and after. The driver sets `_cooling_survives_restart` only if the cooler keeps running. Whether the SDKs of ASI,
FLI, FLI Pro and SBIG do that is not known.

### pyobsd

| command | change |
|---|---|
| `status` | also shows module state and error, a blocked event loop, and "restarting". Asks all sockets in parallel with a 1 s timeout. `--json` keeps its fields and gets new ones |
| `restart [m...]` | via the socket, waits until the new process is ready. `--warmup` warms cameras up first. `--kill` and `--no-wait` as today |
| `log-level <m> <level> [--logger L] [--minutes N]` | new |
| `stacks <m>` | new, falls back to SIGUSR1 if the socket does not answer |
| `stop` | PID-file mode: SIGTERM, then also `stop` via the socket, so that the watchdog starts if the event loop is blocked. systemd mode: unchanged, systemd kills the module itself after `TimeoutStopSec` |

- Without a socket (module started with an older pyobs-core, or not running), `restart` does what it does today. A
  cooled camera warms up first then, and pyobsd prints how long it waits.
- `restart` without names restarts running modules that are enabled, stops those that are disabled and starts the other
  enabled ones, like `_restart_all_no_wait()` does.
- `systemctl restart pyobs@<m>` does not use the socket and warms up.

### pyobs-web-admin

Not part of this plan, but affected: in systemd mode it calls `pyobsd`, so its restart button keeps cameras cold as soon
as pyobs-core is updated. It waits up to 30 s for `pyobsd`, so if the check takes longer (slow host), it shows an error
although the module restarts. In PID-file mode it has its own code and still warms up. Its own plan should settle both,
plus status, log level and stacks in the web interface.

## Steps

Each step is one PR. Steps 1 and 2 do not change how modules stop or restart.

- [x] **1. Socket with `status` and `stop`:** `pyobs/utils/control.py`, `--control-socket`, `pyobsd status`.
  Tests: blocked loop, stale socket file, path too long, `MultiModule`, `stop` while blocked.
- [x] **2. `log_level` and `stacks`:** both commands in pyobsd, SIGUSR1. Tests: level goes back, no variable values in the
  stacks, awaited coroutines are followed.
- [x] **3. Restart, always with warm-up:** `request_restart()`, restart state, PID-file mode, watchdog, `pyobsd restart`.
  Tests with real processes in PID-file mode: same PID, PID file kept, broken config refused, stop during a restart,
  hanging `close()`. Check by hand on a host in systemd mode: the unit stays active, also if the shutdown takes longer than
  `TimeoutStopSec`. Done on monet (systemd 257), together with steps 1 and 2.
- [x] **4. Stay cold:** `_cooling_survives_restart`, `--warmup`, `DummyCamera` as first user.
- [ ] **5. Drivers**, one PR each after the hardware test, with a release of pyobs-core before:
  - [ ] pyobs-qhyccd
  - [ ] pyobs-asi
  - [ ] pyobs-fli
  - [ ] pyobs-flipro
  - [ ] pyobs-sbig
- [ ] **6. Docs:** `docs/source` (pyobsd commands, how a driver requests a restart), changelog, ADR for `os.execv` instead of
  exiting. Reference this plan in the `specs/index.md` of the driver repos that have one.

## Not in this plan

- Automatic restart of the QHY camera after a hang. It can use `request_restart()`, but a reset within the running process
  may make it unnecessary, see pyobs-qhyccd.
