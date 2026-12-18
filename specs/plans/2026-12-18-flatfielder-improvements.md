# Plan: FlatFielder, better exposure time tracking without losing robustness

Status: proposed (2026-12-18), phases 0 and 1 implemented. Issue: pyobs/pyobs-core#1201.

Repos: pyobs-core (all phases), pyobs-monet (config, outside the phases), pyobs-portal (script `functions`, manual).

Facts are marked **[v]** (verified in code or data, 2026-12-18) or **[i]** (inferred or reported, not checked).

## Summary

The first sky-flat run of MONET/N with the KL4040 showed an exposure time that climbs very slowly, about 65 test
frames before the flats start. That climb is mostly correct: the sky darkens by about x1.19 per minute at dusk.
The real problems are elsewhere: the model was copied from another setup and was 3 to 4 times off, the callback
logs wrong data (so the model cannot be refitted from it), the test phase wastes frames, and several small bugs.

The plan has six phases, one PR each. Phase 0 builds a simulator, so that every later phase is checked against the
current behavior first. Phases 1 to 3 change the algorithm in the order of risk. Phase 4 stops publishing flats that
are off target. Phase 5 removes the duplicated `functions` between the `FlatField` module and `SkyFlatsScript`.

Rule for all phases: failure handling stays as it is (low counts, bad images, camera errors, abort, missed twilight
window). Every phase is shippable alone and can be reverted alone.

## Findings

Observed on 2026-12-17/18 (dusk, gf01 on MONET/N, `mn` log and archive):

- **Slow climb is plausible** **[v]**: test frames at 0.05 s at 00:00 UTC, 0.83 s at 00:16 UTC (x16 in 16 min).
- **Model 3 to 4 times off** **[v]**: clear 1x1 predicted 2.97 s at -4.45 deg, measured about 0.8 s.
- **Sloan_i 1x1 skipped** **[v]**: the `Sloan_i` function was a copy of Sloan_r, predicted 10.15 s, which is above
  `2 * max_exptime`, so `_wait` finished the task ("Missed flat-fielding time").
- **Binning** **[v]**: 1x1 needs about 1.8 times the 2x2 exposure time (clear, g, r agree within 3%), not 4 times.
  The config format without a binning layer divides by binning area (`exptimeeval.py`, `__call__`).
- **First test frame saturated** **[v]**: 65535 median at 0.26 s (model 5 times off at the start).

Problems in `pyobs/robotic/utils/skyflats/flatfielder.py`, ranked:

1. **Callback data is wrong** **[v]** (`:560-581`). `_analyse_image` sets the next `self._exptime` (`:488`) before the
   callback runs, so `exptime=` is the next one. `counts=self._target_count` (`:578`) is the target, not the measured
   median. `_exptime_done` (`:562`) adds the next exposure time. These CSVs feed the fit of `functions`.
2. **Model unused after WAITING** **[v]**. TESTING and RUNNING are pure feedback (`_calc_new_exptime`, `:524-539`),
   so the correction always lags the sky.
3. **Fixed 10 s sleep in TESTING** **[v]** (`:411`), with a full-frame test window (16 MP readout each time).
4. **No saturation handling** **[v]** (`:527-536`).
5. **`min_counts` compared with the raw median, bias included** **[v]** (`:479`).
6. **Abort latency** **[v]**. The module has its own `_abort` and never called `flat_fielder.abort()`
   (`modules/flatfield/flatfield.py:205,254`), so `event_wait(self._abort, 10)` could not be interrupted.
   `reset()` did not clear `FlatFielder._abort`. Fixed in phase 1.
7. **No model-based way out of TESTING** **[i]**. Broken frames loop until `@timeout(3600)`.
8. **Off-target flats are published** **[v]**. `_flat_field` calls `_take_image(camera)` with `broadcast=True`
   (`:557`) before `_analyse_image`; frames outside `allowed_offset_frac` are archived but not counted.
9. **Small bugs** **[v]**:
   - `_set_window` (`:450`): test frame `top` uses `width` instead of `height`.
   - `_get_image_median` (`:515-519`): `width, height = data.shape` is swapped, `frame[0]` is applied to rows.
   - `counts_frame` is read as (left, top, width, height), so the default `(25, 25, 75, 75)` is 25 to 100 %, not a
     centred box.
   - `:492` logs a fraction with `%%`; `:480` logs a float with `%d`; leftover docstring params.

Not a problem **[i]**: noise of the median (about 1e6 pixels). No smoothing is needed.

## Phase 0: simulator and characterization tests

PR: tests only, no behavior change. There are no tests for `FlatFielder` itself today
(`tests/modules/flatfield/test_flatfield.py` mocks it).

- [x] Fake clock and observer with sun altitude linear in time (`tests/robotic/utils/skyflats/sim.py`).
- [x] Mock camera: `bias + (target - bias) * t_exp / t_opt(h)`, clipped at saturation, with window, binning and
      failure injection (saturated frames, camera error, unreadable image).
- [x] Mock `vfs.read_image`; comm mock hands out the camera. Filter wheel and pointing are not simulated yet.
- [x] Characterization tests (`test_flatfielder.py`): state sequence at dusk and dawn, exposure times inside
      min/max, wrong model (5x too long, 5x too short), cloud dip, missed window at dusk and dawn, window passing
      during RUNNING, factor limits 0.1 to 10, `denom <= 0`, bias subtraction, low counts, off-target frames,
      callback, abort, reset, camera error.
- [x] Five `xfail(strict=True)` tests for later phases: few test frames with a far-off model (3), saturated frames
      end the run (3), callback data (1), `reset()` clears abort (1), test window `top` (1).

Done when: the characterization tests pass on `develop` and run in CI.

## Phase 1: bookkeeping, small bugs, abort

PR 1 (implemented, stacked on the phase 0 PR). Low risk. Existing CSVs stay biased, so refit the `functions` from
data taken after this lands.

- [x] Callback gets `exptime_used` (not the next one), the measured median as `counts` and the sun altitude at
      mid-exposure. `_exptime_done` adds the used exposure time. The CSV `counts` column now holds measured counts,
      old rows hold the target.
- [x] Small bugs of item 9: `top` uses height, median slice uses rows for top and columns for left, `%%` log of
      `frac`, `%d` log, docstrings.
- [x] `min_counts` compares the median minus bias.
- [x] Abort: `FlatField.abort()` now also calls `flat_fielder.abort()`, `FlatFielder.reset()` clears its abort event
      (item 6 confirmed: neither happened before).
- [x] `counts_frame` default is now the centred half, `(25, 25, 50, 50)`. It was `(25, 25, 75, 75)`, read as
      (left, top, width, height), so 25 to 100 % and off-centre. No config in the fleet sets it, so all medians
      with the default move slightly.
- [x] The callback is also called for the last counted flat (before, the run finished first and the CSV missed one
      row per run).

Done when: callback rows hold used exposure time and measured counts; abort during the sleep returns in under 1 s
(module test: `abort()` reaches the flat fielder).

## Phase 2: saturation and model feedforward

PR 2. Medium risk, bounded by clipping.

- [x] Saturation: config `saturation` (counts), else the `SATURATE` header of the image. A median at or above 0.9 of
      it is not trusted and the factor is forced to 0.1. No saturation value known: today's behavior. `DATAMAX` is
      not used: pyobs writes the maximum of the data there, not the saturation level.
- [x] Feedforward: `exptime_next = exptime_used * (target - bias) / (median - bias) * clip(f(h(t_next_mid)) /
      f(h(t_used_mid)), 0.5, 2)`. `t_next_mid` uses the overhead measured last time (window, pointing) and half the
      next exposure. In TESTING, the 10 s sleep is added to the exposure time the same way (only when it sleeps).
      Only the slope of the model enters, the normalization cancels. Feedback still corrects any normalization error.
- [x] Config switch `feedforward` (default off). Switch the default on after one observed night.

Done when: the simulator tests for lag (dusk undershoot, dawn overshoot) and saturation pass, and a wrong slope
cannot do worse than a factor 2 per step.

## Phase 3: adaptive sleep and model-based exit

PR 3. Highest risk at dawn. Enable at dusk first.

- [x] Calibrated prior `k = exptime_measured / f(h_mid)`, updated after every valid test frame (counts above bias
      plus `min_counts`, not saturated). Limited to 0.05 to 20 times the model, so a bad frame cannot move it far.
      Reset per filter/binning combination.
- [x] In TESTING with state < 0: predict when `k * f(h(t))` reaches `min_exptime` (dusk) or `max_exptime` (dawn)
      (looking 10, 20, 40, ... s ahead, log-interpolated), sleep `clip(0.5 * t_pred, 10 s, 120 s)` with the abortable
      wait. The exposure time for the next frame is scaled with the model over the sleep (also with
      `feedforward` off, otherwise a 120 s sleep leaves it stale). Simulator, model 5x too long at dusk: 8 test
      frames instead of 29.
- [x] Exit: if `k * f(h)` is more than 4 times `max_exptime` at dusk or less than 0.25 times `min_exptime` at dawn,
      finish.
- [x] Config `adaptive_sleep: dusk | both | off`, default `dusk` (sleep and exit).
- [x] Added (not in the first plan): 20 unusable flat-fields in a row in RUNNING finish the run
      (`FlatFielder.MAX_BAD_FRAMES`). A camera at bias level or a stuck exposure time looped there for ever.
- Not changed: the WAITING sleep (before the first test frame) stays at 10 s.

Done when: model 5x and 0.2x off, cloud dip, constant saturated frames and frames at bias level all end in a
defined state without an infinite loop, and no RUNNING exposure is outside min/max.

## Phase 4: publish only good flats

PR 4. Behavior change for the archive: off-target flats are no longer broadcast.

**Skipped (decided 2026-12-18).** The event cannot come from the `FlatField` module: `ImageWriter`, `Pipeline` and
`Seeing` drop `NewImageEvent`s whose sender is not in their `sources` list (for example `sources: kl4040` in
`pyobs-monet/config/north/monet/imagewriter.yaml`), so no flat would be written or archived until every station adds
the flat-field module there. Left as it is: every flat is broadcast, off-target flats reach the archive.

Option if it is wanted later: a new optional camera interface that broadcasts a given filename, implemented once in
`BaseCamera`. The sender stays the camera, so no station config changes. Cameras without it keep broadcasting every
flat. Original items, not done:

- [ ] RUNNING takes frames with `broadcast=False`, analyses, and sends `NewImageEvent(filename, ImageType.SKYFLAT)`
      only for good frames.
- [ ] `FlatFielder` gets a callback or a coroutine to send it, because it holds no `comm`.
- [ ] Rejected frames stay on the file server, unarchived. Log their filenames.

Done when: a frame with `frac > allowed_offset_frac` produces no `NewImageEvent`, and a good one does.

## Phase 5: functions as capabilities

PR 5. Interface change in `IFlatField`.

- [x] `FlatFieldCapabilities` dataclass (`functions`, `min_exptime`, `max_exptime`), `IFlatField.capabilities =
      FlatFieldCapabilities`, like `WindowCapabilities` in `IWindow`. Round trip through the XMPP serializer is
      tested for a single string, a filter dict, a binning dict and the nested form.
- [x] `FlatField` publishes them in `open()` from its `flat_fielder` (new properties `functions`, `min_exptime`,
      `max_exptime` on `FlatFielder`), so the config is the single source of truth.
- [x] `SkyFlatsScript` reads them with `wait_for_capabilities(IFlatField)`, only when the script leaves something
      empty. `functions`, `min_exptime`, `max_exptime` are now optional overrides (`None` default, an empty
      `functions: {}` of an old config counts as unset). The portal form shows them as optional by itself, it is
      generated from the pydantic model.
- [x] Modules that advertise nothing: the script uses its own values, 0.5 s and 5 s for the limits as before. No
      functions anywhere raises `ValueError` naming the module.
- Not changed: the `FlatFieldScheduler` module (`pyobs/modules/flatfield/scheduler.py`) still has its own required
  `functions`, `min_exptime`, `max_exptime`. Same change is possible there, left out of this plan.

Done when: tests cover module values used if unset, script values win if set, and fallback if nothing is advertised.

## Outside the phases

- **pyobs-monet** `config/north/monet/flatfield.yaml` **[v]**: new fitted `functions` (nested binning, then filter;
  clear, Sloan_g/r/i; 1x1 and 2x2; Sloan_i 1x1 estimated). Done in the working tree, not committed.
- **pyobs-portal**: paste the same `functions` into the script's `functions` field and check `min_exptime` and
  `max_exptime` against the module. Manual. Obsolete after phase 5.
- **Test window**: after the `top` fix in phase 1, use a central `test_frame` instead of full frame in the MONET/N
  config.
- **Refit**: after phase 1, refit `functions` from a few nights of corrected data. One evening gives only a few
  tenths of a degree of sun altitude per filter, so the fitted slopes (about 1.27) hold for this regime only.

## Risks and open points

- Saturation level per camera is not always known: phase 2 then keeps today's behavior.
- Dawn windows are short: phase 3 caps the sleep at 120 s and is off at dawn by default.
- Phase 4 is skipped: it would have stopped `ImageWriter`s with a `sources` filter from writing any flat.
