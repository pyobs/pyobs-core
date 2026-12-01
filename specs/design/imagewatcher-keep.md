# `ImageWatcher`: keep files instead of deleting them

Status: implemented (2026-12-01), core 2.35.0.

Repos: pyobs-core (the option), pyobs-allsky-cloudcover (examples that watch a capture archive).

## Problem

`ImageWatcher` deletes every file once it's copied to all destinations. That works for a spool directory pyobs
owns, but not for capture software that only writes into its own archive (INDI, N.I.N.A., the Raspberry Pi
all-sky scripts). pyobs-allsky-cloudcover's `DirectoryWatcher` had `after: keep` for that; four of its five
example configs used it. Since cloudcover dropped its watcher for `ImageWatcherCamera`
(`specs/design/newbitmapevent.md`), those setups need a spool copy outside pyobs.

The hard part isn't skipping the delete. It's restarts: `open()` queues every file in `watchpath`, so without
a record of what's done, every restart re-copies and re-announces the whole archive.

## Decision

`keep: bool = False`, keyword-only. With `True`:

- `_process_file` doesn't remove the file and doesn't clean up empty directories (`remove_empty_dirs` doesn't
  apply). `cleanup_extra` still runs.
- After a file succeeded, a **mark** is advanced to `max(mark, (mtime, relative path))` and written to the state
  file.
- The initial scan in `open()` only queues files whose `(mtime, relative path)` is above the mark.
- Files that appear while running are handled as before (inotify events, poll diffs, scans of new directories),
  not filtered by the mark. Filtering there would skip new files whose mtime was preserved on copy
  (`cp -p`, `rsync -t`).

### State file

`/pyobs/modules/<module name>/imagewatcher.yaml` (`imagewatcher` instead of the name if the module has none),
`{mtime: <float>, path: <relative path>}`, read and written with `vfs.read_yaml`/`write_yaml`, like
`FitsHeaderMixin`'s `/pyobs/modules/<name>/cache.yaml` and `Mastermind`'s `obsnum.yaml`. The `pyobs` root
always exists (default `/opt/pyobs/storage/`), and nothing is written into the archive.

- Missing (first start): the mark is set to the current time and saved right away, so the existing archive is
  skipped. Processing it all would re-announce years of frames; "newest only" suits cloudcover but core
  shouldn't assume a consumer that only wants the latest frame.
- Unreadable or malformed: a warning, then the same as a first start. `LocalFile` doesn't write atomically, so a
  crash mid-write can truncate it; the worst case is skipping what arrived while the module was down.
- A failing write only logs a warning. The file it was written for is not failed or retried: it was copied and
  announced, retrying would announce it again.

### Why a mark, not a list

A list of handled files grows with the archive (a frame a minute is half a million names a year). The mark has
a fixed size. `DirectoryWatcher` used the same idea.

### mtime needs a local watch path

The VFS has no stat call, so keep mode takes mtimes through `vfs.local_path(watchpath)` and `os.stat`. A
`watchpath` on a non-local root raises in `open()`. inotify mode needs a local path anyway; only polling a
remote root in keep mode is ruled out.

## Consequences

- A file that fails for good stays where it is (it would anyway) and is logged as an ERROR. If a newer file
  succeeds afterwards, the mark passes it, so it isn't retried after a restart.
- Files written with an mtime at or below the mark while the module is down are skipped at startup.
- Two files with the same mtime are ordered by path.
- `remove_empty_dirs` is irrelevant with `keep`.

## Alternatives

- **Hardlink or copy into a spool directory outside pyobs** (incron, a systemd path unit). No core change, but a
  deployment chore at every site that runs typical capture software. Rejected since four of five cloudcover
  example setups need it.
- **`after: delete | keep`** instead of a bool. No third mode is in sight ("move" is copy to a destination plus
  delete), and a bool reads clearer next to `remove_empty_dirs`.
- **State file option** (local path, default in `watchpath`). Writes into the capture software's archive, which
  may be unwanted or read-only. Core's convention is the `pyobs` VFS root.
