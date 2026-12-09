# Plan: published module state via the control socket

Status: proposed (2026-12-09), nothing implemented.
Repos: pyobs-core, pyobs-web-admin, pyobs-web-client

## Summary

A new control socket command `state` returns the last state a module published per interface (`comm.set_state`), as
JSON. pyobsd and web-admin pass it on, and web-admin gets `api/state/`. First user: the roof row on the hub card in the
web client (pyobs-web-client issue #73), which today has no REST source for the roof.

Why:

- The roof state (`MotionState` of a module with `IRoof`) is only readable over XMPP. The hub reads everything over
  REST with the Keycloak token and has no XMPP connection.
- web-admin has no XMPP client. Giving it one means a new dependency and an ejabberd account per site.
- The modules already keep their state in typed dataclasses, one per interface, and publish them. Nothing new has to
  be defined, only made readable on the host.

## Decisions (Tim, 2026-12-09)

1. **Via the control socket, not XMPP.** web-admin stays without XMPP.
2. **Local access is admin.** Whoever can open the socket may read all state, the comm ACLs don't apply. What web-admin
   passes on is decided by its own Keycloak roles.
3. **One state per interface**, the dataclass the interface declares (`IMotion.state = MotionState` and so on). That is
   the answer to "a module has several states". No new format.
4. **All published state**, not only the roof. `state` takes an optional filter by interface, there is no size cap.
5. **Read-only.** The socket still never operates the instrument. This is an amendment to the "no method calls"
   decision of `2026-12-03-module-control-socket.md`, not a change of it.
6. **Combined motion status only** for the roof. `MotionStatusMixin` publishes `MotionState` without `devices`, a
   per-device breakdown is not part of this plan.
7. **Hub on all four sites:** MONET North, MONET South, IAG50, IAGVT. All four site files list an `admin` service
   (checked 2026-12-09).

## Today (checked 2026-12-09)

pyobs-core 2.39.3:

- `Comm.set_state(interface, state)` (`comm/comm.py:515-523`) records the interface in `_published_state` and calls
  `_set_state`, which in `XmppComm` publishes to PubSub (`comm/xmpp/xmppcomm.py:1350`). No copy of the value is kept.
- About 40 interfaces declare a `state` dataclass. `Interface.has_own_state()` (`interfaces/interface.py:60`) tells
  the interface that defines a state from one that only inherits it. A roof module publishes `IMotion` and `IReady`
  (`mixins/motionstatus.py:35-36, 93-94`), not `IRoof`.
- The control socket handler (`application.py:628-666`) runs in a thread of its own and answers `status`, `stop`,
  `restart`, `log_level`, `stacks`. `status` gets per module name, state, error and comm connection from
  `Module.control_status()` (`modules/module.py:689-700`, `MultiModule` at 1158), which only reads attributes.
- `Module.interfaces` (`modules/module.py:544`) lists the interfaces of a module.
- pyobsd asks the sockets for `status` (`cli/pyobsd.py:408-422`) and has `log-level` and `stacks` as commands
  (`cli/pyobsd.py:170-182`, `602-615`).

pyobs-web-admin 2.9.1:

- `api/statuses/` (`modules/views.py:549-572`) lists the modules with status, stats, versions and the control status.
  For a remote host it proxies the same path (`_proxy`, 10 s timeout in `modules/proxy.py:24`).
- In PID-file mode web-admin asks the socket itself (`services.get_control_status`, `modules/services.py:1136-1150`,
  1 s timeout, all modules in parallel). In systemd mode it reads what `pyobsd status --json` already got from the
  sockets (`modules/systemd_mode.py:123-127`).

pyobs-web-client 0.20.1:

- The hub card has an empty slot for the roof (`src/components/hub/SiteCard.vue:189`). `useHub.ts` reads `statuses`
  per host with a 10 s cap and caches the result (`pyobs_hub_cache`).

## Design

### pyobs-core: the copy and the command

- `Comm.set_state` keeps a JSON-ready copy of the value per interface, with the time it was set:
  `self._state_copy[interface.__name__] = (time.time(), to_json(state))`. Replacing a dict entry is atomic in CPython,
  so the socket thread reads it without a lock; it copies the dict before it iterates.
- `to_json` (`pyobs/utils/statejson.py`): pydantic's `TypeAdapter(object).dump_python(mode="json")` with a fallback for
  what it doesn't know: `Time` to ISO (`isot`, UTC), numpy scalars to Python numbers, the rest to `str`. Dataclasses
  become dicts, enums their value, NaN and infinity `None`. A value that fails is logged and no copy is made for that
  interface, it never breaks `set_state`.
- `Module.control_state(interfaces: list[str] | None)` returns one entry per module (also for `MultiModule`, like
  `control_status`):

  ```json
  {
    "name": "roof",
    "interfaces": ["IRoof", "IMotion", "IReady", "IWeather"],
    "states": {"IMotion": {"status": "parked", "devices": [], "time": "2026-12-09T20:31:00.000"}},
    "updated": {"IMotion": 1765312260.1}
  }
  ```

  `interfaces` is always the full list (so a client can tell a roof by `IRoof` even when it filters on `IMotion`),
  `states` and `updated` only for the filter.
- Socket command: `{"command": "state", "interfaces": ["IMotion"]}` (filter optional) ->
  `{"ok": true, "modules": [...]}`. It only reads the copies, so it answers while the event loop is blocked; a stale
  value shows by its `updated` time, and `status` already reports `loop_blocked`.
- pyobsd: `pyobsd state [--json] [--interface IMotion ...] [module ...]`, all modules in parallel like `status`. Plain
  output is one line per module and interface.

### pyobs-web-admin: `api/state/`

- `GET api/state/?interfaces=IMotion,IReady` -> `{"modules": [...]}` as above, plus `status` per module so a stopped
  module is listed without states. `host` as for `statuses`, proxied the same way.
- PID-file mode: the socket directly, through the existing `control.request` with the same 1 s timeout, all modules in
  parallel. systemd mode: `pyobsd state --json`, like `status_all()`.
- Same role as `statuses`. Bearer and session auth as for the other `api/` views, CORS like them.
- Not cached on the server; the hub polls every 30 s.

### pyobs-web-client: roof row on the hub card

- Per host, in parallel with `statuses`: `state/?interfaces=IMotion&host=<h>`, 5 s cap. A web-admin without the
  endpoint (404) hides the row for that site, it's not an error.
- Roof modules: entries with `IRoof` in `interfaces`. Row: "Roof: closed" / "open" / "moving" / "unknown", one per roof
  module when a site has several, with the module name. Mapping from `MotionStatus`: `parked` -> closed,
  `positioned`/`idle`/`tracking` -> open, `initializing`/`parking`/`slewing`/`aborting`/`calibrating` -> moving,
  `error` -> error (red), `unknown` -> unknown. The
  exact words per roof (for a dome `tracking` means following the telescope) are settled in step 3.
- A roof module that is not running or no longer listed shows as "unknown (N min ago)", not coloured, and so does a host
  that was not read for 10 min. The age of the value itself is not used: a module publishes on change, so a roof that
  has been parked for a day is fine (found on the phone, 2026-12-09).
- Cached with the card (`pyobs_hub_cache`), validated on load like the other parts.

## Steps

Each step is one PR and one release; the client hides the row until a site has both new versions.

- [ ] **1. pyobs-core:** the copy in `Comm.set_state`, `to_json`, `Module.control_state`, the `state` command,
  `pyobsd state`. Tests: every state dataclass in `pyobs.interfaces` round-trips through `to_json` and `json.dumps`
  (a generic test over all of them), filter, `MultiModule`, answer while the loop is blocked, a value that can't be
  serialized. Docs: the control socket section. Release.
- [ ] **2. pyobs-web-admin:** `api/state/` in both modes and for a remote host. Tests like those of `statuses`. Release.
- [ ] **3. pyobs-web-client:** roof row, parser with runtime validation, cache, e2e with a mocked `state/`. Closes #73.
  Release.
- [ ] **4. Rollout** on the four sites (only with Tim's go-ahead per host): pyobs-core on every host with a roof
  module, restart of the roof modules, web-admin update. Check on each site: `pyobsd state roof`, then the hub card.

## Risks

- **Serializing in `set_state` costs time on every publish.** Measured 2026-12-09: 4.5 µs for a `MotionState` (the
  first, hand-written version needed 6.9 µs), so even a module that publishes many times per second doesn't notice.
  Larger states (`WeatherState.readings`, `DataStackState`) are not measured.
- **Large states** (`WeatherState.readings`, `DataStackState`) go out whole unless filtered. No cap by decision 4; the
  hub always filters.
- **A module that never calls `set_state`** has nothing to report for that interface. `missing_published_state()`
  shows which; the enforcement plan (`2026-07-22-enforce-state-publishing.md`) should already cover the stateful ones.
- **Roof module not on a host with web-admin** (or not under pyobsd) gives no roof row for that site. Which host runs
  the roof module at each site is not checked.
- **Remote hosts:** a site web-admin that is a hub (MONET South, `Frontend`) needs the remote web-admin on 2.10 too.
- **Older pyobs-core** answers `state` with "Unknown command", which web-admin passes on as "no state" for that
  module, not as an error.

## Open questions

- MotionStatus to "open/closed" per roof type: is `parked` always closed, and what does a roof that is open but not
  "positioned" report? To be checked against the roof drivers at the four sites in step 3.
- Should `pyobsd status` show the roof state inline, or is `pyobsd state` enough?

## Not in this plan

- Per-device motion status (`MotionState.devices` filled by `MotionStatusMixin`).
- Writing anything over the socket.
- Other hub rows from `state` (telescope position, current exposure); possible later with the same endpoint.
