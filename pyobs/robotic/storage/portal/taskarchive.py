import asyncio
import logging
from typing import Any
from urllib.parse import urljoin

import aiohttp

from pyobs.robotic.instruments import InstrumentCapabilities
from pyobs.robotic.reservation import Reservation
from pyobs.robotic.storage.portal._validation import validate_portal_payload
from pyobs.robotic.storage.taskarchive import TaskArchive
from pyobs.robotic.task import Project, Task
from pyobs.utils.http import (
    LogThrottle,
    http_request_paginated,
    http_request_with_retries,
    poll_error_quiet_for,
)
from pyobs.utils.time import Time

log = logging.getLogger(__name__)


class PortalTaskArchive(TaskArchive):
    """Task archive based on pyobs-portal."""

    def __init__(self, url: str, token: str, auto_update: bool = True, reservations: bool = False, **kwargs: Any):
        """Creates a new task archive.

        Args:
            url: URL of pyobs-portal.
            token: Auth token.
            reservations: Whether to keep the times free that are reserved in the portal. Needs a portal with
                reservations. If they cannot be loaded, the last known ones stay valid, and nothing is scheduled or
                started before they have been loaded once.
        """
        TaskArchive.__init__(self, **kwargs)
        self._url = url
        self._token = token
        self._aiohttp_session: aiohttp.ClientSession | None = None
        self._last_update: Time | None = None
        self._last_marker: Time | None = None
        self._projects: list[Project] = list()
        self._tasks: list[Task] = list()
        self._instrument_capabilities: InstrumentCapabilities | None = None
        self._instrument_capabilities_marker: Time | None = None
        self._use_reservations = reservations
        self._reservations: list[Reservation] | None = None
        self._announce_reservations = False
        # Failures log immediately at ERROR (someone should know right away), except for transient
        # ones, which stay quiet long enough for a portal deploy; see poll_error_quiet_for().
        # Repeats during the same outage are throttled to at most one ERROR per minute.
        self._poll_error_throttle = LogThrottle(quiet_for=0.0, interval=60.0)

        if auto_update:
            self.add_background_task(self._check_for_changes)

    async def open(self) -> None:
        """Opens the portal task archive."""
        self._aiohttp_session = aiohttp.ClientSession(headers={"Authorization": f"Token {self._token}"})
        await TaskArchive.open(self)

    async def close(self) -> None:
        """Closes the portal task archive."""
        await TaskArchive.close(self)
        if self._aiohttp_session is not None:
            await self._aiohttp_session.close()
            self._aiohttp_session = None

    @property
    def _session(self) -> aiohttp.ClientSession:
        if self._aiohttp_session is None:
            raise ValueError("No session available.")
        return self._aiohttp_session

    async def _check_for_changes(self) -> None:
        """Update tasks in background, gated on the portal's update marker."""
        while True:
            try:
                await self._poll()
                self._poll_error_throttle.clear("poll")
            except Exception as e:
                if self._poll_error_throttle.should_escalate("poll", poll_error_quiet_for(e)):
                    log.error("Failed to update tasks from portal: %s", e)
                else:
                    log.debug("Failed to update tasks from portal: %s", e)
            await asyncio.sleep(5)

    async def _poll(self) -> None:
        """Re-download tasks/projects when the portal's ``last_task_update`` marker moved.

        The marker is a DB-derived ``Max(updated_at)`` (pyobs-portal#84), truthful across
        gunicorn workers, so it is a safe refresh gate. Without it the archive re-downloaded (and
        re-compared) on every poll, and the content comparison misfired whenever runtime code
        mutated a serialized task field (e.g. ``DynamicTarget.resolve()`` overwriting ``name``),
        livelocking the scheduler. The content comparison in :meth:`_update` still decides whether
        to fire ``on_tasks_changed``.
        """
        # first and with its own error handling, so that a problem with the tasks doesn't hide a new reservation
        if self._use_reservations:
            await self._poll_reservations()

        last_update = await self.last_update_time()
        if self._last_marker is None or last_update > self._last_marker:
            await self._update()
            self._last_marker = last_update

        await self._poll_instrument_capabilities()

    async def _poll_reservations(self) -> None:
        """Download the reservations and announce changes. Keeps the last known ones on errors, never raises.

        There is no update marker, since the list is short.
        """
        try:
            data = await http_request_paginated(self._session, urljoin(self._url, "/api/reservations/"), strict=True)
            reservations = [validate_portal_payload(self, Reservation, r) for r in data]
            if self._reservations is None or [r.model_dump() for r in reservations] != [
                r.model_dump() for r in self._reservations
            ]:
                log.info("Downloaded %d reservation(s).", len(reservations))
                self._reservations = reservations
                self._announce_reservations = True

            # wait for the tasks, otherwise the first schedule would be calculated without any
            if self._announce_reservations and self._last_update is not None:
                if self._on_tasks_changed is not None:
                    await self._on_tasks_changed()
                self._announce_reservations = False
            self._poll_error_throttle.clear("reservations")
        except Exception as e:
            if self._poll_error_throttle.should_escalate("reservations", poll_error_quiet_for(e)):
                log.error("Failed to update reservations from portal: %s", e)
            else:
                log.debug("Failed to update reservations from portal: %s", e)

    async def _poll_instrument_capabilities(self) -> None:
        """Re-download instrument capability data when the portal's ``last_instrument_update``
        marker moved.

        Independent of :meth:`_update`'s tasks/projects marker and failure handling -- caught and
        throttled here rather than left to propagate to :meth:`_check_for_changes`, so a failure
        fetching/parsing instrument capabilities (portal unreachable, an ``extra="forbid"``
        rejection on a payload the pyobs-core models don't recognize, ...) never blocks or retries
        the tasks/projects poll, and keeps serving the last-good ``InstrumentCapabilities`` rather
        than clearing it -- the same "optional/degrade to None everywhere, never raise" convention
        as the rest of this plan (see ``get_instrument_capabilities()``'s own ``None`` default).

        Compares with ``!=``, not ``>``: deleting the row that held the current ``max(updated_at)``
        moves the marker *backward*, and a strict ``>`` would silently miss that (a removed device
        would linger in the cache until some later edit happened to push the marker forward again).
        ``!=`` catches a backward move too, at no extra cost.
        """
        try:
            last_instrument_update = await self._last_instrument_update_time()
            if (
                self._instrument_capabilities_marker is None
                or last_instrument_update != self._instrument_capabilities_marker
            ):
                data = await http_request_paginated(self._session, urljoin(self._url, "/api/instruments/"), strict=True)
                self._instrument_capabilities = InstrumentCapabilities.from_api_response(data)
                self._instrument_capabilities_marker = last_instrument_update
            self._poll_error_throttle.clear("instrument_capabilities")
        except Exception as e:
            if self._poll_error_throttle.should_escalate("instrument_capabilities", poll_error_quiet_for(e)):
                log.error("Failed to update instrument capabilities from portal: %s", e)
            else:
                log.debug("Failed to update instrument capabilities from portal: %s", e)

    async def _update(self) -> None:
        """Fetch tasks/projects from the portal and apply them if anything changed.

        Called by :meth:`_poll` after the portal marker moved (or on the first poll); applies the
        download only when the content actually differs from the cached copy. The comparison uses
        ``model_dump()`` rather than pydantic ``==``, which also compares runtime attributes (e.g.
        ``Task._cant_run_reason`` set by ``can_run()``) and would flag unchanged tasks as changed
        on every poll; it is keyed by ID so that a stable reordering of the same items (e.g. an
        unordered portal queryset) is not mistaken for a change. Portal-only fields such as
        ``updated_at`` are dropped by `validate_portal_payload` and never reach the comparison, so
        a no-op re-save doesn't trigger a reschedule (see pyobs-core#856).
        """
        projects = await self._get_projects()
        tasks = await self._get_tasks()
        if {p.code: p.model_dump() for p in projects} != {p.code: p.model_dump() for p in self._projects} or {
            t.id: t.model_dump() for t in tasks
        } != {t.id: t.model_dump() for t in self._tasks}:
            self._projects = projects
            self._tasks = tasks
            self._last_update = Time.now()
            log.info("Downloaded new tasks/projects.")
            if self._on_tasks_changed is not None:
                await self._on_tasks_changed()

    async def last_update_time(self) -> Time:
        """Fetches last schedule update time."""
        res = await http_request_with_retries(self._session, urljoin(self._url, "/api/last_task_update/"))
        return Time(res["last_task_update"])

    async def _last_instrument_update_time(self) -> Time:
        """Fetches the portal's instrument-capability data update marker."""
        res = await http_request_with_retries(
            self._session, urljoin(self._url, "/api/instruments/last_instrument_update/")
        )
        return Time(res["last_instrument_update"])

    async def _get_projects(self) -> list[Project]:
        """Fetch projects from portal."""
        projects = await http_request_paginated(self._session, urljoin(self._url, "/api/projects/"), strict=True)
        return [validate_portal_payload(self, Project, project) for project in projects]

    async def _get_tasks(self) -> list[Task]:
        """Fetch schedulable tasks from portal.

        ``schedulable=true`` lets the portal leave out tasks that must not be scheduled (e.g. of
        projects whose time allocation is used up, pyobs-portal#251), while the plain endpoint keeps
        listing them for the web UI. Later pages follow the portal's ``next`` links, which carry
        the query string along.
        """
        tasks = await http_request_paginated(
            self._session, urljoin(self._url, "/api/tasks/?schedulable=true"), strict=True
        )
        return [validate_portal_payload(self, Task, task) for task in tasks]

    async def last_changed(self) -> Time | None:
        """Returns time when last time any tasks changed (as observed by this archive).

        This is the local time at which the last content change was detected by the polling loop,
        not the portal's marker timestamp -- the marker is per-process and unreliable.
        """
        return self._last_update

    async def get_projects(self) -> list[Project]:
        """Returns list of projects.

        Returns:
            List of projects.
        """
        return self._projects

    async def get_schedulable_tasks(self) -> list[Task]:
        """Returns list of schedulable tasks.

        Returns:
            List of schedulable tasks
        """
        return self._tasks

    async def get_task(self, id: Any) -> Task | None:
        """Returns the task with the given ID.

        Returns:
            Task with given ID.
        """
        for task in self._tasks:
            if task.id == id:
                return task
        else:
            return None

    def get_instrument_capabilities(self) -> InstrumentCapabilities | None:
        """Planning-time instrument capability data, last fetched by the background poll.

        None until the first successful poll (or forever, if the portal has no ``instruments``
        data configured, or every poll so far has failed) -- callers already treat ``None`` as
        "fall back to today's constants" per :class:`TaskArchive`'s own default.
        """
        return self._instrument_capabilities

    @property
    def has_reservations(self) -> bool:
        """Whether this archive provides reservations of the telescope."""
        return self._use_reservations

    def get_reservations(self) -> list[Reservation] | None:
        """Current and future reservations of the telescope, None if they have not been loaded yet."""
        return self._reservations if self._use_reservations else []


__all__ = ["PortalTaskArchive"]
