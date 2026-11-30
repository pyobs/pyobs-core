# `ICloudCover`: cloud cover from an all-sky camera as a pyobs interface

Status: implemented (2026-11-30): core 2.33.0, pyobs-allsky-cloudcover PRs #17 to #19. Open: GUI widget, the `zenith_radius` and `min_coverage` defaults on real frames. Plan: [`specs/plans/2026-11-30-icloudcover.md`](../plans/2026-11-30-icloudcover.md).

Repos: pyobs-core (the interface), pyobs-allsky-cloudcover (the implementation).

## Problem

`pyobs-allsky-cloudcover` estimates cloud cover from all-sky images, but its results are only reachable
over its own HTTP server (`/query/*`, `/weather`, `/status`). For the rest of pyobs it is a black box: a
scheduler or `Mastermind` can't ask whether a target is clear, and the GUI shows nothing. Nothing under
`~/code/pyobs` calls `/query/*`, and there is no deployment, so the HTTP server can be replaced
without a compatibility layer.

## Proposal

A new interface `pyobs.interfaces.ICloudCover`, modelled on `IWeather` (a `state` dataclass plus RPC
methods). `Application` in `pyobs-allsky-cloudcover` implements it.

```python
@dataclass
class CloudCoverState:
    total: float | None = None                # cloud fraction of the whole sky; 0 = clear, 1 = overcast
    zenith: float | None = None               # cloud fraction near the zenith; None: not enough usable data
    sky_brightness: float | None = None       # V mag/arcsec^2 at the zenith, night only
    extinction: float | None = None           # mag, mean over the whole sky
    limiting_magnitude: float | None = None   # mag, mean over the whole sky
    pipeline: str = ""                        # "day" or "night"
    obs_time: Time = field(default_factory=Time.now)  # of the image, not of publishing


class ICloudCover(Interface, metaclass=ABCMeta):
    __module__ = "pyobs.interfaces"
    state = CloudCoverState

    @abstractmethod
    async def get_cloud_cover(self, alt: float, az: float, radius: float = 0.0, **kwargs: Any) -> float | None:
        """Cloud fraction (0 clear, 1 overcast) within ``radius`` deg of alt/az, or None."""
```

### State

- Published with `comm.set_state(ICloudCover, ...)` after every result. Subscribers (GUI, `Mastermind`,
  scheduler) get it without polling.
- `Module.open()` logs an error for a stateful interface without published state, so `open()` publishes a
  placeholder (all `None`) before the first image arrives.
- `total` is the cloud fraction over the whole sky (`query_radius(pi/2, 0, pi/2)`), `zenith` the fraction
  within `zenith_radius` degrees of the zenith (module config, default `20`, i.e. altitude above 70 deg). Both
  are what the old `total` and `zenith` measurement fields computed. Two numbers answer "is it clear overhead"
  and "is it clear anywhere"; a finer split by altitude can be added to the state later if a consumer needs it.
- `extinction` and `limiting_magnitude` are the means over the whole sky. `extinction` and `sky_brightness`
  need the night pipeline in photometric mode and are `None` otherwise (day pipeline, no zero point yet).
- A full per-pixel map is not state: state goes to every subscriber on every update.

### `get_cloud_cover`

- Alt/az only, in degrees; ra/dec conversion is the caller's job, as everywhere in pyobs.
- `radius = 0` is a single point.
- Returns `None` when less than `min_coverage` (module config, default `0.5`) of the area has usable
  pixels: sky mask, image edge, or no star data. Otherwise the fraction over the usable part. A heavily
  masked horizon band therefore can't read as "clear".
- Raises `InvalidArgumentError` for `alt` outside [-90, 90], negative `radius`, and similar.
- The same rule gives `total` and `zenith`.
- No result yet (module just started, or no image for `stale_after`): `None`, not an exception.

### The single value

The value is cloud fraction, not "transparency". Thin cirrus gives a low fraction with real extinction, and
the day pipeline has no extinction at all, so a transparency number would mean different things by day and
night. A caller that needs transparency uses `extinction` (night only). A combined number is a separate
decision and not part of this interface.

## Cloudcover side

- `Application` implements `ICloudCover`: it keeps the latest `CloudCoverageInfo`, answers
  `get_cloud_cover` from `cloud_cover_query`, and builds `CloudCoverState` after each frame, next to the
  existing `set_state`/`set_error_string` health reporting.
- The HTTP server is removed completely (`/query/*`, `/weather`, `/status`, the dashboard images, the `server`
  option). Health stays in the pyobs module state, results in `ICloudCover`. Images are not served any more;
  a GUI that wants them needs another way (decided 2026-11-30, with the removal in pyobs-allsky-cloudcover).
- The measurement-log field evaluators (`FieldEvaluator` and its 8 classes, `Measurement`, `FieldConfig`,
  `FieldEvaluatorFactory`) are removed: the fixed state is the field set. Gone with them: sun and moon cover
  and the change-since-last-image field. If a dashboard needs them, they can come back as extra scalar
  fields on the state.
- The Influx output stays optional and writes the same state (`total`, `zenith` and the scalars).
  `InfluxPublisher` + `BufferedPublisher` work of `MIGRATE_TO_CORE.md` item 3, reduced to "write this
  dataclass"; the timestamp question there (`obs_time` instead of now) is unchanged.

## Alternatives considered

- **Per-pixel or sector map in the state.** Rejected: size on every update, and no consumer needs it. The
  HTTP dashboard images are gone too (see above).
- **Several altitude caps (70/50/30 deg).** More detail than anyone asked for yet; `total` and `zenith` cover
  the two questions a scheduler has. Can be added later.
- **Keep configurable field evaluators.** Rejected: two definitions of "the summary" (evaluators and the
  state) for no current use.
- **Interface in cloudcover until a second implementation exists.** Rejected: `Mastermind` and the GUI need
  to depend on the interface without depending on the cloudcover package.

## Open questions

- `zenith_radius` (20 deg) and `min_coverage` (0.5) are guesses, untested on real images.
- Whether `Mastermind` or the scheduler should act on the value (a "too cloudy" threshold) is a separate
  design; this doc only exposes the data.
- `pyobs-gui` needs a widget (or a status line) for the state; not designed here.
- Interface versioning (`interface_versioning.md`): a new interface needs no versioning, but changing
  `CloudCoverState` later is a wire change.
