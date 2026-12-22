# Job-level capture setting: what each job stores

**Date:** 2026-12-21 · **Status:** design approved 2026-12-22; implemented on the branch
`feat/job-capture-setting` in both repositories, not yet deployed
**Repos touched:** `primemover_runner` (the behaviour), `primemover-orchestrator` (pmspec, the
job-data readers, docs). No `primemover_api` change is expected (§8). The GUI is out of scope.
Builds on the per-crawler `capture_profile` from runner PR #98 and orchestrator PR #84, which stay
as they are.

## Why

Storage on ex63's MinIO is the binding constraint for the large studies, and most of what a
session stores is never analysed: a 30-second wait, a scroll, the visit that only opens the search
page. Today a study can choose *how* a bot's jobs are stored (`capture_profile: full | compact`,
per crawler) but not *which* jobs are stored, nor which artifacts of a job. A study that analyses
only the results page of each search still pays for every other job's page source, screenshot,
cookies and storage.

The user wants to decide, job by job, whether a job is recorded and which artifacts it keeps, so
that an experiment stores what it will analyse and no more.

## Goals

1. Any job can say what it stores: nothing, or a subset of `html`, `screenshot`, `har`, `cookies`,
   `storage`.
2. A default for the jobs that say nothing, at three levels in a spec: experiment, session, job.
3. Nothing changes for a crawler, spec or lock that does not use the setting: same objects, same
   bytes, same lock hash.
4. Every reader can tell "not stored because not asked for" from "asked for and missing".

## Non-goals

- Changing how an artifact is encoded. `capture_profile` keeps deciding that (JPEG screenshot,
  session-storage pointers, the separate `page-finalsource` object).
- Saving the *time* of collecting an artifact. Everything except the HAR is still read from the
  browser and dropped at write time (§3). Skipping the reads is a possible later optimisation.
- A GUI control for the setting.
- `capture` on a `template:` or `repeat:` item in pmspec (§6). The steps inside carry their own.
- Removing the MITM recorder from the browser's path per job. Only the capture is skipped, as
  under `compact` today.
- Retention or deletion of data already in MinIO.

## Anti-goals

Each of these would make the feature a failure even if it works:

- A setting that stores **less** than the spec asked for. An unreadable value stores what the
  crawler stores with no setting at all.
- A job with `capture: none` reported as `warning` ("no browser data recorded") or
  `WARNING_JOBDATA`.
- A reader that reports "not requested" as missing evidence, or missing evidence as "not
  requested".
- Losing a lambda job's decision payload, the proxy-location entry, the job warnings or the
  captcha record under any setting.

## Approaches considered

**A. Per-job list of what to keep, with defaults above it (chosen).** A `capture` setting on any
job: `none`, `all`, or a list of artifacts; defaults per session and per experiment; the existing
`capture_profile` keeps deciding the encoding. Most work (runner, pmspec, readers), and the only
one that gives both halves of the request.

**B. Per-job level only (`none | compact | full`).** A job overrides the crawler's profile with one
of three fixed levels. Smallest change, since the runner's profile switch exists. Rejected: it
cannot say "HTML only, no screenshot", which is the "how" the user asked for.

**C. Rules per crawler.** One preference maps job type or task name to what to keep. One place to
edit, but not job-level: two visits in one session cannot differ unless their task names do.

The user picked A on 2026-12-21.

## Design

### 1. The setting

One value, spelled the same everywhere:

| value | meaning |
|---|---|
| `none` | store no browser artifact for this job |
| `all` | store every artifact |
| a list of names | store exactly those |

Artifact names:

| name | what it covers in the `static-jobdata` ZIP | also |
|---|---|---|
| `html` | `_page_finalsource_<id>.html` | the separate `finalsource/…-page-finalsource-…` object, when the profile is `full` |
| `screenshot` | `_page_screenshot_<id>.png` or `.jpg` | |
| `har` | `_trafic_har_<id>.json` | whether the HAR capture is started at all |
| `cookies` | `_page_cookies_<id>.json` | |
| `storage` | `_page_localstorage_<id>.json` and `_page_sessionstorage_<id>.json` (or its `_ref_` pointer) | |

`storage` is one name for local and session storage together (author's call: nobody has asked for
one without the other, and one name fewer is one mistake fewer).

**Always stored, whatever the setting:** `_proxy_location_`, `_job_warnings_`, the new manifest
(§4), the `static-captcha` object, a lambda job's `lambda-jobdata` object, and any other
job-type-specific writer (`SelectionWriter`). They are the evidence trail.

All but one are small. The exception is `lambda-jobdata`: its input entry
(`_lambda_input_jobdata_`) holds the full page source the decision was made on
(`LambdaSelectJobHandler` puts `driver.getPageSource()` into the lambda input). So a
`lambda_select` job with `capture: none` still stores that page, once, inside its decision
payload. This is deliberate in this version: the payload is the record of what the decision
function saw, the `compact` profile already relies on it for the same reason, and trimming it
means changing the lambda handler and its writer. The docs must say so plainly, because someone
who sets `none` on a select job will otherwise expect nothing to be stored.

On the wire the value is a job **behaviour** named `capture` whose value is a string: `none`,
`all`, or the names joined by commas, lower case (`html,screenshot`). The runner reads it
case-insensitively and ignores surrounding whitespace.

### 2. Resolution in the runner

For each job, the first of these that is present decides:

1. the job's `capture` behaviour;
2. the crawler's active `capture` configuration preference (same value format), which exists so
   that an experiment built in the GUI or with the `pm_` tools can set a bot-wide default without
   touching every job;
3. the crawler's `capture_profile`: `full` means all artifacts, `compact` means all but `har`.
   This is today's behaviour and writes no manifest.

This mirrors the `consent` behaviour (`ConsentPolicy`: job behaviour, then crawler preference, then
default).

A value that is present but cannot be read (empty, an unknown name anywhere in the list) makes the
job behave as if **no level had set anything**: the profile default of level 3, no manifest, and
one WARN log line naming the job or configuration and the value. It does not fall through to the
next level, because falling through from a garbled job value to a crawler's `none` would store
less than someone meant to; and it does not resolve to `all`, because that would bring the HAR
back on a `compact` crawler for a typo. pmspec rejects such values at compile time, so this only
guards hand-made input.

Two decisions made during implementation: a `capture` behaviour row that is present with a null
value (which is how the API delivers an empty string) is unreadable, like any other value that
cannot be read, and does not fall through. An **inactive** `capture` behaviour row is treated as
absent, the same as an inactive `capture` preference.

An explicit value beats the profile: `all`, or a list naming `har`, asks for a HAR on a `compact`
crawler too. It does not beat the box. A HAR is recorded only where this runner can record one for
this job: the recorder is on, `har.recording.enabled` is true, and the job type is not in
`har.recording.excludeJobTypes`. So `har` means "the HAR, where this runner records one for this
kind of job", and a default of `[html, har]` does not start capturing waits and scrolls. Where a
HAR is asked for and the box does not record one, the manifest says so (§4).

### 3. Collect as today, store selectively

The runner keeps reading page source, screenshot, cookies and both storages after every job,
exactly as now. Three checks depend on those reads and stay untouched:

- the challenge-page and captcha check reads the page source;
- the lambda decision is made on the page source;
- the dead-browser warning fires when page source, screenshot, local and session storage are
  **all** unavailable. Because the reads still happen, a healthy browser under `capture: none`
  never trips it, and a dead one still does.

The selection is applied in two places only:

- **HAR:** `startCapturing` is called only when `har` is wanted and available (§2). This replaces
  today's `recordsHar(profile, jobTypeRecordsHar)` decision.
- **Write:** the recorded data carries the resolved selection; `JobDataWriter` writes an entry only
  if its artifact is selected, and the separate `PageSourceWriter` runs only if `html` is selected
  and the profile writes a separate page source (extending today's `keepsWriter`).

**Session-storage pointers (`compact`).** A job that does not store `storage` takes no part in the
dedup: it is not checked, gets no pointer, and never becomes the job a later pointer names. The
existing rule (point only at a full copy whose write succeeded) is otherwise unchanged.

**`none` still writes the archive.** It holds the location entry, the manifest and any warnings: a
few hundred bytes. Every job keeps exactly one `static-jobdata` object and one `reports` row, so
`WARNING_JOBDATA` keeps meaning "the write failed" and no reader has to learn that a job may have
no archive at all (author's call).

### 4. The manifest

When the selection came from a job behaviour or a crawler preference (levels 1 and 2 above), the
ZIP gets one more entry, `<datePrefix>_capture_<jobId>.json`:

```json
{"requested": ["html", "screenshot", "har"], "unavailable": ["har"], "stored": ["html"],
 "source": "job", "profile": "compact"}
```

- `requested`: the resolved selection, in the canonical order `html, screenshot, har, cookies,
  storage`; `[]` for `none`; all five for `all`.
- `unavailable`: the requested artifacts this runner does not record for this job. Today that can
  only be `har` (recorder off, `har.recording.enabled=false`, or an excluded job type). `[]`
  otherwise.
- `stored`: the requested artifacts that were actually written. `storage` counts as stored if
  either storage entry (or a pointer) was written.
- `source`: `job` or `crawler`.
- `profile`: `full` or `compact`.

A reader's rule, identical everywhere:

| manifest | artifact | label |
|---|---|---|
| absent | present or absent | as today: the reader reports what it finds and claims nothing about the rest |
| present | not in `requested` | **not requested** |
| present | in `unavailable` | **not recorded by this runner for this job** |
| present | in `requested`, not in `unavailable`, not in `stored` | **requested, missing** |

No manifest is written at level 3, so an unaffected job's archive is byte-for-byte what it is
today.

A requested artifact that could not be stored does **not** change the job's status. That is how a
missing page source or screenshot is treated today (a log line, no warning), and the one case the
status does cover, a dead browser, is unchanged. A `har` that a job or crawler value asks for on a
box whose recorder is off, or with `har.recording.enabled=false`, is logged at WARN once per queue
and listed under `unavailable`; an excluded job type is listed there without a log line, since it
is the normal case for waits and scrolls (author's call; see "Calls made by the author").

### 5. Runner changes (`primemover_runner`)

- `primemover.capture.CaptureSelection`: parses a value, resolves the three levels, answers
  `stores(artifact)`, and reports its source. Unit-tested like `CaptureProfile` and `ConsentPolicy`.
- `BaseJob` / `IJob`: a `capture` field, set from the behaviours in
  `PrimemoverApiConverter.setBaseFields`, next to `consent`. Two job types are built by
  constructors that never call `setBaseFields` (`ClearStorageJob`, `AssertProxyByOxylabsJob`);
  the field must be set on those paths too, or those jobs store everything under a `none` default
  without saying so. A test walks every job type the converter can build and checks the field
  arrives.
- `TaskOperator`: resolve once per job next to `CaptureProfile.of(...)`; decide the HAR capture
  from it; attach it to the recorded data; skip the session-storage dedup when `storage` is not
  selected; extend `keepsWriter`.
- `RecordedJobData` / `JobDataWriter`: carry the selection, filter the entries, write the manifest.
- `application.properties`: a comment beside the `capture_profile` one. No new property.

The change is written against runner `origin/master` (a local `master` may be stale and lack
`CaptureProfile`) and then carried onto each box's `combined/*` branch, as every runner fix is.
That is a hand port, not a clean cherry-pick: `TaskOperator.runJobInContext` differs by several
hundred lines between `origin/master` and the box branches, and the frozen-browser HAR stop exists
only on the box branches. A jar without the change ignores the behaviour and the preference and
stores everything, which is the safe direction, so nothing has to be deployed in step.

### 6. pmspec changes (`primemover-orchestrator`)

Three places take `capture`, innermost wins:

```yaml
defaults:
  capture: none                      # every job of the experiment
crawlers:
  - from_design: true
    name: "bot_{condition}_{replica:02d}"
    session:
      capture: [html]                # every job of this session
      workflow:
        - visit: https://www.bing.com
        - type: {selector: "#q", text: "{term}", submit: true}
          capture: [html, screenshot]    # this job
        - wait: 30s
          capture: none
```

- `defaults.capture`, in fleet specs and runs specs.
- `session.capture`, and the same key on each `additional_sessions` entry.
- `capture` as a sibling key on a shorthand workflow item. It has to be a sibling, not an option
  inside the job's dict, because `visit` and `wait` take a scalar and have no dict form.
- A full job definition (`type: visitjob`, `behaviors: {...}`) sets `capture` in its `behaviors`
  like any other behaviour; the session and experiment defaults apply to it when it does not.
- On a `template:` or `repeat:` item `capture` is not read, and under the strict contract that is
  a compile error with a hint to put it on the steps inside. Steps inside a template or a repeat
  take `capture` like any other step.

Accepted values: `none`, `all`, one artifact name, or a non-empty list of distinct artifact names.
Anything else, including an empty list, is a compile error.

**Compilation.** The effective value is resolved at compile time and written as the job's `capture`
behaviour, names in canonical order. A job for which no level sets anything gets **no** behaviour,
so a spec that does not use the feature compiles to the lock it compiles to today, and existing
locks keep verifying. pmspec never writes the crawler-level `capture` preference: per-job
behaviours keep the lock explicit about every job, and `verify` already compares behaviours. The
cost is one more behaviour row per affected job in the API database, which is small beside the
objects it saves (author's call).

`capture` joins the job registry as a behaviour every job type accepts, so `pmspec schema job
<type>`, the generated schema and the MCP's `get_job_type_schema` show it. `capture_profile` stays
a plain crawler preference, written as today.

### 7. Reader changes (`primemover-orchestrator`)

- `orchestrator/logs/jobdata_s3.py`: read the manifest out of a `static-jobdata` archive and
  expose it (`None` when absent).
- `orchestrator debug job` (`orchestrator/debug/job_debugger.py`, printed in `orchestrator/cli.py`):
  today it lists the artifacts it found and says nothing about the ones it did not. With a
  manifest it lists all five artifacts with their §4 label. This is a display change only: no new
  error or warning, and nothing for a job without a manifest, so no crawler lookup is needed.
- The unreachable-store rule does not change: no archive at all is still missing evidence.

Nothing that reads the decision verdict is affected: it is on the job row and in `lambda-jobdata`,
both outside the setting. `pmspec audit`, `status`, `verify` and the canary need no change.

### 8. API

Behaviours are free name/value rows; the API has no list of allowed names (it knows neither
`consent` nor `captchaMode`). So a `capture` behaviour on any job type should round-trip through
upload and the runner's work feed unchanged. The builder confirms this against the API's upload
path before relying on it; if it does not hold, that is a change to this design, to be raised.

### 9. Documentation

- `docs/pmspec.md`: a "What each job stores" section, with the example above and the rule that
  `capture` chooses what and `capture_profile` chooses how.
- `docs/integration-contract.md`: the behaviour, the preference, the resolution order, the manifest
  and the reader's table, next to the job-data sections.
- `CLAUDE.md`, "Where job data goes": two or three sentences and a pointer.
- The runner's `application.properties` comment.

## Verification

- Runner unit tests: parsing (every accepted form, every garbled form resolving to all), the three
  resolution levels, the HAR decision table (wanted × recorder × job type × profile), the writer's
  entries and manifest for `none`, a subset and `all`, the dedup skip, and that a job with no
  setting produces today's archive with no manifest.
- pmspec tests: each level and their precedence, the strict errors (bad value, empty list,
  `capture` on a template/repeat item), canonical ordering, and that a spec without the key
  compiles to a byte-identical lock.
- Reader tests: the four rows of the §4 table.
- Live acceptance, on a runner-only box or a Chrome-only dev stack, never on ex63 while a study
  runs: one session with a `none` job, an `[html]` job and an unset job; read the three archives
  from MinIO and check their entries, manifests, sizes and that all three jobs are `success`.

## Left to the builder

- Class and method names beyond those given, and where the selection rides on the recorded data.
- Whether `pmspec preview` / the summary shows the capture setting per session.
- How the registry expresses "a behaviour every job type accepts".
- Whether the live acceptance becomes an automated e2e scenario or stays a documented manual check.
- The order of the work, except that the runner change and the pmspec change are independent and
  either can land first.

## Calls made by the author

These were not decided with the user and are open to correction:

1. `storage` covers local and session storage together.
2. `none` still writes a tiny archive rather than no object.
3. A requested artifact that cannot be stored does not change the job's status; a `har` requested
   on a recorder-off box is a WARN log line per queue and an `unavailable` manifest entry, not a
   job `warning`.
4. The runner also reads a crawler-level `capture` preference, for experiments not built with
   pmspec; pmspec itself only writes job behaviours.
5. An explicit `har` beats the `compact` profile but not the runner's job-type exclusion list.
6. Artifacts other than the HAR are still collected and only dropped at write time.
7. `capture` is not accepted on `template:` / `repeat:` items in this version.
8. A lambda job's decision payload, including the page source in its input, is stored whatever the
   setting (§1).
9. An unreadable value behaves as if nothing were set (the profile default), not as `all`.
10. The readers label artifacts; they do not raise a new diagnostic for a requested artifact that
    is missing.
