# `Handover`: unplugging devices and bringing them back

Status: implemented (2026-12-31), not released, not tested with real cameras.

Repos: pyobs-core (module, interface), pyobs-web-admin (limited tokens), pyobs-web-client (page)

## Problem

Cameras are sometimes unplugged or used with other software, e.g. in public nights. Before that, they have to be warm and
their modules stopped, and nobody could see whether that is the case.

## Decisions

- **One general module, configured per site.** What happens to a device follows from the interfaces of its module, not from
  what it is: `ICooling` is warmed up first, `IExposure` has to be idle. Robot, reservations and several hosts are optional.
- **Modules are stopped, not only released.** Another program can only use a camera when no process has it open.
- **web-admin starts and stops them.** pyobs has no command for that, and a stopped module could not be started with one.
  The token is limited to status, start and stop of the named modules.
- **Warm-up happens while the module still runs.** It would also warm up when it is stopped, but then without a visible
  temperature.
- **The goal is stored, not the step.** Every check compares what is there with the goal and does the next thing. So a
  restart in between needs no special case, and a module that is started while out of service is stopped again.
- **Safe has to be known.** It needs a clear "stopped" from web-admin for every module in the same check. No answer,
  "failed", a missing reading or unknown interfaces are never safe. If a module dies while its cooler was on, that is
  remembered, and it has to be started again to warm up.
- **Safe expires.** The state is published at least every 30 s, and clients take one older than a minute as unknown.
- **Coming back is always confirmed by a person**, also after a reservation. The robot is started at the end. Whether that is
  possible (reservation still running, local mode) is decided by its `start()`, which is repeated until it works.

## Limits

- Warm means that the driver has finished its warm-up ramp and switched the cooler off. There is no fixed temperature, since
  a sensor doesn't get warmer than its surroundings.
- A deactivated module counts as stopped and is not started on the way back.
- The robot is started at the end even if somebody had stopped it before the handover.

## Example

```yaml
class: pyobs.modules.utils.Handover
devices: [camera]
hosts:
  camera-pc: {url: 'http://camera-pc:8765', token: '...'}
robot: mastermind       # optional
tasks:                  # optional, to start with a reservation
  class: pyobs.robotic.storage.portal.PortalTaskArchive
  url: https://portal.example/
  token: '...'
  reservations: true
```
