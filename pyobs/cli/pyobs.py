from __future__ import annotations

import json
import os
import sys
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pyobs.application import Application

from pyobs import version

from ._cli import CLI, PYOBSD_MODE_ENV, pyobsd_mode


class PyobsCLI(CLI):
    """Class for initializing and running pyobs CLI."""

    # name of section in configuration file
    CONFIG_SECTION = "pyobs"

    # list of parameters that can be defined in the config file
    GLOBAL_CONFIG_KEYS = [
        "log_level",
        "syslog",
        "influx_log",
        "debug_time",
        "iers_offline",
        "stop_timeout",
    ]

    def init_cli(self) -> None:
        # config
        self._parser.add_argument("config", type=str, help="Configuration file")

        # name of PID file
        self._parser.add_argument("-p", "--pid-file", type=str, default=self._config.get("pid_file", None))

        # logging
        self._parser.add_argument(
            "--log-level",
            type=str,
            choices=["critical", "error", "warning", "info", "debug"],
            default=self._config.get("log_level", "info"),
        )
        self._parser.add_argument(
            "-l", "--log-file", type=str, help="file to write log into", default=self._config.get("log_file", None)
        )
        self._parser.add_argument(
            "--syslog",
            action="store_true",
            help="send log to systemd journal",
            default=self._config.get("syslog", False),
        )
        self._parser.add_argument(
            "--influx-log",
            type=str,
            nargs=4,
            help="send to influx log: <host> <token> <org> <bucket>",
            default=self._config.get("influx_log", None),
        )
        self._parser.add_argument(
            "--iers-offline",
            action="store_true",
            help="disable astropy IERS/leap-second auto-download, use the bundled snapshot",
            default=self._config.get("iers_offline", False),
        )

        # shutdown
        self._parser.add_argument(
            "--stop-timeout",
            type=float,
            default=self._config.get("stop_timeout", 30.0),
            metavar="SECONDS",
            help="seconds the shutdown may take before the module ends itself, unless it asked for more time",
        )

        # what pyobsd talks to
        self._parser.add_argument(
            "--control-socket",
            type=str,
            default=None,
            metavar="FILE",
            help="Unix socket on which the module answers pyobsd (default: next to the PID file, if there is one)",
        )

        # debug stuff
        self._parser.add_argument(
            "--debug-time",
            type=str,
            help="Fake time at start for pyobs to use",
            default=self._config.get("debug_time", None),
        )

        # what a module runs before it restarts
        self._parser.add_argument(
            "--check",
            action="store_true",
            help="only check the config file (classes and names of options), do not run the module",
        )

        # version
        self._parser.add_argument("-v", "--version", action="version", version=version())

    def application(self, **kwargs: Any) -> Application:
        from pyobs.application import Application

        return Application(**kwargs)

    def run(self) -> None:
        from pyobs.utils import shutdown
        from pyobs.utils.control import SOCKET_SUFFIX
        from pyobs.utils.extras import import_or_exit
        from pyobs.utils.time import Time

        # packages from the full extra for these options: check now, a daemonized process has no stderr
        if self._config["pid_file"] is not None:
            import_or_exit("daemon", "--pid-file")
        if self._config["syslog"]:
            import_or_exit("logging_journald", "--syslog")

        # on a host whose modules run under systemd, a module started with a PID file would run next to its unit
        if self._config["pid_file"] is not None:
            self._check_pid_mode()

        shutdown.remember_start_directory()

        # get full path of config
        self._config["config"] = os.path.abspath(self._config["config"])

        if self._config["check"]:
            from pyobs.application import check_config

            try:
                check_config(self._config["config"], json.loads(os.environ.get(shutdown.KNOWN_OPTIONS_ENV, "[]")))
            except ValueError as e:
                sys.exit(str(e))
            return

        # a module with a PID file always gets a control socket, next to it, where pyobsd looks for it. Absolute for the
        # same reason as the PID file, see _start_daemon
        if self._config["control_socket"] is None and self._config["pid_file"] is not None:
            self._config["control_socket"] = os.path.splitext(self._config["pid_file"])[0] + SOCKET_SUFFIX
        if self._config["control_socket"] is not None:
            self._config["control_socket"] = os.path.abspath(self._config["control_socket"])

        # influx?
        if self._config["influx_log"] and isinstance(self._config["influx_log"], list):
            self._config["influx_log"] = {
                k: self._config["influx_log"][i] for i, k in enumerate(["url", "token", "org", "bucket"])
            }

        # set debug time
        if self._config["debug_time"] is not None:
            # calculate difference between now and given time
            delta = Time(self._config["debug_time"]) - Time.now()
            Time.set_offset_to_now(delta)

        # run app, exit with its exit code
        if self._config["pid_file"] is not None:
            sys.exit(self._start_daemon(**self._config))
        else:
            sys.exit(self.application(**self._config).run())

    def _check_pid_mode(self) -> None:
        """Exits if pyobsd runs the modules on this host under systemd, see pyobsd_mode."""
        try:
            mode = pyobsd_mode(self.file_config)
        except ValueError as e:
            sys.exit(str(e))
        if mode == "systemd":
            sys.exit(
                "This host runs pyobs modules under systemd (pyobsd mode: systemd), so --pid-file is refused. "
                f"Use pyobsd start <module>, or set {PYOBSD_MODE_ENV}=pid to start it with a PID file anyway."
            )

    def _start_daemon(self, pid_file: str, **kwargs: Any) -> int:
        """Start process as a daemon.

        Args:
            pid_file: Name of PID file.
        """
        import daemon
        from daemon import pidfile

        from pyobs.utils import shutdown

        class PidFile(pidfile.TimeoutPIDLockFile):
            """PID file that can already be there with our own PID, after a restart."""

            def acquire(self, *args: Any, **kwargs: Any) -> None:
                if not self.i_am_locking():
                    super().acquire(*args, **kwargs)

        # absolute, since DaemonContext changes into the run directory before the application gets the path
        pid_file = os.path.abspath(pid_file)

        # get run directory
        run_dir = os.path.dirname(pid_file)

        # This launches the daemon in its context. After a restart, the process is a daemon already (None: as needed)
        with daemon.DaemonContext(
            working_directory=run_dir,
            umask=0o002,
            pidfile=PidFile(pid_file),
            detach_process=False if shutdown.is_restarted() else None,
        ) as _:
            return self.application(**{**self._config, "pid_file": pid_file}).run()


def main() -> None:
    cli = PyobsCLI()
    cli()


if __name__ == "__main__":
    main()
