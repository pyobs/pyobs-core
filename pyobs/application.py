import asyncio
import contextlib
import inspect
import logging
import logging.handlers
import os
import platform
import signal
import sys
import time
import warnings
from collections.abc import Awaitable, Callable, Collection, Iterator
from io import StringIO
from typing import Any, TypedDict

import yaml

from pyobs.comm.dummy import DummyComm
from pyobs.modules import Module, MultiModule
from pyobs.object import get_class_from_string, get_object
from pyobs.utils import control, diagnostics, shutdown
from pyobs.utils.config import pre_process_yaml
from pyobs.utils.extras import missing_extra_message
from pyobs.utils.logging.context import ModuleNameFilter
from pyobs.utils.versions import cached_loaded_pyobs_packages

# just init logger with something here, will be overwritten in __init__
log = logging.getLogger(__name__)

# how often the event loop shows that it is not blocked, for the control socket
_HEARTBEAT_SECONDS = 1.0


# --- IERS offline fallback ---------------------------------------------
# Skip live IERS/USNO downloads and rely on the astropy-iers-data snapshot bundled with the
# installed astropy package. Useful when the upstream IERS servers are down/unreachable/slow,
# or when running on a telescope control machine without reliable outbound internet access --
# astropy's own auto-refresh (IERS_Auto, triggered from inside coordinate transforms like
# Observer.altaz) does a synchronous network fetch inline wherever it's called from, which can
# stall an asyncio event loop for as long as that fetch takes if invoked from a module's main
# thread (see pyobs.modules.telescope.basetelescope._update_celestial_headers).
def _log_missing_extra(exc: ModuleNotFoundError, what: str) -> None:
    """Log a hint if a package from the full extra is missing (#1111); other errors stay as they are."""
    message = missing_extra_message(exc, what)
    if message is not None:
        log.error(message)


def _disable_iers_auto_download() -> None:
    from astropy.utils.iers import conf as iers_conf

    iers_conf.auto_download = False
    iers_conf.auto_max_age = None
    iers_conf.iers_degraded_accuracy = "warn"

    log.info(
        "IERS auto-download disabled — relying on the bundled astropy-iers-data snapshot. "
        "Earth orientation/UT1-UTC accuracy may degrade for predictions far from the "
        "snapshot date."
    )


# PYOBS_IERS_OFFLINE=1 kept as a standalone env-var trigger for anyone not going through the
# `pyobs` CLI's config/env machinery (e.g. importing Application directly). The CLI-driven path
# (Application.__init__'s iers_offline kwarg, wired from pyobs.cli.pyobs's GLOBAL_CONFIG_KEYS)
# calls the same _disable_iers_auto_download() below instead.
if os.environ.get("PYOBS_IERS_OFFLINE", "").lower() in ("1", "true", "yes"):
    _disable_iers_auto_download()
# -------------------------------------------------------------------------

# turn RuntimeWarnings into errors
warnings.filterwarnings("error", category=RuntimeWarning)


def _warm_iers_cache() -> None:
    """Force astropy's IERS-A table and leap-second table to be loaded/downloaded now,
    synchronously.

    These are two independent auto-downloads: IERS_Auto.open() only covers UT1-UTC/polar
    motion. The leap-second table is fetched separately, on first use, by whatever Time
    conversion needs it -- update_leap_seconds() (not the lower-level LeapSeconds.auto_open())
    is the call that also installs the result into erfa so real usage later doesn't re-fetch.

    If the refresh fails, auto-download is disabled for the process and the error re-raised.

    Meant to run inside an executor thread (see Application._main) -- calling this directly
    on the event loop would defeat the point.
    """
    from astropy.time import Time
    from astropy.time.core import update_leap_seconds
    from astropy.utils.iers import IERS_Auto

    try:
        table = IERS_Auto.open()
        # open() alone does not refresh a stale table: that only happens on the first lookup
        # for an actual time (IERS_Auto._interpolate -> _refresh_table_as_needed), which would
        # otherwise be the first alt/az on the event loop. Do that lookup here, covering both
        # UT1-UTC and polar motion.
        now = Time.now()
        table.ut1_utc(now)
        table.pm_xy(now)
        update_leap_seconds()
    except Exception:
        # refresh failed (e.g. offline): astropy would otherwise raise (or retry the download)
        # on every later alt/az, so fall back to the bundled table for this process
        _disable_iers_auto_download()
        raise


class InfluxLogConfig(TypedDict):
    url: str
    token: str
    org: str
    bucket: str


def check_config(config: str, known_options: Collection[str] = ()) -> None:
    """Check a config file without creating the modules, since some constructors already access the hardware: whether
    the classes of the modules and their comms can be imported, and have all the given options.

    Args:
        config: Name of config file.
        known_options: Options that are fine, see _config_options(). For classes that don't list all their options.

    Raises:
        ValueError: If there is an error.
    """
    try:
        with StringIO(pre_process_yaml(config)) as f:
            cfg: dict[str, Any] = yaml.safe_load(f)
        for obj in _configured_objects(cfg):
            klass = get_class_from_string(obj["class"])
            accepted = {
                name
                for base in klass.__mro__
                if inspect.isfunction(init := base.__dict__.get("__init__"))
                for name in inspect.signature(init).parameters
            }
            for name in obj:
                if name != "class" and name not in accepted and f"{obj['class']}.{name}" not in known_options:
                    raise TypeError(f"{obj['class']} has no option {name!r}")
    except Exception as e:
        raise ValueError(f"Error in {config}: {type(e).__name__}: {e}") from e


def _configured_objects(cfg: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """The modules in a config and their comms."""
    for module in (cfg, *cfg.get("modules", {}).values()):
        if isinstance(module, dict):
            yield module
            comm = module.get("comm")
            if isinstance(comm, dict):
                yield comm


def _config_options(cfg: dict[str, Any]) -> list[str]:
    """All options in a config, as <class>.<option>."""
    return [f"{obj.get('class')}.{name}" for obj in _configured_objects(cfg) for name in obj]


def _stderr_is_journal() -> bool:
    """Whether stderr is connected to the systemd journal.

    systemd sets $JOURNAL_STREAM to "<device>:<inode>" of that stream. Child processes inherit the variable even if
    their stderr goes elsewhere, so it is compared with stderr's own device and inode (see systemd.exec(5),
    $JOURNAL_STREAM)."""
    value = os.environ.get("JOURNAL_STREAM")
    if not value:
        return False
    try:
        device, inode = (int(v) for v in value.split(":"))
        st = os.fstat(sys.stderr.fileno())
    except (ValueError, OSError, AttributeError):
        return False
    return (st.st_dev, st.st_ino) == (device, inode)


class Application:
    """Class for initializing and shutting down a pyobs process."""

    # versions of the loaded pyobs packages, known once the module is created
    _packages: dict[str, str] = {}

    # what the modules wanted to keep, if this process was restarted
    _restart_state: dict[str, Any] = {}

    # whether a camera is still cold from before the restart, and whether to stop once it is open again
    _cold_start = False
    _stop_when_started = False

    # what this process was started with, see check_config()
    _known_options: list[str] = []

    def __init__(
        self,
        config: str | None = None,
        module_factory: Callable[[], Awaitable[Module]] | None = None,
        loop_module_class: type[Module] | None = None,
        log_file: str | None = None,
        log_level: str = "info",
        syslog: bool = False,
        influx_log: InfluxLogConfig | None = None,
        iers_offline: bool = False,
        pid_file: str | None = None,
        stop_timeout: float = 30.0,
        control_socket: str | None = None,
        **kwargs: Any,
    ):
        """Initializes a pyobs application.

        Exactly one of `config`/`module_factory` must be given.

        Args:
            config: Name of config file.
            module_factory: Async factory that builds the Module once the event loop is already
                running, instead of parsing a config file synchronously in __init__ -- lets the
                factory `await` things (e.g. a login dialog's submit signal) before the module
                (and its comm connection) exists at all. Mutually exclusive with `config`.
            loop_module_class: Module class to pick `new_event_loop()` from when `module_factory`
                is given (the caller already knows which module class it's about to build, e.g.
                `GUI` in pyobs-gui's case). Required when `module_factory` is given, ignored
                otherwise.
            log_file: Name of log file, if any.
            log_level: Logging level.
            syslog: Send log to systemd journal, tagged with SYSLOG_IDENTIFIER=pyobs
                    and PYOBS_MODULE=<module name>. Requires logging-journald.
            iers_offline: Disable astropy's IERS/leap-second auto-download (see
                _disable_iers_auto_download's docstring above). Same effect as setting
                PYOBS_IERS_OFFLINE=1, but sourced from pyobs's own config/CLI machinery
                (pyobs.cli.pyobs's GLOBAL_CONFIG_KEYS) instead of a bare env var, so it applies
                the same way regardless of how the module process was spawned.
            influx_log: Log to influx DB.
            pid_file: PID file of a daemonized module, if any. A module that needs more time to shut
                down then writes its deadline into a stop file next to it (see pyobs.utils.shutdown),
                which pyobsd and web-admin respect before sending SIGKILL.
            stop_timeout: Seconds the shutdown may take after the first signal, unless the module asks for more
                time (see pyobs.utils.shutdown). After that, plus a short grace time, the process ends itself.
                pyobsd passes its own stop_timeout here.
            control_socket: Path of the Unix socket to answer pyobsd on (see pyobs.utils.control), None for no socket.
        """
        self._control_socket = control_socket
        self._log_levels = diagnostics.TemporaryLogLevels()
        self._stop_timeout = float(stop_timeout)
        self._stopping = False
        self._start_time = time.time()
        self._restarted = shutdown.is_restarted()
        self._restart_state, self._cold_start = shutdown.take_restart_state()
        # set once module.startup() has returned, see _signal_handler()
        self._started = False
        # set if a step of _main() raised, makes run() return 1
        self._failed = False
        # stop file for extend_stop_timeout(), removed again at the end of run(); one left behind by an earlier
        # run (e.g. killed during shutdown) would make this run look like it is stopping
        shutdown.set_stop_file(shutdown.stop_file_for(pid_file) if pid_file is not None else None)
        shutdown.clear_stop_file()

        if (config is None) == (module_factory is None):
            raise ValueError("Exactly one of 'config' or 'module_factory' must be given.")
        if module_factory is not None and loop_module_class is None:
            raise ValueError("loop_module_class is required when module_factory is given.")

        # get config name without path and extension
        self._config = config
        config_base = (
            os.path.splitext(os.path.basename(config))[0]
            if config is not None
            else loop_module_class.__name__.lower()  # type: ignore[union-attr]
        )

        # filter that injects %(pyobs_module)s into every LogRecord from the context var
        module_name_filter = ModuleNameFilter()

        # formatters — file/stream include the module name as text; journal omits
        # timestamp/priority since those are captured natively by journald
        formatter = logging.Formatter(
            "%(asctime)s [%(levelname)s] (%(pyobs_module)s) %(filename)s:%(lineno)d %(message)s"
        )
        journal_formatter = logging.Formatter("%(pyobs_module)s %(filename)s:%(lineno)d %(message)s")

        handlers: list[logging.Handler] = []

        # create stderr logging handler, unless stderr goes to the journal anyway (under systemd), where the
        # journal handler below already writes every line, with PYOBS_MODULE
        if not (syslog and _stderr_is_journal()):
            stream_handler = logging.StreamHandler()
            stream_handler.setFormatter(formatter)
            stream_handler.addFilter(module_name_filter)
            handlers.append(stream_handler)

        # create file logging handler, if log file is given
        if log_file is not None:
            # in Windows, append a FileHandler, otherwise we use a WatchedFileHandler, which works well with logrotate
            if platform.system() == "Windows":
                file_handler = logging.FileHandler(log_file)
            else:
                file_handler = logging.handlers.WatchedFileHandler(log_file)

            file_handler.setFormatter(formatter)
            file_handler.addFilter(module_name_filter)
            handlers.append(file_handler)

        # systemd journal handler?
        if syslog:
            from logging_journald import JournaldLogHandler

            class PyobsJournaldLogHandler(JournaldLogHandler):
                """JournaldLogHandler that adds SYSLOG_IDENTIFIER=pyobs and PYOBS_MODULE per record."""

                # logging.CRITICAL and logging.FATAL are both 50, so the upstream LEVELS dict
                # literal collides and silently maps level 50 to FATAL's priority (0, "emerg")
                # instead of CRITICAL's (2, "crit"). Override explicitly to restore priority 2.
                LEVELS = {**JournaldLogHandler.LEVELS, logging.CRITICAL: 2}

                def __init__(self, **kw: Any) -> None:
                    super().__init__(identifier="pyobs", **kw)

                def _format_record(self, record: logging.LogRecord) -> list[tuple[str, Any]]:
                    pairs: list[tuple[str, Any]] = super()._format_record(record)
                    pairs.append(("PYOBS_MODULE", getattr(record, "pyobs_module", "")))
                    return pairs

            journal_handler = PyobsJournaldLogHandler()
            journal_handler.setFormatter(journal_formatter)
            journal_handler.addFilter(module_name_filter)
            handlers.append(journal_handler)

        # influx handler?
        if influx_log is not None:
            from pyobs.utils.influxdb import InfluxHandler

            influx_logging_handler = InfluxHandler(**influx_log, module=config_base)
            handlers.append(influx_logging_handler)

        # basic setup
        logging.basicConfig(handlers=handlers, level=logging.getLevelName(log_level.upper()))
        logging.captureWarnings(True)
        warnings.simplefilter("always", DeprecationWarning)
        # aiohttp's multipart parser calls its own deprecated unread_data(), once per chunk of an upload
        warnings.filterwarnings("ignore", message=r"unread_data\(\) is deprecated", category=DeprecationWarning)

        # change some loggers
        logging.getLogger("slixmpp.util.sasl.client").setLevel(logging.WARNING)

        # set pyobs logger
        global log
        from pathlib import Path

        from pyobs.utils.logging.context import module_name

        log = logging.getLogger(__name__)

        # set (maybe temporary) module name -- filename without leading underscores for the
        # config path, or a placeholder derived from loop_module_class for the factory path
        # (there's no real name yet until the factory resolves the actual module/comm identity)
        module_name.set(Path(self._config).stem.lstrip("_") if self._config is not None else config_base)

        # handlers/module-name context are set up above -- only now can a log.warning() here
        # actually reach journald tagged with PYOBS_MODULE, instead of falling through to
        # logging's untagged handler-of-last-resort
        if iers_offline:
            _disable_iers_auto_download()

        self._module: Module | None = None
        self._module_factory = module_factory

        if config is not None:
            # load config
            log.info("Loading configuration from %s...", config)
            with StringIO(pre_process_yaml(config)) as f:
                cfg: dict[str, Any] = yaml.safe_load(f)
            self._known_options = _config_options(cfg)

            # get module class
            class_name = cfg["class"]
            try:
                klass = get_class_from_string(class_name)
            except ModuleNotFoundError as e:
                _log_missing_extra(e, class_name)
                raise

            # create event loop — if top-level class doesn't override new_event_loop,
            # check child modules for one that does (e.g. pyobs_gui.GUI in a MultiModule)
            loop_class = klass
            if klass.new_event_loop is Module.new_event_loop:
                for mod_cfg in cfg.get("modules", {}).values():
                    if isinstance(mod_cfg, dict) and "class" in mod_cfg:
                        child_klass = get_class_from_string(mod_cfg["class"])
                        if child_klass.new_event_loop is not Module.new_event_loop:
                            loop_class = child_klass
                            break
            self._loop = loop_class.new_event_loop()
            asyncio.set_event_loop(self._loop)

            # create module and open it
            config_stem = Path(config).stem.lstrip("_")
            if "comm" not in cfg and not issubclass(klass, MultiModule):
                # no comm configured -- module would otherwise fall back to a DummyComm named
                # with the fixed placeholder "module", indistinguishable from every other
                # comm-less module in PYOBS_MODULE log tagging (see
                # specs/steering/finding-module-logs-under-pyobsd.md) and guaranteed to trip the
                # stem-mismatch check below. Give it the config file's own stem instead.
                cfg = {**cfg, "comm": {"class": f"{DummyComm.__module__}.{DummyComm.__name__}", "name": config_stem}}
            log.info("Creating module from class %s...", klass.__name__)
            try:
                self._module = get_object(cfg, Module)
            except Exception as e:
                # The module-creation failure (bad kwargs, broken __init__ chain, ...) is
                # otherwise only visible as an uncaught traceback on stderr -- which is
                # /dev/null for daemonized modules (--pid-file, as started by pyobsd /
                # pyobs-web-admin), so it silently vanishes from all logs. Record it through
                # the configured handlers (file/journald) before propagating.
                log.exception("Could not create module %s from config %s.", klass.__name__, config)
                if isinstance(e, ModuleNotFoundError):
                    _log_missing_extra(e, f"{klass.__module__}.{klass.__name__}")
                raise

            # a config file whose stem doesn't match its own module's name silently splits
            # PYOBS_MODULE log tagging in two: logging that falls through both execute()
            # (module.py) and BackgroundTask (background_task.py) stays on the filename set
            # above, while logging covered by either of those uses the module's real
            # Comm-derived name -- refuse to start rather than let that drift run undetected.
            # MultiModule is exempt: its own .name is always the fixed placeholder "multi"
            # (module.py), never meant to match a filename -- each child module is already
            # correctly distinguished via execute()/BackgroundTask.
            if not isinstance(self._module, MultiModule):
                if self._module.name != config_stem:
                    log.warning(
                        "Config file stem (%s) does not match module's own name "
                        "(%s). Rename the config file or fix the module's "
                        "comm configuration so they match.",
                        config_stem,
                        self._module.name,
                    )
        else:
            # module_factory path: pick the event loop from the class the caller already knows
            # it's about to build -- the module itself gets built later, inside the running
            # loop (see _main()), since only there can the factory await anything.
            assert loop_module_class is not None  # validated above
            self._loop = loop_module_class.new_event_loop()
            asyncio.set_event_loop(self._loop)

    def run(self) -> int:
        """Run app.

        Returns:
            Exit code: 1 if creating, opening, running or closing the module raised, otherwise 0. A stop by signal
            is a normal end, so systemd only restarts the module (Restart=on-failure) after an error.
        """

        # run main task forever -- created before the signal handlers are registered below, so
        # a signal arriving the instant it's registered can never find self._main_task unset
        self._main_task = self._loop.create_task(self._main())
        # once _main() is done, e.g. after a failed startup, nothing is left to do, so end the process instead of
        # idling until a signal. Normally, Module.quit() has already stopped the loop by then
        self._main_task.add_done_callback(lambda _: self._loop.stop())

        # signals
        for sig in (signal.SIGTERM, signal.SIGINT):
            self._loop.add_signal_handler(sig, self._signal_handler, sig)
        if self._restarted:
            shutdown.allow_stop()

        control_server = self._start_control_server()

        self._loop.run_forever()
        try:
            self._loop.run_until_complete(self._main_task)
        except asyncio.CancelledError:
            # _signal_handler() cancelled _main_task directly -- only reachable while
            # module_factory hadn't resolved yet (e.g. a login dialog still open), since
            # self._module.quit() is what normally unblocks run_forever()/main otherwise.
            pass
        except RuntimeError:
            # Qt-backed loops (qasync, used by pyobs-gui) can report the underlying Qt event
            # loop as stopped before _main_task is done -- e.g. when the GUI's native window
            # close triggers Qt's own quit independently of self._module.quit(). _main_task
            # keeps running as a plain asyncio task regardless; the cancel/gather below still
            # drains it, so this is a benign race in loop bookkeeping, not a failed shutdown.
            log.warning("Event loop reported as stopped before shutdown finished; continuing cleanup.")

        # main finished, cancel all tasks
        tasks = asyncio.all_tasks(self._loop)
        for t in tasks:
            log.debug("Task %s still running, cancelling it...", t)
            t.cancel()
        group = asyncio.gather(*tasks, return_exceptions=True)
        try:
            self._loop.run_until_complete(group)
        except RuntimeError:
            # same benign qasync race as above, now on the cancellation gather itself.
            log.warning("Event loop reported as stopped before task cancellation finished.")

        # finished
        if shutdown.is_restarting():
            self._handle_pending_stop()
        if control_server is not None:
            control_server.close()
            with contextlib.suppress(OSError):
                os.remove(control.stacks_file_for(str(self._control_socket)))
        log.info("Closing loop...")
        self._loop.close()

        if shutdown.is_restarting():
            log.info("Restarting...")
            shutdown.restart_process()
            self._failed = True

        # shutdown is done, so a deadline from extend_stop_timeout() no longer applies
        shutdown.clear_stop_file()

        return 1 if self._failed else 0

    def _signal_handler(self, sig: int) -> None:
        """React to signals and quit the module."""

        # only the first signal starts the shutdown. The handlers stay installed, since removing them would
        # restore the default action, and a second SIGTERM (e.g. "pyobsd stop" run again) would then kill the
        # module in the middle of its shutdown (e.g. while a camera warms up)
        if self._stopping and not shutdown.is_restarting():
            log.info("Got signal: %s, already shutting down.", sig)
            return

        # let pyobsd/web-admin show the module as "stopping" until it is gone. If it is shutting down for a restart,
        # it now stops instead
        shutdown.mark_stopping()
        self._begin_shutdown()
        log.info("Got signal: %s, shutting down.", sig)

    def _begin_shutdown(self) -> None:
        """Start the shutdown, for a stop or a restart."""
        if self._stopping:
            return

        # end the process if the shutdown takes too long, also when nobody waits to send SIGKILL
        shutdown.start_watchdog(self._stop_timeout)

        if self._cold_start and not self._started:
            # only an open camera can warm up
            log.info("A camera is still cold from before the restart, opening it first to warm it up.")
            shutdown.extend_stop_timeout(shutdown.COLD_STOP_SECONDS)
            self._stop_when_started = True
            return
        self._stopping = True

        if self._module is not None:
            self._module.quit()
            # still in startup() (e.g. XmppComm waiting for an unreachable server): quit() alone doesn't end that
            # wait, and run() would wait for _main_task until SIGKILL. Cancelling it ends startup(), the finally in
            # _main() still closes the module (#1114)
            if not self._started:
                self._main_task.cancel()
        else:
            # module_factory hasn't resolved yet (e.g. a login dialog still open) -- nothing to
            # quit, so cancel the pending factory wait directly instead. Module.quit() would
            # otherwise have called loop.stop() itself (module.py); mirror that here too.
            self._main_task.cancel()
            self._loop.stop()

    def request_restart(self, warmup: bool = False) -> None:
        """Shut down and start again with the same command, in the same process. First checks in another process that
        this would work, which takes some seconds, so it must not be called in the event loop.

        Args:
            warmup: Whether cooled cameras warm up first, also those that can stay cold.

        Raises:
            ValueError: If that's not possible, e.g. because of an error in the config file. The module goes on then.
        """
        if self._config is None or self._module is None or platform.system() == "Windows":
            raise ValueError("This process can't restart itself.")
        if shutdown.current_deadline() is None:
            shutdown.check_restart(self._known_options)
        # also if it began during the check
        if shutdown.current_deadline() is not None:
            raise ValueError("Already shutting down.")

        try:
            state = self._module.get_restart_state()
        except Exception:
            log.exception("Could not get the state to keep over the restart.")
            state = {}
        log.info("Shutting down for a restart.")
        shutdown.mark_restarting(state, warmup)
        # also started here, since a blocked event loop never gets to _begin_shutdown()
        shutdown.start_watchdog(self._stop_timeout)
        self._loop.call_soon_threadsafe(self._begin_shutdown)

    def _handle_pending_stop(self) -> None:
        """Let a SIGTERM that just came in still turn the restart into a stop, also without the event loop."""

        def stop(*_: Any) -> None:
            shutdown.mark_stopping()

        signal.signal(signal.SIGTERM, stop)
        with contextlib.suppress(RuntimeError):
            self._loop.run_until_complete(asyncio.sleep(0))
        # closing the loop would do this, and restore the default action
        self._loop.remove_signal_handler(signal.SIGTERM)
        signal.signal(signal.SIGTERM, stop)

    def _start_control_server(self) -> control.ControlServer | None:
        """Start answering on the control socket, if there should be one. The module also runs without it."""
        if self._control_socket is None:
            return None
        self._heartbeat()
        server = control.ControlServer(self._control_socket, self._handle_control_request)
        try:
            server.start()
        except OSError as e:
            log.warning("Could not create control socket %s: %s", self._control_socket, e)
            return None
        try:
            diagnostics.dump_stacks_on_signal(control.stacks_file_for(self._control_socket))
        except OSError as e:
            log.warning("Could not create the file for stacks: %s", e)
        return server

    def _heartbeat(self) -> None:
        """Note every second that the event loop is running, see _loop_blocked()."""
        self._last_heartbeat = time.monotonic()
        self._loop.call_later(_HEARTBEAT_SECONDS, self._heartbeat)

    def _loop_blocked(self) -> float:
        """For how many seconds the event loop has been blocked."""
        return max(0.0, time.monotonic() - self._last_heartbeat - _HEARTBEAT_SECONDS)

    def _handle_control_request(self, request: dict[str, Any], uid: int | None) -> dict[str, Any]:
        """Run a command from the control socket. Called in a thread of its own, the event loop may be blocked."""
        match request.get("command"):
            case "status":
                return {
                    "pid": os.getpid(),
                    "packages": self._packages,
                    "start_time": self._start_time,
                    "ready": self._started and not self._stopping,
                    "stopping": self._stopping and not shutdown.is_restarting(),
                    "restarting": shutdown.is_restarting(),
                    "stop_deadline": shutdown.current_deadline(),
                    "loop_blocked": self._loop_blocked(),
                    "modules": self._module.control_status() if self._module is not None else [],
                }
            case "stop":
                # the watchdog must also end a process whose event loop never gets to _begin_shutdown()
                if not self._stopping or shutdown.is_restarting():
                    log.info("Got stop command from user ID %s, shutting down.", uid)
                    shutdown.mark_stopping()
                    shutdown.start_watchdog(self._stop_timeout)
                    self._loop.call_soon_threadsafe(self._begin_shutdown)
                return {}
            case "restart":
                log.info("Got restart command from user ID %s.", uid)
                self.request_restart(bool(request.get("warmup", False)))
                return {}
            case "log_level":
                level, logger, minutes = request["level"], request.get("logger", ""), request.get("minutes", 30)
                self._log_levels.set(level, logger, minutes)
                log.info(
                    "User ID %s set the log level of %s to %s for %g min.", uid, logger or "all loggers", level, minutes
                )
                return {}
            case "stacks":
                return diagnostics.stacks(self._loop)
            case "state":
                wanted = request.get("interfaces")
                if wanted is not None and not (isinstance(wanted, list) and all(isinstance(i, str) for i in wanted)):
                    raise ValueError('"interfaces" must be a list of interface names.')
                return {"modules": self._module.control_state(wanted) if self._module is not None else []}
            case command:
                raise ValueError(f"Unknown command: {command!r}")

    async def _main(self) -> None:
        """Actually run the application."""

        # everything in a try/except/finally, so that we can shut down gracefully
        try:
            # prime astropy's IERS earth-orientation cache now, before any module/comm/network
            # setup below -- left implicit, the first UT1-UTC lookup (e.g. basetelescope.py's
            # periodic celestial-header task, ~10-15s after startup) triggers astropy's
            # auto_download synchronously and blocks the event loop for however long that
            # download takes, at an unpredictable point during normal operation. Doing it here
            # in an executor keeps the download latency off the loop and confined to startup.
            # No-op (near-instant) when PYOBS_IERS_OFFLINE disabled auto_download above.
            try:
                await asyncio.get_running_loop().run_in_executor(None, _warm_iers_cache)
            except Exception:
                log.warning("Could not prime IERS earth-orientation data, continuing anyway.", exc_info=True)

            # resolve the module from the factory, if we're in that mode and haven't yet --
            # runs inside the running loop, so the factory can await anything it needs to
            # (e.g. a login dialog's submit signal) before the module/comm connection exists
            if self._module is None:
                assert self._module_factory is not None  # validated in __init__
                log.info("Waiting for module factory to resolve...")
                self._module = await self._module_factory()
                log.info("Module factory resolved.")

            # open module
            log.info("Opening module...")

            # record the loaded pyobs package versions for comm-less consumers (e.g. web-admin
            # reading the log/journal); both construction paths have finished importing everything
            # by this point. Guarded like the IERS priming above: metadata scanning can raise on
            # any installed distribution with broken dist-info, and that's not worth aborting
            # startup over. The scan can take more than a second, so use the cached version: this
            # way the first FITS header does not repeat it while the module is running.
            try:
                packages = self._packages = cached_loaded_pyobs_packages()
                log.info("Loaded pyobs packages: %s", ", ".join(f"{k}={v}" for k, v in packages.items()))
            except Exception:
                log.warning("Could not determine loaded pyobs package versions, continuing anyway.", exc_info=True)

            self._module.set_restart_handler(self.request_restart)
            self._module.set_restart_state(self._restart_state)
            await self._module.startup()
            self._started = True
            if self._stop_when_started:
                self._begin_shutdown()
            log.info("Started successfully.")

            # under systemd (Type=notify), the start only counts as done once the module is open. No-op otherwise
            shutdown.notify("READY=1")

            # run module
            await self._module.main()

        except Exception:
            # some exception was thrown
            log.exception("Something went wrong.")
            self._failed = True

        finally:
            # shutting down
            log.info("Shutting down...")

            # close module
            if self._module is not None:
                log.info("Closing module...")
                try:
                    await self._module.close()
                except Exception:
                    log.exception("Could not close module.")
                    self._failed = True

            # finished
            log.info("Finished shutting down.")


class GuiApplication(Application):
    """Derived Application class that uses a Qt GUI. Allows for graceful shutdown in Windows."""

    def __init__(self, **kwargs: Any):
        """Create a new GUI application."""
        Application.__init__(self, **kwargs)

        # import Qt stuff
        import sys

        from PySide6.QtWidgets import QApplication

        from pyobs.utils.modulegui import ModuleGui

        # create Qt app and window
        self._qapp = QApplication(sys.argv)
        self._window = ModuleGui()

        # show window
        self._window.show()

    def _run(self) -> None:
        """Run qt application."""
        self._qapp.exec()


__all__ = ["Application", "GuiApplication", "check_config"]
