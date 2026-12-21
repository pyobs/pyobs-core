# Plan: derotators via `IRotation`

Status: proposed (2026-12-21). Design:
[`derotator-irotation.md`](../design/derotator-irotation.md).

Repos: pyobs-core, pyobs-brot, pyobs-gemini, fleet config repos (MONET/N, MONET/S).

## 1. pyobs-core

- [ ] `IRotation` docstring: meaning of `angle` for tracking and non-tracking devices, offset
      persists until the next `set_rotation()`.
- [ ] `RotationState`: add `position: Annotated[float, Unit.DEGREES] | None = None`.
- [ ] Test: `RotationState` with and without `position` round-trips through the XMPP serializer,
      and a payload with an unknown extra field still decodes.
- [ ] Changelog, release.

## 2. pyobs-brot (needs core release from step 1)

- [ ] `BrotDerotatorMixin(IRotation)`: `set_rotation()` via `set_offset_derot()`, wait
      `|delta| / derotator_offset_rate + margin` while tracking, return at once otherwise.
- [ ] Config option `derotator_offset_rate` (default 0.5 deg/s).
- [ ] Publish `RotationState(rotation=DEROT.OFFSET, position=DEROT.CURRPOS)` in `_update()`.
- [ ] `stop_motion(device="IRotation")`: documented no-op; `IRotation` in
      `motion_status_interfaces`.
- [ ] Move `DEROTOFF`/`TEL-DERO` from `BrotBaseTelescope.get_fits_header_before` into the mixin.
- [ ] `BrotAltAzDerotatorTelescope(BrotAltAzTelescope, BrotDerotatorMixin)`, exported.
- [ ] Tests: interfaces of `BrotAltAzTelescope` vs. `BrotAltAzDerotatorTelescope`, `set_rotation`
      calls and wait time, state, FITS headers only on the derotator class.
- [ ] Reference the design doc in `pyobs-brot/specs/index.md`.
- [ ] Changelog, release.

## 3. Fleet configs

- [ ] MONET/N and MONET/S telescope configs: `class: pyobs_brot.BrotAltAzDerotatorTelescope`.
- [ ] On sky: set an offset during a track, check the ramp time against the computed wait and the
      `POSANG` of an image after the ramp against an astrometric solution.

## 4. pyobs-gemini (independent of 2 and 3)

- [ ] `set_rotation()` while tracking sets `_rotation_offset`; absolute otherwise.
- [ ] `_rotation_tracker_func`: compare against `pa + self._rotation_offset`.
- [ ] `RotationState` with `rotation` and `position`.
- [ ] Check the sign convention on hardware, then write `DEROTOFF` while tracking.
- [ ] Create `specs/index.md` referencing the design doc (repo has no `specs/` yet).
- [ ] Changelog, release.

## 5. After MONETcommon#338

- [ ] pyobs-brot: replace the computed wait with the applied offset / `DEROT.TARGETDISTANCE`;
      `DEROTOFF` from the applied offset.
