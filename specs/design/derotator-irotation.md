# Derotators via `IRotation`

Status: implemented (2026-12-21): pyobs-core 2.48.0, pyobs-brot #135 and pyobs-gemini #59 released
in 2.12.0 and 2.0.4. Open: MONET/N and MONET/S configs, on-sky check, Gemini `DEROTOFF`. Plan:
[`2026-12-21-derotator-irotation.md`](../plans/2026-12-21-derotator-irotation.md).

Repos: pyobs-core (`IRotation`, `RotationState`), pyobs-brot (`BrotAltAzDerotatorTelescope`),
pyobs-gemini (`set_rotation` semantics while tracking).

Related: BROTLib/MONETcommon#338 (applied derotator offset not published), BROTLib/MONETcommon#339
(unreachable offset ends the track), pyobs/pyobs-core#1228 (optional capabilities as components,
deferred).

## Problem

The BROT alt/az telescopes (MONET/N, MONET/S) have a derotator, but pyobs can't control it. The PLC
tracks it itself: during a track the setpoint is the parallactic angle minus the elevation plus an
offset (`F_DerotatorPosition2(...) + fDerotatorOffsetApplied`, MONETcommon
`FB_MonetTelescopeControl`). The only thing a client can set is that offset (MQTT `derotatoroffset`,
pybrotlib `Telescope.set_offset_derot()`). pyobs-brot today only writes `DEROTOFF` and `TEL-DERO`
into the FITS header, and does that for every BROT telescope, including ones without a derotator.

pyobs-core already has `IRotation` (`set_rotation(angle)`, `RotationState(rotation)`), implemented
only by pyobs-gemini and used by no client (core, pyobs-gui, pyobs-web-client). Its meaning was
never pinned down: Gemini treats the angle as the absolute mechanical position, which its own
parallactic tracker overwrites within a second while tracking.

## Decision

### 1. `IRotation` semantics (pyobs-core)

No signature change. The docstring defines the angle as the rotation the client controls:

- **Device tracks the field rotation** (BROT PLC, Gemini after `move_radec`): `angle` is an offset
  on top of the tracked orientation. Up to a fixed zero point, that's a change of the sky position
  angle. It persists until the next `set_rotation()`, also across targets.
- **Device doesn't track**: `angle` is the mechanical position.

`RotationState` gets an optional field for the mechanical angle:

```python
@dataclass
class RotationState:
    rotation: Annotated[float, Unit.DEGREES]                 # as set by set_rotation()
    position: Annotated[float, Unit.DEGREES] | None = None   # mechanical angle, if known
    time: Time = field(default_factory=Time.now)
```

Wire compatibility: `_xml_to_dataclass` (`pyobs/comm/xmpp/serializer.py:315`) only reads the
fields of the local dataclass, so older clients ignore `position`. `None` is sent as `<nil/>`, and a
payload from an older module without the element decodes to `None`.

The FITS header of a tracking device writes the offset as `DEROTOFF`; `ImageFitsHeaderMixin`
(`pyobs/mixins/fitsheader.py:468`) already computes `POSANG = rotation - DEROTOFF` from it, so the
WCS follows without changes in core.

**Rejected: a new `IDerotator` interface** with `set_derotator_offset()`. Cleaner name, but
`IRotation` already exists, has no consumers that would break, and one interface lets clients
(GUI, scripts) handle Gemini and BROT the same way.

### 2. BROT: `BrotAltAzDerotatorTelescope` (pyobs-brot)

pyobs finds a module's interfaces with `isinstance` (`Module._get_interfaces_and_methods()`), so
"has a derotator" has to be a class, not a config flag:

```python
class BrotAltAzDerotatorTelescope(BrotAltAzTelescope, IRotation): ...
```

A plain subclass, not a mixin as first planned: only one class needs it, and a mixin would have needed
care with the method resolution order for the FITS headers.

- `set_rotation(angle)` calls `brot.telescope.set_offset_derot(angle)`.
- **Waiting:** while tracking, the PLC holds a new offset until the derotator has locked on the
  track (#246), then ramps it at `fDerotatorOffsetRate` (0.5 deg/s). The telemetry only has the
  requested offset (#338), so until #338 is fixed `set_rotation()` waits
  `|new - old| / derotator_offset_rate + margin` (new config option `derotator_offset_rate`,
  default 0.5). Once #338 publishes the applied offset and `DEROT.TARGETDISTANCE`, wait on those
  instead, like the alt/az offsets do. Not tracking: the offset only takes effect at the next
  slew/track, so return at once.
- `RotationState(rotation=DEROT.OFFSET, position=DEROT.CURRPOS)`, published from `_update()`.
- `stop_motion(device="IRotation")` does nothing. The derotator follows the mount; stopping the
  telescope stops it. Documented in the method.
- `DEROTOFF` and `TEL-DERO` move from `BrotBaseTelescope.get_fits_header_before` into the new class,
  so telescopes without a derotator stop writing pybrotlib's 0.0 defaults.
- `IRotation` has its own motion status: `MOTION_STATUS_INTERFACES` is a class attribute of
  `BrotBaseTelescope`, extended by the subclass. SLEWING while `set_rotation()` waits, otherwise the
  telescope's status.

Fleet configs for MONET/N and MONET/S switch to
`class: pyobs_brot.brottelescope.BrotAltAzDerotatorTelescope` (like `BrotAltAzTelescope`, it isn't
exported from the package root).

**Rejected: a `derotator: bool` config flag.** The class would still be an `IRotation` and
advertise it everywhere; hiding it needs a new core mechanism. **Rejected: detecting it from the
telemetry.** Interfaces are fixed at construction, before MQTT connects. **Deferred: composition**
(#1228); with one optional capability it costs one class.

### 3. Gemini (pyobs-gemini)

Bring `pyobs_gemini/gemini.py` in line with the definition above:

- While tracking (`self._skycoord is not None`), `set_rotation(angle)` sets `_rotation_offset`
  (the tracker applies it within a second) instead of commanding an absolute angle that the
  tracker overwrites. Not tracking: absolute, as today.
- Fix `_rotation_tracker_func`: it compares `pa` against `self.rotation` without the offset, so
  with a `rotation_offset` larger than the driver's rotation accuracy it re-sends the rotation every
  second.
  Compare against `pa + self._rotation_offset`.
- State: `RotationState(rotation=<offset while tracking, else position>, position=self.rotation)`.
- FITS: write `DEROTOFF` while tracking so the core WCS uses it. **Not done yet. Unverified:** whether Gemini's
  angle has the same sign convention as BROT's offset; check on hardware before relying on the WCS.

## Known limitations

- An offset the derotator can't reach during a track is accepted by the PLC and ends the track
  when the ramp gets there (#339). pyobs can't check this beforehand; it would need the current
  turn and limits from the PLC.
- `POSANG`/WCS is off while an offset ramps (#338).
- The zero point between `rotation`/`DEROTOFF` and a sky position angle lives in the camera's
  `rotation` config. Converting a requested sky PA (e.g. the LCO portal's `rotator_mode`, parsed
  but unused in `pyobs/robotic/storage/lco/_portal.py`) into an offset is left to the task/script
  layer and not part of this doc.
