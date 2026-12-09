from __future__ import annotations

import abc
import argparse
import glob
import json
import logging
import os
import pwd
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

try:
    import psutil
except ModuleNotFoundError as e:
    from pyobs.utils.extras import exit_if_missing_extra

    exit_if_missing_extra(e, "pyobsd")
    raise

from pyobs.utils import control, diagnostics
from pyobs.utils.shutdown import read_stop_deadline, stop_file_for

from ._cli import CLI, PYOBSD_MODE_ENV, PYOBSD_MODES, pyobsd_mode

log = logging.getLogger("pyobs")

# how long "stop --kill" waits for a killed module to be gone
_KILL_WAIT_SECONDS = 5.0

# how long a module may take to answer on its control socket: for status, and for a command to a single module
_CONTROL_TIMEOUT = 1.0
_COMMAND_TIMEOUT = 5.0

# how long a module may take to check whether it can restart, more than in pyobs.utils.shutdown.check_restart()
_RESTART_CHECK_TIMEOUT = 70.0

# how long "restart" waits for the new program of a module to be ready, the same as systemd for a start
_RESTART_TIMEOUT = 120.0

# "status" mentions an event loop that has been blocked for longer than this
_LOOP_BLOCKED_SECONDS = 3.0


class PyobsDaemonCLI(CLI):
    """Class for initializing and running pyobsd CLI."""

    # name of section in configuration file
    CONFIG_SECTION = "pyobsd"

    # list of parameters that can be defined in the config file
    GLOBAL_CONFIG_KEYS = [
        "path",
        "config_path",
        "run_path",
        "log_path",
        "log_level",
        "syslog",
        "file_log",
        "chuid",
        "stop_timeout",
    ]
    # "mode" is not in GLOBAL_CONFIG_KEYS: pyobs reads it too, so it has its own lookup with $PYOBSD_MODE (see
    # pyobsd_mode), instead of the generic $PYOBS_<KEY>

    def init_cli(self) -> None:
        # mode, an invalid one is only an error for commands other than "setup", which can fix it
        self._mode_error: str | None = None
        try:
            mode = pyobsd_mode(self.file_config)
        except ValueError as e:
            self._mode_error = str(e)
            mode = "pid"
        self._parser.add_argument(
            "--mode",
            type=str,
            choices=PYOBSD_MODES,
            default=mode,
            help="run modules as daemons with PID files, or as instances of the systemd unit pyobs@.service "
            f"(default from ${PYOBSD_MODE_ENV} or pyobsd.mode in the config file, else pid)",
        )

        # init parser
        self._parser.add_argument("-p", "--path", type=str, default=self._config.get("path", "/opt/pyobs"))
        self._parser.add_argument("-c", "--config-path", type=str, default=self._config.get("config_path", "config"))
        self._parser.add_argument("-r", "--run-path", type=str, default=self._config.get("run_path", "run"))
        self._parser.add_argument("-l", "--log-path", type=str, default=self._config.get("log_path", "log"))
        self._parser.add_argument(
            "--log-level",
            type=str,
            choices=["critical", "error", "warning", "info", "debug"],
            default=self._config.get("log-level", "info"),
        )
        self._parser.add_argument(
            "--syslog",
            action=argparse.BooleanOptionalAction,
            help="send module logs to systemd journal (use --no-syslog to disable)",
            default=self._config.get("syslog", True),
        )
        self._parser.add_argument(
            "--file-log",
            action=argparse.BooleanOptionalAction,
            help="also write each module's log to <log-path>/<module>.log (off by default; use --file-log to enable)",
            default=self._config.get("file_log", False),
        )
        self._parser.add_argument("--chuid", type=str, default=self._config.get("chuid", "pyobs:pyobs"))
        self._parser.add_argument(
            "--stop-timeout",
            type=float,
            default=self._config.get("stop_timeout", 30.0),
            metavar="SECONDS",
            help="seconds to wait after SIGTERM before sending SIGKILL, unless the module asked for more time",
        )
        self._parser.add_argument("-v", "--verbose", action="store_true")

        # commands
        # metavar lists the commands for users, without the internal "exec"
        sp = self._parser.add_subparsers(
            dest="command", metavar="{start,stop,restart,status,list,logs,log-level,stacks,setup}"
        )
        start_parser = sp.add_parser("start", help="start modules")
        start_parser.add_argument("modules", type=str, nargs="*")
        start_parser.add_argument(
            "--no-wait",
            action="store_true",
            help="systemd mode: return once the start is queued, do not wait for the modules to be ready",
        )
        stop_parser = sp.add_parser("stop", help="stop modules")
        stop_parser.add_argument("modules", type=str, nargs="*")
        stop_parser.add_argument(
            "--no-wait", action="store_true", help="only send SIGTERM, do not wait for the modules to exit"
        )
        stop_parser.add_argument(
            "--kill",
            action="store_true",
            help="send SIGKILL right away, e.g. for a module whose shutdown hangs (cuts a camera's warm-up)",
        )
        restart_parser = sp.add_parser("restart", help="restart modules")
        restart_parser.add_argument("modules", type=str, nargs="*")
        restart_mode = restart_parser.add_mutually_exclusive_group()
        restart_mode.add_argument(
            "--kill", action="store_true", help="send SIGKILL right away instead of a normal stop, then start"
        )
        restart_mode.add_argument(
            "--warmup", action="store_true", help="warm up cooled cameras first, also those that can stay cold"
        )
        restart_parser.add_argument(
            "--no-wait",
            action="store_true",
            help="systemd mode: return once the restart is queued, do not wait for the stop and the start",
        )
        status_parser = sp.add_parser("status", help="status of modules")
        status_parser.add_argument("--json", action="store_true")
        status_parser.add_argument(
            "--cpu-interval",
            type=float,
            default=None,
            metavar="SECONDS",
            help="measure CPU%% over this many seconds (shared across all modules, one sleep "
            "total, not one per module); omitted by default since it makes status blocking",
        )
        sp.add_parser("list", help="list of modules")
        sp.add_parser("logs", help="show/follow module logs via journalctl").add_argument(
            "args", nargs=argparse.REMAINDER, help="[module] [journalctl arguments...]"
        )
        level_parser = sp.add_parser("log-level", help="change the log level of a running module for a while")
        level_parser.add_argument("module", type=str)
        level_parser.add_argument("level", choices=diagnostics.LOG_LEVELS)
        level_parser.add_argument(
            "--logger", default="", help="only for this logger, e.g. the package of a driver (default: all)"
        )
        level_parser.add_argument(
            "--minutes", type=float, default=30.0, help="when to go back to the old level (default: 30)"
        )
        sp.add_parser("stacks", help="show where a running module is, e.g. one that hangs").add_argument(
            "module", type=str
        )
        state_parser = sp.add_parser("state", help="show the state that running modules have published")
        state_parser.add_argument("modules", nargs="*", help="modules to ask (default: all)")
        state_parser.add_argument(
            "--interface", action="append", dest="interfaces", metavar="NAME", help="only this interface, e.g. IMotion"
        )
        state_parser.add_argument("--json", action="store_true", help="print as JSON")
        self._add_setup_parser(sp)
        # internal: what the systemd unit runs, replaces pyobsd with "pyobs" for the module, in the foreground
        sp.add_parser("exec").add_argument("module", type=str)

    @staticmethod
    def _add_setup_parser(sp: Any) -> None:
        # own dests (setup_*), so they don't clash with the global options of the same name; None means "not given"
        p = sp.add_parser(
            "setup",
            help="set up this host for pyobsd (as root): user, directories, /etc/pyobs.yaml, systemd units",
            description="Set up this host for pyobsd. Asks for every value not given as an option, unless -y is "
            "given or stdin is not a terminal. Run as root.",
        )
        p.add_argument("--mode", dest="setup_mode", choices=PYOBSD_MODES, default=None)
        p.add_argument("--user", dest="setup_user", metavar="USER[:GROUP]", default=None, help="the user for pyobs")
        p.add_argument(
            "--create-user",
            dest="setup_create_user",
            action=argparse.BooleanOptionalAction,
            default=None,
            help="create the user if it doesn't exist (never done unattended without this)",
        )
        p.add_argument("--path", dest="setup_path", metavar="DIR", default=None, help="base path")
        p.add_argument(
            "--syslog",
            dest="setup_syslog",
            action=argparse.BooleanOptionalAction,
            default=None,
            help="log to the systemd journal",
        )
        p.add_argument(
            "--file-log",
            dest="setup_file_log",
            action=argparse.BooleanOptionalAction,
            default=None,
            help="also write log files",
        )
        p.add_argument(
            "--shutdown-timeout",
            dest="setup_shutdown_timeout",
            type=int,
            metavar="MINUTES",
            default=None,
            help="systemd mode: timeout for reboots and poweroffs, for hosts with cooled cameras",
        )
        p.add_argument(
            "--no-shutdown-timeout",
            dest="setup_shutdown_timeout",
            action="store_const",
            const=0,
            help="systemd mode: keep the default timeout for reboots and poweroffs",
        )
        p.add_argument("-y", "--yes", dest="setup_yes", action="store_true", help="ask nothing, don't confirm")
        p.add_argument("--strict", dest="setup_strict", action="store_true", help="exit with 1 on warnings")

    def run(self) -> None:
        if self._config["command"] == "setup":
            self._run_setup()
            return
        if self._mode_error is not None:
            self._parser.error(self._mode_error)

        # "exec" is the same in both modes, and runs at every start of a unit, so it doesn't check the files
        daemon_class: type[PyobsDaemonBase] = PidFileDaemon
        if self._config["mode"] == "systemd":
            from ._systemd_daemon import SystemdDaemon

            daemon_class = SystemdDaemon
            if self._config["command"] != "exec":
                self._warn_systemd_files()

        # init daemon
        daemon = daemon_class(
            str(os.path.join(self._config["path"], self._config["config_path"])),
            str(os.path.join(self._config["path"], self._config["run_path"])),
            str(os.path.join(self._config["path"], self._config["log_path"])),
            log_level=self._config["log_level"],
            syslog=self._config["syslog"],
            file_log=self._config["file_log"],
            chuid=self._config["chuid"],
            stop_timeout=self._config["stop_timeout"],
            verbose=self._config["verbose"],
        )

        # run
        match self._config["command"]:
            case "start":
                daemon.start(modules=self._config["modules"], wait=not self._config["no_wait"])
            case "stop":
                if self._config["kill"]:
                    daemon.kill(modules=self._config["modules"])
                else:
                    daemon.stop(modules=self._config["modules"], wait=not self._config["no_wait"])
            case "restart":
                daemon.restart(
                    modules=self._config["modules"],
                    kill=self._config["kill"],
                    wait=not self._config["no_wait"],
                    warmup=self._config["warmup"],
                )
            case "status":
                daemon.status(print_json=self._config["json"], cpu_interval=self._config["cpu_interval"])
            case "list":
                daemon.list_modules()
            case "logs":
                daemon.logs(self._config["args"])
            case "log-level":
                daemon.log_level(
                    self._config["module"], self._config["level"], self._config["logger"], self._config["minutes"]
                )
            case "stacks":
                daemon.stacks(self._config["module"])
            case "state":
                daemon.state(self._config["modules"], self._config["interfaces"], print_json=self._config["json"])
            case "exec":
                daemon.exec_module(self._config["module"])

    def _run_setup(self) -> None:
        from ._setup import Setup, SetupOptions

        c = self._config
        options = SetupOptions(
            mode=c["setup_mode"],
            user=c["setup_user"],
            create_user=c["setup_create_user"],
            path=c["setup_path"],
            syslog=c["setup_syslog"],
            file_log=c["setup_file_log"],
            shutdown_timeout=c["setup_shutdown_timeout"],
            yes=c["setup_yes"],
            strict=c["setup_strict"],
        )
        sys.exit(Setup(options, self.file_config)())

    def _warn_systemd_files(self) -> None:
        """Warn on stderr if unit, generator or polkit rule differ from what "pyobsd setup" would write."""
        from ._setup import SetupError, find_pyobsd_exec
        from ._systemd_files import SystemdSettings, check_installed

        user, _, group = str(self._config["chuid"]).partition(":")
        try:
            pyobsd_exec = find_pyobsd_exec()
        except SetupError:
            return
        settings = SystemdSettings(
            pyobsd_exec=pyobsd_exec,
            config_path=os.path.abspath(os.path.join(self._config["path"], self._config["config_path"])),
            run_path=os.path.abspath(os.path.join(self._config["path"], self._config["run_path"])),
            user=user,
            group=group or user,
        )
        for warning in check_installed(settings):
            print(f"Warning: {warning}", file=sys.stderr)


class PyobsDaemonBase(abc.ABC):
    """What both modes of pyobsd share: module names, config files, process info, logs."""

    def __init__(
        self,
        config_path: str,
        run_path: str,
        log_path: str,
        log_level: str = "info",
        syslog: bool = False,
        file_log: bool = False,
        chuid: str | None = None,
        stop_timeout: float = 30.0,
        verbose: bool = False,
        **kwargs: Any,
    ):
        self._config_path = config_path
        self._stop_timeout = stop_timeout
        self._run_path = run_path
        self._log_path = log_path
        self._log_level = log_level
        self._syslog = syslog
        self._file_log = file_log
        self._verbose = verbose

        # parse optional user/group from chuid (format: "user:group" or "user")
        self._user: str | None = None
        self._group: str | None = None
        if chuid:
            parts = chuid.split(":", 1)
            self._user = parts[0] or None
            self._group = parts[1] if len(parts) > 1 else None

        # find pyobs executable
        candidates = [
            os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "pyobs"),
            "/usr/bin/pyobs",
            "/usr/local/bin/pyobs",
        ]
        for candidate in candidates:
            if os.path.exists(candidate):
                self._pyobs_exec = candidate
                break
        else:
            self._error("Could not find pyobs executable.")

    # ── helpers ───────────────────────────────────────────────────────────────

    def _error(self, message: str) -> None:
        print(message)
        sys.exit(1)

    @staticmethod
    def _module(path: str) -> str:
        """Return the bare module name from a config or PID file path."""
        return os.path.splitext(os.path.basename(path))[0]

    @staticmethod
    def _strip_disabled(module: str) -> str:
        """Strip a leading underscore, which marks a module as disabled.

        PID and log files are named after the "active" form of a module, so that
        toggling a module between enabled/disabled (by adding/removing the leading
        underscore on its config file) does not change its PID/log file names.
        """
        return module[1:] if module.startswith("_") else module

    def _config_file(self, module: str) -> str:
        return os.path.join(self._config_path, module + ".yaml")

    def _log_file(self, module: str) -> str:
        return os.path.join(self._log_path, self._strip_disabled(module) + ".log")

    def _control_socket(self, module: str) -> str:
        """The socket on which a running module answers (see pyobs.utils.control)."""
        return os.path.join(self._run_path, self._strip_disabled(module) + control.SOCKET_SUFFIX)

    def _control_status(self, module: str) -> dict[str, Any] | None:
        """What a running module says about itself. None if it can't be asked (e.g. started with an older pyobs-core,
        or no access), {"ok": False, ...} if it doesn't answer."""
        try:
            return control.request(self._control_socket(module), "status", timeout=_CONTROL_TIMEOUT)
        except TimeoutError:
            return {"ok": False, "error": "no answer"}
        except (OSError, ValueError):
            return None

    def _control_statuses(self, modules: list[str]) -> dict[str, dict[str, Any] | None]:
        """_control_status() for several modules at once, so that modules that don't answer add up to one timeout."""
        if not modules:
            return {}
        with ThreadPoolExecutor(max_workers=len(modules)) as pool:
            return dict(zip(modules, pool.map(self._control_status, modules)))

    def _fmt_control_status(self, status: dict[str, Any] | None, stopping: bool = False) -> str:
        """What is worth a remark in the status table: errors, a blocked event loop, no connection."""
        if status is None:
            return ""
        remarks = []
        if not status["ok"]:
            remarks.append(status["error"])
        elif status.get("restarting"):
            remarks.append("restarting")
        elif status["loop_blocked"] > _LOOP_BLOCKED_SECONDS:
            remarks.append(f"event loop blocked for {self._fmt_wait(status['loop_blocked'])}")
        elif not stopping:
            for module in status["modules"]:
                remark = ""
                if module["state"] != "ready":
                    remark = module["state"] + (f": {module['error']}" if module["error"] else "")
                elif module["connected"] is False:
                    remark = "not connected"
                if remark:
                    remarks.append(f"{module['name']} {remark}" if len(status["modules"]) > 1 else remark)
        return f"  ({', '.join(remarks)})" if remarks else ""

    def _list_configs(self) -> list[str]:
        """Return sorted module names from *.yaml files, excluding *.shared.yaml."""
        paths = sorted(glob.glob(os.path.join(self._config_path, "*.yaml")))
        return [self._module(p) for p in paths if not p.endswith(".shared.yaml")]

    def _process_info(self, pid: int, control_status: dict[str, Any] | None = None) -> dict[str, Any]:
        """Return uptime (seconds) and rss_mb for a running PID. No CPU -- that needs a
        shared sampling window across all processes, see _sample_cpu_percent."""
        try:
            proc = psutil.Process(pid)
            # a restarted module is still the same process, so only the module itself knows its start time
            uptime = time.time() - ((control_status or {}).get("start_time") or proc.create_time())
            rss_mb = proc.memory_info().rss / 1024 / 1024
            return {"uptime": uptime, "rss_mb": rss_mb}
        except psutil.NoSuchProcess:
            return {"uptime": 0.0, "rss_mb": 0.0}

    @staticmethod
    def _sample_cpu_percent(pids: list[int], interval: float) -> dict[int, float]:
        """Sample CPU% for multiple PIDs over one shared interval, instead of the
        interval-per-process cost of calling Process.cpu_percent(interval=...) serially --
        that would take len(pids) * interval seconds and grows with the number of modules.
        psutil.cpu_percent(interval=None) after construction always returns 0.0 (it has no
        prior sample to diff against); it's the second, unblocked call after the shared
        sleep that reports the percentage actually elapsed, so pids share a single sleep.
        """
        procs = {}
        for pid in pids:
            try:
                proc = psutil.Process(pid)
                proc.cpu_percent(interval=None)  # prime -- discard the meaningless 0.0
                procs[pid] = proc
            except psutil.NoSuchProcess:
                continue
        time.sleep(interval)
        result = {}
        for pid, proc in procs.items():
            try:
                result[pid] = proc.cpu_percent(interval=None)
            except psutil.NoSuchProcess:
                result[pid] = 0.0
        return result

    @staticmethod
    def _fmt_uptime(seconds: float) -> str:
        seconds = int(seconds)
        d, rem = divmod(seconds, 86400)
        h, rem = divmod(rem, 3600)
        m, s = divmod(rem, 60)
        if d:
            return f"{d}d {h:02d}:{m:02d}:{s:02d}"
        return f"{h:02d}:{m:02d}:{s:02d}"

    @staticmethod
    def _fmt_wait(seconds: float) -> str:
        seconds = max(0, int(seconds))
        if seconds < 120:
            return f"{seconds} s"
        return f"{round(seconds / 60)} min"

    # ── public commands ───────────────────────────────────────────────────────

    @abc.abstractmethod
    def start(self, modules: list[str] | None = None, wait: bool = True) -> None:
        """Starts the given modules, or all enabled ones. With wait=False, does not wait for them to be ready
        (systemd mode only)."""

    @abc.abstractmethod
    def stop(self, modules: list[str] | None = None, wait: bool = True) -> None:
        """Stops the given modules, or all running ones. With wait=False, does not wait for them to exit."""

    @abc.abstractmethod
    def kill(self, modules: list[str] | None = None) -> None:
        """Kills the given modules, or all running ones, without a shutdown."""

    @abc.abstractmethod
    def restart(
        self, modules: list[str] | None = None, kill: bool = False, wait: bool = True, warmup: bool = False
    ) -> None:
        """Restarts the given modules. With kill=True, kills them instead of a normal stop. With wait=False, does
        not wait for the stop and the start (systemd mode only). With warmup=True, all cooled cameras warm up first."""

    @abc.abstractmethod
    def status(self, print_json: bool = False, cpu_interval: float | None = None) -> None:
        """Prints the status of all modules."""

    def _pyobs_args(self, module: str) -> list[str]:
        """Options and config file for running a module with pyobs, the same in both modes."""
        args = [
            "--log-level",
            self._log_level,
            # the module ends itself if its shutdown takes longer than this (or what it asked for)
            "--stop-timeout",
            str(self._stop_timeout),
            "--control-socket",
            self._control_socket(module),
            self._config_file(module),
        ]
        if self._file_log:
            os.makedirs(self._log_path, exist_ok=True)
            args += ["--log-file", self._log_file(module)]
        if self._syslog:
            args.append("--syslog")
        return args

    def _find_config(self, name: str) -> str | None:
        """The config of a module by its active name: "<name>", or else the disabled "_<name>". A leading
        underscore in name is ignored. None if neither exists."""
        active = self._strip_disabled(name)
        configs = self._list_configs()
        for module in (active, "_" + active):
            if module in configs:
                return module
        return None

    def exec_module(self, name: str) -> None:
        """Replaces this process with pyobs running the module in the foreground, without a PID file.

        This is what the systemd unit runs ("pyobsd exec %i", with the active name). The process keeps its PID,
        so pyobs is the unit's main process and can notify systemd. Runs as the calling user, chuid is not used.
        """
        module = self._find_config(name)
        if module is None:
            self._error(f"Module {name!r} does not exist.")
            return
        cmd = [self._pyobs_exec, *self._pyobs_args(module)]
        if self._verbose:
            print(f"[DEBUG] Executing: {' '.join(cmd)}")
        sys.stdout.flush()
        os.execv(self._pyobs_exec, cmd)

    def _control_request(self, module: str, command: str, **options: Any) -> dict[str, Any]:
        """Sends a command to a running module, exits if that is not possible or the module refuses.

        Raises:
            TimeoutError: If the module doesn't answer.
        """
        try:
            reply = control.request(self._control_socket(module), command, timeout=_COMMAND_TIMEOUT, **options)
        except TimeoutError:
            raise
        except PermissionError:
            self._error(f"No access to the control socket of {module}, run this as its user or as root.")
            raise
        except (OSError, ValueError):
            self._error(f"{module} is not running, or has no control socket (started with an older pyobs-core).")
            raise
        if not reply["ok"]:
            self._error(reply["error"])
        return reply

    def log_level(self, module: str, level: str, logger: str = "", minutes: float = 30.0) -> None:
        """Changes the log level of a running module for a while."""
        try:
            self._control_request(module, "log_level", level=level, logger=logger, minutes=minutes)
        except TimeoutError:
            self._error(f"{module} doesn't answer.")
        print(f"Log level of {logger or 'all loggers'} in {module} is {level} for {minutes:g} min.")

    def stacks(self, module: str) -> None:
        """Prints where every thread and task of a running module is."""
        try:
            reply = self._control_request(module, "stacks")
        except TimeoutError:
            self._stacks_by_signal(module)
            return
        for kind in ("thread", "task"):
            for entry in reply[kind + "s"]:
                print(f"{kind} {entry['name']}")
                for call in entry["stack"]:
                    print(f"  {call}")
                print()

    def _stacks_by_signal(self, module: str) -> None:
        """Prints the threads of a module that doesn't answer, because a C library keeps Python from running."""
        path = control.stacks_file_for(self._control_socket(module))
        try:
            pid = control.server_pid(self._control_socket(module))
            if not diagnostics.catches_signal(pid, signal.SIGUSR1):
                self._error(f"{module} doesn't answer.")
            with open(path) as f:
                f.seek(0, os.SEEK_END)
                os.kill(pid, signal.SIGUSR1)
                # written by the signal handler, so it's there almost at once
                time.sleep(1)
                text = f.read()
        except OSError as e:
            self._error(f"{module} doesn't answer, and its threads can't be shown: {e}")
            return
        print(f"{module} doesn't answer, these are its threads, innermost call first:\n")
        print(text or "(nothing, the process is probably stuck in the kernel)")

    def _request_restarts(
        self, modules: list[str], warmup: bool
    ) -> tuple[dict[str, dict[str, Any]], list[str], list[str]]:
        """Asks running modules to restart themselves.

        Returns:
            - status from before the restart, by module, for those that restart
            - modules that need a normal stop and start: not running, not answering, already stopping, started by an
              older pyobs-core, or with a renamed config file, e.g. since they were disabled
            - modules that refuse, e.g. because of an error in the config file, and go on running
        """
        restarting, others, refused = {}, [], []
        requested: dict[str, tuple[dict[str, Any], list[str]]] = {}
        for module, status in self._control_statuses(modules).items():
            if status is None or not status["ok"] or "start_time" not in status or status["stopping"]:
                others.append(module)
                continue
            try:
                command_line = psutil.Process(status["pid"]).cmdline()
            except psutil.Error:
                command_line = []
            if self._config_file(module) not in command_line:
                others.append(module)
                continue
            print(f"Restarting {module}...")
            requested[module] = (status, command_line)
        if not requested:
            return restarting, others, refused

        def request(module: str) -> dict[str, Any] | None:
            try:
                return control.request(
                    self._control_socket(module), "restart", timeout=_RESTART_CHECK_TIMEOUT, warmup=warmup
                )
            except (OSError, ValueError):
                return None

        # all at once, since each one checks for some seconds whether it can restart
        with ThreadPoolExecutor(max_workers=len(requested)) as pool:
            replies = list(pool.map(request, requested))
        for (module, (status, command_line)), reply in zip(requested.items(), replies):
            if reply is None:
                others.append(module)
                continue
            if not reply["ok"]:
                print(f"{module}: {reply['error']}")
                refused.append(module)
                continue
            args = self._pyobs_args(module)
            if command_line[-len(args) :] != args:
                print(f"{module} keeps the options it was started with, stop and start it to apply those of pyobsd.")
            restarting[module] = status
        return restarting, others, refused

    def _wait_restarted(self, restarting: dict[str, dict[str, Any]]) -> list[str]:
        """Waits until restarting modules are ready again. Returns those that are not."""
        failed = []
        remaining = dict(restarting)
        announced: dict[str, float] = {}
        # the old program has its own time limit for the shutdown, so this one starts again as long as it answers
        timeouts = {module: time.time() + _RESTART_TIMEOUT for module in remaining}
        try:
            while remaining:
                for module, status in self._control_statuses(list(remaining)).items():
                    now = time.time()
                    before = remaining[module]
                    if not psutil.pid_exists(before["pid"]):
                        print(f"{module} did not start again, see: pyobsd logs {module}")
                    elif now > timeouts[module]:
                        print(f"{module} is not ready yet, see: pyobsd logs {module}")
                    elif status is None or not status["ok"]:
                        continue
                    elif status["stopping"]:
                        print(f"{module} was stopped during the restart.")
                    elif status["start_time"] == before["start_time"]:
                        timeouts[module] = now + _RESTART_TIMEOUT
                        deadline = status["stop_deadline"] or 0.0
                        if deadline > now and announced.get(module) != deadline:
                            announced[module] = deadline
                            print(f"{module} is shutting down, waiting up to {self._fmt_wait(deadline - now)}.")
                        continue
                    elif status["ready"]:
                        del remaining[module]
                        continue
                    else:
                        continue
                    failed.append(module)
                    del remaining[module]
                if remaining:
                    time.sleep(0.2)
        except KeyboardInterrupt:
            print("\nStopped waiting.")
            for module in remaining:
                print(f'{module} keeps restarting in the background, see "pyobsd status".')
            sys.exit(130)
        return failed

    def _control_state(self, module: str, interfaces: list[str] | None) -> dict[str, Any] | None:
        """What a running module says about its published state. None if it can't be asked (not running, started with
        an older pyobs-core, no access), {"ok": False, ...} if it doesn't answer or doesn't know the command."""
        options = {"interfaces": interfaces} if interfaces else {}
        try:
            return control.request(self._control_socket(module), "state", timeout=_CONTROL_TIMEOUT, **options)
        except TimeoutError:
            return {"ok": False, "error": "no answer"}
        except (OSError, ValueError):
            return None

    def state(self, modules: list[str], interfaces: list[str] | None = None, print_json: bool = False) -> None:
        """Prints the state that running modules have published (the last value per interface), read from their control
        sockets. Modules that can't be asked are left out."""
        names = modules or self._list_configs()
        with ThreadPoolExecutor(max_workers=max(1, len(names))) as pool:
            replies = dict(zip(names, pool.map(lambda m: self._control_state(m, interfaces), names)))
        if print_json:
            print(json.dumps({m: r for m, r in replies.items() if r is not None}))
            return
        for module, reply in replies.items():
            if reply is None:
                continue
            if not reply["ok"]:
                print(f"{module}: {reply['error']}")
                continue
            for entry in reply["modules"]:
                for interface, state in entry["states"].items():
                    age = time.time() - entry["updated"][interface]
                    print(f"{entry['name']}  {interface}  {json.dumps(state)}  ({self._fmt_wait(age)} ago)")

    def list_modules(self) -> None:
        print("\n".join(self._list_configs()))

    def logs(self, args: list[str]) -> None:
        """Show/follow module logs by exec'ing into journalctl."""
        match_args = ["SYSLOG_IDENTIFIER=pyobs"]
        remainder = list(args)
        # "--" may have been auto-inserted by main() to work around argparse.REMAINDER
        # refusing to swallow a leading flag (e.g. "pyobsd logs -f") — drop it here.
        if remainder and remainder[0] == "--":
            remainder.pop(0)
        if remainder and remainder[0] in self._list_configs():
            match_args.append(f"PYOBS_MODULE={remainder.pop(0)}")
        cmd = ["journalctl", *match_args, *remainder]
        if self._verbose:
            print(f"[DEBUG] Executing: {' '.join(cmd)}")
        os.execvp("journalctl", cmd)


class PidFileDaemon(PyobsDaemonBase):
    """PID-file mode: runs modules as daemons (pyobs --pid-file) and tracks them by their PID files."""

    # ── helpers ───────────────────────────────────────────────────────────────

    def _pid_file(self, module: str) -> str:
        return os.path.join(self._run_path, self._strip_disabled(module) + ".pid")

    def _stop_file(self, module: str) -> str:
        """Where a stopping module writes its shutdown deadline (see pyobs.utils.shutdown)."""
        return stop_file_for(self._pid_file(module))

    def _read_pid(self, module: str) -> int | None:
        """Read and return the PID from the module's PID file, or None."""
        pid_file = self._pid_file(module)
        if not os.path.exists(pid_file):
            return None
        try:
            with open(pid_file) as f:
                return int(f.read().strip())
        except (ValueError, OSError):
            return None

    def _is_alive(self, pid: int) -> bool:
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    def _running_pid(self, module: str) -> int | None:
        """Return the live PID for a module, or None. Cleans up stale PID files."""
        pid = self._read_pid(module)
        if pid is None:
            return None
        if self._is_alive(pid):
            return pid
        # stale PID file — remove it, together with a stop file the process may have left behind
        self._remove_run_files(module)
        return None

    def _stop_deadline(self, module: str) -> float | None:
        """The deadline a running module wrote into its stop file, or None if it is not stopping."""
        return read_stop_deadline(self._stop_file(module))

    # ── public commands ───────────────────────────────────────────────────────

    def start(self, modules: list[str] | None = None, wait: bool = True) -> None:
        # wait is for the systemd mode, a start here returns once the PID file is there
        configs = self._list_configs()

        # if no modules given, start all non-underscore configs
        if not modules:
            modules = [m for m in configs if not m.startswith("_")]

        for module in sorted(modules):
            if module not in configs:
                print(f"Module {module!r} does not exist.")
                sys.exit(1)
            if self._running_pid(module) is not None:
                print(f"{module} already running.")
            else:
                print(f"Starting {module}...")
                self._start_service(module)

    def stop(self, modules: list[str] | None = None, wait: bool = True) -> None:
        # if no modules given, stop all that have a live PID
        if not modules:
            modules = [m for m in self._list_configs() if self._running_pid(m) is not None]

        # send SIGTERM to all first, then wait for all together, so that one module with a long shutdown
        # (e.g. a camera warming up) does not delay sending SIGTERM to the others
        stopping: dict[str, int] = {}
        for module in modules:
            print(f"Stopping {module}...")
            pid = self._signal_stop(module)
            if pid is not None:
                stopping[module] = pid

        if wait:
            try:
                self._wait_stopped(stopping)
            except KeyboardInterrupt:
                # the modules run in their own session and keep shutting down without us
                print("\nStopped waiting.")
                now = time.time()
                for module, pid in stopping.items():
                    if not self._is_alive(pid):
                        continue
                    deadline = read_stop_deadline(self._stop_file(module))
                    until = ""
                    if deadline is not None and deadline > now:
                        until = f" (up to {self._fmt_wait(deadline - now)})"
                    print(f'{module} keeps shutting down in the background{until}, see "pyobsd status".')
                sys.exit(130)

    def kill(self, modules: list[str] | None = None) -> None:
        """Sends SIGKILL right away, without a shutdown, e.g. to a module whose shutdown hangs, and removes its run
        files. Without modules, kills all that have a live PID."""
        if not modules:
            modules = [m for m in self._list_configs() if self._running_pid(m) is not None]

        killed: dict[str, int] = {}
        for module in modules:
            pid = self._running_pid(module)
            if pid is None:
                print(f"{module} is not running.")
                continue
            print(f"Killing {module}...")
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
            killed[module] = pid

        # SIGKILL can't end a process stuck in the kernel (e.g. in a USB driver call) until that call returns. Keep
        # the PID file of such a process, so that it doesn't show as stopped and can't be started a second time
        deadline = time.time() + _KILL_WAIT_SECONDS
        while killed:
            for module, pid in list(killed.items()):
                if not self._is_alive(pid):
                    self._remove_run_files(module)
                    del killed[module]
            if not killed or time.time() >= deadline:
                break
            time.sleep(0.1)
        for module, pid in killed.items():
            print(f"{module} (PID {pid}) is still alive after SIGKILL, probably stuck in a driver call.")
        if killed:
            sys.exit(1)

    def restart(
        self, modules: list[str] | None = None, kill: bool = False, wait: bool = True, warmup: bool = False
    ) -> None:
        # wait is for the systemd mode: here, the start needs the old process to be gone
        if kill:
            self.kill(modules=modules)
            time.sleep(1)
            self.start(modules=modules)
            return

        # without names, all running modules stop and all enabled ones start
        configs = self._list_configs()
        to_start = modules or [m for m in configs if not m.startswith("_")]
        to_stop = modules or [m for m in configs if self._running_pid(m) is not None]
        restarting, _, refused = self._request_restarts(to_start, warmup)
        done = {*restarting, *refused}
        if to_stop := [m for m in to_stop if m not in done]:
            self.stop(modules=to_stop)
            time.sleep(1)
        if to_start := [m for m in to_start if m not in done]:
            self.start(modules=to_start)
        if self._wait_restarted(restarting) or refused:
            sys.exit(1)

    def status(self, print_json: bool = False, cpu_interval: float | None = None) -> None:
        configs = self._list_configs()
        # map "active" (no leading underscore) name -> config name, so that
        # PID files (always named without underscore) can be matched back to
        # their (possibly disabled) config
        active_to_config = {self._strip_disabled(m): m for m in configs}

        # also include any orphaned PID files not backed by a config
        pid_stems = [self._module(p) for p in glob.glob(os.path.join(self._run_path, "*.pid"))]
        modules = sorted(set(configs) | {active_to_config.get(s, s) for s in pid_stems})

        pids = {module: pid for module in modules if (pid := self._running_pid(module)) is not None}
        # CPU% is off by default -- a meaningful reading needs a real sampling window (see
        # _sample_cpu_percent), and forcing that cost on every plain "status" call would make
        # it slow for no benefit when nobody's looking at CPU. Only pay for it if asked.
        cpu_by_pid = self._sample_cpu_percent(list(pids.values()), cpu_interval) if cpu_interval else {}

        # a running module with a stop file is shutting down (see pyobs.utils.shutdown)
        deadlines = {module: self._stop_deadline(module) for module in pids}
        controls = self._control_statuses(list(pids))
        now = time.time()

        if print_json:
            # "running" stays true while a module is stopping (its process is still alive), so consumers that only
            # know "running" keep working; "state" tells them apart
            result: dict[str, Any] = {}
            for module in modules:
                pid = pids.get(module)
                # same fields as in systemd mode, so consumers can tell the modes apart
                common = {"mode": "pid", "enabled": module in configs and not module.startswith("_")}
                if pid is not None:
                    info = self._process_info(pid, controls[module])
                    deadline = deadlines[module]
                    result[module] = {
                        **common,
                        "running": True,
                        "state": "stopping" if deadline is not None else "running",
                        "stop_deadline": deadline,
                        "pid": pid,
                        "cpu": cpu_by_pid.get(pid),
                        "control": controls[module],
                        **info,
                    }
                else:
                    result[module] = {**common, "running": False, "state": "stopped"}
            print(json.dumps(result))
        else:
            # header
            print(f"{'module':<30}  {'status':<8}  {'uptime':>12}  {'cpu':>6}  {'rss':>8}")
            print("-" * 72)
            for module in modules:
                pid = pids.get(module)
                if pid is not None:
                    info = self._process_info(pid, controls[module])
                    cpu = cpu_by_pid.get(pid)
                    cpu_str = f"{cpu:>5.1f}%" if cpu is not None else f"{'-':>6}"
                    deadline = deadlines[module]
                    state = "stopping" if deadline is not None else "running"
                    wait = (
                        f"  (up to {self._fmt_wait(deadline - now)})" if deadline is not None and deadline > now else ""
                    )
                    print(
                        f"{module:<30}  {state:<8}  "
                        f"{self._fmt_uptime(info['uptime']):>12}  "
                        f"{cpu_str}  "
                        f"{info['rss_mb']:>6.1f} MB"
                        f"{wait}{self._fmt_control_status(controls[module], stopping=deadline is not None)}"
                    )
                else:
                    print(f"{module:<30}  {'stopped':<8}")

    # ── process management ────────────────────────────────────────────────────

    def _start_service(self, module: str) -> None:
        os.makedirs(self._run_path, exist_ok=True)

        # a stop file left behind by a previous run (e.g. killed during warm-up) must not apply to this one
        try:
            os.remove(self._stop_file(module))
        except FileNotFoundError:
            pass

        cmd = [self._pyobs_exec, "--pid-file", self._pid_file(module), *self._pyobs_args(module)]

        if self._verbose:
            print(f"[DEBUG] Executing: {' '.join(cmd)}")

        # pyobs refuses --pid-file if the config says systemd mode, but this pyobsd runs in PID-file mode (e.g. with
        # --mode pid), so pass that on
        env = os.environ.copy()
        env[PYOBSD_MODE_ENV] = "pid"
        kwargs: dict[str, Any] = dict(
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,  # detach from pyobsd's process group
            env=env,
        )
        if self._user:
            kwargs["user"] = self._user
            # subprocess.Popen(user=...) switches uid but does NOT touch the
            # environment, so HOME would stay /root — breaking anything that
            # writes to $HOME (astropy cache, matplotlib config, etc.).
            # Mimic `su`/`sudo -u` and set HOME/USER/LOGNAME for the target user.
            try:
                pw = pwd.getpwnam(self._user)
                env["HOME"] = pw.pw_dir
                env["USER"] = self._user
                env["LOGNAME"] = self._user
            except KeyError:
                self._error(f"User {self._user!r} not found.")
        if self._group:
            kwargs["group"] = self._group

        proc = subprocess.Popen(cmd, **kwargs)

        # pyobs daemonizes itself and writes the PID file asynchronously — wait for it
        for _ in range(15):
            pid = self._read_pid(module)
            if pid and self._is_alive(pid):
                if self._verbose:
                    print(f"[DEBUG] {module} running with PID {pid}")
                return
            time.sleep(0.2)

        # launcher exited without confirming — show whatever it printed
        stdout, stderr = proc.communicate(timeout=2)
        print(f"Warning: {module} launched but PID not confirmed.")
        if stdout:
            print(f"  stdout: {stdout.decode(errors='replace').strip()}")  # type: ignore[attr-defined]
        if stderr:
            print(f"  stderr: {stderr.decode(errors='replace').strip()}")  # type: ignore[attr-defined]

    def _stop_service(self, module: str) -> None:
        """Stops a single module and waits for it."""
        pid = self._signal_stop(module)
        if pid is not None:
            self._wait_stopped({module: pid})

    def _signal_stop(self, module: str) -> int | None:
        """Sends SIGTERM to a module. Returns its PID, or None if it is not running (anymore)."""
        pid = self._running_pid(module)
        if pid is None:
            print(f"{module} is not running.")
            return None

        # already shutting down (e.g. an earlier "pyobsd stop" was interrupted): don't signal again, a module with
        # an older pyobs-core would get killed by a second SIGTERM in the middle of its shutdown
        if os.path.exists(self._stop_file(module)):
            print(f"{module} is already shutting down.")
            return pid

        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            return None

        # a module with a blocked event loop doesn't react to SIGTERM, but via its socket it at least ends itself
        # after its stop timeout, also if nobody waits here to send SIGKILL
        try:
            control.request(self._control_socket(module), "stop", timeout=_CONTROL_TIMEOUT)
        except (OSError, ValueError):
            pass
        return pid

    def _wait_stopped(self, stopping: dict[str, int]) -> None:
        """Waits for the given modules to exit and sends SIGKILL to those that take too long.

        "Too long" is stop_timeout after SIGTERM, or later if the module wrote a later deadline into its stop
        file (pyobs.utils.shutdown.extend_stop_timeout, e.g. while a camera warms up).

        The last deadline read is kept: the application removes its stop file once its shutdown is done, but the
        process lives on for a moment after that, and must not fall back to stop_timeout and get killed then."""
        default_deadline = time.time() + self._stop_timeout
        announced: dict[str, float] = {}
        last_requested: dict[str, float] = {}
        remaining = dict(stopping)

        while remaining:
            now = time.time()
            for module, pid in list(remaining.items()):
                if not self._is_alive(pid):
                    del remaining[module]
                    self._remove_run_files(module)
                    continue

                requested = read_stop_deadline(self._stop_file(module))
                if requested is not None:
                    last_requested[module] = requested
                else:
                    requested = last_requested.get(module)
                deadline = max(default_deadline, requested or 0.0)
                if requested is not None and requested > default_deadline and announced.get(module) != requested:
                    announced[module] = requested
                    print(f"{module} is shutting down, waiting up to {self._fmt_wait(requested - now)}.")

                if now >= deadline:
                    if self._verbose:
                        print(f"[DEBUG] {module} did not stop in time, sending SIGKILL")
                    else:
                        print(f"{module} did not stop in time, killing it.")
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except OSError:
                        pass
                    del remaining[module]
                    self._remove_run_files(module)

            if remaining:
                time.sleep(0.1)

    def _remove_run_files(self, module: str) -> None:
        """Removes PID and stop file of a module."""
        for path in (self._pid_file(module), self._stop_file(module)):
            try:
                os.remove(path)
            except OSError:
                pass


# old name, from before there were two modes
PyobsDaemon = PidFileDaemon


def main() -> None:
    # argparse.REMAINDER can't swallow a leading flag (e.g. "pyobsd logs -f")
    # unless a "--" already precedes it — insert one automatically so users
    # don't need to type it themselves.
    if "logs" in sys.argv:
        idx = sys.argv.index("logs") + 1
        if idx < len(sys.argv) and sys.argv[idx].startswith("-") and sys.argv[idx] != "--":
            sys.argv.insert(idx, "--")

    cli = PyobsDaemonCLI()
    cli()


if __name__ == "__main__":
    main()
