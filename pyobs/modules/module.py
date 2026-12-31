from __future__ import annotations

import asyncio
import contextvars
import inspect
import logging
import sys
import threading
import time
import traceback
import typing
from collections.abc import Callable, Coroutine
from typing import Any, TypeVar, cast

import packaging.version
from py_expression_eval import Parser

from pyobs.events import Event, ModuleOpenedEvent
from pyobs.interfaces import (
    ConfigCapabilities,
    ConfigValue,
    IConfig,
    ICooling,
    IGain,
    IImageFormat,
    IModule,
    Interface,
    IResettable,
    ModuleCapabilities,
    ModuleLocation,
)
from pyobs.object import Object
from pyobs.utils import exceptions as exc
from pyobs.utils.enums import ModuleState
from pyobs.version import version

log = logging.getLogger(__name__)


F = TypeVar("F", bound=Callable[..., Any])


def timeout(func_timeout: str | int | Callable[..., Any] | None = None) -> Callable[[F], F]:
    """Decorates a method with information about timeout for an async HTTP call.

    :param func_timeout:  Integer or string that specifies the timeout.
                          If string, it is parsed using the variables in kwargs.
    """

    def timeout_decorator(func: F) -> F:
        async def _timeout(obj: Any, *args: Any, **kwargs: Any) -> float:
            # init to 0 second
            to = 0.0

            # do we have a timeout?
            if func_timeout is not None:
                # what is it?
                if callable(func_timeout):
                    # this is a method, does it have a timeout on it's own? then use it
                    try:
                        if hasattr(func_timeout, "timeout"):
                            # call timeout method, only works if this has the same parameters
                            to = await getattr(func_timeout, "timeout")(obj, *args, **kwargs)
                        else:
                            # call method directly
                            to = await func_timeout(obj, *args, **kwargs)
                    except Exception:
                        log.exception("Could not call timeout method.")

                elif isinstance(func_timeout, str):
                    # this is a string with a function, so evaluate it
                    try:
                        parser = Parser()
                        to = parser.parse(func_timeout).evaluate(kwargs)
                    except Exception:
                        log.error('Could not find timeout "%s" in list of parameters.', func_timeout)

                else:
                    # it's a number, add timeout directly
                    try:
                        to = float(func_timeout)
                    except ValueError:
                        log.exception("Could not convert timeout to float.")
                        to = 0.0

            # return it
            return to

        # decorate method
        setattr(func, "timeout", _timeout)
        return func

    return timeout_decorator


def raises(*exceptions: type[exc.PyobsError]) -> Callable[[F], F]:
    """
    Decorates a method with documentation metadata about which pyobs exceptions it raises. Every domain
    PyobsError already logs as a quiet INFO line by default (see Module.execute()), regardless of whether
    it's declared here -- this decorator no longer affects logging. It exists purely for documentation
    purposes: a future cross-check could compare it against a method's docstring or its actual raise sites.

    :param exceptions:  One or more exceptions.
    """

    def raises_decorator(func: F) -> F:
        # decorate method
        setattr(func, "raises", exceptions)
        return func

    return raises_decorator


class Module(Object, IModule, IConfig):
    """Base class for all pyobs modules."""

    __module__ = "pyobs.modules"

    def __init__(
        self,
        label: str | None = None,
        own_comm: bool = True,
        additional_config_variables: list[str] | None = None,
        acl: dict[str, Any] | None = None,
        trace_stalls: bool = False,
        **kwargs: Any,
    ):
        """
        Args:
            label: Label for module. If None, name is used.
            own_comm: If True, module owns comm and opens/closes it.
            additional_config_variables: List of additional variable names available to remote config getter/setter.
            acl: Access control config, with either an "allow" or a "deny" key (mutually exclusive), and an
                optional "mode" key ("enforce", the default, or "log"). No acl block means fully open access.
            trace_stalls: Log the stacks of all threads while the event loop is blocked. For debugging, costs some CPU.
        """
        Object.__init__(self, **kwargs)

        # detect the event loop itself stalling (e.g. a blocking call somewhere in this
        # module or one of its background tasks) directly in this module's own log, instead
        # of only showing up indirectly as this module failing to answer other modules'
        # requests in time
        self.add_background_task(self._watch_event_loop_lag)
        if trace_stalls:
            self.add_background_task(self._trace_event_loop_stalls)

        # get list of client interfaces
        self._interfaces: list[type[Interface]] = []
        self._methods: dict[str, tuple[Callable[..., Any], inspect.Signature, dict[Any, Any]]] = {}
        self._interface_methods: dict[str, list[str]] = {}
        self._get_interfaces_and_methods()

        # access control -- parsed after interfaces/methods, since "allow" entries may
        # name an interface as shorthand for all of that interface's methods
        self._acl_allow: dict[str, list[str] | str] | None = None
        self._acl_deny: list[str] | None = None
        self._acl_mode: str = "enforce"
        self._parse_acl(acl)

        # get configuration caps, i.e. all parameters from c'tor
        self._additional_config_variables = additional_config_variables
        self._config_caps = self._get_config_caps()

        # name and label -- name always tracks the comm's own identity (e.g. XMPP JID),
        # since other modules address us by that, not by any locally configured string
        self._device_name = self.comm.name
        self._label = label if label is not None else self._device_name

        # state -- starts STARTING, moved to READY once Application finishes the full open() chain
        # (see Module.execute()'s guard and Application._main)
        self._state = ModuleState.STARTING
        self._error_string = ""

        # own?
        self._own_comm = own_comm

        # close
        self._closing = asyncio.Event()
        self._quit_parent: Callable[[], None] | None = None  # set by MultiModule

        # restart, see request_restart()
        self._restart_handler: Callable[[bool], None] | None = None
        self._restart_state: dict[str, Any] = {}

        # exception types this module has opted out of logging locally (see _disable_exception_logging)
        self._disabled_exception_logging: tuple[type[exc.PyobsError], ...] = ()

        # severity-escalation state (see _register_exception/_record_exception) -- instance-scoped,
        # not module-level globals, so two Module instances in the same process (e.g. under
        # MultiModule) never share counters
        self._exception_log: dict[type[exc.PyobsError], list[exc.LoggedException]] = {}
        self._remote_exception_log: dict[tuple[type[exc.PyobsError], str], list[exc.LoggedException]] = {}
        self._exception_handlers: list[exc.ExceptionHandler] = []

    # how often to check for event loop lag, and how much lag counts as worth a warning
    _LOOP_LAG_CHECK_INTERVAL = 1.0
    _LOOP_LAG_WARN_THRESHOLD = 0.5

    async def _watch_event_loop_lag(self) -> None:
        """Detects the event loop stalling by timing its own wakeups against how long it
        actually asked to sleep for. Works even though it runs on the loop it's measuring:
        if something else blocks the loop synchronously, this task's own wakeup is delayed
        right along with everything else, and the resulting gap shows up here retroactively.

        Logs once when a stall starts and once when it clears, rather than on every check
        while it persists -- a single long block only ever produces one check anyway (this
        task can't run until the block clears either), but a sustained-yet-fluctuating
        overload (still yielding briefly, but staying over threshold for many checks in a
        row) would otherwise log once per check for as long as it lasts.
        """
        loop = asyncio.get_running_loop()
        last = loop.time()
        stalled_since: float | None = None
        while True:
            await asyncio.sleep(self._LOOP_LAG_CHECK_INTERVAL)
            now = loop.time()
            lag = now - last - self._LOOP_LAG_CHECK_INTERVAL
            if lag > self._LOOP_LAG_WARN_THRESHOLD:
                if stalled_since is None:
                    stalled_since = last
                    log.warning("Event loop stalled for %.2fs -- some call is blocking it.", lag)
            elif stalled_since is not None:
                log.warning("Event loop recovered after being stalled for %.2fs total.", now - stalled_since)
                stalled_since = None
            last = now

    # heartbeat/poll interval and threshold for trace_stalls. The threshold is below _LOOP_LAG_WARN_THRESHOLD, so
    # that the stack is taken while a block of that length is still running
    _STALL_TRACE_INTERVAL = 0.1
    _STALL_TRACE_THRESHOLD = 0.3

    async def _trace_event_loop_stalls(self) -> None:
        """Updates a heartbeat, which a separate thread watches. _watch_event_loop_lag only runs after a block has
        ended, so it cannot tell what caused it."""
        heartbeat = [time.monotonic()]
        stop = threading.Event()
        # run in a copy of the context, which contains the name of the module for the log
        watcher = threading.Thread(
            target=contextvars.copy_context().run,
            args=(self._watch_heartbeat, heartbeat, stop, threading.get_ident()),
            name="pyobs-stall-trace",
            daemon=True,
        )
        watcher.start()
        try:
            while True:
                heartbeat[0] = time.monotonic()
                await asyncio.sleep(self._STALL_TRACE_INTERVAL)
        finally:
            stop.set()

    def _watch_heartbeat(self, heartbeat: list[float], stop: threading.Event, loop_thread: int) -> None:
        """Runs in its own thread and logs all stacks once per stall.

        Note that code holding the GIL also blocks this thread, so the stacks are then taken after it released it.

        Args:
            heartbeat: Single-element list with the time of the last heartbeat.
            stop: Set to end the thread.
            loop_thread: ID of the thread running the event loop.
        """
        reported = False
        while not stop.wait(self._STALL_TRACE_INTERVAL):
            lag = time.monotonic() - heartbeat[0] - self._STALL_TRACE_INTERVAL
            if lag <= self._STALL_TRACE_THRESHOLD:
                reported = False
            elif not reported:
                reported = True
                # local log only, the stacks are too long to be sent to other modules
                log.warning(
                    "Event loop blocked for %.2fs, stacks:\n%s",
                    lag,
                    self._format_stacks(loop_thread),
                    extra={"pyobs_no_forward": True},
                )

    @staticmethod
    def _format_stacks(loop_thread: int) -> str:
        """Returns the stacks of all other threads, the event loop's first."""
        names = {t.ident: t.name for t in threading.enumerate()}
        frames = sys._current_frames()
        frames.pop(threading.get_ident(), None)
        return "".join(
            f"Thread {names.get(ident, ident)}{' (event loop)' if ident == loop_thread else ''}:\n"
            + "".join(traceback.format_stack(frames[ident]))
            for ident in sorted(frames, key=lambda i: i != loop_thread)
        )

    # exception types that always need local attention, regardless of _disable_exception_logging:
    # ModuleError means the module itself is broken; UnclassifiedError means something escaped
    # un-typed, either locally or across an RPC boundary. Neither is part of the deliberate
    # per-type logging contract a module author gets to opt out of.
    _UNSUPPRESSIBLE: tuple[type[exc.PyobsError], ...] = (exc.ModuleError, exc.UnclassifiedError)

    # methods still callable while the module is ModuleState.STARTING -- introspection/recovery
    # only, nothing that touches a device that may not be initialized yet. get_version/get_label
    # are deliberately not listed: they aren't declared on IModule, so they never appear in
    # self._methods and can't be called via execute() at all, in any state.
    _STARTING_WHITELIST: tuple[str, ...] = ("get_permitted_methods", "reset_error")

    # methods still callable while the module is ModuleState.LOCAL, in addition to those of IModule: they only read, and
    # other devices still need them for the headers of their frames.
    _LOCAL_WHITELIST: tuple[str, ...] = ("get_fits_header_before", "get_fits_header_after")

    def _disable_exception_logging(self, *exceptions: type[exc.PyobsError]) -> None:
        """Declare that the given PyobsError types (and their subclasses) fire often enough that even the
        default quiet INFO line is too much, and should not be logged locally at all -- the caller already
        sees them.

        Args:
            *exceptions: One or more PyobsError subclasses to silence locally.
        """
        for e in exceptions:
            if issubclass(e, self._UNSUPPRESSIBLE):
                raise ValueError(f"{e.__name__} cannot be silenced -- it always needs local attention.")
        self._disabled_exception_logging = self._disabled_exception_logging + exceptions

    def _register_exception(
        self,
        exc_type: type[exc.PyobsError],
        limit: int,
        timespan: float | None = None,
        module: str | None = None,
        callback: Callable[[exc.PyobsError], Coroutine[Any, Any, None]] | None = None,
    ) -> None:
        """Watch for repeated occurrences of exc_type -- optionally scoped to a specific remote
        module -- and fire callback once limit occurrences are seen (optionally within timespan
        seconds). Call from __init__.

        Args:
            exc_type: Exception type (or a shared ancestor) to watch for. RemoteError also
                counts remote domain faults, except expected PointingLimitError,
                InitAbortedError, InitRefusedError and ModuleLocalError rejections.
            limit: Number of occurrences that triggers the callback.
            timespan: If given, only count occurrences within the last timespan seconds.
            module: If given, only count occurrences tagged as coming from this remote module
                (see _record_exception) instead of ones raised locally.
            callback: Coroutine called with the triggering exception once the threshold is hit.
        """
        self._exception_handlers.append(exc.ExceptionHandler(exc_type, limit, timespan, module, callback))

    def _record_exception(self, exception: exc.PyobsError) -> None:
        """Records exception for severity tracking (see _register_exception) and fires any handler
        whose threshold is now met. Call from execute()'s catch block -- every exception it lets
        through is already a PyobsError by then (see execute()'s UnclassifiedError wrapping)."""
        module = getattr(exception, "remote_module", None)
        self._store_exception(exception, module)

        triggered = self._check_exception_severity()
        handlers = [h for h in triggered if self._exception_matches(exception, h.exc_type)]
        for h in handlers:
            if h.callback is not None:
                asyncio.create_task(h.callback(exception))

    def _exception_matches(self, exception: Exception, exc_type: type[exc.PyobsError]) -> bool:
        """Match actual ancestors and eligible remote faults, consistently with severity storage."""
        if isinstance(exception, exc_type):
            return True
        return exc_type is exc.RemoteError and self._counts_as_remote_error(exception)

    @staticmethod
    def _counts_as_remote_error(exception: Exception) -> bool:
        """Classify remote domain failures for broad handlers, excluding expected rejections.

        Expected rejections are PointingLimitError, InitAbortedError, InitRefusedError and ModuleLocalError.

        Actual RemoteError inheritance and explicit domain handlers are handled separately.
        """
        return getattr(exception, "remote_module", None) is not None and not isinstance(
            exception, exc.PointingLimitError | exc.InitAbortedError | exc.InitRefusedError | exc.ModuleLocalError
        )

    def _store_exception(self, exception: exc.PyobsError, module: str | None) -> None:
        # Preserve actual ancestors and classify eligible remote domain faults as RemoteError
        # for broad severity handlers. Expected rejections (pointing limits, aborted or refused init) retain their
        # domain buckets.
        classes: list[type] = list(type(exception).__mro__)
        if self._counts_as_remote_error(exception) and exc.RemoteError not in classes:
            classes.append(exc.RemoteError)

        for e in classes:
            # only pyobs exceptions
            if not issubclass(e, exc.PyobsError):
                continue

            # is it handled by any handler?
            if not any(e == h.exc_type for h in self._exception_handlers):
                continue

            # log
            le = exc.LoggedException(time=time.time(), exception=exception)

            # store it
            if module is None:
                self._exception_log.setdefault(e, []).append(le)
            else:
                self._remote_exception_log.setdefault((e, module), []).append(le)

    def _check_exception_severity(self) -> list[exc.ExceptionHandler]:
        """Checks all handlers against all recorded exceptions and returns those whose threshold is met."""
        triggered: list[exc.ExceptionHandler] = []
        for h in self._exception_handlers:
            if h.module is None:
                exceptions = self._exception_log.get(h.exc_type, [])
            else:
                exceptions = self._remote_exception_log.get((h.exc_type, h.module), [])

            if h.timespan is None:
                count = len(exceptions)
            else:
                earliest = time.time() - h.timespan
                count = len([le for le in exceptions if le.time >= earliest])

            if count >= h.limit:
                triggered.append(h)

        return triggered

    async def open(self) -> None:
        # open comm
        if self._comm is not None and self._own_comm:
            # open it and connect module
            self.comm.module = self
            await self.comm.open()

            # react to connecting modules
            await self.comm.register_event(ModuleOpenedEvent, self._on_module_opened)

        """Open module."""
        await Object.open(self)

        # publish base capabilities
        if self._comm is not None:
            location = (
                ModuleLocation(
                    longitude=self._observer.location.lon.degree,
                    latitude=self._observer.location.lat.degree,
                    elevation=self._observer.location.height.value,
                    timezone=str(self._timezone),
                )
                if self._observer is not None
                else None
            )
            await self._comm.set_capabilities(
                IModule,
                ModuleCapabilities(
                    version=await self.get_version(),
                    label=await self.get_label(),
                    location=location,
                ),
            )
            await self._comm.set_capabilities(
                IConfig,
                ConfigCapabilities(caps=self._config_caps),
            )

    async def startup(self) -> None:
        """Open the module and mark it ready for RPC dispatch.

        Runs the full open() override chain (base Module setup plus every subclass's own
        setup) and only then transitions ModuleState.STARTING -> READY, so Module.execute()
        starts accepting non-whitelisted calls exactly once startup has actually finished.
        Every caller that opens a module standalone (Application, MultiModule) should call
        this instead of open() directly -- otherwise the module stays in STARTING forever.
        Callers that need finer-grained control (e.g. tests exercising STARTING behavior
        directly) can call open() and set_state() separately instead.

        Named startup() rather than start() because start() is already IStartStop's abstract
        RPC method -- a plain start() here would be silently shadowed by any module
        implementing that interface (guiding, mastermind, scheduler, weather, kiosk, ...),
        which would then never leave STARTING under Application/MultiModule.
        """
        await self.open()

        # put the module into its fully configured state -- hardware included -- before it can
        # receive any RPCs; see specs/design/iresettable.md
        if isinstance(self, IResettable):
            try:
                await self.full_reset()
            except Exception:
                log.exception("Could not reset module %s to its defaults during startup.", self.name)

            # every driver that hasn't migrated its hardware setup into full_reset()/reset() yet
            # should show up in the log on every start, so the gap can't go stale
            if isinstance(self, ICooling) and getattr(
                type(self).full_reset,  # type: ignore[missing-attribute]
                "__pyobs_default_reset__",
                False,
            ):
                log.warning(
                    "%s implements ICooling but doesn't override full_reset(), so cooling is "
                    "not reset to its configured defaults (see specs/design/iresettable.md).",
                    self.name,
                )
            gap_interfaces = [
                name for name, iface in (("IGain", IGain), ("IImageFormat", IImageFormat)) if isinstance(self, iface)
            ]
            if gap_interfaces and getattr(
                type(self).reset,  # type: ignore[missing-attribute]
                "__pyobs_default_reset__",
                False,
            ):
                log.warning(
                    "%s implements %s but doesn't override reset(), so those settings are not "
                    "reset to their configured defaults (see specs/design/iresettable.md).",
                    self.name,
                    "/".join(gap_interfaces),
                )

        if self._restart_state:
            try:
                await self.restore_restart_state(self._restart_state)
            except Exception:
                log.exception("Could not restore the state of module %s from before the restart.", self.name)

        # a stateful interface with no published state by now isn't a transient, self-healing
        # condition -- it's a standing defect (missing placeholder publish in open()) that sits
        # there on every single startup until fixed, so this is an error, not a warning, even
        # though it doesn't block startup itself (see specs/plans/enforce-state-publishing.md)
        if self._comm is not None:
            missing = self._comm.missing_published_state(self._interfaces)
            for iface in missing:
                log.error(
                    "Module %s implements %s which declares state, but no state has been published for it yet.",
                    self.name,
                    iface.__name__,
                )

        await self.set_state(ModuleState.READY)

    async def before_close(self) -> None:
        """Called at the start of close(), while the child objects (archives, connections, ...) are still open. For
        work that needs them, e.g. writing a final state somewhere. Must not raise and should not take long, since
        it delays the shutdown. A MultiModule calls it on all its sub-modules before it closes anything."""

    async def close(self) -> None:
        """Close module."""
        await self.before_close()
        await Object.close(self)

        # close comm
        if self._comm is not None and self._own_comm:
            log.info("Closing connection to server...")
            await self.comm.close()

    @staticmethod
    def new_event_loop() -> asyncio.AbstractEventLoop:
        return asyncio.new_event_loop()

    async def main(self) -> None:
        """Main loop for application."""
        await self._closing.wait()

    @property
    def name(self) -> str:
        """Returns name of module."""
        return "" if self._device_name is None else self._device_name

    async def get_label(self, **kwargs: Any) -> str:
        """Returns label of module."""
        return "" if self._label is None else self._label

    async def get_version(self, **kwargs: Any) -> str:
        """Returns pyobs version of module."""
        return version()

    async def _on_module_opened(self, event: Event, sender: str) -> bool:
        """React to other modules connecting."""
        if sender == self.comm.name or not isinstance(event, ModuleOpenedEvent):
            return False

        # get proxy and version
        try:
            async with self.proxy(sender, IModule) as proxy:
                caps = proxy.get_capabilities(IModule)
                module_version = caps.version if caps is not None else ""
                remote_location = caps.location if caps is not None else None
        except (exc.PyobsError, ValueError):
            # however this failed (transport, domain, or unresolvable peer), we just skip this module
            return True

        # log it
        log.debug("Other module %s found, running on pyobs %s.", sender, module_version)

        # compare location, if both sides have one configured -- surfaces config drift between
        # modules that are supposed to share a site, since pyobs has no shared "site" concept
        if remote_location is not None and self._observer is not None:
            from astropy.coordinates import EarthLocation

            local = self._observer.location
            remote = EarthLocation.from_geodetic(
                remote_location.longitude, remote_location.latitude, remote_location.elevation
            )
            distance = ((remote.x - local.x) ** 2 + (remote.y - local.y) ** 2 + (remote.z - local.z) ** 2) ** 0.5
            if distance.to_value("m") > 100:  # tolerance, tune as needed
                log.warning(
                    "Module %s reports a location %.0fm from ours (lon=%.4f, lat=%.4f, elevation=%.1fm).",
                    sender,
                    distance.to_value("m"),
                    remote_location.longitude,
                    remote_location.latitude,
                    remote_location.elevation,
                )

        # no version reported, cannot compare
        if not module_version:
            return True

        # check version, only compare major and minor, ignore patch level
        v1, v2 = packaging.version.parse(version()), packaging.version.parse(module_version)
        msg = (
            f'Found module "{sender}" with different pyobs version {module_version} (≠{version()}), '
            f"please update pyobs."
        )
        if v1.major != v2.major:
            log.critical(msg)
        elif v1.minor != v2.minor:
            log.info(msg)

        # okay
        return True

    @property
    def interfaces(self) -> list[type[Interface]]:
        """List of implemented interfaces."""
        return self._interfaces

    @property
    def methods(self) -> dict[str, tuple[Callable[..., Any], inspect.Signature, dict[Any, Any]]]:
        """List of methods."""
        return self._methods

    def _parse_acl(self, acl: dict[str, Any] | None) -> None:
        """Parse the optional "acl" config block into _acl_allow/_acl_deny/_acl_mode.

        Args:
            acl: Raw "acl" config dict, or None if no ACL block was given (fully open access).

        Raises:
            ValueError: If both "allow" and "deny" are set, or "mode" is neither "enforce" nor "log".
        """
        if acl is None:
            return

        allow = acl.get("allow")
        deny = acl.get("deny")
        mode = acl.get("mode", "enforce")

        if allow is not None and deny is not None:
            raise ValueError('acl config must set either "allow" or "deny", not both.')
        if mode not in ("enforce", "log"):
            raise ValueError(f'Invalid acl mode "{mode}", must be "enforce" or "log".')

        if allow is not None:
            allow = {sender: self._expand_acl_entries(entries) for sender, entries in allow.items()}

        self._acl_allow = allow
        self._acl_deny = deny
        self._acl_mode = mode

    def _expand_acl_entries(self, entries: list[str] | str) -> list[str] | str:
        """Expand any interface names (e.g. "ICamera") in an "allow" entry list into that
        interface's own method names, so listing an interface is shorthand for listing all
        of its methods individually. Unrecognized entries are kept as-is (plain method names).

        Args:
            entries: Either "*" (kept as-is) or a list of method and/or interface names.
        """
        if entries == "*":
            return entries

        expanded = []
        for entry in entries:
            expanded.extend(self._interface_methods.get(entry, [entry]))

        # de-duplicate while preserving order
        return list(dict.fromkeys(expanded))

    def _get_interfaces_and_methods(self) -> None:
        """List interfaces and methods of this module."""
        from pyobs.interfaces.interface import registered_interfaces

        # get interfaces
        self._interfaces = []
        self._methods = {}
        self._interface_methods = {}
        for interface in registered_interfaces().values():
            # is module a sub-class of that class that inherits from Interface?
            if isinstance(self, interface):
                # add interface
                self._interfaces += [interface]

                # loop methods of that interface
                method_names = []
                for method_name, method in inspect.getmembers(interface, predicate=inspect.isfunction):
                    # get method and signature
                    func = getattr(self, method_name)
                    signature = inspect.signature(func)
                    type_hints = typing.get_type_hints(func)

                    # fill dict of name->(method, signature)
                    self._methods[method_name] = (func, signature, type_hints)
                    method_names.append(method_name)

                # remember method names per interface, for acl "allow" interface-name sugar
                self._interface_methods[interface.__name__] = method_names

    def _acl_denied(self, sender: str, method: str) -> bool:
        """Whether the acl policy denies `sender` calling `method`, ignoring `mode` (enforce vs. log).

        Args:
            sender: Name of the calling module.
            method: Name of the method being called.

        Returns:
            True if the configured "allow"/"deny" policy denies this call.
        """
        if self._acl_allow is not None:
            allowed = self._acl_allow.get(sender)
            if allowed is None:
                return True
            if allowed == "*":
                return False
            return method not in allowed
        if self._acl_deny is not None:
            return sender in self._acl_deny
        return False

    def quit(self) -> None:
        """Quit module."""
        self._closing.set()
        if self._quit_parent is not None:
            self._quit_parent()
        else:
            asyncio.get_running_loop().stop()

    async def request_restart(self, warmup: bool = False) -> None:
        """Shut down this process and start it again, e.g. for a driver that can't recover otherwise. Returns when the
        shutdown begins, after a check that takes some seconds. Restarts all modules of a MultiModule.

        Args:
            warmup: Whether cooled cameras warm up first, also those that can stay cold.

        Raises:
            ValueError: If that's not possible, e.g. because of an error in the config file. The module goes on then.
        """
        if self._restart_handler is None:
            raise ValueError("This process can't restart itself.")
        await asyncio.to_thread(self._restart_handler, warmup)

    def set_restart_handler(self, handler: Callable[[bool], None]) -> None:
        """Sets what request_restart() calls. Used by the application."""
        self._restart_handler = handler

    def set_restart_state(self, state: dict[str, Any]) -> None:
        """Sets what startup() passes to restore_restart_state(). Used by the application."""
        self._restart_state = state

    def get_restart_state(self) -> dict[str, Any]:
        """What this module needs to know after a restart, as JSON. Overwrite together with restore_restart_state().

        Called before the shutdown, from another thread, possibly while the event loop is blocked, so it should only
        read attributes."""
        return {}

    async def restore_restart_state(self, state: dict[str, Any]) -> None:
        """Gets what get_restart_state() returned before the restart, if anything, once the module is open."""

    def control_status(self) -> list[dict[str, Any]]:
        """Status of this module for the control socket, with one entry per module in this process.

        Called from another thread, possibly while the event loop is blocked, so it only reads attributes."""
        return [
            {
                "name": self.name,
                "state": self._state.value,
                "error": self._error_string,
                "connected": self._comm.connected if self._comm is not None else None,
            }
        ]

    def control_state(self, interfaces: list[str] | None = None) -> list[dict[str, Any]]:
        """The last published state of this module for the control socket, with one entry per module in this process.

        Args:
            interfaces: Names of the interfaces whose state is wanted, None for all published ones.

        Called from another thread, possibly while the event loop is blocked, so it only reads copies."""
        copies = self._comm.state_copies() if self._comm is not None else {}
        wanted = {name: copy for name, copy in copies.items() if interfaces is None or name in interfaces}
        return [
            {
                "name": self.name,
                "interfaces": [i.__name__ for i in self.interfaces],
                "states": {name: copy[1] for name, copy in wanted.items()},
                "updated": {name: copy[0] for name, copy in wanted.items()},
            }
        ]

    async def execute(self, method: str, *args: Any, **kwargs: Any) -> Any:
        """Execute a local method safely with type conversion

        All incoming variables in args and kwargs must be of simple type (i.e. int, float, str, bool, tuple) and will
        be converted to the requested type automatically. All outgoing variables are converted to simple types
        automatically as well.

        Args:
            method: Name of method to execute.
            *args: Parameters for method.
            **kwargs: Parameters for method.

        Returns:
            Response from method call.

        Raises:
            KeyError: If method does not exist.
        """

        # is module still starting up?
        if self._state == ModuleState.STARTING and method not in self._STARTING_WHITELIST:
            raise exc.ModuleStartingError("Module is still starting up, please try again shortly.")

        # is module in error state?
        if self._state == ModuleState.ERROR:
            # if called method is not from IModule, raise error
            if not hasattr(IModule, method):
                raise exc.ModuleError("Module is in error state, please reset it.")

        # is somebody on site in control of the device?
        if self._state == ModuleState.LOCAL:
            if not hasattr(IModule, method) and method not in self._LOCAL_WHITELIST:
                raise exc.ModuleLocalError("Module is in local mode, it does not accept commands.")

        # get method and signature (may raise KeyError)
        func, signature, type_hints = self._methods[method]

        # check acl, exempting get_permitted_methods itself so a denied caller can still ask what it's denied from
        sender = kwargs.get("sender", "")
        # correlation id (XEP-0009's per-call iq id, passed through by the XMPP transport) -- lets
        # an operator jump from a caller-side exception straight to this log line by id, instead of
        # neither side pointing at the other. Not set for LocalComm/MultiModule, which are already
        # in the same log stream as the caller.
        call_id = kwargs.get("call_id", None)

        # call method — set module name context var so log messages from RPC calls
        # carry the correct module name rather than the caller's context
        from pyobs.utils.logging.context import module_name as _module_name_var

        _module_name_var.set(self._device_name or "")

        try:
            # ACL check and parameter binding live inside this try too, not just the call to
            # func() itself -- a denied caller (ForbiddenError) needs the same call_id stamping,
            # logging, and _record_exception treatment as every other domain exception below,
            # rather than a special case elsewhere (see comm/xmpp/rpc.py's fault encoding).
            if method != "get_permitted_methods" and self._acl_denied(sender, method):
                if self._acl_mode == "enforce":
                    raise exc.ForbiddenError(
                        f"Caller '{sender}' is not permitted to invoke '{method}'.",
                        sender=sender,
                        method=method,
                        module=sender,
                    )
                else:
                    log.warning('Caller "%s" would be denied calling "%s" (acl mode=log, allowing).', sender, method)

            # bind parameters
            ba = signature.bind(*args, **kwargs)
            ba.apply_defaults()

            # get additional args and kwargs and delete from ba
            func_args = []
            func_kwargs = {}
            if "args" in ba.arguments:
                func_args = ba.arguments["args"]
                del ba.arguments["args"]
            if "kwargs" in ba.arguments:
                func_kwargs = ba.arguments["kwargs"]
                del ba.arguments["kwargs"]

            response = await func(*func_args, **ba.arguments, **func_kwargs)
        except Exception as raised:
            # classify: anything that isn't a domain PyobsError wasn't part of the deliberate
            # contract (goal 5) -- wrap it so every transport (XMPP, LocalComm, MultiModule) and
            # every caller can rely on always receiving a PyobsError, regardless of what actually
            # escaped. exc_info=True below still captures the real traceback via sys.exc_info(),
            # and raising a freshly-constructed exception here chains it as __context__ for free.
            if isinstance(raised, exc.PyobsError):
                e: exc.PyobsError = raised
            else:
                original_type = f"{type(raised).__module__}.{type(raised).__qualname__}"
                e = exc.UnclassifiedError(str(raised), original_type=original_type)
            setattr(e, "call_id", call_id)

            call_id_suffix = f" (call_id={call_id})" if call_id else ""

            # ModuleError/UnclassifiedError always need local attention -- never suppressible, always loud.
            if isinstance(e, self._UNSUPPRESSIBLE):
                e.log(log, "ERROR", f"Exception was raised in call to {method}{call_id_suffix}: {e}", exc_info=True)
            else:
                # every other domain exception logs as a quiet INFO line by default -- a module opts
                # out per-type via _disable_exception_logging, it doesn't opt in per-method anymore.
                # ForbiddenError is the one exception kept at WARNING rather than INFO -- an ACL
                # denial is arguably security-relevant, worth more default visibility than a
                # routine domain failure.
                level = "WARNING" if isinstance(e, exc.ForbiddenError) else "INFO"
                if not isinstance(e, self._disabled_exception_logging):
                    e.log(log, level, f"Exception was raised in call to {method}{call_id_suffix}: {e}", exc_info=False)
                # else: caller already has it; nothing to log locally

            self._record_exception(e)
            raise e

        return response

    def _get_config_caps(self) -> dict[str, tuple[bool, bool, bool]]:
        """Returns a dictionary with config caps."""

        # init dict of caps and types
        caps: dict[str, tuple[bool, bool, bool]] = {}

        # loop super classes
        for cls in inspect.getmro(self.__class__):
            # ignore Object and Module
            if cls in [Object, Module]:
                continue

            # get signature
            sig = inspect.signature(getattr(cls, "__init__"))
            for name in sig.parameters:
                # ignore self, args, kwargs
                if name in ["self", "args", "kwargs"]:
                    continue

                # only add if at least one capability flag is set
                cap = self._add_config_cap(name)
                if any(cap):
                    caps[name] = cap

            # also add all additional config vars
            if self._additional_config_variables:
                for name in self._additional_config_variables:
                    cap = self._add_config_cap(name)
                    if any(cap):
                        caps[name] = cap

        # finished
        return caps

    def _add_config_cap(self, name: str) -> tuple[bool, bool, bool]:
        """Check for getter and setter

        Params:
            name: Name of variable.

        Returns:
            Tuple of booleans indication whether getter, setter and get_options exist.
        """
        return (
            hasattr(self, "_get_config_" + name),
            hasattr(self, "_set_config_" + name),
            hasattr(self, "_get_config_options_" + name),
        )

    async def get_config_caps(self, **kwargs: Any) -> dict[str, tuple[bool, bool, bool]]:
        """Returns dict of all config capabilities. First value is whether it has a getter, second is for the setter,
        third is for a list of possible options..

        Returns:
            Dict with config caps
        """
        return self._config_caps

    async def get_config_value(self, name: str, **kwargs: Any) -> ConfigValue:
        """Returns current value of config item with given name.

        Args:
            name: Name of config item.

        Returns:
            Current value.

        Raises:
            InvalidArgumentError: If config item of given name does not exist.
        """

        # valid parameter?
        if not name:
            raise exc.InvalidArgumentError("No parameter name given.")
        if name not in self._config_caps:
            raise exc.InvalidArgumentError(f"Invalid parameter {name}")
        if not self._config_caps[name][0]:
            raise exc.InvalidArgumentError("Parameter %s is not remotely accessible.")

        # get getter method and call it
        getter = getattr(self, "_get_config_" + name)
        return await getter()

    async def get_config_value_options(self, name: str, **kwargs: Any) -> list[str]:
        """Returns possible values for config item with given name.

        Args:
            name: Name of config item.

        Returns:
            Possible values.

        Raises:
            InvalidArgumentError: If config item of given name does not exist.
        """

        # valid parameter?
        if not name:
            raise exc.InvalidArgumentError("No parameter name given.")
        if name not in self._config_caps:
            raise exc.InvalidArgumentError(f"Invalid parameter {name}")
        if not self._config_caps[name][2]:
            raise exc.InvalidArgumentError("Parameter %s has no list of possible values.")

        # get getter method and call it
        options = getattr(self, "_get_config_options_" + name)
        return cast(list[str], await options())

    async def set_config_value(self, name: str, value: ConfigValue, **kwargs: Any) -> None:
        """Sets value of config item with given name.

        Args:
            name: Name of config item.
            value: New value.

        Raises:
            InvalidArgumentError: If config item of given name does not exist.
            ValueError: If value is invalid.
        """

        # valid parameter?
        if not name:
            raise exc.InvalidArgumentError("No parameter name given.")
        if name not in self._config_caps:
            raise exc.InvalidArgumentError(f"Invalid parameter {name}")
        if not self._config_caps[name][1]:
            raise exc.InvalidArgumentError("Parameter %s is not remotely settable.")

        # get setter and call it
        setter = getattr(self, "_set_config_" + name)
        await setter(value)

    async def set_state(self, state: ModuleState, error_string: str | None = None) -> None:
        """Set state of module.

        Args:
            state: New state to set.
            error_string: If given, set error string.
        """

        # log?
        if state != self._state:
            log.info("Set module state to %s.", state)

        # set it
        self._state = state
        if error_string is not None:
            self.set_error_string(error_string)

        # publish presence
        if self._comm is not None:
            await self._comm.set_presence(state, error_string if error_string is not None else self._error_string)

            # first time reaching READY, tell the transport it may now announce this module to
            # peers -- e.g. XmppComm delays its initial XMPP presence until here, see mark_ready()
            if state == ModuleState.READY:
                await self._comm.mark_ready()

    async def get_state(self, **kwargs: Any) -> ModuleState:  # type: ignore[override]
        """Returns current state of module."""
        return self._state

    async def reset_error(self, **kwargs: Any) -> bool:
        """Reset error of module, if any. Should be overwritten by derived class to handle error resolution."""
        # local mode is not an error, only the module itself can end it
        if self._state != ModuleState.LOCAL:
            self._state = ModuleState.READY
        self.set_error_string()
        return True

    async def get_permitted_methods(self, **kwargs: Any) -> list[str]:
        """Returns names of all methods the calling module is allowed to invoke on this module."""
        # a rule that isn't actually enforced yet (mode=log) shouldn't be reflected here
        if self._acl_mode == "log":
            return list(self._methods.keys())

        sender = kwargs.get("sender", "")
        return [name for name in self._methods if not self._acl_denied(sender, name)]

    async def _default_remote_error_callback(self, exception: exc.PyobsError) -> None:
        """Called on severe errors.

        Args:
            exception: Exception that caused severe error.
        """

        # set error string -- "module" is a generic context attribute (see PyobsError.__init__), not
        # guaranteed to be set, even on a RemoteError, so read it defensively
        module = getattr(exception, "module", None)
        if isinstance(exception, exc.RemoteError) and module is not None:
            error = f"Servere error in {module} module: {exception}"
        else:
            error = f"Severe error: {exception}"
        self.set_error_string(error)

        # log it and set state
        log.critical(error)
        await self.set_state(ModuleState.ERROR)

    def set_error_string(self, error: str = "") -> None:
        """Set error string."""
        self._error_string = error

    async def get_error_string(self, **kwargs: Any) -> str:
        """Returns description of error, if any."""
        return self._error_string


class MultiModule(Module):
    """Wrapper for running multiple modules in a single process."""

    __module__ = "pyobs.modules"

    def __init__(
        self,
        modules: dict[str, Module | dict[str, Any]],
        shared: dict[str, Any | dict[str, Any]] | None = None,
        **kwargs: Any,
    ):
        """
        Args:
            modules: Dictionary with modules.
            shared: Shared objects between modules.
        """
        Module.__init__(self, **kwargs)
        # MultiModule itself has no real comm identity (its children each have their own),
        # so give it a fixed, recognizable tag for its own log lines
        self._device_name = "multi"

        # create shared objects
        self._shared: dict[str, Module] = {}
        if shared:
            for name, obj in shared.items():
                # if obj is an object definition, create it, otherwise just set it
                self._shared[name] = self.add_child_object(obj, None)

        # create modules
        self._modules = {}
        for name, mod in modules.items():
            # what is it?
            if isinstance(mod, Module):
                # it's a module already, store it
                self._modules[name] = mod
            elif isinstance(mod, dict):
                # dictionary, create it
                self._modules[name] = self.add_child_object(mod, None, **self._shared, copy_comm=False)

        # register ourselves as quit parent on each child so any child quitting
        # propagates to the MultiModule
        for mod in self._modules.values():
            mod._quit_parent = self.quit

    @property
    def modules(self) -> dict[str, Module]:
        return self._modules

    def __contains__(self, name: str) -> bool:
        """Checks, whether this multi-module contains a module of given name."""
        return name in self._modules

    def __getitem__(self, name: str) -> Module:
        """Returns module of given name."""
        return self._modules[name]

    async def open(self) -> None:
        """Open MultiModule.

        Shared/non-module child objects are opened normally. Each sub-module is
        spawned as its own asyncio task so that the module name context var — set
        at the top of each task — is inherited by all background tasks that module
        creates, giving correct PYOBS_MODULE attribution in log output.
        """
        # open shared objects (anything in _child_objects that is not a sub-module)
        for obj in self._child_objects:
            if obj not in self._modules.values() and hasattr(obj, "open"):
                if inspect.iscoroutinefunction(obj.open):
                    await obj.open()
                else:
                    obj.open()

        # spawn each sub-module as its own task, each with a fresh context
        # so that module_name ContextVar is isolated per module from the start
        from contextvars import copy_context

        from pyobs.utils.logging.context import module_name as _module_name_var

        self._module_tasks: list[asyncio.Task[None]] = []
        for name, mod in self._modules.items():
            # create a fresh context for each module with module_name pre-set
            ctx = copy_context()
            ctx.run(_module_name_var.set, name)
            task = asyncio.create_task(self._run_module(name, mod), name=f"pyobs.module.{name}", context=ctx)
            self._module_tasks.append(task)

        self._opened = True

    async def _run_module(self, name: str, mod: Module) -> None:
        """Run a single sub-module: open, main, close — all within one task.

        Setting the context var here means every background task spawned by
        mod.open() inherits it via asyncio's copy-on-create_task semantics.
        """
        from pyobs.utils.logging.context import module_name as _module_name_var

        _module_name_var.set(name)
        try:
            await mod.startup()
            await mod.main()
        except asyncio.CancelledError:
            pass
        except Exception:
            log.exception("Exception in sub-module %s.", name)
        finally:
            try:
                await mod.close()
            except Exception:
                log.exception("Error closing sub-module %s.", name)

    async def main(self) -> None:
        """Wait until all sub-module tasks have finished."""
        if self._module_tasks:
            await asyncio.gather(*self._module_tasks, return_exceptions=True)

    async def close(self) -> None:
        """Cancel sub-module tasks and close shared objects."""
        # before anything is cancelled or closed, the sub-modules may share objects
        await asyncio.gather(*(mod.before_close() for mod in self._modules.values()), return_exceptions=True)

        for task in getattr(self, "_module_tasks", []):
            task.cancel()

        for obj in self._child_objects:
            if obj not in self._modules.values() and hasattr(obj, "close"):
                await obj.close()

        await Module.close(self)

    def set_restart_handler(self, handler: Callable[[bool], None]) -> None:
        for mod in self._modules.values():
            mod.set_restart_handler(handler)
        super().set_restart_handler(handler)

    def set_restart_state(self, state: dict[str, Any]) -> None:
        for name, mod in self._modules.items():
            mod.set_restart_state(state.get(name, {}))

    def get_restart_state(self) -> dict[str, Any]:
        """States of all sub-modules."""
        return {name: mod.get_restart_state() for name, mod in self._modules.items()}

    def control_status(self) -> list[dict[str, Any]]:
        """Status of all sub-modules."""
        return [status for mod in self._modules.values() for status in mod.control_status()]

    def control_state(self, interfaces: list[str] | None = None) -> list[dict[str, Any]]:
        """Published state of all sub-modules."""
        return [state for mod in self._modules.values() for state in mod.control_state(interfaces)]

    def quit(self) -> None:
        """Quit all sub-modules."""
        # temporarily clear _quit_parent on children to avoid recursion
        # (children would otherwise call back into this method)
        for mod in self._modules.values():
            mod._quit_parent = None
            mod.quit()
        super().quit()


__all__ = ["Module", "MultiModule", "timeout", "raises"]
