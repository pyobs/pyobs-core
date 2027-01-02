# Plans

Implementation plans, checklist-style. Newest at the bottom.

- [2026-07-19-pyobs_2_0_work_plan.md](2026-07-19-pyobs_2_0_work_plan.md) — pyobs 2.0 rollout.
  **implemented, closed** (Repos: pyobs-core, pyobs-gui)
- [2026-07-19-exception-handling.md](2026-07-19-exception-handling.md) — exception handling across
  the RPC boundary (reconstructed). **implemented, closed**
- [2026-07-19-icamera-iexposure.md](2026-07-19-icamera-iexposure.md) — decouple `ICamera`/
  `IExposure` (reconstructed). **implemented, closed**
- [2026-07-19-idatasequence.md](2026-07-19-idatasequence.md) — `IDataSequence` server-side counted
  sequences (reconstructed). **implemented, closed**
- [2026-07-19-image-trim.md](2026-07-19-image-trim.md) — unify TRIMSEC into `Image.trim()`
  (reconstructed). **implemented, closed**
- [2026-07-19-module-observer-location.md](2026-07-19-module-observer-location.md) — module
  observer-location capabilities (reconstructed). **implemented, closed**
- [2026-07-22-ejabberd-throughput-benchmarking.md](2026-07-22-ejabberd-throughput-benchmarking.md) —
  systematic ejabberd throughput/latency benchmarking. **closed, out of scope** (Repos: pyobs-brot)
- [2026-07-22-enforce-state-publishing.md](2026-07-22-enforce-state-publishing.md) — enforce state
  publishing for stateful interfaces. **implemented, closed** (Repos: pyobs-brot)
- [2026-07-22-state-freshness-max-age.md](2026-07-22-state-freshness-max-age.md) — `max_age` for
  `get_state()`/`wait_for_state()`. **implemented, closed**
- [2026-07-26-gui-interactive-login.md](2026-07-26-gui-interactive-login.md) — interactive
  login/settings dialog for pyobs-gui. **implemented, closed** (Repos: pyobs-core, pyobs-gui)
- [2026-07-27-gui-login-window.md](2026-07-27-gui-login-window.md) — pyobs-gui login window.
  **implemented, closed** (Repos: pyobs-gui, pyobs-core)
- [2026-07-29-gui-acl-aware-widget-gating.md](2026-07-29-gui-acl-aware-widget-gating.md) — ACL-aware
  widget gating. **implemented, closed** (Repos: pyobs-gui, pyobs-core)
- [2026-07-29-gui-iacquisition-widget.md](2026-07-29-gui-iacquisition-widget.md) — `IAcquisition`
  widget. **implemented, closed** (Repos: pyobs-gui, pyobs-core)
- [2026-07-29-gui-iautofocus-widget.md](2026-07-29-gui-iautofocus-widget.md) — `IAutoFocus` widget.
  **implemented, closed** (Repos: pyobs-gui, pyobs-core)
- [2026-07-29-gui-iautoguiding-widget.md](2026-07-29-gui-iautoguiding-widget.md) — `IAutoGuiding`
  widget. **implemented, closed** (Repos: pyobs-gui, pyobs-core)
- [2026-07-29-gui-navbar-shortcuts.md](2026-07-29-gui-navbar-shortcuts.md) — navbar keyboard
  shortcuts. **implemented, closed** (Repos: pyobs-gui)
- [2026-07-31-pipeline-step-error-control.md](2026-07-31-pipeline-step-error-control.md) — per-step
  error control in image-processing pipelines. **implemented**
- [2026-08-03-scheduler-event-loop-blocking.md](2026-08-03-scheduler-event-loop-blocking.md) — stop
  scheduler constraint/merit evaluation blocking the event loop. **implemented**
- [2026-08-04-event-role-advertising.md](2026-08-04-event-role-advertising.md) — advertise event
  send/subscribe role in disco#info. **implemented, closed** (Repos: pyobs-core, pyobs-web-client)
- [2026-08-04-httpfilecache-cors-token-auth.md](2026-08-04-httpfilecache-cors-token-auth.md) — CORS
  + token auth for `HttpFileCache`. **implemented, closed** (Repos: pyobs-core, pyobs-web-client)
- [2026-08-08-pyobs-pipeline.md](2026-08-08-pyobs-pipeline.md) — pyobs-pipeline. **implemented**
  (Repos: pyobs-pipeline)
- [2026-08-08-logevent-double-delivery-investigation.md](2026-08-08-logevent-double-delivery-investigation.md) —
  pyobs-gui receives every LogEvent twice. **implemented, closed 2026-08-20** — the fix the
  investigation called for (drop `add_interest()`) landed via PR #761 (explicit XEP-0060
  subscriptions); open threads recorded in the doc: why `srv-c`'s accounts specifically double-
  delivered, and rollout of #761 to production sites (operational) (Repos: pyobs-core,
  pyobs-monet)
- [2026-08-09-night-archive-io-hardening.md](2026-08-09-night-archive-io-hardening.md) — rename
  `Night` → `Reduction`, complete `LocalArchive` I/O. **implemented**
- [2026-08-15-log-loaded-pyobs-package-versions.md](2026-08-15-log-loaded-pyobs-package-versions.md) —
  log loaded pyobs-* package versions at module startup. **implemented**
- [2026-08-16-fits-header-fetch-timeout.md](2026-08-16-fits-header-fetch-timeout.md) — bound the
  FITS-header fetch so a dead peer can't stall the frame. **implemented, closed**
- [2026-08-15-pydantic-extra-validation.md](2026-08-15-pydantic-extra-validation.md) — make the
  pydantic config layer reject unknown keys. **implemented, closed** (merged as `e398117f`, #762;
  closed #755)
- [2026-08-05-scheduler-archive-prefetch-for-process-isolation.md](2026-08-05-scheduler-archive-prefetch-for-process-isolation.md) —
  split archive prefetch from CPU-bound merit evaluation. **steps 1-3 implemented 2026-08-06; step
  4 (`ProcessPoolExecutor` swap) dropped 2026-08-15, stress test showed no GIL contention at 6x
  scale. Closed, superseded by 2026-12-22-scheduler-process**
- [2026-08-09-object-kwarg-validation.md](2026-08-09-object-kwarg-validation.md) — surface
  unrecognized kwargs in `Object.__init__`. **implemented, closed 2026-08-19** (comm_cfg leak fixed
  at source, #773; fleet cleanup done; enforcement landed as #782, prerequisite was
  2026-08-18-cooperative-mixin-init.md)
- [2026-08-18-cooperative-mixin-init.md](2026-08-18-cooperative-mixin-init.md) — convert mixin
  `__init__` fan-out to cooperative `super()` chains across 10 repos, prerequisite for
  `Object.__init__` raise enforcement. **implemented, closed 2026-08-19**, all 10/10 repos merged,
  `pyobs-core` released as `v2.0.0.dev82` (Repos: pyobs-core, pyobs-alpaca, pyobs-brot, pyobs-fli,
  pyobs-gemini, pyobs-iagvt, pyobs-monet, pyobs-monti, pyobs-sbig, pyobs-zwoeaf)
- [2026-08-16-logevent-double-delivery-fix-discussion.md](2026-08-16-logevent-double-delivery-fix-discussion.md) —
  discussion notes: drop `add_interest()` to fix `srv-c` double-delivery, plus whether/how to get
  real interest-based event filtering. **closed** (actioned as ADR 0012 below)
- [2026-08-16-explicit-pubsub-event-subscriptions.md](2026-08-16-explicit-pubsub-event-subscriptions.md) —
  real interest-based event delivery via explicit XEP-0060 subscriptions, decoupled from
  presence. **implemented, closed** (merged 2026-08-16, PR #761; 9 integration tests + full 30/30
  XMPP suite passing). Rollout to production sites is a standalone operational step, not part of
  this plan's closure.
- [2026-08-20-backend-archive-marker-loss.md](2026-08-20-backend-archive-marker-loss.md) —
  stop gating backend-archive refreshes on the per-process `last_*_update` marker; re-fetch
  every poll and detect changes by content. **implemented, closed 2026-08-20** (PR #790,
  issue #789 closed; portal root cause fixed separately via #84, closing #83;
  Repos: pyobs-core, pyobs-portal)
- [2026-08-21-keycloak-idp-hint-login.md](2026-08-21-keycloak-idp-hint-login.md) — one-click IdP
  login via `kc_idp_hint`: `IDP_HINT` support in pyobs-auth + dual login buttons (hinted IdP vs.
  local Keycloak account) in the services' login pages. **implemented, closed 2026-08-23** — all
  four repos landed and pinned to `pyobs-auth>=2.0.0.dev9`; live browser E2E / SSO short-circuit /
  deployment env vars are operational follow-ups, not part of this plan's closure (Repos:
  pyobs-auth, pyobs-archive, pyobs-portal, pyobs-web-admin)
- [2026-08-20-imagewatcher-event-loop-blocking.md](2026-08-20-imagewatcher-event-loop-blocking.md) —
  stop `ImageWatcher._worker`'s FITS parse and `LocalFile` I/O from blocking the event loop.
  **implemented, closed 2026-08-23** (PR #798; MONET South incident, 2026-08-20)
- [2026-08-24-rename-robotic-backend-to-portal.md](2026-08-24-rename-robotic-backend-to-portal.md) —
  execute ADR 0013: rename `pyobs-robotic-backend` → `pyobs-portal` fleet-wide; in
  pyobs-core, `pyobs.robotic.storage.backend` → `.storage.portal`,
  `Backend*Archive` → `Portal*Archive`. **implemented, closed 2026-08-25** — code merged
  everywhere; pyobs-core `2.0.0.dev97` (contains the rename) published to PyPI; iagvt/monet
  pins bumped to it and pushed (`612d9e4`, `ab02dfc`) (Repos: pyobs-core, pyobs-portal,
  pyobs-auth, pyobs-archive, pyobs-web-admin, pyobs-iagvt, pyobs-monet)

- [2026-08-28-shared-authz-keycloak.md](2026-08-28-shared-authz-keycloak.md) — centralized
  authorization: Keycloak groups/roles become the source of truth; services gate on token claims
  instead of per-service `is_active` activation (design: `specs/design/shared-authz-keycloak.md`,
  ADR `0014`). **implemented, closed 2026-08-31** — verified released across the stack: pyobs-auth,
  pyobs-archive, pyobs-portal, pyobs-web-admin all on v2.1.0; live-verified on MONET/S web-admin
  (Repos: pyobs-auth, pyobs-archive, pyobs-portal, pyobs-web-admin)
- [2026-08-28-precreate-pubsub-nodes.md](2026-08-28-precreate-pubsub-nodes.md) — pre-create pubsub
  event nodes (not state — enforce-state-publishing already narrows that gap) at module startup
  so subscriptions can land before the first publish (XEP-0060 `create_node`); plus the #824 retry
  hardening (`_retry_delay` exponent clamp, stuck-key cleanup in both retry loops). **implemented,
  closed 2026-08-31** (`ea9fe7ef`) — `_retry_delay` now clamps `min(attempt, 60)` before
  exponentiation; on `develop`, not yet in a tagged release (Repos: pyobs-core)
- [2026-08-28-structuredconfig-widget.md](2026-08-28-structuredconfig-widget.md) — generic
  schema-driven `IStructuredConfig` form widget for pyobs-gui, auto-built from `ConfigSchema`.
  **implemented, closed** (pyobs-gui#154; Repos: pyobs-gui, pyobs-core)

## Not finished
- [2026-07-27-gui-widget-plugins-and-packaging.md](2026-07-27-gui-widget-plugins-and-packaging.md) —
  widget plugin mechanism + `pyside6-deploy` packaging. **abandoned 2026-09-14** — umbrella goal
  (`gui-standalone-binary.md`) rejected, real build came out several GB (Repos: pyobs-gui)
- [2026-07-29-gui-telescopewidget-layout.md](2026-07-29-gui-telescopewidget-layout.md) —
  `TelescopeWidget` width-floor investigation. **proposed** (Repos: pyobs-gui)
- [2026-08-11-basevideo-raw-frame-streaming.md](2026-08-11-basevideo-raw-frame-streaming.md) —
  raw-frame streaming endpoint in `BaseVideo`. **implemented, closed**
- [2026-08-11-camera-driver-gui-split.md](2026-08-11-camera-driver-gui-split.md) — driver/GUI split
  for all camera modules. **implemented, closed 2026-08-19** — all 8 repos' findings fixed
  (PRs #59/#66 qhyccd, #32 asi, #41 aravis, #71 sbig, #35 flipro, #19 v4l, #83 fli, #13 tis) and
  the missing gui apps built (fli #85, tis #14); real-hardware verification of the two new gui
  apps tracked separately (blocked on hardware access, no cameras available) (Repos: qhyccd, fli,
  tis, asi, aravis, sbig, flipro, v4l)
- [2026-08-11-core-tier-test-baseline-and-dependabot-automerge.md](2026-08-11-core-tier-test-baseline-and-dependabot-automerge.md) —
  baseline tests + grouped Dependabot auto-merge for core-tier repos. **implemented, closed
  2026-08-19** — tests/CI/pyrefly + grouped dependabot + branch protection across 13 repos, and
  the Dependabot auto-merge workflow (validated live on pyobs-alpaca#33). Closes #752
- [2026-08-12-shared-auth-keycloak.md](2026-08-12-shared-auth-keycloak.md) — `pyobs-auth` +
  Keycloak integration. **implemented, closed 2026-08-19** — `pyobs-auth` (`2.0.0.dev7`),
  `pyobs-archive` cutover (`2.0.0.dev8`), and `pyobs-portal` all landed/released; live
  Keycloak login + logout verified; observation-portal brokering (Section 0) tracked separately,
  Keycloak admin/deployment config only (Repos: pyobs-archive, pyobs-portal)
- [2026-08-19-archive-project-access-control.md](2026-08-19-archive-project-access-control.md) —
  show only images the logged-in user has access to, keyed on projects from
  `pyobs-portal`. **superseded, implemented** — see
  `pyobs-archive/specs/plans/2026-08-20-archive-project-access-control.md` for the current design
  (pyobs/pyobs-archive#42) (Repos: pyobs-archive, pyobs-portal, pyobs-core)
- [2026-08-21-basevideo-http-token-auth.md](2026-08-21-basevideo-http-token-auth.md) —
  shared-token auth + browser login page for `BaseVideo`'s HTTP endpoints (design:
  `specs/design/basevideo-http-auth.md`). **implemented, closed** (Repos: pyobs-core, pyobs-gui)
- [2026-08-24-script-field-interface-annotations.md](2026-08-24-script-field-interface-annotations.md) —
  tag `Script` module-name fields (`ImagingScript.camera`, etc.) with required `pyobs.interfaces`
  via `typing.Annotated`, for pyobs-portal's module dropdowns. **implemented, closed**
  (closed #808, PR #809)
- [2026-08-28-observation-portal-keycloak-auth.md](2026-08-28-observation-portal-keycloak-auth.md) —
  attach observation-portal (MONET fork) to OIDC via generic `mozilla-django-oidc` (no pyobs-auth
  dependency, upstream-submittable), config-gated via `OIDC_ENABLED`, additive next to local
  username/password auth; supersedes Section 0 (portal brokered behind Keycloak) of the
  2026-08-12 plan. **implemented, 2026-09-03** — deployed and running for MONET on branch
  `oidc-auth` (open PR #1, not yet merged to `main` by design) (Repos: observation-portal)
- [2026-09-01-morning-darks-match-science-exptimes.md](2026-09-01-morning-darks-match-science-exptimes.md) —
  robotic/archive side of dark-exptime matching: expose `EXPTIME` on the archive API, derive a
  night's distinct science exptimes, `DarkBiasScript` takes darks at those exptimes.
  **implemented** (issue #831, landed on `develop` 2026-09-01 via PR #840; reduction side is
  `2026-09-01-per-exptime-dark-masters.md`)
- [2026-09-01-per-exptime-dark-masters.md](2026-09-01-per-exptime-dark-masters.md) —
  reduction/pipeline side: per-exposure-time dark masters, strict exptime matching, reference
  master scales down only (ADR `0015`). **implemented** (issue #832, landed on `develop`
  2026-09-01 via PR #842; depends on `2026-09-01-morning-darks-match-science-exptimes.md`)
- [2026-09-02-polymorphic-model-dump-exclude-include.md](2026-09-02-polymorphic-model-dump-exclude-include.md) —
  `PolymorphicBaseModel`'s hand-rolled `model_serializer` silently ignores `exclude`/`include`/
  `by_alias`/`exclude_none`/`exclude_defaults`/`exclude_unset`; make it honor flat (non-nested)
  specs and raise `NotImplementedError` on anything nested rather than silently doing the wrong
  thing. **implemented, closed 2026-09-02** (issue #855; PR #857, merged `4baeb68e`; Repos:
  pyobs-core)
- [2026-09-01-instrument-capability-duration-estimates.md](2026-09-01-instrument-capability-duration-estimates.md) —
  feed pyobs-portal#133's instrument capability data (readout/filter-change/slew/dome-rotate
  times) into `Script.estimate_duration()` for `ImagingScript` and 4 other leaf scripts, via a new
  `TaskData.instrument_capabilities` field; wires the portal's script builder and
  `OnDemandScheduler` (not `AstroplanScheduler` — see plan's Non-goals). pyobs-portal-side
  implementation detail (cache helper, `last_instrument_update/` marker, `schema.py` wiring) is
  its own plan: `../../../pyobs-portal/specs/plans/2026-09-02-instrument-capability-estimate-duration-endpoint.md`.
  **implemented, closed 2026-09-03** (pyobs-core#864/#865/#867/#868, released as pyobs-core
  v2.4.0; pyobs-portal#144/#145; Repos: pyobs-core, pyobs-portal)
- [2026-09-01-scheduler-reschedule-on-portal-task-removal.md](2026-09-01-scheduler-reschedule-on-portal-task-removal.md) —
  drop `Scheduler._update_schedule()`'s "was it scheduled?" gate, which is unconditionally wrong
  for `PortalObservationArchive` (permanently empty cache by construction) and stalls
  rescheduling when a portal task is deactivated/deleted; plus mastermind self-heals an
  unresolvable *pending* observation by marking it canceled instead of looping forever (review on
  PR #852 caught and fixed a non-nullable-FK payload bug, a startup-race false-cancel, and scoped
  the self-heal off `get_current_observation()`). **implemented** (issue #847; PR #852; Repos:
  pyobs-core)
- [2026-09-01-scheduler-reschedule-on-project-and-task-changes.md](2026-09-01-scheduler-reschedule-on-project-and-task-changes.md) —
  `Scheduler._update_schedule()`'s change-detection is task-ID-only, so a project priority change
  or a same-ID task content change never triggers a reschedule; adds project/task content-diff
  (`model_dump()`-keyed, mirroring `PortalTaskArchive._update()`) plus a fix for an
  assignment-order bug that overwrites `self._projects` before it could ever be compared. Also
  dropped the schedule-membership guard for the new `changed` set, rebasing onto #852's removal
  of that same guard for `removed` (both silently discarded real changes against
  `PortalObservationArchive`'s permanently-empty schedule cache). **implemented** (issue #848; PR
  #854; Repos: pyobs-core; portal-side signal fix pyobs-portal#134)
- [2026-09-02-imagewatcher-relative-path-recursive.md](2026-09-02-imagewatcher-relative-path-recursive.md) —
  `ImageWatcher`: optional relative-path preservation (`flatten=False`) and recursive directory
  watching, needed so it can relocate a nested directory tree wholesale instead of flattening it.
  **implemented, merged, released** (PR #860, `v2.3.0`)
- [2026-09-03-package-versions-fits-header.md](2026-09-03-package-versions-fits-header.md) —
  record loaded pyobs-* package versions per module as `HIERARCH <MODULE> VERSION <PACKAGE>` FITS
  headers, reusing `loaded_pyobs_packages()` from #759 (design:
  `specs/design/package_versions_fits_header.md`). **implemented, closed** (#739, closed;
  `b197528c`)
- [2026-09-03-fits-header-audit-followthrough.md](2026-09-03-fits-header-audit-followthrough.md) —
  checklist from the #872 fleet-wide FITS header audit: new `FilterHeaderMixin`/
  `FocuserHeaderMixin` + several direct header additions in pyobs-core, plus per-driver header
  gaps across 15 sibling repos. **implemented, closed 2026-09-03** — all 16 repos released
  (pyobs-core 2.6.1, includes a patch for a `FilterHeaderMixin`/`FocuserHeaderMixin` abstract-
  method chaining bug found during rollout); two `pyobs-iagvt` items flagged as unverified against
  live hardware (Repos: pyobs-core, pyobs-qhyccd, pyobs-sbig, pyobs-asi, pyobs-fli, pyobs-flipro,
  pyobs-aravis, pyobs-tis, pyobs-zwoeaf, pyobs-zaber, pyobs-alpaca, pyobs-brot, pyobs-gemini,
  pyobs-iagvt, pyobs-monet, pyobs-monti)
- [2026-09-03-comm-unregister-event-task-cancellation.md](2026-09-03-comm-unregister-event-task-cancellation.md) —
  `Comm.unregister_event()` cancels already-scheduled handler tasks, closing the stale-widget race
  in `_send_event_to_module()`. **implemented** (issue #871; PR #876, merged `a9ed16fe`; GitHub
  issue stays open pending release to `main`)
- [2026-09-04-first-task-slew-rotate-distance.md](2026-09-04-first-task-slew-rotate-distance.md) —
  `DomeCapability.estimate_rotate_time_s()` (mirrors the telescope's mean-distance estimate) +
  `dome` field on `Pointing`/`Imaging`/`AutoFocusScript`, combined with telescope slew time via
  `max()`. Descoped from an original live-telescope-position design (see doc's History section)
  after review — no observed accuracy problem justified the added scheduler-threading risk.
  Plain-roof open/close time split out to #877. **implemented** (issue #858; Repos: pyobs-core)
- [2026-09-04-roof-open-close-capability.md](2026-09-04-roof-open-close-capability.md) — new
  `RoofCapability` model (pyobs-portal `instruments` app + pyobs-core mirror), `roof` field on
  `Pointing`/`Imaging`/`AutoFocusScript`, folded into the same `max()` first-task estimate. Real
  motivating fleet: MONET-N/S/MONTI are plain roofs, no rotating dome (`monet/pyobs-monet#3`).
  **implemented, pending PR merge** (issue #877; Repos: pyobs-core, pyobs-portal)
- [2026-09-04-camera-filterwheel-descriptive-fields.md](2026-09-04-camera-filterwheel-descriptive-fields.md)
  — `model`/`sensor_type` fields for reference data; `FilterWheelCapability.module_name` made
  required (was nullable but silently unreachable — dead-data bug); every capability model in
  `pyobs/robotic/instruments.py` switched to `extra="ignore"` so a portal ahead of a fleet site's
  pyobs-core release degrades gracefully instead of a hard parse failure (surfaced live: a
  running `mastermind` started erroring the moment the two new fields landed). **implemented,
  pending PR merge** (no issue; Repos: pyobs-core, pyobs-portal)
- [2026-09-10-mastermind-reschedule-on-late-skip.md](2026-09-10-mastermind-reschedule-on-late-skip.md)
  — new `TaskSkippedEvent` emitted by `Mastermind` when a task's start window is skipped as too
  late, and subscribed to by `Scheduler` so it recomputes; replaces the `first_late_start_warning`
  global bool with a per-observation gate. Event-vs-command decision recorded in
  [ADR 0019](../adrs/0019-task-skip-reschedule-via-fact-event.md). **implemented, merged to
  develop** (PR #897; issue #895; Repos: pyobs-core)
- [2026-09-13-per-exptime-darks-on-lco-sites.md](2026-09-13-per-exptime-darks-on-lco-sites.md) —
  general design for per-science-exptime darks on `LcoTaskArchive` + `AstroplanScheduler` sites: a
  DIRECT-scheduled `SCRIPT` request dispatches through the already-built `LcoTaskRunner` →
  `LcoScript` → `DarkBiasScript(match_science_exptimes=True)` chain, sidestepping
  `AstroplanScheduler`'s plan-once limitation entirely. No pyobs-core code change needed; per-site
  instantiation lives in that site's own repo. **accepted** — iag50cm's instantiation implemented
  in pyobs-iag50 (issue #896, closed; Repos: pyobs-core)
- [2026-09-14-struct-field-schemas.md](2026-09-14-struct-field-schemas.md) — publish struct field
  schemas (name/type/unit) in disco#info's `<types>` block, generalizing the existing `enum(Name)`
  treatment. **implemented, closed** (issue #898, closed)
- [2026-09-14-brot-settle-loop-staleness-and-resend.md](2026-09-14-brot-settle-loop-staleness-and-resend.md)
  — shared `wait_until_settled()` helper for BROT telescope/dome/roof settle loops: detects stalled
  telemetry (distinct from a genuinely stuck mount) and resends idempotent setpoint commands. Resend
  verified safe against the real PLC code but confirmed *not* to explain #61's actual symptom
  (genuine mount struggle / drive fault remains the likelier cause, still uninvestigated — no longer
  tracked by any issue since #61 closed). **implemented, closed** (issue pyobs-brot#61, closed;
  Repos: pyobs-brot, pybrotlib)
- [2026-09-14-forbidden-error-call-id-and-fault-encoding.md](2026-09-14-forbidden-error-call-id-and-fault-encoding.md)
  — stop special-casing ACL-denial `ForbiddenError`: widened `Module.execute()`'s existing try
  block to cover the ACL check so it gets `call_id`/logging/`_record_exception` like every other
  domain exception, and deleted `rpc.py`'s separate `except exc.ForbiddenError` branch so it flows
  through the normal `send_fault` path instead of a raw XEP-0009 `forbidden` IQ error; back-compat
  fallback paths (`xmppcomm.py`, `rpc.py`'s `_on_jabber_rpc_error`) upgraded to raise
  `ForbiddenError` with `call_id` instead of a generic `RemoteError`. **implemented, closed** —
  released in v2.8.9 (issue #899, closed; Repos: pyobs-core)
- [2026-09-17-imagewatcher-retry-hardening.md](2026-09-17-imagewatcher-retry-hardening.md) —
  `ImageWatcher._worker` retry rework: destination-write failures currently retry forever with no
  cap or alerting, while read/cleanup failures drop the file on the first error with no retry at
  all. Replaces both with one mechanism: bounded exponential backoff, a one-time `ERROR` log once a
  file's been failing longer than `error_after` (default 1800s since the 2026-09-18 follow-up;
  originally mandatory with no default, which broke every deployed config on upgrade), and
  internal (in-memory, not a `failed/` dir) failure-state tracking; failures are further split by
  exception type into terminal (never re-queued) vs. transient (retried). **implemented, closed**
  (`061d4f78`; no issue; Repos: pyobs-core)
- [2026-09-18-pushnotifier-per-user-preferences.md](2026-09-18-pushnotifier-per-user-preferences.md) —
  per-user push-notification type preferences in `PushNotifier`: opt in/out of the three shipped
  kinds (module `ERROR`, log `ERROR`, log `CRITICAL`) via `IPushNotifications.get_push_preferences`
  / `set_push_preferences` + `PushNotificationType` enum (and `register_device` renamed
  `register_push_device`), enforced at send time (all-on default, backward compatible;
  storage restructured with a read-time migration). **implemented, uncommitted** (2026-09-18;
  pyobs-web-client#57; pyobs-core#902; Repos: pyobs-core)
- [2026-09-23-pushnotifier-payload-size-cap.md](2026-09-23-pushnotifier-payload-size-cap.md) —
  harden `PushNotifier` against the MONET/S outage: cap log-event bodies to FCM's 4 KB message
  limit (reduce to "first non-empty line — last non-empty line" + byte-cap on a UTF-8 boundary),
  skip the notifier's own log events, log one aggregated failure per alert instead of one per
  device token, set `httpTimeout` so a hung send finishes inside the wait window, and prune
  unregistered tokens. **implemented, uncommitted** (2026-09-23; 12 new tests, 48 passing; Repos:
  pyobs-core)
- [2026-09-27-data-pipeline-stack-reset.md](2026-09-27-data-pipeline-stack-reset.md):
  `IResettable`, `IDataPipeline`, `IDataStack` in `BaseCamera`/`BaseVideo`. **implemented
  (pyobs-core, phases 1-7); phase 8 (opening driver issues) waits on Tim's go-ahead after
  merge/release** (2026-09-27; Repos: pyobs-core, driver plugins)
- [2026-09-29-basevideo-frame-buffer-redesign.md](2026-09-29-basevideo-frame-buffer-redesign.md):
  `BaseVideo` frame buffer + `frames()` driver contract, grab path, raw-stream extensions, stream
  guiding, selectable live view. **in progress: pyobs-core phases merged (PR #926); drivers, clients open**
  (2026-09-29; #924, #925; Repos: pyobs-core, pyobs-gui, pyobs-web-client, driver plugins)
- [2026-10-12-string-task-ids-and-empty-scheduler-run.md](2026-10-12-string-task-ids-and-empty-scheduler-run.md):
  string portal task ids break a `%d` log line, `FollowMerit`/`ObservationList.filter`, and an empty
  task list crashes `find_next_best_task`. **implemented** (2026-10-12; #952 items 1-2, #953; Repos: pyobs-core)
- [2026-10-12-disco-info-failure-handling.md](2026-10-12-disco-info-failure-handling.md):
  a failed disco#info is treated as "no interfaces": peer stays invisible, event subscriptions are
  skipped for good, an empty proxy is cached; also log events dropped as too old. **implemented**
  (2026-10-12; #952 items 3, 5, 6; Repos: pyobs-core)
- [2026-10-12-derived-events-for-module-event-classes.md](2026-10-12-derived-events-for-module-event-classes.md):
  `Event` subclasses outside `pyobs.events` get no handler on any transport and are dropped by
  `EventFactory` over XMPP; add an `Event` registry via `__init_subclass__`. **implemented**
  (2026-10-12; #952 item 4; Repos: pyobs-core)
- [2026-10-12-exception-types-across-the-wire.md](2026-10-12-exception-types-across-the-wire.md):
  module-specific `PyobsError` types arrive as `UnclassifiedError` on callers that never imported
  them; add a `<bases>` ancestor fallback to RPC faults, document it, then decide on the three
  errors it doesn't fix. **implemented** (step 3 as 3B) (2026-10-12; #952 item 8; Repos: pyobs-core)
- [2026-10-12-state-subscriber-reads-old-item-after-restart.md](2026-10-12-state-subscriber-reads-old-item-after-restart.md):
  historical investigation of a reported stale state item after restart; logged v2.16.1
  retest received the restarted process's latest item. **withdrawn by reporter, no code change**
  (2026-10-15; #952 item 7; Repos: pyobs-core)
- [2026-10-13-fits-header-constraints-and-priorities.md](2026-10-13-fits-header-constraints-and-priorities.md):
  the mastermind writes the task's constraints, task priority and project priority as
  `HIERARCH REQ ...` cards; each constraint class declares its own cards. **implemented**
  (2026-10-13; #962 parts 6, 7, 9; no-limit solar-bound follow-up included in v2.16.1 (PR #974); Repos: pyobs-core)
- [2026-10-13-fits-header-scheduler-merit.md](2026-10-13-fits-header-scheduler-merit.md):
  the portal stores `Observation.priority` (the scheduler's plan-time ranking value) and the
  mastermind writes it as `HIERARCH REQ MERIT`. **implemented** (2026-10-13; #962 part 8; core v2.15.0, portal v2.6.0;
  Repos: pyobs-core, pyobs-portal)
- [2026-10-13-moon-illumination-below-horizon.md](2026-10-13-moon-illumination-below-horizon.md):
  ignore `MoonIlluminationConstraint` below 0 degrees Moon altitude, matching astroplan;
  cache Moon AltAz and cover the horizon boundary and scheduler parity. **implemented, v2.16.0 (PR #968)**
  (2026-10-13; #954; pyobs-core)
- [2026-10-13-follow-merit-observing-night.md](2026-10-13-follow-merit-observing-night.md):
  fix #967 with consistent observing periods for nighttime and solar daytime operation;
  preserve prefetch/freeze and standalone use. **implemented, v2.16.0 (PR #969)**
  (2026-10-13; pyobs-core)
- [2026-10-14-solar-reset-search-window.md](2026-10-14-solar-reset-search-window.md):
  preserve a valid daily reset when Astroplan's follow-up search returns masked;
  cover northern seasonal sunrise/sunset drift and retain period validation.
  **implemented, v2.16.1 (PR #975)** (2026-10-14; #972; pyobs-core)

- [2026-10-14-basetelescope-fits-namespaces.md](2026-10-14-basetelescope-fits-namespaces.md):
  move provider namespace support into `BaseTelescope` and preserve the dummy focus contribution
  with matching namespace context. **implemented; PR #977** (2026-10-14; related #971; Repos: pyobs-core).
  Camera provider selection remains separate.

- [2026-10-14-fits-header-provider-allowlist.md](2026-10-14-fits-header-provider-allowlist.md):
  optional camera `fits_header_modules` selection for before/after remote FITS providers;
  preserve broadcast by default and support an empty selection. **implemented; PR #977**
  (2026-10-14; #971; Repos: pyobs-core).
- [2026-10-14-typed-config-choices.md](2026-10-14-typed-config-choices.md) — **implemented; core v2.18.0, GUI/portal v2.7.0 released; provider/deployment rollout pending**. Typed structured-config choices, shared label metadata,
  transport compatibility and coordinated core/GUI/portal rollout (pyobs-gui#211).
- [2026-10-15-basetelescope-radec-geometry-headers.md](2026-10-15-basetelescope-radec-geometry-headers.md) —
  derive telescope geometry FITS cards from RA/Dec, time and site independently of
  `IPointingAltAz`, retaining interface-gated state publication. **implemented; merged PR #998, not yet released** (#973; Repos: pyobs-core).

- [2026-10-15-night-obs-stable-local-date.md](2026-10-15-night-obs-stable-local-date.md) —
  keep `Time.night_obs()` stable from local civil noon to noon and use the sunset's
  local date, preventing mid-night `DAY-OBS`/cached-counter flips and repeated frame
  names. **implemented, merged PR #999; issue #995 closed; release and deployment pending** (Repos: pyobs-core).

- [2026-10-15-expected-pointing-fault-escalation.md](2026-10-15-expected-pointing-fault-escalation.md) —
  exclude expected pointing-limit faults from broad remote-error escalation while
  preserving explicit domain handlers and genuine failure thresholds. **implemented; merged PR #1000, not yet released**
  (#959; Repos: pyobs-core).

- [2026-10-15-portal-issue-169.md](2026-10-15-portal-issue-169.md) —
  complete plain-machine setup, packaging, bounded task/project priorities and
  explicit pending-observation cancellation. **proposed; not implemented**
  (pyobs-portal#169; Repos: pyobs-portal, pyobs-core contract verification).

- [2026-10-17-vfs-unknown-root-error.md](2026-10-17-vfs-unknown-root-error.md):
  `UnknownRootError(ValueError)` with `root`/`path` from every `VirtualFileSystem` entry point,
  replacing the message-only `ValueError` and the bare `KeyError`; pyobs-gui switches to the type
  after release. **implemented in core** (v2.19.0, #941; pyobs-gui switch open in pyobs-gui#223;
  Repos: pyobs-core, pyobs-gui).

- [2026-10-16-brot-fleet-inventory.md](2026-10-16-brot-fleet-inventory.md) — repository-backed
  inventory of the three BROT telescope deployments (MONET/N, MONET/S, IAG50) and their
  controllers, input to the initialization-completion plan. **reference** (Repos: pyobs-core,
  pyobs-brot, BROTLib, MONETcommon, IAG50cm)
- [2026-10-16-brot-initialization-completion.md](2026-10-16-brot-initialization-completion.md) —
  BROT `READY_STATE` 1.0 only after full startup (new 0.8 calibrating state, `-2.0` for aborted
  startup); PLC implemented, pyobs-brot hardened, hardware acceptance open. **implemented, not
  deployed** (pyobs-brot#91, BROTLib#68, MONETcommon#70, IAG50cm#104; Repos: pyobs-core,
  pyobs-brot, pybrotlib, BROTLib, MONETcommon, IAG50cm)
- [2026-10-27-filewritten-event.md](2026-10-27-filewritten-event.md): new `FileWrittenEvent`
  (VFS filename only) sent by `ImageWriter` after a successful write and by `ImageWatcher` once
  per destination; send errors only logged. **implemented** (Repos: pyobs-core)
- [2026-10-29-newdataevent.md](2026-10-29-newdataevent.md): generic `NewDataEvent` as base of
  `NewImageEvent`/`NewSpectrumEvent` (no `data_type`), plus `BaseSpectrograph` event registration
  fix; `BaseData` base class decided after step (a). **proposed** (Repos: pyobs-core, pyobs-gui, pyobs-iagvt)
- [2026-11-02-mastermind-allowed-overrun.md](2026-11-02-mastermind-allowed-overrun.md): abort tasks running more
  than `allowed_overrun` past their window again (#1022); `ABORTED` state, `None` disables. **implemented**
  (Repos: pyobs-core)
- [2026-11-02-basetelescope-altitude-watch.md](2026-11-02-basetelescope-altitude-watch.md): enforce
  `min_altitude` while tracking via a `BaseTelescope` background watch and `altitude_action`
  (stop/park/none). **implemented** (Repos: pyobs-core)
- [2026-11-02-init-aborted-error.md](2026-11-02-init-aborted-error.md): `InitAbortedError` so a deliberately
  aborted `init()` no longer counts towards `MotionError` escalation (#1031). **implemented in core**
  (Repos: pyobs-core, pyobs-brot)
- [2026-11-02-init-refused-error.md](2026-11-02-init-refused-error.md): `InitRefusedError` so an `init()` refused on a
  precondition (e.g. bad weather) no longer counts towards `MotionError` escalation (#1034). **implemented in
  core** (Repos: pyobs-core, pyobs-brot)
- [2026-11-11-shared-cooling-ramp.md](2026-11-11-shared-cooling-ramp.md): shared `CoolingRamp` planner and
  `CoolingRampMixin` that ramp the cooling setpoint at a configurable degC/min (warm-up priority),
  `CoolingState.target`/`ramping`, adoption by asi/sbig/fli/flipro/qhyccd and local camera GUIs (#1066).
  **core implemented**, drivers and GUIs proposed (Repos: pyobs-core, pyobs-asi, pyobs-sbig, pyobs-fli,
  pyobs-flipro, pyobs-qhyccd, pyobs-gui)
- [2026-11-25-pyobsd-systemd-mode.md](2026-11-25-pyobsd-systemd-mode.md): optional `mode: systemd` for pyobsd
  that runs modules as `pyobs@<module>` systemd system units as the pyobs user (start on boot, restart on
  failure, stderr in the journal), boot state from the `_` filename prefix via a generator, start/stop for the
  pyobs user via polkit (ADR 0020); web-admin calls `pyobsd` in that mode. PID-file mode unchanged. Also fixes
  the 5 s SIGKILL that cuts camera warm-up on stop (both modes). **implemented** (pyobs-core 2.30.0/2.30.1,
  pyobs-web-admin 2.5.0, see its `specs/plans/2026-11-26-pyobsd-systemd-mode.md`) (Repos: pyobs-core,
  pyobs-web-admin)
- [2026-11-30-icloudcover.md](2026-11-30-icloudcover.md) — `ICloudCover` interface in core and its
  implementation in `pyobs-allsky-cloudcover`; drops the HTTP server and the field evaluators. **steps 1 to 8 done**
  (design: `design/icloudcover.md`; Repos: pyobs-core, pyobs-allsky-cloudcover)
- [2026-12-01-newbitmapevent.md](2026-12-01-newbitmapevent.md) — `NewBitmapEvent` for JPEG/PNG/TIFF from
  `ImageWatcherCamera` (pass-through, `obs_time` in the event), `parse_time` into core, cloudcover drops
  `DirectoryWatcher`, SAAO migration. **steps 1 to 5 done, step 6 configs ready (install pending)** (design: `design/newbitmapevent.md`; Repos: pyobs-core, pyobs-allsky-cloudcover, pyobs-gui)
- [2026-12-01-influx-buffered-publisher.md](2026-12-01-influx-buffered-publisher.md) — `InfluxPublisher` and
  `BufferedPublisher` in core (`time=` as point time), `pyobs.utils.publisher` importable without pandas,
  cloudcover's `measurement_log` replaced by a `publisher` option. **done** (core 2.36.0, cloudcover 2.0.0; manual outage check open) (Repos: pyobs-core,
  pyobs-allsky-cloudcover, pytel-dev)
- [2026-12-03-module-control-socket.md](2026-12-03-module-control-socket.md): control socket for modules (`status`,
  `stop`, `restart`, `log_level`, `stacks`), restart in the same process, cooled cameras stay cold. **steps 1 to 4 implemented** (Repos:
  pyobs-core, pyobs-qhyccd, pyobs-asi, pyobs-fli, pyobs-flipro, pyobs-sbig)
- [2026-12-09-module-state-via-control-socket.md](2026-12-09-module-state-via-control-socket.md): control socket command
  `state` with the last published state per interface, `pyobsd state`, web-admin `api/state/`, roof row on the hub
  card. **proposed** (Repos: pyobs-core, pyobs-web-admin, pyobs-web-client)
- [2026-12-18-flatfielder-improvements.md](2026-12-18-flatfielder-improvements.md): FlatFielder exposure time tracking
  (callback data, saturation, model feedforward, adaptive sleep, publish only good flats, `functions` as
  capabilities of `IFlatField`), pyobs-core#1201. **proposed** (Repos: pyobs-core, pyobs-monet, pyobs-portal)
- [2026-12-20-scheduler-start-after-running-observation.md](2026-12-20-scheduler-start-after-running-observation.md):
  scheduler start must be after the running observation's end and never in the past (inverted comparison in
  `_schedule_worker`, latest-ending in_progress in portal/memory/filesystem backends). **implemented**
  (Repos: pyobs-core)
- [2026-12-20-mastermind-abort-state.md](2026-12-20-mastermind-abort-state.md): Mastermind writes ABORTED for the
  running observation on shutdown (from `close()`, before the archive closes) and aborts stale `in_progress`
  observations at startup. **proposed** (Repos: pyobs-core)
- [2026-12-20-reduction-store-uncertainty-and-mask.md](2026-12-20-reduction-store-uncertainty-and-mask.md): `Reduction`
  flags `store_uncertainty` and `store_mask`; by default `UNCERT`/`MASK` are stripped from all stored masters and
  calibrated frames (HTTP 413 on the archive upload). **implemented** (Repos: pyobs-core)
- [2026-12-20-archive-frame-valid-flag.md](2026-12-20-archive-frame-valid-flag.md): `valid` and `invalid_reason`
  on archive frames; invalid frames are hidden from the list API by default, so old clients skip them too.
  **phase 1 implemented** (Repos: pyobs-archive, pyobs-core, pyobs-pipeline)
- [2026-12-21-derotator-irotation.md](2026-12-21-derotator-irotation.md): `IRotation` semantics and
  `RotationState.position`, `BrotAltAzDerotatorTelescope`, Gemini fixes. **implemented, MONET configs and on-sky check open** (Repos: pyobs-core,
  pyobs-brot, pyobs-gemini)
- [2026-12-22-scheduler-process.md](2026-12-22-scheduler-process.md): run `OnDemandScheduler` in its own process, with a
  helper shared with `AstroplanScheduler`, since its thread starves the event loop of the GIL. **implemented,
  released in 2.53.0**
  (Repos: pyobs-core)
- [2026-12-26-auto-check-raw-calibs.md](2026-12-26-auto-check-raw-calibs.md): phase 2 of the archive `valid` flag:
  `Reduction` checks the level of raw bias, dark and flat frames, drops outliers and sets them invalid in the archive.
  **proposed** (Repos: pyobs-core, pyobs-pipeline)
- [2026-12-26-calib-history-checks.md](2026-12-26-calib-history-checks.md): phase 3 of the archive `valid` flag: compare the
  level of master biases and darks with other nights, replay tool for flats, and distinct names for dark masters of
  different exposure times. **proposed** (Repos: pyobs-core, pyobs-pipeline, pyobs-archive)
- [2026-12-27-latest-image-server.md](2026-12-27-latest-image-server.md): `LatestImageServer`, a module that serves the
  latest image of a camera as JPEG via HTTP, first for the site overview in pyobs-web-client (#1275). **phase 1 implemented, not released**
  (Repos: pyobs-core)
- [2027-01-02-cooling-monitor-mixin.md](2027-01-02-cooling-monitor-mixin.md): `CoolingMonitorMixin` for all cooled cameras: warns
  if the cooler runs at its limit or the sensor is off its setpoint, with optional logging to InfluxDB. **proposed**
  (Repos: pyobs-core, pyobs-flipro, pyobs-sbig, pyobs-fli, pyobs-asi, pyobs-qhyccd)
