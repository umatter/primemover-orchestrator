---
name: primemover-compose
description: "Use when the user wants to create or build up a PrimeMover experiment/bot/run via the orchestrator MCP write tools — e.g. \"compose a run on bot 14 that opens youtube then waits\", \"create an experiment with a bot\", \"add a wait job to run 40\", \"schedule a run\". Drives the pm_* write tools with a dry-run → confirm discipline against the local API only."
---

# /primemover-compose

Compose and manage PrimeMover experiments through the **orchestrator MCP write tools** (`pm_*`).
Every write is **dry-run by default**; you apply it only after the user confirms. Writes are
refused unless the API target is the local dev server (`localhost:8090`).

## Prerequisites

- The `primemover` MCP server is connected. If the `pm_*` tools (e.g. `pm_compose_run`) are not in
  the available tools, tell the user to start it (`primemover-orchestrator/scripts/mcp-server.sh`,
  or `--http --port 8100` + `claude mcp add`) and stop.
- The local API is up on `:8090` (`orchestrator status` shows API RUNNING). If not, tell the user
  to run `orchestrator up` first.

## Entity model (the hierarchy you're building)

```
Experiment  →  Bot (crawler = agent + proxy + configuration)  →  Run (queue)  →  Job  →  Behaviour
```

- A **Bot** is composed from **Library** blocks: an agent (browser identity), a proxy (connection),
  and a configuration (profile). Creating a *new* bot needs those ids.
- A **Run** is a scheduled session (name + start_at + timezone).
- A **Job** is one ordered step with a `type`; its parameters are **Behaviours** (`name → value`).

## The tools

Read (orient first): `list_experiments`, `list_crawlers`, `list_queues`, `list_library`
(agents/proxies/configurations with ids), `get_experiment`, `get_crawler`, `get_queue`, `get_job`,
`list_job_types`, `get_job_type_schema`.

Write (all take `confirm` — omit for a preview, pass `confirm=true` to apply):
`pm_create_experiment`, `pm_add_bot`, `pm_create_run`, `pm_add_job`, `pm_set_behaviour`,
`pm_activate_run`, `pm_delete`, and the composite **`pm_compose_run`**.

## Playbook

### Step 1 — Orient
Run `list_experiments` (and `list_crawlers` if the target is an existing bot). Confirm the ids you'll
act on. Never guess an id — read it.

### Step 2 — Pick the path
- **Compose a run on an existing bot** (most common, cleanest): you need a `crawler_id` from
  `list_crawlers`. Go to Step 3.
- **Create a whole new experiment + bot**: call `pm_create_experiment(name, contact, ...)` —
  **`contact` is required** (an email address; omitting it fails with a 422) — (confirm), then get
  the Library block ids with **`list_library`** (agents / proxies / configurations), and call
  `pm_add_bot(experiment_id, name, agent_id, proxy_id, configuration_id)` (dry-run → confirm). Then Step 3.
- **Factorial / multi-arm design**: don't hand-build every cell. Write the YAML DSL and use the spec
  tools — `get_spec_template` → `validate_experiment_spec` → `preview_factorial_design` →
  `compile_experiment_spec(yaml, files=…, seed=…, git_commit=…, spec_path=…)` — the MCP cannot
  see the spec's repo, so pass its short HEAD (`-dirty` if unclean) and the spec's repo-relative
  path, then write the returned lock into that repo and commit it →
  `upload_experiment(lock, mode='test', dry_run=true)` then `dry_run=false`;
  `verify_experiment(id, lock)` afterwards. Never upload a spec; `real` mode refuses a lock with
  no commit. A **runs** lock (`kind: runs`, adding sessions to an existing fleet) needs
  `upload_experiment(lock, mode=…, experiment_id=<id>)` — without `experiment_id` it is refused,
  since it appends to the experiment its base fleet lock created; pass the fleet lock's text in
  `compile_experiment_spec(files={"<name runs_for: uses>": <lock text>})` to compile one. The DSL, and the treatment-param traps
  (pi/psi/kappa/tau are **0/1 switches**), are in the `doc://pmspec` and
  `doc://treatment-params` MCP resources.
- **A lock over ~200 KB does not fit in a tool call** (it travels through the context; a 500-bot
  lock is megabytes). Have the user `scp` it to the box's lock drop directory —
  `scp my-study.lock.yaml ex63:.local/share/pmspec/locks/` — and pass a reference instead of the
  text: `upload_experiment(lock_path="my-study.lock.yaml", mode=…)`,
  `verify_experiment(id, lock_path=…)`, `audit_experiment(id, lock_path=…)`,
  `experiment_status(id, lock_path=…)`, `diff_locks(lock_a_path=…, lock_b_path=…)`, and
  `compile_experiment_spec(file_paths={"<name runs_for: uses>": "my-study.lock.yaml"})` for a runs
  spec's fleet lock. Exactly one of the content and path form per lock. Nothing outside that
  directory can be read. Report the `lock_sha256` the tool echoes and ask the user to check it
  against `sha256sum` of the committed lock — a stale copy in the drop directory is otherwise
  indistinguishable from the right one.

### Step 3 — Compose the run (preferred: one call)
Prefer `pm_compose_run` — it builds the run + ordered jobs + each job's behaviours in one go:

```
pm_compose_run(
  crawler_id=14,
  run={"name": "Week 1 — morning", "start_at": "2026-08-01T09:00"},
  jobs=[
    {"type": "visitjob", "name": "Open YouTube", "behaviours": [{"name": "url", "value": "https://youtube.com"}]},
    {"type": "waitjob",  "name": "Watch",        "behaviours": [{"name": "seconds", "value": "30"}]}
  ]
)
```

Call it **without `confirm`** first and show the user the returned plan. Only after they approve,
call again with `confirm=true`. Report the created `run_id` and job ids.

Granular alternative (when editing an existing run): `pm_create_run` → `pm_add_job` (repeat, it
auto-orders and chains) → `pm_set_behaviour` per parameter.

### Checking on it after upload
Once a pmspec upload has gone through, `experiment_status(experiment_id, lock_content=<lock text>)`
— or `experiment_status(experiment_id, lock_path="<name in the drop dir>")` for a big lock —
is the one call worth reaching for: provenance (what was uploaded), health, and — because a lock is
in hand — whether the live experiment is still bound to, and identical to, it, all in one response.
It supersedes a separate `verify_experiment` call for this purpose.

### Step 4 — Get the job parameters right
Each job type needs specific behaviours. Check `get_job_type_schema(<type>)` when unsure — it accepts
**either** the API type (`visitjob`, what the `pm_` write tools take) **or** the DSL yaml_name
(`visit`). `list_job_types` returns both names side by side; the write tools below use the **API
type**. Common ones:

| Job type | Required behaviours | Notes |
|---|---|---|
| `visitjob` | `url` | + optional `captchaMode` (default `never`), `consent` (`accept`\|`reject`\|`ignore`) |
| `waitjob` | `seconds` | |
| `clickjob` / `singleselectjob` | `selector` | + `selectionType` (default `XPATH`) |
| `entertextfieldjob` | `text`, `selector` | + `typingMode`, `appendReturn` |
| `scrollbydurationjob` | `duration` | + `scrollDirection` (default `DOWN`) |
| `scrollbylengthjob` | `length` | |
| `handlealertjob` | `action` | `accept` or `dismiss` |

Any job type also accepts an optional `capture` behaviour (`none`, `all`, or names such as `html,screenshot`) choosing what the job stores; see `docs/pmspec.md` "What each job stores". The `pm_` tools take the wire string, names joined by commas (`value: "html,screenshot"`); pmspec YAML takes a list (`capture: [html, screenshot]`), and a comma-joined string there is a compile error.

### Step 5 — Verify, then (optionally) activate
`get_queue(run_id)` to read the composed run back and show the user. A new run is created
**inactive** (`active=0`). Only when the user says to run it, `pm_activate_run(run_id)` (dry-run →
confirm) so the runner will pick it up.

## Test runs — clean up when done
A factorial-path experiment uploaded with `upload_experiment(..., mode='test')` should end with
`pm_cleanup_test_experiments(older_than=…)` (dry-run: lists candidates), then `confirm=true` once
the user agrees. It only ever deletes experiments whose name starts `test-` **and** whose
`pmspec.mode` preference is `"test"` — set by that upload, never by name alone — so a real study is
never at risk. The list it works from is scoped to the MCP's login, and the shared MCP identity is
a service account: it sees *everyone's* pmspec test experiments, not just this session's. Prefer
`older_than`, and never run it while a colleague's test is in flight.

## Safety rules
- **Always dry-run first.** Show the plan; get explicit approval before `confirm=true`.
- Deletes (`pm_delete(entity, id)`) show a cascade warning in dry-run — surface it before confirming.
- If a tool returns `{"error": "MCP writes are restricted to the local dev API…"}`, the API target
  isn't local — do not try to work around it; tell the user.
- Report ids and outcomes plainly; if a write returns `applied: false`, show the error (usually a
  422 body pinpointing the bad field).

Reference: `docs/specs/mcp-control-surface.md` and `docs/specs/runs-and-bots.md` (monorepo root).
