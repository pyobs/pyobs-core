from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal
from urllib.parse import urljoin

import aiohttp

from pyobs.robotic import ObservationArchive, Task, TaskArchive
from pyobs.robotic.observation import Observation, ObservationList, ObservationState
from pyobs.robotic.storage.portal._validation import validate_portal_payload
from pyobs.utils.http import (
    LogThrottle,
    http_request_paginated,
    http_request_with_retries,
    poll_error_quiet_for,
)
from pyobs.utils.time import Time

log = logging.getLogger(__name__)


class PortalObservationArchive(ObservationArchive):
    """Observation archive based on pyobs-portal."""

    def __init__(
        self,
        url: str,
        token: str,
        mode: Literal["day", "night"] = "night",
        auto_update: bool = True,
        announce_updates: bool = True,
        **kwargs: Any,
    ):
        ObservationArchive.__init__(self, **kwargs)
        self._url = url
        self._token = token
        self._mode = mode
        self._announce_updates = announce_updates
        self._aiohttp_session: aiohttp.ClientSession | None = None
        self._last_update: Time | None = None
        self._last_marker: Time | None = None
        self._observations = ObservationList()
        # Failures log immediately at ERROR (someone should know right away), except for transient
        # ones, which stay quiet long enough for a portal deploy; see poll_error_quiet_for().
        # Repeats during the same outage are throttled to at most one ERROR per minute.
        self._poll_error_throttle = LogThrottle(quiet_for=0.0, interval=60.0)
        # Same pattern, keyed per observation id: a portal outage would otherwise re-log an
        # ERROR every poll for as long as the cancel PUT keeps failing.
        self._cancel_error_throttle = LogThrottle(quiet_for=0.0, interval=60.0)

        if auto_update:
            self.add_background_task(self._check_for_changes)

    async def open(self) -> None:
        """Opens the portal observation archive."""
        self._aiohttp_session = aiohttp.ClientSession(headers={"Authorization": f"Token {self._token}"})
        await ObservationArchive.open(self)

    async def close(self) -> None:
        """Closes the portal observation archive."""
        await ObservationArchive.close(self)
        if self._aiohttp_session is not None:
            await self._aiohttp_session.close()
            self._aiohttp_session = None

    @property
    def _session(self) -> aiohttp.ClientSession:
        if self._aiohttp_session is None:
            raise ValueError("No session available.")
        return self._aiohttp_session

    async def _check_for_changes(self) -> None:
        """Update schedule in background, gated on the portal's update marker."""

        while True:
            try:
                await self._poll()
                self._poll_error_throttle.clear("poll")
            except Exception as e:
                if self._poll_error_throttle.should_escalate("poll", poll_error_quiet_for(e)):
                    log.error("Failed to update observations from portal: %s", e)
                else:
                    log.debug("Failed to update observations from portal: %s", e)
            await asyncio.sleep(5)

    async def _poll(self) -> None:
        """Re-download the schedule when the portal's ``last_observation_update`` marker moved.

        The marker is a DB-derived ``Max(updated_at)`` (pyobs-portal#84), truthful across
        gunicorn workers, so it is a safe refresh gate; see ``PortalTaskArchive._poll``. The
        content comparison in :meth:`_update` still decides whether to fire ``on_tasks_changed``.
        """
        last_update = await self.last_update_time()
        if self._last_marker is None or last_update > self._last_marker:
            await self._update()
            self._last_marker = last_update

    async def _update(self) -> None:
        """Fetch the schedule from the portal and apply it if anything changed.

        Called by :meth:`_poll` after the portal marker moved (or on the first poll). Changes are
        detected by comparing full observation contents via ``model_dump(use_task_id=True)``,
        keyed by observation ID so a stable reordering of the same items is not mistaken for a
        change: the portal serializes ``task`` as a plain FK ID, while cached copies get their
        ``task`` replaced by a full ``Task`` when the mastermind calls ``fetch_task()``, so the ID
        normalization keeps both sides comparable. The comparison includes ``state``
        (``Observation.__eq__`` ignores it), which matters for in-set transitions such as
        ``pending`` -> ``in_progress``; observations leaving the fetched set -- e.g.
        ``window_expired``, which the server-side ``state``/``end_after`` filters drop -- are
        picked up as list shrinkage on the next marker-triggered refetch (the ``mark_window_expired``
        sweep stamps ``updated_at``, so expiry moves the marker within one sweep interval).
        """
        observations = await self._get_schedule()
        if {o.id: o.model_dump(use_task_id=True) for o in observations} != {
            o.id: o.model_dump(use_task_id=True) for o in self._observations
        }:
            self._observations = observations
            self._last_update = Time.now()
            if self._announce_updates:
                sorted_obs = sorted(
                    filter(lambda o: o.state == ObservationState.PENDING, self._observations),
                    key=lambda o: o.start,
                )
                if len(sorted_obs) == 0:
                    log.info("Downloaded new schedule.")
                else:
                    obs = sorted_obs[0]
                    log.info("Downloaded new schedule. Next observation is task %s at %s.", obs.task, obs.start)

    async def last_update_time(self) -> Time:
        """Fetches last schedule update time."""
        res = await http_request_with_retries(self._session, urljoin(self._url, "/api/last_observation_update/"))
        return Time(res["last_observation_update"])

    async def _get_schedule(self) -> ObservationList:
        """Fetch schedule from portal.

        Returns:
            Dictionary with tasks.

        Raises:
            Timeout: If request timed out.
            ValueError: If something goes wrong.
        """
        return await self.get_observations(
            end_after=Time.now(), state=[ObservationState.PENDING, ObservationState.IN_PROGRESS]
        )

    async def add_observations(self, tasks: ObservationList) -> None:
        """Add the list of scheduled tasks to the schedule.

        Args:
            tasks: Scheduled tasks.
        """
        await http_request_with_retries(
            self._session,
            urljoin(self._url, "/api/observations/"),
            method="post",
            expected_status=201,
            json=tasks.model_dump(use_task_id=True),
        )

    async def clear_schedule(self, start_time: Time) -> None:
        """Clear schedule after given start time.

        Args:
            start_time: Start time to clear from.
        """
        await http_request_with_retries(
            self._session, urljoin(self._url, "/api/cancel_observations/"), params={"after": start_time.isot}
        )

    async def get_schedule(self, time: Time | None = None) -> ObservationList:
        """Fetch schedule from portal.

        Returns:
            Dictionary with tasks.

        Raises:
            Timeout: If request timed out.
            ValueError: If something goes wrong.
        """
        return self._observations

    async def _resolve_or_cancel_pending(self, obs: Observation, task_archive: TaskArchive) -> bool:
        """Resolve a *pending* obs.task; if the task archive has completed at least one poll and
        the portal no longer has the task, mark obs canceled so it stops being retried on every
        subsequent poll instead of logged-and-skipped forever.

        Only for pending observations: an in-progress one should be allowed to finish even if its
        task was deactivated mid-run, not flipped to canceled out from under the mastermind.

        Returns:
            True if obs.task resolved and obs is usable.
        """
        task_id = obs.task
        await obs.fetch_task(task_archive)
        if obs.task is not None:
            return True
        if await task_archive.last_changed() is None:
            # task archive has never completed a poll (e.g. still starting up) -- a genuinely
            # missing task looks the same as this transient race, so don't cancel on it.
            log.error("Could not resolve task for observation %s, skipping.", obs.id)
            return False
        log.error("Could not resolve task for observation %s, marking canceled.", obs.id)
        obs.task = task_id  # portal's task FK is non-nullable -- keep the id for the PUT payload
        obs.state = ObservationState.CANCELED
        try:
            await self.update_observation(obs)
            self._cancel_error_throttle.clear(str(obs.id))
        except Exception as e:
            if self._cancel_error_throttle.should_escalate(str(obs.id)):
                log.error("Failed to mark observation %s canceled on portal: %s", obs.id, e)
            else:
                log.debug("Failed to mark observation %s canceled on portal: %s", obs.id, e)
        return False

    async def get_next_observation(self, time: Time, task_archive: TaskArchive | None = None) -> Observation | None:
        """Returns the active scheduled task at the given time.

        Args:
            time: Time to return task for.
            task_archive: Task archive to get task from.

        Returns:
            Scheduled task at the given time.
        """
        for obs in self._observations:
            if obs.state == "pending" and obs.start < time < obs.end:
                if task_archive is not None and not await self._resolve_or_cancel_pending(obs, task_archive):
                    continue
                return obs
        else:
            return None

    async def get_current_observation(
        self, task_archive: TaskArchive | None = None, time: Time | None = None
    ) -> Observation | None:
        """Returns the currently running observation.

        Args:
            task_archive: Task archive to get task from.

        Returns:
            Currently running observation.
        """
        # latest end wins, so a stale in_progress leftover never hides the one really running
        running = sorted(
            (obs for obs in self._observations if obs.state == "in_progress"), key=lambda o: o.end, reverse=True
        )
        for obs in running:
            if task_archive is not None:
                await obs.fetch_task(task_archive)
                if obs.task is None:
                    log.error("Could not resolve task for observation %s, skipping.", obs.id)
                    continue
            return obs
        else:
            return None

    async def update_observation(self, observation: Observation) -> None:
        """Updates observation.
        Args:
            observation: Observation to update.
        """

        await http_request_with_retries(
            self._session,
            urljoin(self._url, f"/api/observations/{observation.id}/"),
            method="put",
            expected_status=200,
            json=observation.model_dump(use_task_id=True),
        )

    async def get_observations(
        self,
        task: Task | None = None,
        state: ObservationState | list[ObservationState] | None = None,
        start_before: Time | None = None,
        start_after: Time | None = None,
        end_before: Time | None = None,
        end_after: Time | None = None,
    ) -> ObservationList:
        """Returns a list of observations matching the given filters.

        Args:
            task: If given, only return observations for this task.
            state: If given, only return observations in this state.
            start_before: If given, only return observations that start before this time.
            start_after: If given, only return observations that start after this time.
            end_before: If given, only return observations that end before this time.
            end_after: If given, only return observations that end after this time.

        Returns:
            List of matching observations.
        """

        url = urljoin(self._url, "/api/observations/")
        params = {}
        if task is not None:
            params["task"] = task.id
        if state is not None:
            if isinstance(state, str):
                params["state"] = state
            else:
                params["state"] = ",".join(state)
        if start_before is not None:
            params["start_before"] = start_before.isot
        if start_after is not None:
            params["start_after"] = start_after.isot
        if end_before is not None:
            params["end_before"] = end_before.isot
        if end_after is not None:
            params["end_after"] = end_after.isot
        observations = await http_request_paginated(self._session, url, params=params, strict=True)
        return ObservationList([validate_portal_payload(self, Observation, obs) for obs in observations])


__all__ = ["PortalObservationArchive"]
