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

from pyobs.events import FileWrittenEvent, NewImageEvent
from pyobs.modules import Module
from pyobs.utils.enums import ImageType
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
    the file is deleted.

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

    With ``broadcast_image`` enabled, a :class:`~pyobs.events.NewImageEvent` is sent in addition for every
    destination, but only for files that are really FITS images (see ``broadcast_image``). The same duplicate
    caveat applies.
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
        broadcast_image: bool = False,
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
            broadcast_image: If True, also send a :class:`~pyobs.events.NewImageEvent` for each destination a file
                was written to. Only done for files that are really FITS images: the name must have a FITS suffix,
                the content must parse as FITS, and it must contain an HDU with image data of at least two
                dimensions. Other files are still copied, just not announced as images. The event's
                ``image_type`` is taken from ``IMAGETYP`` in that HDU's header (or the primary header), and left
                empty if missing or not a valid :class:`~pyobs.utils.enums.ImageType`.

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
        self._broadcast_image = broadcast_image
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
            if self._broadcast_image:
                await self.comm.register_event(NewImageEvent)

        # add all files from directory to queue (recursive, so subdirectories are picked up too;
        # unfiltered by pattern here -- add_file is the single point of pattern filtering, same as
        # inotify mode)
        for filename in await self.vfs.find(self._watchpath, "*"):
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

        # only real FITS images are announced via NewImageEvent
        is_image, image_type = False, None
        if self._broadcast_image and fits_file is not None:
            is_image, image_type = await asyncio.to_thread(self._inspect_image, fits_file)
            if not is_image:
                log.warning("%s contains no image data, not sending NewImageEvent.", filename)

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
            if is_image:
                await self._send_new_image(out_filename, image_type)

            # do extra processing
            if not await self.process_extra(filename):
                raise RuntimeError(f"process_extra rejected {filename}.")

        # close and delete files
        log.info("Removing file from watch directory...")
        if not await self.vfs.remove(filename):
            log.warning("Could not delete %s.", filename)
        else:
            # clean up any now-empty parent directories the file left behind
            await self._cleanup_empty_parents(filename)

        # cleanup extra -- the file has already been removed from watchpath and copied to every
        # destination by this point, so a failure here can't be fixed by re-running the pipeline
        # (it would just re-read a now-deleted file); log it and move on instead of re-queueing.
        try:
            await self.cleanup_extra(filename)
        except Exception:
            log.error("cleanup_extra failed for %s (file already transferred, not retrying).", filename)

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

    @staticmethod
    def _inspect_image(hdu_list: fits.HDUList) -> tuple[bool, ImageType | None]:
        """Check whether a parsed FITS file holds an image and get its image type.

        Args:
            hdu_list: Parsed FITS file.

        Returns:
            Whether an HDU with image data of at least two dimensions exists, and the ``IMAGETYP`` from that
            HDU's header or the primary header, if valid.
        """
        for hdu in hdu_list:
            if not hdu.is_image:
                continue
            try:
                data = hdu.data
            except Exception:
                continue
            if data is None or data.ndim < 2:
                continue

            # image type from this HDU, falling back to primary header
            value = hdu.header.get("IMAGETYP", hdu_list[0].header.get("IMAGETYP"))
            try:
                image_type = ImageType(str(value).lower()) if value is not None else None
            except ValueError:
                image_type = None
            return True, image_type
        return False, None

    async def _send_new_image(self, filename: str, image_type: ImageType | None) -> None:
        """Send a NewImageEvent. Like ``_send_file_written``, a failure is only logged.

        Args:
            filename: Name of the written file.
            image_type: Type of image, if known.
        """
        if self._comm is None:
            return
        try:
            await self.comm.send_event(NewImageEvent(filename, image_type=image_type))
        except Exception as e:
            log.warning("Could not send NewImageEvent for %s: %s", filename, e)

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
