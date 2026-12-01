# `NewBitmapEvent`: announcing JPEG/PNG/TIFF images from `ImageWatcherCamera`

Status: implemented (2026-12-01), plan step 2. Plan: [`specs/plans/2026-12-01-newbitmapevent.md`](../plans/2026-12-01-newbitmapevent.md).

Repos: pyobs-core (event and watcher), pyobs-allsky-cloudcover (first consumer), pyobs-gui (later, step 8).

## Problem

Some cameras pyobs doesn't control write bitmaps, not FITS. The SAAO all-sky camera runs indi-allsky, which
writes JPEGs. `pyobs-allsky-cloudcover` reads them with its own `DirectoryWatcher`, a second implementation of
what core's `ImageWatcher` already does, without its hardening (retries, recursive inotify, backoff).
`ImageWatcherCamera` copies such files already, but only announces FITS images (`NewImageEvent`), so no other
module learns about a new bitmap.

## What a bitmap is here

An image file that's no FITS: JPEG, PNG, TIFF. The watcher decides by file name suffix only
(`bitmap_suffixes`) and never opens the file. Whether its content decodes is up to the consumer.

## Event

```python
class NewBitmapEvent(Event):
    def __init__(self, filename: str, image_type: ImageType | None = None, obs_time: Time | None = None,
                 exptime: float | None = None, **kwargs): ...
```

- Wire `data`: `{"filename", "image_type", "obs_time", "exptime"}`. `obs_time` is the exposure start as UTC
  ISO string (`Time.utc.isot`), `exptime` seconds as float, both `None` if unknown.
- A bitmap has no reliable header, so what FITS keeps in `DATE-OBS`/`EXPTIME` goes into the event.
- `from_dict` builds `cls(...)` (plugin subclasses come back as themselves) and ignores unknown keys, so a field
  added later doesn't break old receivers.
- `Time` is imported at runtime, not only under `TYPE_CHECKING`. The disco#info schema is built from the
  `__init__` type hints; with a `TYPE_CHECKING` import `get_type_hints` fails and the schema comes out empty
  without any error. That is the case for `GoodWeatherEvent` and `TaskStartedEvent` today (checked), separate bug.

### Why not `NewImageEvent` or `NewDataEvent`

- `NewImageEvent` consumers assume FITS: `ImageWriter`, `Pipeline`, `Seeing`, the `Save` processor, pyobs-gui's
  `DataDisplayWidget` and `CloudCoverWidget`. A subclass would reach all of them.
- A `NewDataEvent` handler also receives its subclasses, and pyobs-gui's `DataDisplayWidget` treats new data
  as FITS. So it subclasses `Event` for now and moves under `NewDataEvent` once the GUI shows bitmaps (plan
  step 8). Moving it later is cheap; a GUI broken by JPEGs isn't.

## `ImageWatcherCamera`

New options:

| Option | Default | Meaning |
|---|---|---|
| `bitmap_suffixes` | `.jpg .jpeg .png .tif .tiff` | Suffixes announced as bitmaps, case ignored. `[]` turns it off. |
| `bitmap_timestamp` | `None` (source `none`) | `source` (`filename` or `none`), `filename_format` (strptime of the whole name), `timezone`. |
| `bitmap_image_type` | `None` | `image_type` for all bitmaps. |

- Bitmaps are announced by default as soon as the suffix matches, without further config. Existing configs
  with a `pattern` matching JPEGs start sending `NewBitmapEvent`, which nobody subscribes to yet. The current
  iagvt config uses `pattern: "*.fits"`.
- `process_extra` handles a file with `hdu_list is None` and a bitmap suffix: it works out `obs_time` once per
  file and sends one `NewBitmapEvent` per destination, with the destination name. `_last_image`, `grab_data`
  and `NewImageEvent` stay FITS only.
- Timestamp sources are `filename` and `none` only. EXIF and mtime come when a camera needs them. The watcher
  has no `offset`: it reports the time the file name says, consumers apply their own corrections.
- A timestamp that can't be parsed gives `obs_time=None` and a warning (the first one per module at
  `WARNING`, later ones at `DEBUG`, since a wrong format fails every file). It never fails or retries the
  file, like all event problems in the watcher.
- Config errors (unknown source, missing format, unknown zone, unknown keys, invalid image type) raise
  `ValueError` in `__init__`.

## `ImageWatcher`

`_process_file` is unchanged: a bitmap already goes through the plain destination branches and keeps its name
(templated destinations need FITS and fall through). The only change is a `remove_empty_dirs` flag (default
`True`, today's behaviour). indi-allsky writes one directory per hour with a frame every minute or so, so after
nearly every frame the directory is empty and `_cleanup_empty_parents` removes it. If indi-allsky then writes
the next frame into the directory it created earlier, that write fails (inferred, not observed). SAAO sets it
to `false`; empty old directories are left to indi-allsky's own expiry.
