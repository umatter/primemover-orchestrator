# Job-level capture setting Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let each job say which artifacts it stores (`none`, `all`, or a subset of `html`, `screenshot`, `har`, `cookies`, `storage`), with defaults per session and per experiment, so an experiment stores only what it will analyse.

**Architecture:** The runner resolves one `CaptureSelection` per job (job behaviour, then crawler preference, then the existing `capture_profile`), keeps reading everything from the browser, and applies the selection only when it starts the HAR capture and when it writes the archive, which gains a manifest entry. pmspec resolves the three spec levels at compile time into a per-job `capture` behaviour. The orchestrator's readers label each artifact from the manifest.

**Tech Stack:** Java 25 / Spring Boot / JUnit 5 + AssertJ + Mockito (runner); Python 3.10+, Click, pytest (pmspec, orchestrator).

**Spec:** `docs/superpowers/specs/2026-12-21-job-capture-setting-design.md`. Read it first; section numbers below (§) refer to it.

**Two parts, one plan.** Part A (runner) and Part B (orchestrator) share only the wire contract below, can be built in either order or in parallel, and each ends in its own PR. They are in one document because that contract must not drift between them.

## Global Constraints

- **Wire contract.** A job behaviour named `capture`; a crawler configuration preference named `capture`. Value: `none`, `all`, or artifact names joined by commas. Artifact names, in canonical order: `html, screenshot, har, cookies, storage`.
- **Manifest entry** in the `static-jobdata` ZIP: `<datePrefix>_capture_<jobId>.json` with exactly the keys `requested`, `unavailable`, `stored` (lists of artifact names, canonical order), `source` (`job` | `crawler`), `profile` (`full` | `compact`).
- **Nothing changes when the setting is unused:** a spec without `capture` compiles to a byte-identical lock; a job with neither behaviour nor preference writes today's archive with no manifest.
- **Never store less than asked.** An unreadable value behaves as if no level had set anything (the profile default, no manifest, one WARN line). It never falls through to the next level and never becomes `all`.
- **Always stored:** `_proxy_location_`, `_job_warnings_`, the manifest, the `static-captcha` object, `lambda-jobdata`, `SelectionWriter` output.
- **The browser reads do not become conditional.** Page source, screenshot, cookies, local and session storage are read after every job as today. Only the HAR capture start and the write are gated.
- No `primemover_api` or GUI change. No deploy to any box: carrying the runner change onto `combined/*` box branches and restarting a runner are outside this plan and need the user's go-ahead.
- **Runner workspace:** the local checkout sits on a box branch. Work in a worktree off `origin/master`: `git -C ~/tools/primemover_runner fetch origin && git -C ~/tools/primemover_runner worktree add ../primemover_runner-jobcapture -b feat/job-capture-setting origin/master`. Run Maven from the worktree root: `mvn -q -pl primemover-runner -am test -Dtest=<Class> -Dsurefire.failIfNoSpecifiedTests=false`.
- **Orchestrator workspace:** the main checkout has unrelated uncommitted changes (among them `pmspec/tests/test_spec.py`). Do not stage or touch them. Work in a worktree: `git worktree add ../primemover-orchestrator-jobcapture -b feat/job-capture-setting master`, with the venv symlinked in as in `../primemover-orchestrator-ssref`. Line length 100; `make check` must pass before a push.
- Commit messages follow the repos' style (`runner: …`, `pmspec: …`) and end with `Co-Authored-By: Claude Fable 5.2 <noreply@anthropic.com>`.

## Review Focus

Conditions the spec implies that are most likely to bite; each has a test in the task named.

1. **A YAML value that is not a string or list:** `capture: no` / `off` (PyYAML gives `False`), or `capture:` left empty (`None`). Expected: a compile error that says to write `none`, never "unset". Test in B1.
2. **A hand-made wire value with quotes, case or spaces:** preference value `"None"` (JSON-quoted, as the GUI stores strings) or ` HTML , Screenshot `. Expected: read as intended. Test in A1.
3. **An inactive `capture` preference** (`active: false`). Expected: ignored, as an inactive `capture_profile` is. Test in A1.
4. **A manifest from a newer runner** naming an artifact this reader does not know, or carrying extra keys. Expected: no crash; the unknown name is labelled like any other. Test in B4.
5. **A dead browser under `capture: none`.** Expected: the "no browser data recorded" warning still fires, because the reads still happen. No unit test reaches that inline block of `runJobInContext`, so this one is a reading check, not a test: the reviewer of A4 confirms that the diff makes none of the page-source, screenshot, cookie or storage reads conditional and leaves the dead-browser block untouched.

---

# Part A: runner (`primemover_runner`, worktree `../primemover_runner-jobcapture`)

Paths below are relative to `primemover-runner/src/`.

### Task A1: `CaptureSelection`: parse and resolve

**Files:**
- Create: `main/java/primemover/capture/CaptureSelection.java`
- Test: `test/java/primemover/capture/CaptureSelectionTest.java`

**Interfaces:**
- Consumes: `primemover.capture.CaptureProfile` (`FULL`, `COMPACT`, `recordsHar()`), `primemover.api.model.Configuration` / `Preference` (read as `CaptureProfile.of` reads them).
- Produces:

```java
public final class CaptureSelection {
	public enum Artifact { HTML, SCREENSHOT, HAR, COOKIES, STORAGE;   // declaration order = canonical order
		public String wireName();                                  // lower case
	}
	public enum Source { JOB, CRAWLER, PROFILE }
	public static final String BEHAVIOUR = "capture";
	public static final String PREFERENCE = "capture";

	/** Empty = unreadable. Never called with null (null means absent). */
	static Optional<EnumSet<Artifact>> parse(String value);

	public static CaptureSelection resolve(@Nullable String jobBehaviour,
			@Nullable Configuration rawConfiguration, CaptureProfile profile, @Nullable Long jobId);

	public boolean stores(Artifact artifact);
	public Set<Artifact> requested();        // canonical order
	public Source source();
	public CaptureProfile profile();
	public boolean writesManifest();         // source != PROFILE
}
```

- [ ] **Step 1: Write the failing tests** in `CaptureSelectionTest` (style of `CaptureProfileTest` and `ConsentPolicyTest`; build preferences the way `CaptureProfileTest` does):

  - `parse`: `"none"` → empty set; `"all"` → all five; `"html,screenshot"` → {HTML, SCREENSHOT}; `" HTML , Screenshot "` → same; `"html,html"` → {HTML}; `""`, `"   "`, `"html,video"`, `"none,html"`, `"[\"html\"]"` → `Optional.empty()`.
  - `resolve`, job level: behaviour `"html"`, crawler preference `none`, profile FULL → requested {HTML}, source JOB, `writesManifest()` true.
  - crawler level: behaviour `null`, preference `screenshot,cookies` → source CRAWLER. Preference value `"\"None\""` (JSON-quoted) → requested empty, source CRAWLER.
  - inactive preference (`active=false`), behaviour `null`, profile COMPACT → source PROFILE, stores everything except HAR, `writesManifest()` false.
  - profile level: FULL → all five; COMPACT → all but HAR.
  - explicit beats profile: behaviour `"all"` on COMPACT → `stores(HAR)` true; behaviour `"har"` on COMPACT → true.
  - unreadable job value does not fall through: behaviour `"htlm"`, preference `none`, profile COMPACT → source PROFILE, stores HTML, SCREENSHOT, COOKIES, STORAGE, not HAR.
  - unreadable preference, behaviour `null` → source PROFILE.
  - `null` configuration and `null` preferences list → profile level, no exception.

- [ ] **Step 2: Run** `mvn -q -pl primemover-runner -am test -Dtest=CaptureSelectionTest -Dsurefire.failIfNoSpecifiedTests=false`. Expected: compilation failure, `CaptureSelection` does not exist.

- [ ] **Step 3: Implement `CaptureSelection`.** Preference lookup mirrors `CaptureProfile.of` (name compared case-insensitively after `strip()`, inactive skipped, one pair of surrounding double quotes removed). An unreadable value logs one WARN naming the job id or the configuration id and the raw value, then yields the profile-level selection. Class Javadoc states the three levels and the never-store-less rule.

- [ ] **Step 4: Run** the same command. Expected: all tests pass.

- [ ] **Step 5: Commit** `runner: CaptureSelection resolves what a job stores (job, crawler, profile)`.

### Task A2: every job carries its `capture` behaviour

**Files:**
- Modify: `main/java/primemover/model/jobs/BaseJob.java` (next to `consent`)
- Modify: `main/java/primemover/api/converter/PrimemoverApiConverter.java` (`setBaseFields`, and the `ClearStorageJob` / `AssertProxyByOxylabsJob` conversions near lines 514 and 524)
- Modify: `main/java/primemover/capture/CaptureSelection.java` (add the convenience overload)
- Test: `test/java/primemover/api/converter/PrimemoverApiConverterCaptureTest.java`

**Interfaces:**
- Produces: `BaseJob#getCapture(): String` / `setCapture(String)` (null = no behaviour), and
  `CaptureSelection.resolve(IJob job, @Nullable Crawler crawler, CaptureProfile profile)`, which reads the job's behaviour the way `ConsentPolicy.resolve(IJob, Crawler, …)` reads `consent` and the crawler's `getRawConfiguration()`.

- [ ] **Step 1: Write the failing test.** `everyJobTypeCarriesCapture`: for **every** API job type the converter's dispatch accepts (enumerate them from the converter's own switch/if chain, so a type added later without the field fails the test), convert a minimal job whose behaviours include `capture=html,cookies` plus whatever that type requires, and assert `((BaseJob) job).getCapture()` equals `"html,cookies"`. Second test `absentBehaviourIsNull`: same job without the behaviour → `getCapture()` is null. Name `clearstoragejob` and the Oxylabs assert type explicitly in the test's Javadoc as the two that bypass `setBaseFields`.

- [ ] **Step 2: Run** `-Dtest=PrimemoverApiConverterCaptureTest`. Expected: fails to compile (`getCapture`).

- [ ] **Step 3: Implement.** Field and accessors on `BaseJob`; `job.setCapture(behaviours.get(CaptureSelection.BEHAVIOUR))` in the seven-argument `setBaseFields`; the same call on the two constructor paths.

- [ ] **Step 4: Run** the test, then `-Dtest=CaptureSelectionTest`. Expected: pass.

- [ ] **Step 5: Commit** `runner: every job type carries its capture behaviour`.

### Task A3: the archive stores the selection and says what was asked

**Files:**
- Modify: `main/java/primemover/runner/RecordedJobData.java`
- Modify: `main/java/primemover/service/datawriter/JobDataWriter.java`
- Test: `test/java/primemover/service/datawriter/JobDataWriterCaptureTest.java`

**Interfaces:**
- Consumes: `CaptureSelection` (A1).
- Produces on `RecordedJobData`:
  `void setCaptureSelection(@Nullable CaptureSelection selection)`, `@Nullable CaptureSelection getCaptureSelection()`,
  `void setCaptureUnavailable(Set<CaptureSelection.Artifact> unavailable)`, `Set<CaptureSelection.Artifact> getCaptureUnavailable()` (empty by default).
  A null selection means "no selection attached": write every entry that has data, no manifest. That keeps every existing test and caller valid.

- [ ] **Step 1: Write the failing tests** (helpers as in `JobDataWriterCompactTest`; key entries by the name after the date prefix). Recordings hold page source, a screenshot, a HAR string, cookies, local and session storage, location info and one warning.

  - `noSelectionIsUnchanged`: no selection → the same entry set `JobDataWriterCompactTest#defaultIsUnchanged` style asserts for this data, and no `capture_` entry.
  - `profileLevelWritesNoManifest`: selection resolved at PROFILE/FULL → all entries, no `capture_` entry.
  - `none`: job-level `none` → entries are exactly location, `capture_<id>.json`, warnings. Manifest JSON equals `{"requested":[],"unavailable":[],"stored":[],"source":"job","profile":"full"}`.
  - `subset`: job-level `html,screenshot` on COMPACT → entries: location, page source, screenshot, manifest, warnings; no HAR, cookies, local or session storage. Manifest `requested` and `stored` both `["html","screenshot"]`, `profile` `"compact"`.
  - `requestedButMissing`: crawler-level `html,cookies`, recordings without cookies → `stored` is `["html"]`, `source` `"crawler"`.
  - `unavailableHar`: job-level `all`, no HAR recorded, `setCaptureUnavailable({HAR})` → `requested` has all five, `unavailable` `["har"]`, `stored` lacks `har`.
  - `storagePointerCountsAsStored`: selection includes STORAGE, recordings carry a `SessionStorageRef` → the `_ref_` entry is written and `stored` contains `storage`.
  - `storageNotSelectedDropsPointerToo`: selection without STORAGE, recordings carry a ref → neither storage entry nor ref entry.

- [ ] **Step 2: Run** `-Dtest=JobDataWriterCaptureTest`. Expected: fails to compile.

- [ ] **Step 3: Implement.** In `JobDataWriter.writeData`, each browser entry is written only if it has data **and** (selection is null or `selection.stores(…)`); track which artifacts were written; when `selection != null && selection.writesManifest()`, write `_capture_<jobId>.json` before the warnings entry, serialised with the `ObjectMapper` already there, keys in the order `requested, unavailable, stored, source, profile`.

- [ ] **Step 4: Run** `-Dtest='JobDataWriter*Test'`. Expected: the new tests and the existing `JobDataWriterCompactTest` / `JobDataWriterWarningsTest` pass.

- [ ] **Step 5: Commit** `runner: the job-data archive stores the selected artifacts and a capture manifest`.

### Task A4: `TaskOperator` applies the selection

**Files:**
- Modify: `main/java/primemover/runner/TaskOperator.java` (the block from `CaptureProfile.of(…)` to `sessionStorageDedup.written(…)`, and the static helpers `recordsHar`, `keepsWriter`, `recordSessionStorage`)
- Modify: `main/java/primemover/capture/HarRecordingFilter.java` (expose the global switch)
- Modify: `config/application.properties` (comment beside the `capture_profile` one, primemover-runner/config/)
- Test: `test/java/primemover/runner/TaskOperatorCaptureSelectionTest.java`; update `TaskOperatorCaptureProfileTest` for the changed signatures

**Interfaces:**
- Consumes: A1 to A3.
- Produces (static, package-private, in `TaskOperator`):

```java
static boolean recordsHar(CaptureSelection selection, boolean runnerRecordsHar);
static Set<CaptureSelection.Artifact> unavailable(CaptureSelection selection, boolean runnerRecordsHar);
static boolean keepsWriter(CaptureSelection selection, IDataWriter writer);
static void recordSessionStorage(IJobDataRecorder recorder, IJob job, @Nullable String storage,
		CaptureSelection selection, SessionStorageDeduplicator dedup);
```
  and `HarRecordingFilter#isEnabled(): boolean` (the `har.recording.enabled` value).
  `runnerRecordsHar` is `recorderEnabled && harRecordingFilter.shouldRecordHar(job)`, with a new `@Value("${recorder.enabled:false}") boolean recorderEnabled` (the default matches `Config`'s `matchIfMissing` on `NoRecordingProxy`).

- [ ] **Step 1: Write the failing tests.**
  - `harDecisionTable`: `recordsHar` is true only when the selection stores HAR **and** `runnerRecordsHar`. Rows: PROFILE/FULL × true → true; PROFILE/COMPACT × true → false; job `har` on COMPACT × true → true; job `html` × true → false; job `all` × false → false.
  - `unavailableIsTheWantedHarTheRunnerDoesNotRecord`: job `all` × `runnerRecordsHar=false` → {HAR}; job `html` × false → empty; job `all` × true → empty. (The caller attaches the result only when `selection.writesManifest()`.)
  - `writers`: `keepsWriter` for a `PageSourceWriter`: PROFILE/FULL → true; PROFILE/COMPACT → false; job `html` on FULL → true; job `screenshot` on FULL → false; job `html` on COMPACT → false. For a `JobDataWriter`: always true, including job `none`.
  - `storageNotSelectedSkipsDedup`: job `html` on COMPACT, two jobs with identical session storage → the recorder gets the storage set, no ref is set, and a later job that does select STORAGE with the same content gets **no** pointer to either (it stores in full).
  - `storageSelectedDedupesAsBefore`: job `storage` on COMPACT behaves as `TaskOperatorCaptureProfileTest#sessionStorage` does today.
  - `writtenForAJobThatNeverCheckedIsHarmless`: `dedup.written(id, true)` for a job never passed to `check` does not make it a pointer target.

- [ ] **Step 2: Run** `-Dtest='TaskOperatorCapture*Test'`. Expected: fails to compile.

- [ ] **Step 3: Implement.** In `runJobInContext`: resolve `CaptureSelection.resolve(job, context.getCrawler(), captureProfile)` once, right after the profile; decide the HAR start with `recordsHar`; call `setCaptureSelection` on the job's recordings and, when `selection.writesManifest()`, `setCaptureUnavailable(unavailable(…))`. Keep `captureProfile` for `recordScreenshot` (the encoding). **Do not wrap any of the page-source, screenshot, cookie or storage reads in a condition.** When the selection wants HAR, `writesManifest()` is true, and the cause is the box (`!recorderEnabled || !harRecordingFilter.isEnabled()`) rather than the job type, log one WARN per `TaskOperator` instance (a boolean field beside `sessionStorageDedup`, which has the same per-session lifetime): `"HAR requested by capture setting but this runner records none (recorder.enabled={}, har.recording.enabled={})"`. Update the properties comment to describe the `capture` behaviour and preference in three lines and point at the orchestrator's `docs/integration-contract.md`.

- [ ] **Step 4: Run** `mvn -q -pl primemover-runner -am test` (whole module). Expected: all pass, including the adapted `TaskOperatorCaptureProfileTest`.

- [ ] **Step 5: Commit** `runner: a job's capture setting decides its HAR capture and what its archive holds`, push the branch and open a PR against `master` whose body links the spec and states that box branches need a hand port (§5).

---

# Part B: orchestrator (worktree `../primemover-orchestrator-jobcapture`)

### Task B0: carry the spec and the plan onto the branch

- [ ] **Step 0:** Confirm §8 before building on it: read `../primemover_api/app/Http/Requests/ExperimentUploadRequest.php` (the behaviour rules, near lines 56-60) and check that a behaviour is validated by shape only, with no list of allowed names per job type. If that does not hold, stop and raise it with the user; it changes the design.

- [ ] **Step 1:** Copy `docs/superpowers/specs/2026-12-21-job-capture-setting-design.md` and `docs/superpowers/plans/2026-12-22-job-capture-setting.md` from the main checkout into the worktree (they are untracked there), `git add` exactly those two files, commit `docs: design and plan for the job-level capture setting`. Leave the main checkout's other changes alone.

### Task B1: the value, in one place

**Files:**
- Create: `pmspec/spec/capture.py`
- Test: `pmspec/tests/test_capture.py`

**Interfaces:**
- Produces:

```python
ARTIFACTS: tuple[str, ...] = ("html", "screenshot", "har", "cookies", "storage")
BEHAVIOR = "capture"

def canonical_capture(value: Any) -> str:
    """'none' | 'all' | names joined by ',' in ARTIFACTS order. Raises ValueError."""
```

- [ ] **Step 1: Write the failing tests** (`pmspec/tests/test_capture.py`, self-contained like the other pmspec tests):
  - accepts: `"none"` → `"none"`; `"all"` → `"all"`; `"html"` → `"html"`; `" HTML "` → `"html"`; `["screenshot", "html"]` → `"html,screenshot"`; all five in any order → `"html,screenshot,har,cookies,storage"`.
  - rejects with `ValueError`, each message naming the accepted forms: `[]`; `["html", "html"]`; `["html", "video"]`; `"html,screenshot"` (message says to write a list); `["none"]`, `["all", "html"]`; `None` (message: say `none` or remove the key); `False` and `True` (message: YAML read `no`/`off`/`yes` as a boolean, write `none` or `all`); `3`; `{"html": True}`.

- [ ] **Step 2: Run** `pytest pmspec/tests/test_capture.py -v`. Expected: `ModuleNotFoundError`.

- [ ] **Step 3: Implement `canonical_capture`.**

- [ ] **Step 4: Run** the test file. Expected: pass.

- [ ] **Step 5: Commit** `pmspec: one canonical form for a capture value`.

### Task B2: the validator accepts `capture` in three places and nowhere else

**Files:**
- Modify: `pmspec/spec/validator.py` (`_KEYS_SESSION`, `_KEYS_DEFAULTS`, `_KEYS_DEFAULTS_RUNS`, `_validate_workflow_item`, the session and defaults value checks)
- Modify: `pmspec/spec/job_registry.py` (`JobRegistry.register` adds the common behaviour)
- Modify: `pmspec/spec/schema_gen.py`, regenerate `pmspec/schema/experiment-spec.schema.json`
- Test: `pmspec/tests/test_capture.py` (extend), `pmspec/tests/test_schema_gen.py` (must keep passing)

**Interfaces:**
- Consumes: `canonical_capture`, `BEHAVIOR` (B1).
- Produces: every `JobTypeSchema` returned by `JobRegistry.get_schema` / `list_all` has a non-required `capture` `BehaviorSchema` whose description names the accepted values and says it overrides the session and experiment defaults.

- [ ] **Step 1: Write the failing tests.** Use the smallest valid spec the other strict-contract tests use as a base.
  - valid, no errors and no drops: `defaults.capture: none`; `session.capture: [html]`; `additional_sessions[0].capture: all`; a shorthand step `{visit: "https://a.example", capture: [html, screenshot]}`; `{wait: "5s", capture: none}`; a full job with `behaviors: {capture: [html]}`; a step inside a template's item list carrying `capture`; a runs spec with `defaults.capture: none`.
  - errors (in `errors`, so `--lax` does not soften them), each path-prefixed: `session.capture: []`; a step `capture: [html, video]`; `defaults.capture: false`; a full job with `behaviors: {capture: "html,screenshot"}`.
  - drops under the strict contract: `capture` on a `template:` item and on a `repeat:` item, with the hint `put capture on the steps inside the template or repeat`; a full job with a sibling `capture:` key (existing `_FULL_JOB_KEYS` message).
  - a shorthand step with `capture` and a second job key (`visit` + `wait` + `capture`) still reports the `wait` drop and does not report `capture`.
  - `JobRegistry.get_schema("wait")` and `("visit")` both list a `capture` behaviour, not required.

- [ ] **Step 2: Run** `pytest pmspec/tests/test_capture.py -v`. Expected: the new tests fail (unknown key `capture`, etc.).

- [ ] **Step 3: Implement.** Add `"capture"` to the three key sets; validate each occurrence with `canonical_capture`, appending `f"{prefix}.capture: {e}"` to `errors`; in the shorthand branch exempt `capture` from the "only the first job shorthand is used" drop; in the template/repeat branch give `capture` its own hint; validate a full job's `capture` behaviour whether `behaviors` is a dict or the list form. In `schema_gen.py` describe `capture` (a `oneOf`: the two keywords, one artifact name, or a unique non-empty array of artifact names) for defaults, session and `workflowItem`; regenerate with `python -m pmspec.spec.schema_gen`.

- [ ] **Step 4: Run** `pytest pmspec/tests/test_capture.py pmspec/tests/test_schema_gen.py pmspec/tests/test_strict_contract.py -v`. Expected: pass. If an existing test counts a job type's behaviours, update the count there and say so in the commit body.

- [ ] **Step 5: Commit** `pmspec: capture is accepted on defaults, a session and a step`.

### Task B3: compile the three levels into job behaviours

**Files:**
- Modify: `pmspec/spec/parser.py` (`_expand_session`, `_expand_workflow_item` shorthand branch, `_normalize_job`)
- Test: `pmspec/tests/test_capture.py` (extend), `pmspec/tests/test_lock_runs.py` only if the runs path needs a fixture there

**Interfaces:**
- Consumes: `canonical_capture`, `BEHAVIOR`.
- Produces: in the expanded crawler JSON and the lock, an affected job has one behaviour `{"name": "capture", "value": "<canonical>", "description": "", "active": True}` (the `_make_behaviors` shape), appended after the job's other behaviours. A session dict never keeps a `capture` key.

- [ ] **Step 1: Write the failing tests.** Compile small specs through the same entry point `test_lock_build.py` uses and read the jobs' behaviours.
  - `step_wins_over_session_over_defaults`: `defaults.capture: none`, `session.capture: [html]`, steps: plain visit, visit with `capture: [screenshot, html]`, wait with `capture: all` → values `html`, `html,screenshot`, `all`.
  - `defaults_reach_every_job`: only `defaults.capture: none` → every job of every crawler and of an `additional_sessions` entry has `capture=none`.
  - `additional_session_has_its_own_default`: main session `capture: all`, extra session `capture: none`.
  - `template_and_repeat_steps`: steps inside a template and inside `repeat: {jobs: […]}` take their own `capture`, and the session default reaches the ones that set none.
  - `full_job`: `behaviors: {capture: [cookies, html]}` → `html,cookies`; a full job without it under `session.capture: none` → `none`; a full job in list-form behaviours is canonicalised the same way.
  - `session_key_does_not_leak`: the queue object has no `capture` key.
  - `unused_emits_nothing`: compile each spec in `pmspec/examples/` (none uses `capture`) and assert the string `capture` does not occur among any job's behaviour names. Byte-identity itself is held by the existing lock tests that pin content hashes (`pmspec/tests/test_lock_*.py`): they must pass in Step 4 **without any edit to an expected hash**; an edited hash there is a failed task, not a fixture update.
  - `runs_spec`: a runs spec with `defaults.capture: [html]` and one session step `capture: none` → the appended queues' jobs carry `html` and `none`.
  - `lock_roundtrip`: a lock compiled from a spec using all three levels passes `validate` on the lock and the summary round-trip helper `test_lock_summary_roundtrip.py` uses.

- [ ] **Step 2: Run** `pytest pmspec/tests/test_capture.py -v`. Expected: the new tests fail (no `capture` behaviour emitted).

- [ ] **Step 3: Implement.** In the shorthand branch, a sibling `capture` becomes the behaviour. `_normalize_job` rewrites a `capture` behaviour's value to its canonical form. `_expand_session` pops `capture`, takes `defaults.get("capture")` when the session has none, and appends the behaviour to every expanded job that lacks one (jobs from `workflow` and from `jobs:` alike). A `ValueError` from `canonical_capture` goes to `self.errors` with the session or step named.

- [ ] **Step 4: Run** `pytest pmspec/ -q`. Expected: all pass.

- [ ] **Step 5: Commit** `pmspec: defaults, session and step capture compile to a per-job behaviour`.

### Task B4: readers label artifacts from the manifest

**Files:**
- Modify: `orchestrator/logs/jobdata_s3.py`
- Modify: `orchestrator/debug/job_debugger.py` (`Artifacts`, `_find_artifacts`)
- Modify: `orchestrator/cli.py` (the "Artifacts Section" of `debug job`, near line 4249)
- Test: `orchestrator/tests/test_jobdata_capture_manifest.py`

**Interfaces:**
- Produces in `orchestrator/logs/jobdata_s3.py`:

```python
CAPTURE_ARTIFACTS: tuple[str, ...] = ("html", "screenshot", "har", "cookies", "storage")

@dataclass(frozen=True)
class CaptureManifest:
    requested: tuple[str, ...]
    unavailable: tuple[str, ...]
    stored: tuple[str, ...]
    source: str
    profile: str
    def label(self, artifact: str) -> str: ...
    def labels(self) -> dict[str, str]: ...      # CAPTURE_ARTIFACTS, then any other name the manifest mentions
    def to_dict(self) -> dict[str, Any]: ...     # the five fields plus "labels"

def parse_capture_manifest(raw: bytes | str) -> CaptureManifest | None
def read_capture_manifest(archive: bytes) -> CaptureManifest | None   # from a static-jobdata ZIP
```
  Labels, exactly: `"stored"`, `"not requested"`, `"not recorded by this runner for this job"`, `"requested, missing"`. Precedence: stored, then not requested, then unavailable, then missing.
- `Artifacts.capture: CaptureManifest | None = None`, serialised by `Artifacts.to_dict` under `"capture"` (`None` when absent).

- [ ] **Step 1: Write the failing tests** (ZIP helper as in `test_jobdata_compact_capture.py`).
  - the four labels from one manifest: requested `[html, screenshot, har]`, unavailable `[har]`, stored `[html]` → html `stored`, screenshot `requested, missing`, har `not recorded by this runner for this job`, cookies and storage `not requested`.
  - `read_capture_manifest` returns `None` for: an archive with no `_capture_<id>.json` entry; bytes that are not a zip; a manifest that is not JSON, is a JSON list, or lacks `requested` (each logged at WARNING, none raising).
  - a manifest with an unknown artifact `video` in `requested` and an extra key `runner_version` parses; `labels()` includes `video: "requested, missing"`.
  - an entry named `…_page_sessionstorage_ref_12.json` or `…_trafic_har_12.json` is never mistaken for the manifest (match on `_capture_<digits>.json` at the end of the name).
  - `JobDebugger._find_artifacts` on a store holding a `static-jobdata` archive with a manifest sets `artifacts.capture`, and on one without leaves it `None`; `to_dict()["capture"]["labels"]["har"]` is present in the first case.
  - CLI: `debug job` output (via `cli_runner`, debugger mocked to return a report with a manifest) contains `not requested` and the source; with `capture=None` the Artifacts section is exactly what it is today.

- [ ] **Step 2: Run** `pytest orchestrator/tests/test_jobdata_capture_manifest.py -v`. Expected: import errors.

- [ ] **Step 3: Implement.** `_find_artifacts` reads the manifest from the materialised job directory (`*_capture_*.json`, which `_materialise_from_store` already writes out as a plain file) with `parse_capture_manifest`. The CLI prints, under Artifacts, `Capture (<source>, <profile> profile):` and one line per artifact with its label. No new error or warning is raised anywhere (§7).

- [ ] **Step 4: Run** `pytest orchestrator/tests/test_jobdata_capture_manifest.py orchestrator/tests/test_jobdata_compact_capture.py -v`. Expected: pass.

- [ ] **Step 5: Commit** `debug job: label each artifact from the capture manifest`.

### Task B5: documentation

**Files:**
- Modify: `docs/pmspec.md` (new section "What each job stores", linked from the workflow shorthand reference)
- Modify: `docs/integration-contract.md` (new subsection after §7.2)
- Modify: `CLAUDE.md` ("Where job data goes")
- Modify: `.claude/skills/primemover-compose/SKILL.md` only if it lists job behaviours

- [ ] **Step 1: Write the docs.** They must state, in these words or closer to the reader's: `capture` chooses **what** a job stores and `capture_profile` chooses **how**; the three spec levels and their precedence; the value grammar; the always-stored list; **that a `lambda_select` job's decision payload keeps the page it decided on whatever the setting** (§1); the runner's three resolution levels and the never-store-less rule; the manifest and the four reader labels; that `har` means "where this runner records one for this job"; that a runner without the change stores everything.

- [ ] **Step 2: Run** `make check`. Expected: format, lint, type check and the full test suite pass.

- [ ] **Step 3: Commit** `docs: the job-level capture setting`, push, open a PR against `master` linking the spec and the runner PR.

### Task B6: live acceptance (needs the user's go-ahead; not automated)

Requires a runner built from Part A and pmspec from Part B. Never on ex63 while a study runs; read `~/control_room/nodes/<node>.md` and ask before any restart.

- [ ] **Step 1:** On a Chrome-only dev stack (`orchestrator up --dev`) or a runner-only box the user names, compile and upload in `test` mode a one-bot spec whose session has three jobs: a visit with `capture: none`, a visit with `capture: [html]`, a visit with no setting.
- [ ] **Step 2:** After the session, check: all three jobs are `success`; the first archive holds only location, manifest and (if any) warnings; the second holds the HTML and a manifest with `requested: ["html"]`; the third has no manifest and today's entries; `orchestrator debug job <id>` prints the labels for the first two and the unchanged section for the third.
- [ ] **Step 3:** Record the three archive sizes in the PR.
