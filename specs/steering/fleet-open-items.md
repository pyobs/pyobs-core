# Fleet open items: open issues and plans across the pyobs fleet

Status: standing snapshot: GitHub issues and fleet plan entries checked 2026-12-04.

<details>
<summary>Changelog (most recent first)</summary>

- **2026-12-04** (releases): pyobs-core v2.38.0 (`53283d19`: #1166 script cleanup,
  `Comm.wait_for_capabilities()`) and pyobs-gui v2.10.1 (`72530539`: macOS notifications reported
  as unsupported, PR #278) released and on PyPI. #226 and #193 stay listed. Nothing deployed,
  nothing else re-queried. Table 15.
- **2026-12-04** (evening re-check): re-queried open issues and latest releases of the 25 public
  repos: 18 GitHub-open, 15 listed (brot #91 and portal #173 excluded as before),
  no new issues and no new releases since the entries below. Core PR #1168
  (`Comm.wait_for_capabilities()`, `f5430b08`) merged to `develop`, no open item attached. Updated
  the desktop notification plan line for pyobs-gui PR #278. No reply yet on core #915 or gui #226.
  Plans were only re-checked for what changed on `develop` since midday. Table 15.
- **2026-12-04** (gui #226): pyobs-gui PR #278 merged to `develop` (`a1c0e2be`), CI ruff and
  pyrefly passed. #226 and #193 stay listed, macOS still doesn't work. Nothing else re-queried.
  Table 15.
- **2026-12-04** (#1166): PR #1167 merged to `develop` (`01b34657`), CI pytest, ruff and pyrefly
  passed. Removed #1166; the issue is closed with a comment naming the PR (not released yet).
  Nothing else re-queried. Table 15.
- **2026-12-04** (later): filed pyobs-core #1166 (imaging scripts skip cleanup on cancellation,
  follow-up to #1022) and pyobs-archive #91 (loading box on refresh, reported on #74 after closing).
  Replied on core #915 and pyobs-gui #226. Nothing else re-queried. Table 16.
- **2026-12-04** (refresh): queried all 25 public, non-archived repos (the private
  `pyobs-dashboard-utils` is out of scope) and checked plans on `origin/develop` after a fetch.
  16 GitHub-open issues, 14 listed. Added pyobs-allsky-cloudcover #16. Closed as fixed and
  released, each with a comment: pyobs-asi #79 and #80 (filed and fixed 2026-11-16, PR #81,
  `63c1815`, v2.4.0) and pyobs-portal #198 (`7a8f24b`, v2.8.0). Excluded although still open:
  pyobs-brot #91 and portal #173, as before. Updated the notes for core #915 (reporter's reply of 2026-10-08) and gui #193/#226
  (macOS 26 test of 2026-10-18). Added plans: init errors, shared cooling ramp, pyobsd systemd
  mode, `ICloudCover`, `NewBitmapEvent`, buffered Influx publisher, module control socket
  (core and web-admin). Removed the finished gui settings-dialog line. BROT initialization: the PLC
  issues (BROTLib #68, MONETcommon #70, IAG50cm #104) closed 2026-11-06. Stale statuses, not
  edited here: core plans index says `NewDataEvent` is proposed (plan: steps implemented); init
  error plans say brot not released (it is, v2.5.0/v2.6.0); cooling ramp plan and index say
  drivers proposed (merged and released); control socket step 5 box for pyobs-qhyccd is unticked
  (code in v2.4.0); `NewBitmapEvent` step 7 is unticked (cloudcover v2.0.2 has the support);
  portal restricted-users index says unreleased; cloudcover #16 still lists the stable release.
  Earlier-noted pyobs-flipro and portal instrument-config statuses are still stale. Not
  re-checked: hardware and deployment state, GitLab repos, open pull requests, BROTLib release
  tags. Table 14.
- **2026-10-17** (third skill run): re-queried all 26 live GitHub repos and `develop` commits since
  2026-10-17 in the local checkouts. Removed pyobs-brot #91: Python side released in brot v2.4.3
  (`b1f24f1`, `init()` joins a running startup and fails on an aborted one; on `main`, v2.4.2 had
  the status mapping), and the PLC side is merged to `develop` in BROTLib (PR #69), MONETcommon
  (PR #71) and IAG50cm (PR #105). The issue stays GitHub-open; deployment and hardware acceptance
  are tracked in the plan line below. Added pyobs-gui #226, #227 and #228 (filed today, the
  consolidated desktop-notification checks): they overlap #192 to #196, which are still open, so
  the table lists both sets until Tim closes one. pyobs-gui PR #223 merged (`11dd5a0`), released in
  v2.8.0 (`main`), so the settings-dialog line lost its open item; v2.8.1 is the latest tag. The
  web-client live-view plan (`0185962`) and the aravis frames plan (`a4b7b0c`) now say implemented
  on `develop`, lines adjusted. Portal #173 stays excluded as before; no portal commits since. No
  issues closed or filed. Not re-checked: sibling plan checklists against code, hardware and
  deployment state, BROTLib release tags. Table 13.
- **2026-10-17** (later, skill run): re-queried all 26 live GitHub repos (25 public plus the
  private `pyobs-dashboard-utils`, out of scope) and `develop` commits since 2026-10-16 in the local
  checkouts. Removed core #941: `UnknownRootError` landed in PR #1002 (`4ef39c19`) and is released
  in v2.19.0 (ancestor of `main`), so the issue is closed with a comment naming both. The pyobs-gui
  switch from the message match to the type is open as PR #223 (not merged, needs core v2.19.0
  as floor), tracked in the settings-dialog line below. Filed pyobs-gui #224 for that follow-up,
  then closed it as not planned within minutes: my check for existing issues missed that #223 is a
  PR. Dropped `basevideo-live-view.md` from the design list: its status now says implemented
  (`c011f93b`); the remaining zoom and crop work is #198 and the web-client plan. Updated the
  pyobs-aravis line: the plan header, index and changelog were corrected (aravis `a4b7b0c`, pushed),
  and the plan now records that settings changes no longer restart acquisition (v2.1.2). No other
  issue was added, changed or fixed; portal #173 stays excluded as in the entry below. Stale plan
  statuses: the three found were fixed afterwards (core plan index entry for
  `2026-10-17-vfs-unknown-root-error.md`, `guiding-raw-stream.md` released in v2.13.0). The pyobs-gui
  settings-dialog plan, design and index say implemented only in uncommitted edits in the local
  pyobs-gui checkout (together with the PR #223 work), so on `develop` they still say proposed. Not re-checked: sibling plan checklists against code, hardware and deployment state. Table 11.
- **2026-10-17** (fleet refresh): queried all 25 public, non-archived repos directly (the
  private `pyobs-dashboard-utils` is out of scope; tiers cross-check shows no missing repo) and
  commits on `develop` since 2026-10-16. Removed archive #78: closed, fix `8194b1a`
  released in v2.1.5; the follow-up tests and changelog entry are in archive PR #81 (open, not
  merged). Added pyobs-brot #91 (filed 2026-10-16): the Python status mapping landed in PR #92
  (`2814b08`, `938f8e3`, brot v2.4.2) and the BROTLib contract in PR #69, but the early-online
  behaviour is fixed in the PLC controllers, whose implementation issues are still open, so the row
  stays. Closed 13 issues that were GitHub-open only pending release, each with a comment naming
  the commit and tag (all tags are ancestors of `main`): core #959 (`8d2883c8`, v2.18.1), #971
  (`28ea2853`, v2.18.0), #973 (`ad4d7344`, v2.18.1); GUI #168 (`327f849`), #182 (`767c8a0`), #185
  (`19b45ac`), #186 (`327f849`), all v2.6.0, and #197 (`80e669e`, v2.7.1); brot #83 (`65e439d`,
  v2.3.0), #85 (`bbb4474`, v2.4.0); portal #169 (`1e62ce2`, v2.7.1; all six findings checked
  against the v2.7.1 tree); pipeline #24 (`b29fd86`, v2.2.6; PR #25 chose red instead of the
  proposed blue); web-client #58 (`d723040`, v0.14.0). Kept portal #173 open: only the choice-label
  part is clearly covered by PR #181, the string-versus-number and capitalisation points were not
  verified. Added the BROT initialization plan (core) and the brot client validation plan.
  Stale plan statuses, not edited here: the portal #169 plan still says proposed (released in
  portal v2.7.1); the #998, #999 and #1000 plans say not yet released (all in core v2.18.1); the BROT
  initialization plan header says no implementation although the Python part is released. Not
  re-checked: PLC controller source and firmware (only issue and PR state of the BROTLib
  repos), hardware and deployment state, discussions, sibling plan checklists against code
  (their repos only gained version bumps since 2026-10-16). Table 12.

- **2026-10-16** (restore completed-item removals): corrected the scope-cleanup revert,
  which accidentally restored Archive #74, Portal #169, Pipeline #24 and GUI #197.
  Archive #74 is closed; the other implementations merged in Portal PR #183,
  Pipeline PR #25 and GUI PR #221. Removed the completed portal plan entry and
  GUI icon follow-up again. Windows verification #192 remains open. Table 12.

- **2026-10-15** (scope correction): keep this list limited to public repositories.
  Removed out-of-scope project links and deployment notes; preserved public issue history.
  Visibility check confirms 25 active public repositories; unresolved issue count remains 16.

- **2026-10-15** (latest fleet refresh): queried all 26 active GitHub repos directly: 27
  GitHub-open issues, 16 unresolved items. Removed core #959 after PR #1000 merged to
  `develop` (not released); #995 is already closed after PR #999 and stays absent. Added
  Pipeline #24 (blue app icon/favicons) and the proposed portal #169 implementation plan.
  Eleven GitHub-open issues remain excluded as implemented: core #959/#971/#973, portal
  #173, BROT #83/#85, GUI #168/#182/#185/#186 and web-client #58. Existing user edits to
  the plan index and the new portal plan were preserved. No GitHub issues were changed;
  release/deployment verification was not performed. Table remains 16.

- **2026-10-15** (#995): merged core PR #999 (`150c785e`) after all required CI
  passed and closed issue #995. Removed the issue and completed implementation plan
  from open items; release/deployment and historical-data review remain in the plan.
  Table 16 (down from 17); other repositories were not re-queried.

- **2026-10-15** (post-release refresh): queried all 26 active GitHub repos again: 27 open
  issues, 17 unresolved items. Core #973 is implemented in merged PR #998 and is removed
  from the table (not yet released). GUI #211 is closed. Alpaca #54 and BROT #87 are closed
  after v2.0.4/v2.4.1; #952 is closed after withdrawal. No new issue reports or comments
  changed the remaining rows. Ten GitHub-open issues are intentionally excluded because
  their code is merged/released: core #971/#973, portal #173, BROT #83/#85, GUI
  #168/#182/#185/#186 and web-client #58. Provider/deployment verification remains below.
  No GitHub issues or deployments were changed during this refresh. Table 17.

- **2026-10-15** (driver FITS routing): merged Alpaca PR #55 and BROT PR #88 after pytest,
  Ruff and pyrefly passed. Released Alpaca v2.0.4 (release PR #57) and BROT v2.4.1 (release
  PR #90), with release CI passing. Removed Alpaca #54 and BROT #87 from open items; both
  closed automatically on the release merges. Table 18; GitHub-open total now 28 relative
  to the last snapshot. No live hardware verification was performed.

- **2026-10-15** (#952): closed on GitHub after the reporter withdrew item 7; items 1–6
  and 8 were released in v2.15.0. Already absent from the unresolved-items table, which remains 20.
  GitHub-open total is now 30 (down from the refresh snapshot's 31).

- **2026-10-15** (fleet refresh): queried all 26 active GitHub repos directly: 31 GitHub-open
  issues, 20 listed unresolved items. Added core #995 (DAY-OBS/frame-number reset and repeated
  filenames) and archive #78 (linked UTC windows interpreted in the browser's local timezone).
  Removed core #952: the reporter withdrew item 7 after a logged v2.16.1 reproduction attempt;
  its other items shipped in v2.15.0. Core #971 remains excluded: PR #977 implemented both
  provider selection and telescope namespace filtering. Typed-choice issues GUI #211 / portal
  #173 are implemented in merged PRs #218 / #181 (shared core #996); track remaining rollout
  and provider metadata verification below, not as unfinished application code. Core v2.18.0
  and GUI/portal v2.7.0 are released; provider/deployment rollout remains. The seven previously
  excluded released issues (BROT #83/#85, GUI #168/#182/#185/#186, web-client #58) remain excluded.
  Reviewed public plan headers and recent public spec commits. Driver namespace PRs
  Alpaca #55 and BROT #88 remained open at this check. No GitHub issues or deployments
  were changed. Table 20.

- **2026-10-14** (#972 / v2.16.1): PR #975 merged to `develop` (`a9b4df9f`), CI pytest,
  Ruff and pyrefly passed. Removed #972 and its plan from open items. Patch release v2.16.1
  includes this solar-reset regression fix and #962's no-limit FITS-bound omission. Table 18.

- **2026-10-14** (#972 planning): Astra wrote the solar-reset search-window plan after local
  reproduction and exploratory validation. Covers night/day operation and missing/ambiguous
  event errors; production implementation remains open. Table remains 19.

- **2026-10-14** (#962 follow-up): PR #974 merged to `develop` (`a60e8ccb`), with pytest,
  Ruff and pyrefly passing. Removed #962 and its follow-up plan from open items; the solar
  no-limit bound omission is not released yet. Table 19.

- **2026-10-14** (GitHub refresh): queried all 26 non-archived fleet repos directly: 27 open
  issues, of which 20 need implementation or investigation. Added external core #971 (FITS
  header requests on a shared bus), #972 (v2.16.0 solar-reset lookup regression) and #973
  (measured geometry cards missing on RA/Dec-only telescopes). Re-added #962 for the reporter's
  new request to omit no-limit constraint defaults; its original implementation is released
  and real-run priority/merit cards are confirmed. #954 and #967 are closed after v2.16.0.
  Seven other GitHub-open issues remain excluded because their implementation is released:
  BROT #83/#85, GUI #168/#182/#185/#186 and web-client #58. No GitHub issues were changed.
  Local plan inventories and GitLab trackers were not refreshed. Table 20.

- **2026-10-13** (pyobs-core v2.16.0): release includes #954 (Moon illumination below the
  horizon) and #967 (observing periods for nighttime and solar scheduling). Both were already
  removed from open items after implementation merged; table remains 16.

- **2026-10-13** (#967): PR #969 merged to `develop` (`0fb9fddd`), CI pytest/Ruff/Pyrefly
  passed. Removed #967 and its plan from open items; not yet released. Table 16.

- **2026-10-13** (#954): PR #968 merged to `develop` (`c301e252`), CI pytest/Ruff/Pyrefly
  passed. Removed #954 and its plan from open items; not yet released. Table 17.

- **2026-10-13** (#954 planning): reproduced the Moon-illumination disagreement after moonset;
  agreed to ignore the limit strictly below 0 degrees, matching astroplan. Added
  `2026-10-13-moon-illumination-below-horizon.md` (proposed); implementation remains open.
  No GitHub issue changes. Table remains 18.
- **2026-10-13** (fleet refresh): queried all 26 non-archived GitHub repos; 26 open issues,
  of which 18 still need implementation or investigation. Added pyobs-core #967 (FollowMerit
  fetches a UTC calendar day instead of the observing night; reporter supplied measurements).
  Removed pyobs-web-client #58: phases a-c landed (`a17d8f3`, `a2403f4`, `d723040`) and shipped
  in v0.14.0; remaining checks are in its plan entry. BROT #83/#85 are already released in
  v2.3.0/v2.4.0 (`65e439d`, `bbb4474`), so never added. The other excluded open GitHub issues
  are core #962 and gui #168/#182/#185/#186 (implementation released; platform checks remain
  separate gui issues). No GitHub issues were changed. Added the missing state-subscriber,
  web-client live-view and Aravis verification plans, plus local IAG open plans and deployment
  checks. Corrected sibling links. Some sibling indexes/status lines lag their plan bodies and
  releases; this refresh updates only this snapshot. GitLab issue trackers and live deployments
  were not queried; four fleet projects lack local clones, so their plans were not checked.
  Table remains 18.
- **2026-10-13** (releases, pyobs-core and pyobs-portal only): pyobs-core v2.15.0 and pyobs-portal v2.6.0
  released. #953 closed. #952 items 1 to 6 and 8 and #962 (parts 6 to 9, PRs #963, #964 and pyobs-portal #170)
  are released, so the #962 row and its two plans are gone; #962 stays open on GitHub until the reporter
  has tried it. Table 18.
- **2026-10-13** (pyobs-core only): new external issue #962 added (FITS header: constraints, priorities,
  merit). Other pyobs-core rows unchanged. Table 19.
- **2026-10-12** (later, pyobs-core only): #952 item 8 finished on `develop`: guide `recipes/exceptions.rst`
  (PR #960) and `PointingLimitError` as the base of `AltitudeLimitError`, `WeatherResponseError` and
  `ScriptError` under `GeneralError` (step 3B). The exception plan row is gone from the open plans.
  #952 now has item 7 only open. Nothing released yet.
- **2026-10-12** (pyobs-core only, other repos not re-queried): external issues #952 and #953
  (MichaelJEvan) worked on. On `develop`, none released: #953 and #952 items 1 and 2 (PR #955,
  string task ids, empty task list), items 3, 5 and 6 (PR #956, failed disco#info retried instead
  of read as "no interfaces", empty proxy not cached, dropped old events logged), item 4 (PR #957,
  `Event` registry), item 8 step 1 (PR #958, `<bases>` ancestor fallback in RPC faults). So the
  #953 row is gone and the #952 row now lists items 7 and 8 only (plan
  `2026-10-12-exception-types-across-the-wire.md`, steps 2 and 3 open). New: #959 (remote faults
  such as `AltitudeLimitError` count towards `RemoteError` escalation in pointing and flat-field),
  found while doing item 8, not reproduced. Commented on #952 and #953. #954 not looked at. Table
  stays at 18.
- **2026-10-04** (skill run, after the desktop notification work in pyobs-gui): re-queried all 27
  live GitHub repos (`gh repo list`) and every open issue; the tiers doc names 8 more repos that are
  not live on GitHub (not queried). pyobs-gui #168 (desktop notifications) landed on `develop`
  (policy `dbf3aaf`, backend `2d39b0e`, manager `a68a4b2`, test button `1c86150`, user docs
  `dd409a1`; no pyobs-gui release contains it, latest tag is v2.5.3), so its row is gone and the
  issue stays open pending release. Same for #185 (`8f4c500`, PR #187) and #186 (PR #190,
  `1ddc106`), which were never rows; #186 has not been tried in a real standalone session. Also
  fixed the same day: pyobs-gui `9066c29`, importing pyobs-gui after pyobs-core (the order of
  `pyobs <config>`) failed since the settings schema because pydantic loads lazily after PySide6;
  no release contained it. pyobs-core v2.13.5 is out (`VirtualFileSystem.set_roots()`, PR #939,
  `0806737c`); nothing in the commits since the last check touches #927, #915 or #819 (only
  dependency bumps), and pyobs-brot and pyobs-web-client have no commits on `develop` since.
  Rows added: pyobs-gui #192 to #197, six open checks of the notification work (Windows shortcut
  COM code, macOS, GNOME, startup summary, shutdown traceback, app icon), filed 2026-10-04 by
  Tim and Claude outside the skill. Filed by this run, each named as a follow-up in a plan or PR and
  with no existing issue: pyobs-core #941 (dedicated unknown-root exception, PR #939 "not in this
  PR", pyobs-gui plan step 2) and pyobs-gui #198 (zoom and pan with server-side crop, unticked box
  in `2026-09-29-live-view-mjpeg-raw.md`). Closed nothing: no open issue has its fix in a release.
  Plans and designs: dropped `basevideo-frame-source.md` and `basevideo-grab-path.md` from
  "still proposed" (both say implemented); `basevideo-live-view.md` and `guiding-raw-stream.md`
  stay, rewritten. Added the three pyobs-gui plans under sibling repos. Stale status lines found,
  files not touched: pyobs-gui `specs/plans/2026-10-04-settings-dialog.md` and its design doc and
  index say "proposed" although steps 1 to 5 landed (and the unticked docs and status boxes in
  steps 6 and 7 are done: `dd409a1`); pyobs-gui `2026-08-28-structuredconfig-widget.md` says
  "proposed" but PR #158 (`b99c3d4`) shipped in v2.4.0 and #154 closed 2026-09-01; pyobs-core
  `basevideo-live-view.md` still says "not yet released" and "pyobs-gui (#182) not started",
  `basevideo-grab-path.md` and `guiding-raw-stream.md` say "not yet released" (v2.13.0 is out); its
  plan has the unticked gui mode-switch box although #182 landed. The earlier-noted stale
  pyobs-flipro and pyobs-portal plan statuses are unchanged. Not re-checked: the GitLab fleet repos
  (out of scope), pyobs-web-client plans beyond the three listed, pyobs-web-admin designs, and the
  code behind plan checkboxes beyond the ones named. Table 6 to 13.
- **2026-10-04** (skill run): first run of the `update-fleet-open-items` skill. Re-queried all 26
  GitHub repos in the org (`gh repo list`): the same 7 open issues as before, no new, no closed,
  none with a fix released, so nothing closed or filed. Table stays at 6 (pyobs-gui #182 is on
  `develop` as `767c8a0`, in no tag yet, latest pyobs-gui tag is v2.5.3). `pyobs-auth` is in the
  org but not in the tiers doc (0 open issues). Plans and designs checked against commits in the
  local checkouts. Added the two pyobs-web-client items with open work: the Android weather
  widgets plan (implemented 2026-09-29, open: Android < 12 untested, picker previews for < 12) and
  `native-app-shell-capacitor.md` (in progress, iOS blocked on Mac access, same as mobile-first
  Phase 4). Stale status lines found, plan files not touched: pyobs-flipro
  `2026-08-16-nogil-libflipro-driver-calls.md` still says "in progress", but every box except
  "update this status" is ticked, `with nogil:` is in `fliprodriver.pyx` and its issue is closed;
  pyobs-portal `2026-09-01-portal-instrument-config-app.md` still says "proposed", but `140f48c`
  implemented it (#133, closes #116). Not checked: pyobs-web-admin design docs (no status
  lines), the GitLab fleet repos (out of scope), and the code behind plan checkboxes beyond the
  two above. Table unchanged at 6.
- **2026-10-04** (later): re-queried the fleet, no new issues. pyobs-gui #182 (live-view mode:
  MJPEG or raw stream) landed on `develop` (`767c8a0`, not yet released, issue stays open), so its
  row is gone. Doing it exposed a pyobs-core bug: `stretch_to_uint8()` resolved the cuts after
  downsampling to float32, so `cuts=full` with `scale > 1` raised and closed the MJPEG stream, and
  the raw stream meta had no original dtype for binned frames. Fixed in `3e68e906` (cuts follow the
  input dtype, optional `dtype` argument, `SRCDTYPE` in the raw meta), released as pyobs-core
  v2.13.4; pyobs-gui's floor is `>=2.13.4`. The gui part has not had a manual test with
  `test/video.yaml` yet, and the follow-up issue for zoom plus server-side crop is not filed.
  Table down to 6.
- **2026-10-04**: re-queried the fleet with per-repo `gh api` (all 26 repos in the tiers doc plus
  `pyobs.github.io`). The four "use brand color as page accent color" issues filed 2026-09-29
  (pyobs-archive #66 `888b6bb`, pyobs-portal #160 `dc50f4c`, pyobs-weather #41 `968c51b`,
  pyobs-web-admin #101 `1014bc0`) were already released the same day (v2.1.2, v2.5.2, v2.2.2,
  v2.3.6) and are now closed with a comment naming the release; never in the table.
  pyobs-asi #49 (v2.1.0 failed to import on Python 3.11/3.12, `threading.Lock | None` annotation, reported
  externally 2026-10-02) fixed (`29342a7`), released as pyobs-asi v2.1.1 and closed; never in the table. pyobs-asi CI now also tests 3.11 and 3.12. The 7 table
  rows were checked against `develop` commits since 2026-09-29: none landed (pyobs-gui/web-client
  commits for #182/#58 only reference the design docs). Plans and design docs not re-checked.
  Table unchanged at 7.
- **2026-09-29** (evening): pyobs-asi #46 (`AsiVideo`, `69c7959`) and pyobs-qhyccd #81
  (`QHYCCDVideo` plus live-mode bindings, `ecda1fe`) implemented on `frames()`, released as
  pyobs-asi v2.1.0 and pyobs-qhyccd v2.1.0, both issues closed. Removed from the table. Neither
  has run on real hardware yet (open points listed under the plan entry below). Also dropped the
  stale "blocked on pyobs-core PR #926" notes from the pyobs-tis/pyobs-v4l/pyobs-gui/pyobs-web-client
  rows: #926 is merged and released in v2.13.0. Table down to 9. Closed the issues that were
  already fixed and released but still open on GitHub, each with a comment naming the release:
  pyobs-core #924/#925 (v2.13.0), #902 (v2.9.0), #895 (v2.8.8), #871/#858 (v2.7.0), #831/#832
  (v2.2.0); pyobs-aravis #56/#57 (v2.1.0). Every open GitHub issue in the fleet is now in the table.
  Then pyobs-tis #23 (`3e41b2e`) and pyobs-v4l #27 (`e09f238`) moved to `frames()` and released
  as pyobs-tis v2.1.0 and pyobs-v4l v2.1.0, both closed; the v4l change also fixes a busy loop on
  failed reads and converts BGR frames to greyscale by default. Neither tested on hardware yet.
  Table down to 7.
- **2026-09-29** (later): re-queried the fleet with per-repo `gh api`. pyobs-aravis #56
  (`_wait_for_frame` thread leak, `1890e7a`) and #57 (`AravisCamera` on `frames()`, `64620dc`) are
  both on `develop` (released as v2.1.0), so they are not in the table (issues stay open pending
  closure). Every other open issue outside the table is already landed on `develop` (see 2026-09-18
  entry). Table down to 11.
- **2026-09-29**: PR #926 (`BaseVideo` frame buffer, grab path, raw-stream extensions, stream
  guiding) merged to `develop`. Removed #924 and #925 from the table (fixed on `develop`; they stay
  open on GitHub until the release to `main`). Follow-up issues now point at `develop` and are
  unblocked, pending a pyobs-core release for the driver repos.
- **2026-09-29**: `BaseVideo` redesign opened. Filed pyobs-core #924 (configurable stretch for
  16-bit live-view JPEGs) and #925 (`grab_data()` polling and `_set_image()` sleeps, superseded by
  the grab-path design), pyobs-asi #46 (`AsiVideo`) and pyobs-qhyccd #81 (`QHYCCDVideo`), all
  assigned to Tim. Added four *proposed* design docs (`basevideo-frame-source.md`,
  `basevideo-grab-path.md`, `basevideo-live-view.md`, `guiding-raw-stream.md`) and one plan
  (`2026-09-29-basevideo-frame-buffer-redesign.md`); referenced from pyobs-gui and
  pyobs-web-client `specs/index.md`. Other issue rows not re-checked. Later the same day: pyobs-core
  part implemented in PR #926; follow-up issues filed for the rest (pyobs-aravis #57, pyobs-tis
  #23, pyobs-v4l #27, pyobs-gui #182, pyobs-web-client #58, pyobs-core #927).
- **2026-09-28**: pyobs-web-client #40-#47 closed on GitHub (all 8 already fixed on `main`, see
  the 2026-09-10 entry for commits) and removed from the issues table, where they had been
  re-added despite that entry. #40 also got a follow-up (`a91be56`, on `develop`): dropped the
  last wire-type label, in `StructConfigForm.vue`. pyobs-web-client has no open issues now.
- **2026-09-28**: Closed out the `IResettable` driver-override follow-up from the entry below.
  Found and fixed a real bug along the way: all 6 GitHub sibling repos (pyobs-aravis, pyobs-asi,
  pyobs-fli, pyobs-flipro, pyobs-qhyccd, pyobs-sbig) had `pyobs-core` locked below v2.11.0 (the
  first release with `IResettable`), so the new `reset()`/`full_reset()` overrides raised
  `AttributeError` at runtime — missed locally (editable install of a newer local `pyobs-core`
  checkout masked it), caught by each repo's own CI resolving its committed lockfile fresh.
  Bumped the public drivers' `pyobs-core` floor to `>=2.11.0` and released pyobs-fli v2.0.3,
  pyobs-flipro v2.0.4, pyobs-sbig v2.0.4, pyobs-asi v2.0.4, pyobs-aravis v2.0.4 and
  pyobs-qhyccd v2.0.3. All six repositories' CI passed. Closed the 12 upstream GitHub
  issues with comments linking the fixing releases.

- **2026-09-28**: The public `IResettable` driver-override issues from `2026-09-27-data-pipeline-stack-reset.md`
  phase 8 implemented and landed on `develop`: pyobs-aravis (`f855158`), pyobs-asi (`5550ff8`),
  pyobs-fli (`49d8feb`), pyobs-flipro (`98d38cd`), pyobs-qhyccd (`31c5b75`), pyobs-sbig
  (`e73dae3`). Removed the 12 GitHub rows (two issues per public driver) and the completed
  plan entry after the implementations landed. Correction along the way: the pyobs-qhyccd
  issue's "needs a default policy" framing was wrong — `open()` already hardcoded
  gain=10/offset=140 before reading them back; the phase-7
  survey missed those two lines, so it needed configurable defaults, not a new design decision.
- **2026-09-27**: pyobs-core `2026-09-27-data-pipeline-stack-reset.md` plan landed (`41c82da3`; phases 1-7 for `BaseCamera`/`BaseVideo` + `IResettable`/`IDataPipeline`/`IDataStack` interfaces; released as v2.11.0) — phase 8 (driver issues) waits on Tim's release/go-ahead before merging downstream. Coordinated batch of 14 new driver issues opened on the same day (all 2026-09-27 16:30–17:45 UTC) targeting each camera module to implement the new interface overrides: pyobs-aravis #51/#52, pyobs-asi #42/#43, pyobs-fli #98/#99, pyobs-flipro #48/#49, pyobs-qhyccd #77/#78, pyobs-sbig #86/#87 (each pairing is "implement base override" + "add specialized behavior"). All added to the issues table below. Separate from this: pyobs-core #915 opened 2026-09-23 (`What does BaseTelescope want to know about meridian flips for the first-task logic?`), questioning whether the meridian-flip cutoff logic should move from `OnDemandScheduler` into `BaseTelescope`'s capabilities — waiting on Tim's decision on scope/approach. New: `2026-09-23-pushnotifier-payload-size-cap.md` (implemented 2026-09-23; 12 new tests; addresses MONET/S outage failure modes: cap log-event bodies to FCM's 4 KB limit, skip the notifier's own logs, prune dead tokens, set HTTP timeout). `2026-09-18-pushnotifier-per-user-preferences.md` had status "implemented, uncommitted" but commits now live on `develop` (released in v2.11.0 tag); web-client half also completed, so pyobs-web-client#57 (**closed** 2026-09-27 — both sides done, no web-client preference UI remaining).
- **2026-09-18**: pyobs-core half of pyobs-web-client#57 implemented (plan
  `2026-09-18-pushnotifier-per-user-preferences.md`): `PushNotificationType` enum +
  `IPushNotifications.get_push_preferences`/`set_push_preferences` (and `register_device` renamed
  `register_push_device`), per-account type filtering at send time in `PushNotifier`,
  all-on default with a read-time storage migration; `push-notification-module.md` gains §6 and its
  v1 "one fixed rule set" non-goal is marked superseded. Web-client toggle UI still to do, so #57
  stays in the table.
- **2026-09-18**: re-checked with per-repo `gh issue list` (authoritative — the org-wide
  `search/issues` query the 2026-09-17 check used lagged the same-day #57). #57 is in the table;
  every other open GitHub issue is one whose fix already landed on `develop` (#40-#47,
  pyobs-core#831/#832/#858/#871/#895/#902), so its absence is correct. No plan or design-doc
  changes. The stale status lines corrected alongside the 2026-09-17 entry landed in `5ee33df8`
  (imagewatcher plan + its plans-index entry, and the design index's `irobotic.md`).
- **2026-09-17**: filed pyobs-web-client#57 (let users choose which push notification types they
  receive, per-type opt-in/out for `PushNotifier` (#902) notifications) — added to the issues
  table.
- **2026-09-17**: re-queried the fleet (org-wide `gh api search/issues`): no issue changes since the
  2026-09-15 check — nothing opened, closed, or updated in the window, so the issues table stands
  (pyobs-core#819, pyobs-brot#71, pyobs-gui#168 all still open, none landed on `develop`). Open
  plans and the *proposed* design doc unchanged (`gui-telescopewidget-layout` still partially
  implemented; `interface_versioning` still *proposed*; `mobile-first-redesign` still in progress,
  Phase 4/iOS remaining). New pyobs-core plan `2026-09-17-imagewatcher-retry-hardening.md` (bounded
  exponential backoff + one-time `ERROR` alerting for `ImageWatcher._worker` failures) was written
  and its fix (`061d4f78`) landed on `develop` (and `main`) in the same window — never an open item,
  not added here; its own status line still reads "not yet committed" (stale).
- **2026-09-15**: re-queried the fleet (org-wide `gh api search/issues`). pyobs-core#902
  (`PushNotifier` module) found already **implemented and on `develop`** (`5b688528`, `90b7ded1`,
  committed directly, no PR) — `pyobs.modules.utils.PushNotifier` implementing a new
  `IPushNotifications` interface; the `pyobs-web-client` companion `register_push_device` call also
  landed (`31538b7`). `push-notification-module.md` updated to *implemented* and dropped from the
  open design docs list below. Checked the design doc's three open questions against the shipped
  code: "which interfaces count" was resolved (any state-bearing interface, no allow/deny-list, as
  sketched); stale-token pruning and the exact-message dedup key are **still open as shipped** —
  left as caveats in the design doc rather than split into new issues, pending Tim's call on
  whether either is worth tracking separately. New: pyobs-gui#168 (native desktop notification for
  the same module-`ERROR`/log-`ERROR`-CRITICAL signals, for an operator with pyobs-gui open but not
  watching it — explicitly independent of `PushNotifier`, no design doc yet) — added to the issues
  table. No other org-wide issue changes since the 2026-09-14 check.
- **2026-09-15**: qfitswidget's responsive toolbar (`2026-09-14-fitswidget-toolbar-overflow.md`,
  hosted in pyobs-gui's specs/) released in qfitswidget v1.1.3; pyobs-gui's floor bumped to match
  and released in v2.4.2 (also picks up today's TelescopeWidget/sidebar/scroll-fallback fixes).
  Live testing after the "implemented" changelog entry below surfaced five *more* real bugs beyond
  the original three — a minimumSizeHint chicken-and-egg deadlock specific to being embedded in a
  resizable QScrollArea, missing hysteresis causing real flicker, a `uv run` auto-sync trap that
  silently discarded a manual editable install across several rounds of "still broken" reports (so
  none of those rounds' fixes were ever actually running), a `QWidgetAction.deleteLater()` crash
  only reproducible with a real Qt event loop pumped, and a one-tier-deep repeat of the
  minimumSizeHint bug for the second overflow-able checkbox. See the plan doc's "Implementation
  notes" for the full account.
- **2026-09-14**: pyobs-gui's `2026-09-14-fitswidget-toolbar-overflow.md` implemented (Repos:
  qfitswidget) — responsive Cuts/Stretch/Colormap toolbar in `QFitsWidget`, hide-then-overflow as
  width shrinks. Design changed mid-implementation from hardcoded pixel thresholds to
  runtime-measured ones (Tim's objection: a hand-picked number drifts with font/DPI/style/text
  changes). Three real bugs found and fixed via headless testing: a dangling `QWidgetAction`
  widget on restore (needed `releaseWidget()`, not plain reparenting), `addWidget()`'s reparent
  silently re-hiding a just-restored widget (`setVisible(True)` must come after, not before), and
  `resizeEvent` reading `self.width()` instead of `event.size().width()`. Dropped from the
  open-plans list.
- **2026-09-14**: two stale pyobs-web-client entries corrected. `idatasequence` was listed
  *proposed*; it's done — count/delay/progress/abort and per-grab image display all
  implemented and live-verified against `pyobs-core` 2.8.9 (the per-grab image display needed
  a separate fix, pyobs-web-client#56: event subscription targeted the wrong pubsub host/node
  id, silently breaking live event delivery fleet-wide in that client — found, fixed, and
  closed same day, so never added to the issues table above). `struct-typed-command-params`
  was listed *in progress — uncommitted working-tree changes*; it landed days ago
  (`a6fbf18`, already on `develop` before this correction). Both dropped from the sibling-repos
  open-plans list.
- **2026-09-14**: pyobs-gui's `2026-09-14-stacked-widget-scroll-fallback.md` implemented —
  `stackedWidget` wrapped in a `QScrollArea` (`stackedWidgetScroll`) as a general fallback once a
  module page can't shrink further. The flagged mouse-wheel-over-spinbox risk was confirmed real
  (headless test: an unfocused spinbox's value changed on a wheel event) and fixed with an
  app-wide event filter (`nowheelfilter.py`). Dropped from the open-plans list.
- **2026-09-14**: pyobs-web-admin#95 (server-side log grep over full history) fixed, released in
  v2.3.4 (`d3014c4`), and closed by another session — missed in this doc until Tim asked about it.
  Dropped from the issues table.
- **2026-09-14**: pyobs-core#859 closed as not worth it — `Scheduler`'s full reschedule on every
  task start/finish means a later-slot task from one `OnDemandScheduler.schedule()` pass never
  executes off that same pass's estimate, so the fudged slew distance this issue would fix
  self-corrects before it matters, except inside `check_for_better_task`/`can_postpone_task`'s
  same-pass lookahead — judged unlikely to flip a real decision (same "no observed operational
  symptom" bar #858 was rejected on). Dropped from the issues table.
- **2026-09-14**: `gui-standalone-binary.md` rejected (Tim: the real build came out several GB, not
  a viable one-file download for a non-technical remote observer) — dropped from both the open
  design docs list and `2026-07-27-gui-widget-plugins-and-packaging.md` from the open plans list
  (that plan's own purpose was serving this goal, now moot). The login-deferral/login-window pair
  underneath it already shipped independently and isn't affected.
- **2026-09-14**: pyobs-core#899 (ACL-denial faults missing `call_id`/proper fault encoding) fixed,
  released in v2.8.9, and closed — per
  `specs/plans/2026-09-14-forbidden-error-call-id-and-fault-encoding.md`. Dropped from the issues
  table.
- **2026-09-14**: pyobs-web-client#54 and pyobs-gui#167 (RPC fault `call_id`) both closed —
  implemented in pyobs-web-client (`86e96c2`, Shell's command log now shows `call_id`) per
  `specs/plans/2026-08-03-rpc-fault-call-id.md`; pyobs-gui's own side of #167 was the same fix
  landing client-side, no separate pyobs-gui change needed. Dropped from the issues table and the
  `rpc-fault-call-id` plan dropped from the sibling-repos open-plans list (done). Live-verifying it
  surfaced a related gap: ACL-denial faults (`ForbiddenError` from `Module.execute()`'s pre-`try`
  ACL check) carry no `call_id` and don't even arrive as a parseable RPC `<fault>` client-side —
  raw XMPP-level error instead. Split out to new pyobs-core#899 (`fed5068` references it from
  pyobs-web-client), added to the issues table below — no plan yet.
  `struct-typed-command-params.md` (unblocked by #898 landing) is now actively being implemented in
  pyobs-web-client — uncommitted working-tree changes there (`pyobs-codec.ts`, `ParamForm.vue`,
  `useXmpp.ts`, `ShellView.vue`, plus a new spec file) build struct-typed params/widgets from the
  `disco#info` field schema; not yet committed, so left as *in progress* rather than done.
- **2026-09-14**: pyobs-brot#61 closed — settle loops across telescope/dome/roof drivers now
  detect a stalled MQTT telemetry stream (`pybrotlib` 1.2.2's new `Transport.telemetry_age()`) and
  fail fast with a distinct `MoveError` instead of silently spinning to the outer `@timeout`;
  offset/focus setpoints also periodically resent as defense-in-depth against MQTT's QoS-0 command
  delivery. Landed `pybrotlib` 1.2.1→1.2.2, `pyobs-brot` 2.0.3→2.0.4, per
  `specs/plans/2026-09-14-brot-settle-loop-staleness-and-resend.md`. **Caveat, checked against the
  real PLC source (`~/code/brotlib`)**: the resend does not explain this issue's actual symptom — a
  dropped offset command would show as instant false convergence, not the sustained elevated
  `TARGETDISTANCE` reported. The genuine drive-fault/following-error root cause is still
  unconfirmed. Split out to pyobs-brot#71 (added to the issues table below) so it stays tracked.
  #61 itself dropped from the issues table.
- **2026-09-14**: pyobs-brot#68 closed — `MQTTTransport.run()` now auto-reconnects with exponential
  backoff (1s-30s) instead of dying silently on disconnect, and resets `_connected`/
  `_connected_event` immediately so `publish()` correctly blocks through an outage instead of
  racing a stale client. Landed `pybrotlib` 1.2.0→1.2.1, `pyobs-brot` 2.0.2→2.0.3, per `pyBROT`'s
  own `specs/plans/mqtt-reconnect.md`. Dropped from the issues table.
- **2026-09-14**: pyobs-core#898 closed — struct field schemas (name/type/unit) now published in
  disco#info's `<types>` block alongside `<enum>`, generalizing existing enum treatment; nesting
  capped at one level (the cap doubles as the cycle guard for self-/mutually-recursive structs).
  Landed on `develop` (`f34184de`), 10 new unit tests. Unblocks pyobs-web-client's
  `struct-typed-command-params.md` plan below. Dropped from the issues table.
- **2026-09-14**: pyobs-core#846 closed — on hold and not required at the moment (caller-level
  archive/site inheritance for `DarkBiasScript`); revisit if the redundancy becomes a real pain
  point. Dropped from the issues table.
- **2026-09-14**: pyobs-core#884 closed — pyobs-web-client is the Android app now (mobile-first
  redesign covers the need), no separate native mobile app needed. Dropped from the issues table.
- **2026-09-14**: re-queried the fleet. New: pyobs-core#898 (publish struct field schemas in
  `disco#info`, like `enum(Name)` does) — this is the upstream blocker pyobs-web-client's
  `struct-typed-command-params.md` plan has been waiting on. pyobs-web-admin#95 (log filtering
  should grep the real log/journal on the server, over all history when no date is set) — opened
  2026-09-12, missed in the last check; pyobs-web-admin re-added to the issues table (had been
  dropped 2026-09-03 when #89 closed and nothing else was open). Dropped pyobs-portal's
  `instrument-capability-estimate-duration-endpoint.md` — its own status line already says
  implemented/closed 2026-09-03, just stale in this doc. Added pyobs-core design doc
  `push-notification-module.md` (sketch stage — direction and v1 scope decided, not yet built;
  written 2026-09-09, missed). pyobs-allsky-cloudcover/pyobs-astrometry
  confirmed 0 open issues each (no local checkout to check their plans). No other changes.
- **2026-09-13**: pyobs-web-client #49 (reconnect on connection drop) and #48 (auth for embedding
  other pyobs apps) both real-device verified and closed — dropped from the issues table. #49's
  fix (PR #50) turned out to have a real hang bug found during verification (`DISCONNECTED` firing
  without a prior `CONNFAIL` left `attemptReconnect()`'s retry loop stuck on the connecting spinner
  indefinitely — fixed in the same pass, `8808c62`). #48 landed as plain external links (PR #51),
  not the originally-proposed in-app overlay. Also same day: #52 (show connected server in the
  header) and #53 (non-native web build fell back to plaintext password storage, unlike
  pyobs-polaris's `QtKeychain`, which never does — found comparing the two apps' saved-connections
  models) both filed and closed same day, not added to the table. New: pyobs-web-client#54 and
  pyobs-gui#167 (both "surface RPC fault `call_id` for correlating with server-side logs",
  cross-filed same day, both assigned to Tim) — added to the table below, pyobs-gui newly appearing
  there. `mobile-first-redesign.md` now fully done through Phase 2 (`SettingsView` migrated) and
  Phase 3 (`safe-area-insets`/`keyboard-avoidance`, both real-device verified) — only Phase 4 (iOS,
  blocked on Mac access) remains; `safe-area-insets.md` dropped from the open-plans list below
  (done). Also: `testing/pyobs-gui-configs/xmpp/*.yaml`'s stale `name:`→`label:` rename finished
  (5 remaining files) plus an independent `port:`→`http_port:` fix found live-testing a new
  token-protected `IVideo` fixture; new `robotic.yaml` fixture added (no fixture existed before for
  either interface).
- **2026-09-13**: pyobs-pipeline#17 (Keycloak login) implemented, released, and deployed live at
  MONET same day — `pyobs_pipeline.authentication` app + `pyobs-auth` wiring (v2.2.0), plus a
  same-day follow-up fix for a template bug found in prod (multi-line `{# #}` Django comment
  leaking into rendered HTML — v2.2.1). Keycloak client `pipeline` + group `/pyobs-pipeline`
  created centrally; `thusser` assigned. Closed and
  dropped from the issues table. `specs/design/shared-auth-keycloak.md` and
  `shared-authz-keycloak.md` (living docs) updated with a follow-up note + `Repos:` line —
  this is now a fourth cutover of that design, not just three. ADRs 0011/0014 left untouched
  (frozen decision records, not living docs — same reason web-admin's earlier cutover never
  updated ADR 0011's `Repos:` line either). See pyobs-pipeline's own
  `specs/plans/2026-09-13-keycloak-login.md` for the full writeup.
- **2026-09-13**: pyobs-polaris#6 — MIT `LICENSE` added and README given a
  proof-of-concept/retired-status notice, per the reporter's follow-up request; commented on the
  issue with the commit (`8ce297a`). Issue itself had already been closed won't-fix on 2026-09-10
  (thusser: polaris retiring, pyobs-web-client is the maintained client path) but was missed in
  that day's table update — dropped now.
- **2026-09-13**: #896 closed — a consuming site pushed the darkbias-script implementation using
  the DIRECT-scheduled `SCRIPT` mechanism (`darkbias_<binning>` requests via
  `DarkBiasScript(match_science_exptimes=True)`, 3h windows). Evening zeros deliberately left
  unconverted — `match_science_exptimes` defaults to "the night that just ended," which before
  sunset still resolves to the *previous* night, already covered by morning zeros. Dropped from
  the issues table and pyobs-core's own open-plans list (design landed, doc-only).
- **2026-09-13**: #896's open design question answered and split in two: the general mechanism
  (DIRECT-scheduled `SCRIPT` requests dispatching through the already-built `LcoTaskRunner` →
  `LcoScript` → `DarkBiasScript(match_science_exptimes=True)` chain, sidestepping
  `AstroplanScheduler`'s plan-once limitation) is now pyobs-core's own
  `specs/plans/2026-09-13-per-exptime-darks-on-lco-sites.md` (*accepted* — no pyobs-core code
  change needed, the mechanism already ships). The site-specific instantiation is kept in that
  site's own sibling repo, out of pyobs-core, to avoid baking site config/topology into a
  public-repo doc.
- **2026-09-13**: pyobs-core#891 root cause (`_update()` swallowing the API exception, so
  `_loop()`'s 60s outage backoff was dead code) was already fixed in `bfcdc3f4` and released in
  v2.8.7 — closed and dropped from the issues table. The secondary observation in that issue
  (`weather_api.py`'s `_get_response()` retrying 3x with no delay between attempts) was never
  addressed; noted in the closing comment, no follow-up issue opened.
- **2026-09-13**: pyobs-core#895 fix (branch `895-mastermind-reschedule-on-late-skip`) reviewed
  (state-consistency gap in `Mastermind`'s event-send await, unthrottled skip-reschedule loop in
  `Scheduler` — both fixed; `_same_observation`/reschedule-trigger duplication cleaned up;
  alternatives moved to `specs/adrs/0019-task-skip-reschedule-via-fact-event.md`), opened as PR
  #897, merged to `develop` (`45a9bf51`) — dropped from the issues table and from open plans per
  the maintenance rule; issue stays open pending release to `main`.
- **2026-09-10**: added pyobs-core #896 (`question`, design-stage — how #831/#832's per-exptime
  dark masters map onto an LCO portal + `AstroplanScheduler` site; the reduction
  half and archive API additions apply unchanged, but there's no pyobs task to hang
  `match_science_exptimes` on, pyobs-core can't submit LCO request groups, and
  `AstroplanScheduler` plans once rather than reacting, so four candidate directions are left
  open for Tim's call). pyobs-core#895 fix is on branch `895-mastermind-reschedule-on-late-skip`
  (`4087b5f9`), pending PR — kept in the issues table until it lands on `develop`. Added plan
  pyobs-core `2026-09-10-mastermind-reschedule-on-late-skip.md` (*implemented, pending PR*).
  Re-queried all 26 active fleet repos: no other issue/plan changes.
- **2026-09-10**: pyobs-web-client #40-#47 all verified **fixed and released** (`v0.8.0`/`v0.9.0`)
  against the pulled `develop` (`b60eacf`) — commits `1a7e834`/`1e3fc34`/`7327f91` (#40, #42),
  `af58992` (#41, #43), `af4d0b5` (#44), `701ae13` (#45), `6e78ea0` (#46), `5b302aa` (#47) —
  dropped per the maintenance rule (GitHub issues stay open pending closure). #48 (auth for
  embedding other pyobs apps) and #49 (don't drop the XMPP connection on brief
  background/foreground) verified still open in code: no app-lifecycle/`appStateChange` handling
  and no embedding-auth design yet.
- **2026-09-09**: added pyobs-core #895 (Mastermind reschedule on a late-skipped start window),
  #891 (weather module never backs off on repeated station failures); pyobs-brot #68 (MQTT client
  no auto-reconnect); pyobs-pipeline #17 (Keycloak login); pyobs-polaris #6 (CameraView renders
  nothing — looks for `ICamera` in the stateful list); pyobs-web-client #44-#49 (six new issues:
  form field labels, confirm-exit swipe, connection-label leak, reconnect error message, auth for
  embedding other pyobs apps, background/foreground connection drop). Dropped pyobs-web-client #33
  (closed) and its `auxiliary-interface-widgets` plan (done 2026-09-08). Added plans: pyobs-web-client
  `2026-09-09-safe-area-insets.md` (*proposed*), pyobs-portal
  `2026-09-02-instrument-capability-estimate-duration-endpoint.md` (*proposed*).
- **2026-09-08**: pyobs-core#866 confirmed closed (closed 2026-09-04, same day as the prior
  check — missed being dropped then). pyobs-core#884 opened — mobile app (Android/iOS)
  design-and-reasoning issue, deliberately kept as discussion rather than a `specs/design/`
  doc/plan yet. `2026-09-04-camera-filterwheel-descriptive-fields.md` merged same day it was
  written (pyobs-core PR #882, pyobs-portal PR #152) — never needed adding here. pyobs-web-client
  shipped three of the six previously-tracked plans (`acl-aware-shell-forms`, `telescope-page`,
  `vfs-token-auth` — all now **done**) and opened a new one,
  `2026-09-06-mobile-first-redesign.md` (**in progress**: Phase 1 done — Dashboard,
  Connections/Login, ModulePage drill-down migrated; per-widget compact visual passes
  outstanding). Five new pyobs-web-client issues (#33, #40, #41, #42, #43), all filed
  2026-09-08 against `CameraView.vue`/`ParamForm.vue`, look like follow-ons surfacing from that
  redesign work — added to the issues table since pyobs-web-client wasn't being tracked there at
  all before.
- **2026-09-04**: pyobs-weather#6 (historic data download) rescoped to a login-gated CSV export
  now that Keycloak login exists, implemented and merged to `develop` via pyobs-weather#38
  (`767dec9`), plan doc `pyobs-weather/specs/plans/2026-09-04-historic-data-csv-export.md` —
  dropped per the maintenance rule (issue stays open pending release to `master`, this repo's
  default branch).
- **2026-09-04**: pyobs-core#858 rescoped — review decided against the live-telescope-position
  piece entirely ("no observed operational symptom motivating this"), kept only the mean-distance
  dome-rotate-time half (`specs/plans/2026-09-04-first-task-slew-rotate-distance.md`). Plain-roof
  capability field split out to #877, closed same day
  (`specs/plans/2026-09-04-roof-open-close-capability.md`). Both pieces landed on `develop`
  (`2dd30a1b`, PR #878 / pyobs-portal#149) and are released — #858 dropped per the maintenance
  rule (GitHub issue stays open pending closure). #859 flagged as likely moot: it's a follow-on to
  the live-position idea #858 just decided not to build; left open pending Tim's call rather than
  closed unilaterally.
- **2026-09-04**: pyobs-core#871 fix merged to `develop` via PR #876 (`a9ed16fe`) per
  `specs/plans/2026-09-03-comm-unregister-event-task-cancellation.md`, dropped per the maintenance
  rule (issue stays open pending release to `main`).
- **2026-09-03**: pyobs-web-admin#89 closed, dropped. #831/#832 landed on `develop` via PR
  #840/#842, dropped per the maintenance rule (issues stay open pending release to `main`).
  observation-portal-keycloak-auth plan dropped — implemented and deployed for MONET.
  pyobs-portal#141 and pyobs-weather#35 closed. pyobs-core#871 and pyobs-web-admin#89 opened (new
  repo in this table). pyobs-portal's
  `2026-09-02-instrument-capability-estimate-duration-endpoint.md` added then dropped same day —
  implemented/closed (`e9f3f55`/`b3f6a59`). pyobs-core#849 closed — fix landed `f95da2c6`
  2026-09-01, issue just hadn't been closed. pyobs-core#861 closed — fixed in pyobs-web-client,
  landed `7fa5061`. pyobs-archive#57 closed as won't-do — archive admin surface stays manual, no
  Keycloak-synced role. pyobs-portal#143 fixed and closed — dashboard timeline forces UTC axis
  labels via vis-timeline's moment hook, landed `9cf7d1d`. pyobs-core#872 opened — audit fleet for
  missing FITS header fields (follow-up to #739), then closed same day — implemented and released
  fleet-wide (pyobs-core 2.6.1 + 15 sibling repos) per
  `specs/plans/2026-09-03-fits-header-audit-followthrough.md`. pyobs-gui#150 closed —
  main-vs-sidebar-widgets plan released `v2.3.0`, dropped; pyobs-gui's video-widget-split plan (D6
  follow-up) also landed and released in the same `v2.3.0`, dropped. pyobs-core#863 restricted to
  pyobs-weather-only scope, implemented client-side and closed — landed on pyobs-weather `develop`
  `a6dcb65`, see pyobs-weather `specs/adrs/0001-per-theme-color-adaptation-stays-client-side.md`.
  pyobs-core#739 closed — implemented in `b197528c` per
  `specs/plans/2026-09-03-package-versions-fits-header.md`.

</details>

Fleet-wide view of what's open across the pyobs project fleet (see
`specs/steering/pyobs-project-tiers.md` for the fleet definition). This is a **derived view**, not
a source of truth:

- **Open issues**: GitHub is authoritative — re-query with `gh issue list --repo pyobs/<repo>
  --state open`.
- **Open plans**: each repo's own `specs/plans/index.md` (or `specs/index.md` for repos that keep
  their plans there) is authoritative; this doc links the docs and copies their one-line status.

**Maintenance rule: update this file whenever you open/close an issue or change a plan's status —
and remove items outright once their fix has landed on `develop` (even if the GitHub issue stays
open pending a release to `main`), never annotate them.** Only open items live here.

Repos: public pyobs projects only.

Snapshot scope: issues from the 25 verified public, non-archived repositories in the
`pyobs` GitHub organization, including the homepage; plans and verification work documented
in public repositories only. A local sibling checkout does not establish public visibility.
Plan summaries use public plan bodies and public commits/tags when an index is stale;
hardware/deployment status is taken from public docs, not a new live check.

## Open issues (15, checked 2026-12-04, see changelog)

One row per issue — same layout for every repo.

| Repo | # | Title | Notes |
|---|---|---|---|
| pyobs-core | [#927](https://github.com/pyobs/pyobs-core/issues/927) | Stream guiding: re-centre the crop when the guide star drifts | filed 2026-09-29; follow-up to PR #926 |
| pyobs-core | [#915](https://github.com/pyobs/pyobs-core/issues/915) | Does BaseTelescope want to know about meridian flips? | **external** (MichaelJEvan); filed 2026-09-23; design-stage; on 2026-10-08 the reporter described a working `pyobs-meridianflip` module that publishes an event ahead of the flip, proposed how Mastermind would consume it and offered to share the code or write up the event; answered 2026-12-04, asking for both, suggesting a published state and asking about a running guider; waiting for the reporter |
| pyobs-core | [#819](https://github.com/pyobs/pyobs-core/issues/819) | Proposal: additive interface versioning (`IDome`, `IDomeV2`, ...) | *design* — design doc landed 2026-08-28 and sanity-checked against `develop`; no plan yet |
| pyobs-allsky-cloudcover | [#16](https://github.com/pyobs/pyobs-allsky-cloudcover/issues/16) | 2.0: open items before stable release | filed 2026-11-30; open: real-sky validation, partial cloud at night, NaN cast warning in `calibration/mask.py`; 2.0 is already released (v2.0.2) |
| pyobs-archive | [#91](https://github.com/pyobs/pyobs-archive/issues/91) | Frame list still flashes the loading box on refresh | filed 2026-12-04; **external** report (MichaelJEvan) on #74 |
| pyobs-brot | [#71](https://github.com/pyobs/pyobs-brot/issues/71) | Investigate root cause of settle timeouts on MONET South (was #61) | *bug* — split from #61 after its mitigation (staleness detection) shipped but was confirmed via the real PLC source not to explain the original symptom; needs mount-side telemetry/drive-fault investigation for the 2026-08-24 incident |
| pyobs-gui | [#228](https://github.com/pyobs/pyobs-gui/issues/228) | Desktop notifications: remaining live checks (GNOME, startup summary, SIGTERM traceback) | filed 2026-10-17; overlaps #194, #195 and #196 |
| pyobs-gui | [#227](https://github.com/pyobs/pyobs-gui/issues/227) | Desktop notifications: check Windows Start Menu shortcut (create_link_com) | filed 2026-10-17; overlaps #192 |
| pyobs-gui | [#226](https://github.com/pyobs/pyobs-gui/issues/226) | Desktop notifications: check on macOS | filed 2026-10-17; overlaps #193; **external** test 2026-10-18 (MichaelJEvan, macOS 26.6.2, gui 2.8.1): no notification from a pip install (silently dropped, no error in the GUI) or from an ad-hoc signed conda bundle started in Terminal; answered 2026-12-04; pyobs-gui PR #278 (`a1c0e2be`, released in v2.10.1) reports an error outside an app bundle and documents macOS as unsupported for now; notifications still don't work there |
| pyobs-gui | [#198](https://github.com/pyobs/pyobs-gui/issues/198) | Live view: zoom and pan with a server-side crop | filed 2026-10-04; follow-up to #182, the raw-stream crop (`x`/`y`/`w`/`h`) already exists in pyobs-core |
| pyobs-gui | [#196](https://github.com/pyobs/pyobs-gui/issues/196) | Traceback at shutdown after SIGTERM (hideEvent without running loop, event filter recursion) | filed 2026-10-04; not yet checked whether it is older than the notification work |
| pyobs-gui | [#195](https://github.com/pyobs/pyobs-gui/issues/195) | Live check of the startup summary for modules already in ERROR | filed 2026-10-04; only unit tested so far |
| pyobs-gui | [#194](https://github.com/pyobs/pyobs-gui/issues/194) | GNOME: live check of desktop notifications | filed 2026-10-04; needs a GNOME session; done on KDE |
| pyobs-gui | [#193](https://github.com/pyobs/pyobs-gui/issues/193) | macOS: check desktop notifications on a Mac | filed 2026-10-04; see the test result on #226 |
| pyobs-gui | [#192](https://github.com/pyobs/pyobs-gui/issues/192) | Windows: verify Start Menu shortcut creation for desktop notifications (create_link_com untested) | filed 2026-10-04; the COM code has never run on Windows |

## Open plans

### pyobs-core `specs/plans/`

- [2026-07-29-gui-telescopewidget-layout.md](../plans/2026-07-29-gui-telescopewidget-layout.md) —
  *partially implemented* (pyobs-gui `2ef4b55`). `TelescopeWidget` width-floor fixes #1
  (`MoveStack`) and #3 (`WrapLongRows`) landed; #4 (breakpoint reflow) likely moot per the plan.
- [2026-09-29-basevideo-frame-buffer-redesign.md](../plans/2026-09-29-basevideo-frame-buffer-redesign.md):
  *in progress*. pyobs-core phases (1, 2, 4, 5, server side of 6) merged to `develop` (PR #926,
  2026-09-29, released v2.13.0). Phase 3 (pyobs-aravis) and 3b (pyobs-asi v2.1.0, pyobs-qhyccd
  v2.1.0) code landed; 3b still needs a hardware check (QHY binned window offsets, stale frames
  after a live-mode restart, `readout_time` per sensor), so its boxes stay unticked. Phase 7 code landed for pyobs-tis
  v2.1.0 and pyobs-v4l v2.1.0 (not hardware-tested). Open: driver/subclass hardware verification (3/3b/7), client
  verification (6: gui v2.6.0 and web-client v0.14.0 code released), shim removal (8).

- [2026-10-16-brot-initialization-completion.md](../plans/2026-10-16-brot-initialization-completion.md):
  *implemented, released on the Python side* (#91, pyobs-brot v2.4.3). PLC side merged to `develop`
  (BROTLib, MONETcommon, IAG50cm), PLC issues closed 2026-11-06. A live retest of `init` from parked
  against a BROTLib 0.7.2 PLC passed (#91 comment, 2026-10-17); `park` during an `init` was not
  exercised. The plan header still says not deployed. Open: per-site deployment and acceptance.
- [2026-11-02-init-aborted-error.md](../plans/2026-11-02-init-aborted-error.md) and
  [2026-11-02-init-refused-error.md](../plans/2026-11-02-init-refused-error.md): *implemented,
  released* (core 2.23.0, pyobs-brot v2.5.0/v2.6.0). Open: deployment on the telescope hosts.
- [2026-11-11-shared-cooling-ramp.md](../plans/2026-11-11-shared-cooling-ramp.md): *implemented,
  released* in core, pyobs-asi, -sbig, -fli, -flipro (Nov 2026), -qhyccd v2.4.0 and the gui display
  (v2.9.0). Open: hardware check per camera before deploying (step 4; the plan records one
  ASI2600MM warm-up check).
- [2026-11-25-pyobsd-systemd-mode.md](../plans/2026-11-25-pyobsd-systemd-mode.md): *implemented,
  released* (core 2.30.0/2.30.1, web-admin 2.5.0). Open: core tests for `pyobsd setup` (unticked).
- [2026-11-30-icloudcover.md](../plans/2026-11-30-icloudcover.md): *implemented, released*,
  including the GUI page with image overlays (gui v2.10.0). Open: check the `zenith_radius` and
  `min_coverage` defaults on real frames.
- [2026-12-01-newbitmapevent.md](../plans/2026-12-01-newbitmapevent.md): *steps 1 to 5 done,
  support released*. Open: SAAO install and one-night check (step 6). Optional, not started: bitmaps
  in the GUI, `allsky2fits.py` review, DNG/raw.
- [2026-12-01-influx-buffered-publisher.md](../plans/2026-12-01-influx-buffered-publisher.md):
  *done* (core 2.36.0, cloudcover 2.0.0). Open: manual InfluxDB outage check (step 8).
- [2026-12-03-module-control-socket.md](../plans/2026-12-03-module-control-socket.md): *steps 1 to 4
  released* (core 2.37.0); pyobs-qhyccd keeps the camera cold over a restart (v2.4.0). Open: step 5
  for asi, fli, flipro and sbig (one PR each after a hardware test), step 6 docs and ADR.

### Design and rollout verification

- [typed-config-choices.md](../plans/2026-10-14-typed-config-choices.md): application implementation
  merged in core [#996](https://github.com/pyobs/pyobs-core/pull/996), GUI
  [#218](https://github.com/pyobs/pyobs-gui/pull/218) and portal
  [#181](https://github.com/pyobs/pyobs-portal/pull/181); core v2.18.0 and GUI/portal v2.7.0 released.
  Remaining: coordinated producer/decoder/client upgrades, module restart/capability
  republish and live verification. GUI #211 is closed; portal #173 remains GitHub-open,
  with its code merged and released. Local sibling plan headers still say release pending; remote PR/release state takes
  precedence for this snapshot.
- [guiding-raw-stream.md](../design/guiding-raw-stream.md): guiding from the `BaseVideo` raw
  stream. *Implemented* in pyobs-core v2.13.0, not yet tried on a real camera; re-centring the
  crop is #927.
- [interface_versioning.md](../design/interface_versioning.md) — additive interface versioning
  (`IDome`, `IDomeV2`, ...) (#819). Sanity-checked against `develop` 2026-08-28 (MRO/diamond,
  registration, discovery, wire round-trip all verified); gaps recorded before a plan; no plan yet.

### Sibling repos

One line per plan — same layout for every repo.

- **pyobs-web-admin**: [2026-11-26-pyobsd-systemd-mode.md](../../../pyobs-web-admin/specs/plans/2026-11-26-pyobsd-systemd-mode.md):
  *implemented, released* in v2.5.0. Open: a hub with one host in each mode not checked.
- **pyobs-web-admin**: [2026-12-04-module-control-socket.md](../../../pyobs-web-admin/specs/plans/2026-12-04-module-control-socket.md):
  *implemented, released* in v2.7.0 (needs core 2.37.2 on the host). Open: duration of "Restart all"
  on a small host not measured.
- **pyobs-brot**: client validation plan (see its `specs/plans/index.md`): *proposed*;
  validate the telescope classes against a live BROT telescope (offsets, preemption, state mapping,
  error and power handling, DUT1 and multi-field commands). Nothing implemented.
- **pyobs-web-client** — [2026-09-06-mobile-first-redesign.md](../../../pyobs-web-client/specs/plans/2026-09-06-mobile-first-redesign.md) —
  mobile-first app shell + per-view redesign, breakpoint-adaptive (*in progress* — Phases 1-3 done
  and real-device verified; only Phase 4, iOS, remains, blocked on Mac access)
- **pyobs-web-client** — [2026-09-28-android-weather-widget.md](../../../pyobs-web-client/specs/plans/2026-09-28-android-weather-widget.md) —
  Android home-screen widgets for pyobs-weather instances (*implemented* 2026-09-29, device
  verified; open: Android < 12 untested, picker preview PNGs for < 12)
- **pyobs-web-client** — [native-app-shell-capacitor.md](../../../pyobs-web-client/specs/design/native-app-shell-capacitor.md) —
  Capacitor app shell, Android first (*in progress*; push, secure storage and offline screen done,
  iOS blocked on Mac access)
- **pyobs-gui**: [2026-09-29-live-view-mjpeg-raw.md](../../../pyobs-gui/specs/2026-09-29-live-view-mjpeg-raw.md):
  live view mode, MJPEG or raw (*implementation released* in v2.6.0; spec marked implemented; open: manual test with
  `test/video.yaml`, zoom and crop follow-up #198)
- **pyobs-gui**: [2026-10-04-desktop-notifications.md](../../../pyobs-gui/specs/plans/2026-10-04-desktop-notifications.md):
  desktop notifications for module `ERROR` and log `ERROR`/`CRITICAL` (*implemented, released* in v2.6.0,
  checked on KDE; open: Windows shortcut #192/#227, macOS #193/#226 (unsupported for now, reported
  as an error since v2.10.1), GNOME #194, startup summary #195, shutdown traceback #196, the last three
  consolidated in #228)
- **pyobs-web-client** — [2026-10-04-video-live-view-modes.md](../../../pyobs-web-client/specs/plans/2026-10-04-video-live-view-modes.md) —
  *implemented* (v0.14.0; plan marked implemented in `0185962`). Open: run the
  committed MJPEG/raw E2E tests, measure 2048×2048 Canvas cost, check multi-camera connection
  limits and Android WebView streaming; colour-camera support remains separate work.
- **pyobs-aravis** — [2026-09-29-frames-migration.md](../../../pyobs-aravis/specs/plans/2026-09-29-frames-migration.md) —
  *implemented, released* in v2.1.0, refined in v2.1.2 (plan marked implemented in `a4b7b0c`) (settings are applied while streaming,
  restart only as fallback). Open: hardware read-back and PTP/timestamp checks, optional device
  timestamps, long-running hardware verification. A frame exposing during a settings change can
  still carry the new generation.
