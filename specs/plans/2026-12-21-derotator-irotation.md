# Plan: derotators via `IRotation`

Status: implemented (2026-12-21): pyobs-core 2.48.0, pyobs-brot #135 and pyobs-gemini #59 released
in 2.12.0 and 2.0.4. Open: MONET/N and MONET/S configs, on-sky check, Gemini `DEROTOFF`. Design:
[`derotator-irotation.md`](../design/derotator-irotation.md).

Repos: pyobs-core, pyobs-brot, pyobs-gemini, fleet config repos (MONET/N, MONET/S).

## 1. pyobs-core

- [x] `IRotation` docstring: meaning of `angle` for tracking and non-tracking devices, offset
      persists until the next `set_rotation()`.
- [x] `RotationState`: add `position: Annotated[float, Unit.DEGREES] | None = None`.
- [x] Test: `RotationState` with and without `position` round-trips through the XMPP serializer,
      and a payload with an unknown extra field still decodes.
- [x] Changelog, release (2.48.0).

## 2. pyobs-brot (needs core release from step 1)

- [x] `BrotAltAzDerotatorTelescope(BrotAltAzTelescope, IRotation)` (plain subclass instead of a
      mixin): `set_rotation()` via `set_offset_derot()`, wait
      `|delta| / derotator_offset_rate + margin` while tracking, return at once otherwise.
- [x] Config option `derotator_offset_rate` (default 0.5 deg/s).
- [x] Publish `RotationState(rotation=DEROT.OFFSET, position=DEROT.CURRPOS)` in `_update()`.
- [x] `stop_motion(device="IRotation")`: documented no-op; `IRotation` in
      `motion_status_interfaces`.
- [x] Move `DEROTOFF`/`TEL-DERO` from `BrotBaseTelescope.get_fits_header_before` into the new class.
- [x] Exported in `pyobs_brot.brottelescope.__all__` (not from the package root, like
      `BrotAltAzTelescope`).
- [x] Tests: interfaces of `BrotAltAzTelescope` vs. `BrotAltAzDerotatorTelescope`, `set_rotation`
      calls and wait time, state, FITS headers only on the derotator class.
- [x] Reference the design doc in `pyobs-brot/specs/index.md`.
- [x] Changelog, release (2.12.0).

## 3. Fleet configs

- [ ] MONET/N and MONET/S telescope configs: `class: pyobs_brot.brottelescope.BrotAltAzDerotatorTelescope`.
- [ ] On sky: set an offset during a track, check the ramp time against the computed wait and the
      `POSANG` of an image after the ramp against an astrometric solution.

## 4. pyobs-gemini (independent of 2 and 3)

- [x] `set_rotation()` while tracking sets `_rotation_offset`; absolute otherwise.
- [x] `_rotation_tracker_func`: compare against `pa + self._rotation_offset`.
- [x] `RotationState` with `rotation` and `position`.
- [ ] Check the sign convention on hardware, then write `DEROTOFF` while tracking.
- [x] Create `specs/index.md` referencing the design doc (repo has no `specs/` yet).
- [x] Changelog, release (2.0.4).

## 5. After MONETcommon#338

- [ ] pyobs-brot: replace the computed wait with the applied offset / `DEROT.TARGETDISTANCE`;
      `DEROTOFF` from the applied offset.
