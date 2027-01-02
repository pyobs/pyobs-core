# Plan: `CoolingMonitorMixin`, warnings and optional logging for cooled cameras

Status: step 1 implemented, not merged (2027-01-02).

Repos: pyobs-core (step 1), pyobs-flipro, pyobs-sbig, pyobs-fli, pyobs-asi, pyobs-qhyccd (step 2), MONET config (step 3).

Facts are marked **[v]** (verified in code, logs or FITS headers, 2027-01-02) or **[i]** (inferred, not checked).

## Why

The cooler of the KL4040 on MONET/N has little reserve, and nobody is told when it runs out. At -10 °C **[v]**:

| Outside | Base plate | Cooler power |
|---|---|---|
| 0 °C | 4 to 7 °C | 42 to 46% |
| 11 to 13 °C | 19 to 22 °C | 68 to 73% |
| 22 °C (Jan 1, 22 UTC) | 30 °C | 89% |

A linear fit gives 100% at a base plate temperature of 36 °C, so at about 26 to 28 °C outside **[i]**. Then the sensor drifts away
from its setpoint, and darks and science frames don't match anymore.

## Decided (Tim, 2027-01-02)

- A mixin of its own. Not part of `CoolingRampMixin`, no extra module, no checkmk.
- All five drivers get it at once: FLI Kepler, SBIG, FLI, ASI, QHY.
- Warnings are on by default, logging is off until it is configured.
- On `mn`, the values go into a new InfluxDB bucket `cameras`.

## Behaviour

Once a minute, the mixin reads setpoint, power and sensor temperature.

| Level | Condition, for 10 minutes | Seen in |
|---|---|---|
| WARNING | power >= 95% | log |
| ERROR | sensor more than 1 °C off the setpoint, in either direction | log and push notification |

- `PushNotifier` sends every ERROR log of any module **[v]**, so it needs no change.
- Each problem is logged once, and once more as INFO when it is over. Power has to drop below 90% for that, the deviation below the
  limit, both again for 10 minutes.
- Nothing is checked while cooling is off or a ramp is running, and the 10 minutes start again after that. This also covers the
  warm-up on close, which is a ramp.
- "For 10 minutes" means all readings in that time. A failed reading is skipped and neither counts nor resets. The drivers already
  log a warning if the camera can't be read, so the mixin only does so at debug level.
- A camera that doesn't report a value is not checked for it.

Why 1 °C: the SBIG reads its temperature in steps of 0.42 °C and settles 0.2 °C below the setpoint **[v]**. The Kepler holds it to
0.06 °C, so `kl4040` gets 0.5 °C in its config.

## Config

All optional, on the camera module:

```yaml
cooling_max_power: 95          # null: no check
cooling_max_deviation: 1.0     # null: no check
cooling_alert_after: 600       # seconds
cooling_monitor_interval: 60   # seconds
cooling_publisher:             # default: none
  class: pyobs.utils.publisher.BufferedPublisher
  publisher:
    class: pyobs.utils.publisher.InfluxPublisher
    url: "http://monet.monetn:8086"
    org: ...
    bucket: "cameras"
    token: ...
    measurement: "kl4040"      # one per camera
```

`cooling_publisher` takes any `Publisher`, as in `Seeing` **[v]**. A CSV file is only for short tests, since `CsvPublisher` writes
the whole file again with each point **[v]**. An InfluxDB that is down doesn't
affect the camera, since `BufferedPublisher` never waits and never raises **[v]**.

Logged fields: `time`, `enabled`, `ramping`, `setpoint`, `power`, `temperature`, plus what the driver adds. Points are also logged
while cooling is off or ramping. The camera is the measurement and not a field: `InfluxPublisher` writes no tags **[v]**, and
filtering by a field is awkward.

With both limits `null` and no publisher, the mixin doesn't read the camera at all.

## Step 1: pyobs-core

`pyobs/mixins/coolingmonitor.py`:

- `CoolingReading`, a dataclass: `enabled`, `setpoint`, `power`, `temperature`, `extra: dict[str, float | bool]`.
- `CoolingMonitorMixin` with one hook, `_read_cooling() -> CoolingReading`. Its default uses `_get_cooling_hardware()` and
  `_get_sensor_temperature()`, which all five drivers already have for the ramp **[v]**.
- It asks `cooling_ramping` whether a ramp is running. `CoolingRampMixin` has that property **[v]**, without it the answer is no.
- The decision (limits, duration, hysteresis) goes into a small class without I/O in `pyobs/utils/coolingmonitor.py`, like
  `CoolingRamp`, so that it can be tested without waiting.
- `DummyCamera` gets the mixin, for tests and as an example.
- Export in `pyobs/mixins/__init__.py`, docs in `mixins.rst`, CHANGELOG.

Tests:

- Limits, duration, hysteresis, each problem reported only once.
- Quiet while ramping or off, and the time starts again afterwards.
- Missing values and failed readings.
- Publisher gets the points, a failing publisher changes nothing.
- No reading at all if everything is switched off.
- Together with `CoolingRampMixin` in `DummyCamera`, including close with warm-up.

Release: minor version.

## Step 2: drivers

Each: add `CoolingMonitorMixin` right after `CoolingRampMixin` in the bases, require the new pyobs-core, test with the mock driver,
CHANGELOG, release (minor).

| Driver | Extra work |
|---|---|
| pyobs-flipro | `_read_cooling()` in one SDK call, with `base_temperature` and `fan` (`get_fan_enable()` exists in the driver **[v]**) |
| pyobs-fli | `_read_cooling()` with `_commanded_setpoint()`, since the SDK can't read the setpoint **[v]**, and `base_temperature` |
| pyobs-sbig | none expected |
| pyobs-asi | only `AsiCoolCamera`, a cooled camera configured as `AsiCamera` is not checked |
| pyobs-qhyccd | none expected |

To check in each driver: whether the keyword arguments reach the new mixin. Some call `CoolingRampMixin.__init__()` directly
**[v]**, which should pass them on through `super()` **[i]**. ASI and QHY also have `BlockingSdkMixin`, FLI has `FliBaseMixin` in
between.

Load on the camera: the drivers already read cooling in the background, every 1 (QHY) to 10 s **[v]**. One more reading per minute
through the same path should not matter **[i]**.

## Step 3: rollout

`kl4040` on MONET/N first, the others with their next regular update.

1. Create the bucket `cameras` on `mn` and a token that can only write there (Tim).
2. Read the changelog of pyobs-core from 2.49.0, which runs on the camera computer **[v]**, to the new version. This is a large jump.
   `cl114` and `eaf` share the venv and need a restart, too.
3. In the morning after the darks, with the roof closed: install, add the config, restart. The restart takes about 30 minutes for the
   warm-up, plus the time to cool down again, so it must not be close to the evening darks at about 22 UTC.
4. In `kl4040.yaml`: `cooling_max_deviation: 0.5`, the publisher, and the outdated comment above `cooling_warmup_on_close`:
   `# warm the camera up slowly when the module is stopped (about 30 min)`.
5. Check that points arrive, and whether the fan is on.
6. Test the alert once: set `cooling_max_power` below the current power, which gives a WARNING. For the push notification, switch the
   limit for the deviation to a value the camera can't hold. Both need a restart, so do it together with step 3.

Where the other cameras run, and whether there is one to test each driver on, has to be clarified before step 2 is released. In the
configs I found SBIG cameras (MONET/S, IAG 50cm) and an FLI camera (MONET/S), but no QHY and no `AsiCoolCamera` in use. MONET/S is
offline at the moment.

## Not included

- Switching the fan, or changing the setpoint automatically.
- A warmer setpoint for the summer. The logged values will show whether it is needed. It needs new darks and a check of the black
  levels, which were only measured at -10 °C.
- A plot or dashboard for the logged values.

## Open

1. Should the mixin also warn if the fan is off? I would only log it until we know what the camera reports.
2. Release the drivers without a camera to test on (probably ASI and QHY), or keep those pull requests open until there is one? I would
   keep them open.
