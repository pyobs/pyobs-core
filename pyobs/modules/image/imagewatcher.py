import asyncio
import fnmatch
import logging
import os
import time
import warnings
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from astropy.io import fits

from pyobs.events import FileWrittenEvent
from pyobs.modules import Module
from pyobs.utils.fits import format_filename

log = logging.getLogger(__name__)

# Filename suffixes whose content is attempted to be parsed as FITS (for templated destination
# names and derived classes' process_extra/cleanup_extra hooks). Files whose names don't match
# are still watched and copied as-is to non-templated destinations, just never handed to astropy
# -- which is what produced the header warnings on non-FITS files.
FITS_FILENAME_SUFFIXES = (".fits", ".fitz", ".fits.gz", ".fits.fz")


@dataclass
class CurrentFile:
    filename: str
    data: bytes | str
    out_filename: str | None = None
    hdu_list: fits.HDUList | None = None


@dataclass
class _RetryState:
    attempts: int = 0
    first_failed_at: float = field(default_factory=time.time)
    alerted: bool = False


# Exceptions treated as unrecoverable regardless of which phase (read or write) raises them: no
# amount of retrying fixes a deleted file or wrong permissions. Everything else is assumed
# possibly transient (a down destination, a network hiccup) and gets bounded-backoff-forever
# retries instead. Deliberately coarse and biased towards over-retrying rather than silently
# dropping a file we misclassified -- see the design doc for the reasoning.
_TERMINAL_EXCEPTIONS = (FileNotFoundError, PermissionError, IsADirectoryError)


class ImageWatcher(Module):
    """Watch for new files and write them to all given destinations.

    Watches a path for new files and stores them in all given destinations. Only if all operations were successful,
    the file is deleted -- unless ``keep`` is set: then it stays, and a mark in a state file
    (``/pyobs/modules/<module name>/imagewatcher.yaml``) remembers the newest file handled, so a restart doesn't
    process the whole directory again.

    New files are not processed immediately, but only after a wait time (``wait_time``) has passed since they were
    detected. This is mainly to make sure the file is fully written before it is read: while the inotify watcher
    only reports files after they have been closed for writing (``CLOSE_WRITE``), the polling watcher and the
    initial scan in ``open()`` can see a file while its write is still in progress.

    A file that fails to process is retried with exponentially growing backoff, up to ``backoff_cap``, unless the
    failure is unrecoverable (see ``_handle_failure``), in which case it's left in place and never retried. See
    the ``error_after``/``backoff_cap`` constructor args for details.

    After each successful write to a destination, a :class:`~pyobs.events.FileWrittenEvent` with the destination
    filename is sent, i.e. one event per destination. If a later destination (or ``process_extra``) fails and the
    file is retried, the earlier destinations are written again and their events are sent again, so receivers
    should handle getting the same filename twice.
    """

    __module__ = "pyobs.modules.image"

    def __init__(
        self,
        watchpath: str,
        destinations: list[str] | None = None,
        poll: bool = False,
        poll_interval: int = 5,
        wait_time: int = 10,
        pattern: str = "*",
        flatten: bool = True,
        *,
        error_after: int = 1800,
        backoff_cap: int = 3600,
        remove_empty_dirs: bool = True,
        keep: bool = False,
        **kwargs: Any,
    ):
        """Create a new image watcher.

        Args:
            watchpath: Path to watch.
            destinations: Filename patterns for destinations.
            poll: If True, watchpath is polled instead of watched by inotify.
            poll_interval: Interval for polling in seconds, if poll is True.
            wait_time: Time in seconds between adding a file to the list and processing it. Gives a file that is
                still being written time to finish (relevant for poll mode and the initial scan) and is also the
                base interval for retrying a file after a transient failure (see ``error_after``).
            pattern: Only watch/process files matching this fnmatch pattern, checked against the full path (so
                e.g. "*.fits" also matches files found in subdirectories). This is the single point of filtering,
                applied uniformly in ``add_file`` regardless of watch mode -- inotify events, polling, and the
                initial scan in ``open()`` all discover candidates first and let ``add_file`` decide, none of
                them pre-filter by pattern before that.
            flatten: For a non-templated destination (one without ``{placeholder}``s), whether to collapse the
                file's path to just its basename under that destination (the historical behavior, default) or to
                preserve its path relative to ``watchpath`` under the destination instead. Files found via
                recursive watching or polling only keep their subdirectory structure at the destination when this
                is False. Note this relies on the destination VFS root creating missing parent directories on
                write (the default for e.g. ``LocalFile``) -- a destination configured to not do that would
                repeatedly fail and re-queue any file whose relative path needs a parent directory that doesn't
                exist yet.
            error_after: Seconds a file may keep failing with a transient error (see below) before a single
                ``ERROR`` is logged for it. Defaults to 1800 (30 minutes), a middle ground for the deployments
                seen so far; how long a destination can legitimately be unreachable (a remote archive, an NFS
                mount, ...) varies per deployment, so override it per config where an outage should page someone
                sooner or later. The file keeps being retried (with growing backoff, capped at ``backoff_cap``)
                indefinitely either way; this only controls when the one-time alert fires, not whether retrying
                continues.
            backoff_cap: Maximum seconds between retries of a file that keeps failing transiently. The interval
                starts at ``wait_time`` and doubles on each failure up to this cap.
            remove_empty_dirs: Whether to remove subdirectories of ``watchpath`` that a processed file left empty.
                Turn it off if the software writing the files creates a directory and writes into it later, and
                might do so right after a file was removed from it (e.g. one directory per hour with a frame every
                minute): removing the directory in between would make its write fail.
            keep: Don't delete files once processed, e.g. when watching the archive of capture software that can't
                write into a directory of its own. The newest file handled (by mtime, then relative path) is
                remembered in ``/pyobs/modules/<module name>/imagewatcher.yaml`` in the VFS, and on start only
                newer files are processed. On the very first start (no state file yet), files already there are
                skipped. Files appearing while running are processed as usual. Needs ``watchpath`` on a local
                root, for the modification times. ``remove_empty_dirs`` doesn't apply.

        Note:
            A failure is either transient (retried forever, with the backoff/``error_after`` behavior above) or
            terminal (``FileNotFoundError``, ``PermissionError``, ``IsADirectoryError``, wherever in the pipeline
            they're raised) -- a terminal failure is logged as an ``ERROR`` immediately and the file is never
            re-queued; it's simply left where it is in ``watchpath``; neither watch mode re-detects an existing,
            unchanged file, so it stays visibly stuck rather than being retried forever or silently vanishing.

        Note:
            If a directory holding a file that's already queued (added but not yet processed by ``_worker``) is
            renamed before that happens, the worker's read of the file at its captured (pre-rename) path fails
            and the file is dropped rather than picked up at its new location -- this is unrelated to, and not
            covered by, the recursive-watching support for directories renamed after they no longer hold queued
            files. Avoid renaming directories that may still hold queued/retrying files.
        """
        Module.__init__(self, **kwargs)

        # add thread func
        self.add_background_task(self._worker)
        if poll:
            self.add_background_task(self._watch_poll)
        else:
            self.add_background_task(self._watch_inotify)

        # variables
        self._watchpath = watchpath
        self._notifier: Any | None = None
        self._queue = asyncio.Queue[tuple[str, float]]()
        # files queued by add_file and not yet picked up by the worker, mapped to the time they're
        # ready. A repeated event (e.g. a writer closing the file twice) moves the deadline instead
        # of queueing the file again.
        self._pending: dict[str, float] = {}
        # files the worker is processing right now
        self._active: set[str] = set()
        self._poll = poll
        self._poll_interval = poll_interval
        self._wait_time = wait_time
        self._pattern = pattern
        self._flatten = flatten
        self._error_after = error_after
        self._backoff_cap = backoff_cap
        self._remove_empty_dirs = remove_empty_dirs
        self._keep = keep
        # keep mode: local directory of watchpath, and the newest file handled as (mtime, path relative to watchpath)
        self._local_watchpath: str | None = None
        self._mark: tuple[float, str] | None = None
        self._retry: dict[str, _RetryState] = {}
        self.current_file: CurrentFile | None = None

        # filename patterns
        if not destinations:
            raise ValueError("No filename patterns given for the destinations.")
        self._destinations = destinations

    async def _watch_inotify(self) -> None:
        from asyncinotify import Mask, RecursiveWatcher

        # get local directory
        local = await self.vfs.local_path(self._watchpath)

        # recursively watch the local directory: watches are added for subdirectories as they're
        # created or moved in, and removed as they're moved out (deletion needs no explicit
        # removal -- the kernel invalidates the watch on its own, see the plan doc for details).
        # A directory can also vanish between an event being received and asyncinotify acting on
        # it (its own add_watch/rm_watch racing a concurrent delete), which raises OSError from
        # inside the library rather than being handled there. Restart with a fresh watcher (a
        # full re-walk) on that instead of letting it kill this task outright -- self-heals faster
        # than falling back to the module's outer background-task restart-with-backoff.
        while True:
            try:
                # CLOSE_WRITE for files written in place, MOVED_TO for files renamed into the tree
                # (a rename produces no CLOSE_WRITE). CREATE is only there to see new directories:
                # asyncinotify adds the watches for them, but anything written into them before that
                # happened is never reported, so they're scanned below.
                watcher = RecursiveWatcher(Path(local), Mask.CLOSE_WRITE | Mask.MOVED_TO | Mask.CREATE)
                async for event in watcher.watch_recursive():
                    log.debug("Inotify event: mask=%s path=%s", event.mask, event.path)

                    # get filename by replacing local with watchpath
                    filename = str(event.path).replace(local, self._watchpath)

                    # new or moved-in directory: the watches exist by now, so scanning it finds
                    # everything written earlier, inotify reports everything written later
                    if Mask.ISDIR in event.mask:
                        if Mask.CREATE in event.mask or Mask.MOVED_TO in event.mask:
                            await self._scan_directory(filename)
                        continue

                    # a file that was only created isn't finished yet, wait for its CLOSE_WRITE
                    if not event.mask & (Mask.CLOSE_WRITE | Mask.MOVED_TO):
                        continue

                    # add file
                    await self.add_file(filename)
            except OSError as e:
                log.warning("Inotify watch error (directory likely vanished mid-scan), restarting watch: %s", e)

    async def _scan_directory(self, dirname: str) -> None:
        """Add all files already in a directory that just appeared in the watch tree.

        Files that are being processed right now are skipped, so a scan can't queue a file the worker
        is just about to remove.

        Args:
            dirname: Directory to scan (recursively), as a path below the watch path.
        """
        try:
            found = await self.vfs.find(dirname, "*")
        except Exception as e:
            log.warning("Could not scan new directory %s: %s", dirname, e)
            return
        for f in found:
            filename = os.path.join(dirname, f)
            if filename not in self._active:
                await self.add_file(filename)

    async def _watch_poll(self) -> None:
        # init list (recursive, so subdirectories are picked up too; unfiltered by pattern here --
        # add_file is the single point of pattern filtering, same as inotify mode)
        files = set(await self.vfs.find(self._watchpath, "*"))

        # run forever
        while True:
            await asyncio.sleep(self._poll_interval)

            # get new list
            new_files = set(await self.vfs.find(self._watchpath, "*"))

            # find all new files and add them
            for f in new_files - files:
                await self.add_file(os.path.join(self._watchpath, f))

            # store new list
            files = new_files

    async def open(self) -> None:
        """Open image watcher."""
        await Module.open(self)

        # register event for written files
        if self._comm is not None:
            await self.comm.register_event(FileWrittenEvent)

        # in keep mode, find out which files were handled before
        if self._keep:
            self._local_watchpath = await self.vfs.local_path(self._watchpath)
            self._mark = await self._load_mark()

        # add all files from directory to queue (recursive, so subdirectories are picked up too;
        # unfiltered by pattern here -- add_file is the single point of pattern filtering, same as
        # inotify mode)
        for filename in await self.vfs.find(self._watchpath, "*"):
            if self._keep and not await self._newer_than_mark(filename):
                continue
            await self.add_file(os.path.join(self._watchpath, filename))

    async def close(self) -> None:
        """Close image watcher."""
        await Module.close(self)

        # stop watching
        if self._notifier:
            log.info("Stop watching directory...")
            self._notifier.stop()

    async def add_file(self, filename: str) -> None:
        """Add a file to the file queue.

        Args:
            filename (str): Local filename of new file.
        """

        # check pattern
        if not fnmatch.fnmatch(filename, self._pattern):
            return

        ready_at = time.time() + self._wait_time

        # already queued: just restart its timer, the worker reads the file when it's processed
        if filename in self._pending:
            log.info("File %s changed again, restarting wait time...", filename)
            self._pending[filename] = ready_at
            return

        # log and add file
        log.info("Adding new file %s...", filename)
        self._pending[filename] = ready_at
        self._queue.put_nowait((filename, ready_at))

    async def _worker(self) -> None:
        """Worker thread."""

        # run forever
        while True:
            # get next filename and wait some time
            filename, ready_at = await self._queue.get()

            # wait until ready, the deadline may be pushed back by add_file in the meantime
            while True:
                ready_at = self._pending.get(filename, ready_at)
                wait = ready_at - time.time()
                if wait <= 0:
                    break
                await asyncio.sleep(wait)
            self._pending.pop(filename, None)
            log.info("Working on file %s...", filename)

            self._active.add(filename)
            try:
                await self._process_file(filename)
            except Exception as e:
                self._handle_failure(filename, e)
            else:
                self._retry.pop(filename, None)
            finally:
                self._active.discard(filename)

    async def _process_file(self, filename: str) -> None:
        """Read, archive and clean up a single file. Raises on any failure short of cleanup.

        Args:
            filename: Local filename of the file to process.
        """
        # in keep mode, the mark the file sets once it's done; taken before reading, so a later change of the file
        # is never covered by it
        mark = await asyncio.to_thread(self._file_mark, filename) if self._keep else None

        # get file data
        async with self.vfs.open_file(filename, "rb") as fd:
            data = await fd.read()

        # only attempt to load the file as FITS when its name suggests it is one; any
        # other file (e.g. a raw camera binary like "w123.0") is still copied as-is to
        # non-templated destinations, just without the parse attempt and the astropy
        # header warnings it raises on non-FITS content. A matching name is no
        # guarantee, though -- the data may be corrupt or truncated -- hence the
        # try/except below.
        fits_file = None
        if os.path.basename(filename).lower().endswith(FITS_FILENAME_SUFFIXES):
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", fits.verify.VerifyWarning)
                    fits_file = await asyncio.to_thread(fits.HDUList.fromstring, data)
            except Exception:
                fits_file = None

        # fill current file
        self.current_file = CurrentFile(filename=filename, data=data, hdu_list=fits_file)

        # loop archive and upload
        for pattern in self._destinations:
            # if it contains {placeholders}, we assume it's a FITS file and format filename
            if "{" in pattern and "}" in pattern and fits_file is not None:
                # format filename
                out_filename = format_filename(fits_file["SCI"].header, pattern)
                if out_filename is None:
                    raise ValueError("Could not create name for file.")

            elif self._flatten:
                # no formatting, so just add filename to destination
                out_filename = os.path.join(pattern, os.path.basename(filename))

            else:
                # preserve the file's path relative to watchpath under the destination
                rel = PurePosixPath(filename).relative_to(self._watchpath)
                out_filename = str(PurePosixPath(pattern) / rel)

            # store it
            log.info("Storing file as %s...", out_filename)
            self.current_file.out_filename = out_filename
            async with self.vfs.open_file(out_filename, "wb") as fd:
                await fd.write(data)
            await self._send_file_written(out_filename)

            # do extra processing
            if not await self.process_extra(filename):
                raise RuntimeError(f"process_extra rejected {filename}.")

        # keep the file and remember it, or delete it
        if mark is not None:
            await self._advance_mark(mark)
        else:
            await self._remove_file(filename)

        # cleanup extra -- the file has already been removed from watchpath (unless kept) and copied to every
        # destination by this point, so a failure here can't be fixed by re-running the pipeline
        # (it would just re-read a now-deleted file); log it and move on instead of re-queueing.
        try:
            await self.cleanup_extra(filename)
        except Exception:
            log.error("cleanup_extra failed for %s (file already transferred, not retrying).", filename)

    async def _remove_file(self, filename: str) -> None:
        """Delete a processed file from watchpath, and the parent directories it left empty."""
        log.info("Removing file from watch directory...")
        if not await self.vfs.remove(filename):
            log.warning("Could not delete %s.", filename)
        elif self._remove_empty_dirs:
            # clean up any now-empty parent directories the file left behind
            await self._cleanup_empty_parents(filename)

    @property
    def _state_file(self) -> str:
        """VFS path of the keep-mode state file. Computed lazily, the module name depends on comm."""
        return f"/pyobs/modules/{self.name or 'imagewatcher'}/imagewatcher.yaml"

    def _relative(self, filename: str) -> str:
        """Path of a file below watchpath, relative to it."""
        return str(PurePosixPath(filename).relative_to(self._watchpath))

    def _file_mark(self, filename: str) -> tuple[float, str]:
        """(mtime, relative path) of a file in watchpath. Blocking, run it in a thread."""
        if self._local_watchpath is None:
            raise RuntimeError("Keep mode needs the local watch path, set in open().")
        rel = self._relative(filename)
        return os.stat(os.path.join(self._local_watchpath, rel)).st_mtime, rel

    async def _newer_than_mark(self, rel: str) -> bool:
        """Whether a file found by the initial scan (path relative to watchpath) is newer than the mark."""
        if self._mark is None:
            return True
        try:
            mark = await asyncio.to_thread(self._file_mark, os.path.join(self._watchpath, rel))
        except OSError:
            # gone already, or not a regular file; add_file and the worker deal with it
            return True
        return mark > self._mark

    async def _load_mark(self) -> tuple[float, str]:
        """Read the mark from the state file. Without a usable one, start at the current time, so files already in
        watchpath are skipped, and save that."""
        try:
            state = await self.vfs.read_yaml(self._state_file)
            return float(state["mtime"]), str(state["path"])
        except FileNotFoundError:
            log.info("No state file %s yet, skipping files already in %s.", self._state_file, self._watchpath)
        except Exception as e:
            log.warning(
                "Can't read state file %s (%s), skipping files already in %s.", self._state_file, e, self._watchpath
            )
        mark = (time.time(), "")
        await self._save_mark(mark)
        return mark

    async def _advance_mark(self, mark: tuple[float, str]) -> None:
        """Move the mark forward to a file just processed, if it's newer, and save it."""
        if self._mark is not None and mark <= self._mark:
            return
        self._mark = mark
        await self._save_mark(mark)

    async def _save_mark(self, mark: tuple[float, str]) -> None:
        """Write the mark to the state file. A failure is only logged: the file it's written for was transferred
        already, and failing it would transfer it again."""
        try:
            await self.vfs.write_yaml(self._state_file, {"mtime": mark[0], "path": mark[1]})
        except Exception as e:
            log.warning("Could not write state file %s: %s", self._state_file, e)

    async def _send_file_written(self, filename: str) -> None:
        """Send a FileWrittenEvent. A failure is only logged: raising here would make ``_handle_failure`` re-queue
        the file and write every destination again.

        Args:
            filename: Name of the written file.
        """
        if self._comm is None:
            return
        try:
            await self.comm.send_event(FileWrittenEvent(filename))
        except Exception as e:
            log.warning("Could not send FileWrittenEvent for %s: %s", filename, e)

    def _handle_failure(self, filename: str, exc: Exception) -> None:
        """Handle a failure from ``_process_file``: re-queue transient failures with backoff, give
        up (without re-queueing) on unrecoverable ones.

        Args:
            filename: The file that failed to process.
            exc: The exception raised by ``_process_file``.
        """
        if isinstance(exc, _TERMINAL_EXCEPTIONS):
            log.error("Giving up on %s, unrecoverable error: %s", filename, exc)
            self._retry.pop(filename, None)
            return

        state = self._retry.setdefault(filename, _RetryState())
        state.attempts += 1
        elapsed = time.time() - state.first_failed_at
        delay = min(self._wait_time * 2**state.attempts, self._backoff_cap)
        if elapsed >= self._error_after and not state.alerted:
            log.error(
                "Still failing on %s after %.0fs of retries (attempt %d): %s",
                filename,
                elapsed,
                state.attempts,
                exc,
            )
            state.alerted = True
        else:
            log.warning("Retrying %s (attempt %d, next in %ds): %s", filename, state.attempts, delay, exc)
        self._queue.put_nowait((filename, time.time() + delay))

    async def _cleanup_empty_parents(self, filename: str) -> None:
        """Remove now-empty parent directories left behind by a just-deleted file.

        Walks from filename's immediate parent up towards (but excluding) watchpath, removing
        each directory while it's empty and stopping at the first one that isn't (or otherwise
        can't be removed) -- most commonly a directory that still holds sibling files/dirs, which
        is the normal, expected way this loop ends. Only relevant for recursive watching
        (watchpath itself is never removed); a flat watch directory has no subdirectories for
        this to ever act on.
        """
        watchpath = PurePosixPath(self._watchpath)
        parent = PurePosixPath(filename).parent
        while parent != watchpath and watchpath in parent.parents:
            if not await self.vfs.rmdir(str(parent)):
                break
            parent = parent.parent

    async def process_extra(self, filename: str) -> bool:
        """Can be overwritten by derived classes to do extra processing on files.
        All information are stored in self.current_file and can be checked against the given filename.

        Note:
            This hook runs on the module's event loop and must not block: no CPU-heavy or
            synchronous I/O here. Offload such work to a thread, e.g. with ``asyncio.to_thread``.

        Args:
            filename: Input name of original file.

        Returns:
            Whether processing was successful
        """
        return True

    async def cleanup_extra(self, filename: str) -> None:
        """Can be overwritten by derived classes to do clean up after successful copying.
        All information are stored in self.current_file and can be checked against the given filename.

        Note:
            This hook runs on the module's event loop and must not block: no CPU-heavy or
            synchronous I/O here. Offload such work to a thread, e.g. with ``asyncio.to_thread``.

        Args:
            filename: Input name of original file.
        """
        ...


__all__ = ["ImageWatcher"]
