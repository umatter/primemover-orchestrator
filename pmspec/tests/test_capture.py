"""The canonical form of a `capture` value: which artifacts a job stores."""

import pytest

from pmspec.spec.capture import ARTIFACTS, BEHAVIOR, canonical_capture


def test_constants():
    assert ARTIFACTS == ("html", "screenshot", "har", "cookies", "storage")
    assert BEHAVIOR == "capture"


@pytest.mark.parametrize(
    "value, expected",
    [
        ("none", "none"),
        ("all", "all"),
        ("html", "html"),
        (" HTML ", "html"),
        (["screenshot", "html"], "html,screenshot"),
        (
            ["Storage", " cookies", "har", "screenshot", "html"],
            "html,screenshot,har,cookies,storage",
        ),
    ],
)
def test_accepts(value, expected):
    assert canonical_capture(value) == expected


@pytest.mark.parametrize(
    "value",
    [[], ["html", "html"], ["html", "video"], ["none"], ["all", "html"], [1], 3, {"html": True}],
)
def test_rejects_and_names_accepted_forms(value):
    with pytest.raises(ValueError) as exc:
        canonical_capture(value)
    msg = str(exc.value)
    assert "none" in msg and "all" in msg and "html" in msg and "storage" in msg


def test_comma_string_says_write_a_list():
    with pytest.raises(ValueError, match="list"):
        canonical_capture("html,screenshot")


def test_none_says_none_or_remove_key():
    with pytest.raises(ValueError, match="remove the key"):
        canonical_capture(None)


@pytest.mark.parametrize("value", [True, False])
def test_boolean_says_yaml_misread(value):
    with pytest.raises(ValueError, match="boolean") as exc:
        canonical_capture(value)
    assert "no/off/yes/on" in str(exc.value)


# ---------------------------------------------------------------- validator, registry
import yaml  # noqa: E402

from pmspec.spec.job_registry import JobRegistry  # noqa: E402
from pmspec.spec.validator import SpecValidator  # noqa: E402

_BASE = """
version: "1.0"
experiment:
  name: Capture
crawlers:
  - name: bot
    session:
      start: "+1m"
      workflow:
        - visit: https://example.com
"""


def _check(text: str, *, lax: bool = False, runs: bool = False):
    return SpecValidator(lax=lax, runs=runs).validate(yaml.safe_load(text))


def _step(step: str) -> str:
    return _BASE.replace("        - visit: https://example.com\n", step)


_HINT = "put capture on the steps inside the template or repeat"

VALID = {
    "defaults": "defaults:\n  capture: none\n" + _BASE,
    "session": _BASE.replace('      start: "+1m"\n', '      start: "+1m"\n      capture: [html]\n'),
    "additional_session": _BASE
    + "    additional_sessions:\n      - start: '+2m'\n        capture: all\n"
    "        workflow:\n          - visit: https://example.com\n",
    "shorthand_step": _step(
        '        - {visit: "https://a.example", capture: [html, screenshot]}\n'
    ),
    "wait_step": _step('        - {wait: "5s", capture: none}\n'),
    "full_job_dict": _step(
        "        - type: visitjob\n          behaviors: {capture: [html], url: 'https://a.example'}\n"
    ),
    "full_job_list": _step(
        "        - type: visitjob\n          behaviors:\n"
        "            - {name: capture, value: [html]}\n"
    ),
    "template_step": "templates:\n  t:\n    - {visit: 'https://a.example', capture: [html]}\n"
    + _step("        - template: t\n"),
}


@pytest.mark.parametrize("name", sorted(VALID))
def test_capture_accepted(name):
    result = _check(VALID[name])
    assert result.errors == [], result.errors
    assert result.dropped == 0


def test_capture_in_runs_defaults_is_accepted():
    text = "runs_for: fleet.lock.yaml\ndefaults:\n  capture: none\n" + _BASE.replace(
        "experiment:\n  name: Capture\n", ""
    )
    result = _check(text, runs=True)
    assert not any("capture" in e for e in result.errors), result.errors


@pytest.mark.parametrize(
    "text, prefix",
    [
        (
            _BASE.replace('start: "+1m"\n', 'start: "+1m"\n      capture: []\n'),
            "crawler[0].session",
        ),
        (_step('        - {visit: "https://a.example", capture: [html, video]}\n'), "workflow[0]"),
        ("defaults:\n  capture: false\n" + _BASE, "defaults"),
        (
            _step("        - type: visitjob\n          behaviors: {capture: 'html,screenshot'}\n"),
            "workflow[0]",
        ),
        (
            _step(
                "        - type: visitjob\n          behaviors:\n"
                "            - {name: capture, value: 'html,screenshot'}\n"
            ),
            "workflow[0]",
        ),
    ],
)
def test_capture_bad_value_is_an_error_even_with_lax(text, prefix):
    for lax in (False, True):
        result = _check(text, lax=lax)
        assert any(f"{prefix}" in e and "capture" in e for e in result.errors), result.errors


@pytest.mark.parametrize(
    "step",
    [
        "        - {template: t, capture: none}\n",
        "        - {repeat: 3, jobs: [{visit: 'https://a.example'}], capture: none}\n",
    ],
)
def test_capture_on_template_or_repeat_item_is_a_drop(step):
    text = "templates:\n  t:\n    - visit: https://a.example\n" + _step(step)
    result = _check(text)
    assert any("workflow[0].capture" in e and _HINT in e for e in result.errors), result.errors
    lax = _check(text, lax=True)
    assert lax.errors == [] and lax.dropped == 1


def test_capture_sibling_of_a_full_job_is_a_drop():
    text = _step("        - {type: visitjob, capture: none, behaviors: {}}\n")
    result = _check(text)
    assert any("workflow[0].capture" in e and "key not read" in e for e in result.errors)


def test_second_job_key_is_dropped_but_capture_is_not():
    text = _step('        - {visit: "https://a.example", wait: 5, capture: none}\n')
    result = _check(text)
    assert any("workflow[0].wait" in e for e in result.errors)
    assert not any("workflow[0].capture" in e for e in result.errors)


@pytest.mark.parametrize("name", ["wait", "visit"])
def test_every_job_type_lists_a_capture_behaviour(name):
    schema = JobRegistry.get_schema(name)
    assert schema is not None
    behaviours = [b for b in schema.behaviors if b.name == BEHAVIOR]
    assert len(behaviours) == 1 and not behaviours[0].required
    assert "none" in behaviours[0].description and "session" in behaviours[0].description


def test_capture_behaviour_added_once_per_schema():
    assert all(sum(b.name == BEHAVIOR for b in s.behaviors) == 1 for s in JobRegistry.list_all())


# --- compile: three levels -> one per-job behaviour -------------------------------------------

from pathlib import Path  # noqa: E402

from pmspec.lock.build import compile_spec  # noqa: E402
from pmspec.lock.io import dump_lock, load_lock, validate_lock_dict  # noqa: E402
from pmspec.spec.parser import SpecParser  # noqa: E402


def _compiled(text: str):
    parsed = SpecParser().parse(text)
    assert parsed.errors == [], parsed.errors
    return parsed.crawlers


def _caps(queue: dict) -> list:
    out = []
    for job in queue["jobs"]:
        b = job["behaviors"]
        if isinstance(b, dict):  # a hand-written job keeps its dict; the converter lists it
            vals = [b["capture"]] if "capture" in b else []
        else:
            vals = [x["value"] for x in b if x["name"] == "capture"]
        assert len(vals) <= 1
        out.append(vals[0] if vals else None)
    return out


def _lock_caps(result) -> dict:
    """{(crawler, queue): (each job's one capture value, in job order)} from a compiled lock.

    Every job must carry exactly one `capture` behaviour."""
    lock = getattr(result, "lock", result)
    out = {}
    for crawler in lock.crawlers:
        for queue in crawler.get("queues", []):
            values = []
            for job in queue["jobs"]:
                found = [b["value"] for b in job["behaviors"] if b["name"] == "capture"]
                assert len(found) == 1, (crawler["name"], queue["name"], job)
                values.append(found[0])
            out[(crawler["name"], queue["name"])] = tuple(values)
    return out


def test_step_wins_over_session_over_defaults():
    text = """
version: "1.0"
experiment: {name: T}
defaults: {capture: none}
crawlers:
  - name: bot
    session:
      capture: [html]
      workflow:
        - visit: https://a.example
        - {visit: "https://b.example", capture: [screenshot, html]}
        - {wait: 5s, capture: all}
"""
    q = _compiled(text)[0]["queues"][0]
    assert _caps(q) == ["html", "html,screenshot", "all"]
    assert q["jobs"][1]["behaviors"][-1]["name"] == "capture"
    assert q["jobs"][1]["behaviors"][-1] == {
        "name": "capture",
        "value": "html,screenshot",
        "description": "",
        "active": True,
    }


def test_defaults_reach_every_job():
    text = """
version: "1.0"
experiment: {name: T}
defaults: {capture: none}
crawlers:
  - name: a
    session:
      workflow: [{visit: "https://a.example"}, {wait: 1s}]
  - name: b
    session:
      workflow: [{visit: "https://a.example"}]
    additional_sessions:
      - workflow: [{visit: "https://c.example"}, {wait: 1s}]
"""
    for c in _compiled(text):
        for q in c["queues"]:
            assert set(_caps(q)) == {"none"}


def test_additional_session_has_its_own_default():
    text = """
version: "1.0"
experiment: {name: T}
crawlers:
  - name: a
    session:
      capture: all
      workflow: [{visit: "https://a.example"}]
    additional_sessions:
      - capture: none
        workflow: [{visit: "https://c.example"}]
"""
    q = _compiled(text)[0]["queues"]
    assert _caps(q[0]) == ["all"] and _caps(q[1]) == ["none"]


def test_template_and_repeat_steps():
    text = """
version: "1.0"
experiment: {name: T}
templates:
  t:
    - {visit: "https://t.example", capture: [har]}
    - wait: 1s
crawlers:
  - name: a
    session:
      capture: none
      workflow:
        - template: t
        - repeat: 2
          jobs:
            - {visit: "https://r.example", capture: [cookies]}
            - wait: 1s
"""
    q = _compiled(text)[0]["queues"][0]
    assert _caps(q) == ["har", "none", "cookies", "none", "cookies", "none"]


def test_full_job_forms():
    text = """
version: "1.0"
experiment: {name: T}
crawlers:
  - name: a
    session:
      capture: none
      workflow:
        - type: visitjob
          behaviors: {url: "https://a.example", capture: [cookies, html]}
        - type: visitjob
          behaviors: {url: "https://b.example"}
        - type: visitjob
          behaviors:
            - {name: url, value: "https://c.example", description: "", active: true}
            - {name: capture, value: [storage, har], description: "", active: true}
"""
    q = _compiled(text)[0]["queues"][0]
    assert _caps(q) == ["html,cookies", "none", "har,storage"]


def test_hand_written_jobs_list_is_canonicalised():
    text = """
version: "1.0"
experiment: {name: T}
crawlers:
  - name: a
    session:
      capture: none
      jobs:
        - type: visitjob
          behaviors: {url: "https://a.example", capture: [cookies, html]}
        - type: visitjob
          behaviors: {url: "https://b.example"}
"""
    q = _compiled(text)[0]["queues"][0]
    assert _caps(q) == ["html,cookies", "none"]


def test_session_key_does_not_leak():
    text = """
version: "1.0"
experiment: {name: T}
defaults: {capture: none}
crawlers:
  - name: a
    session:
      capture: all
      workflow: [{visit: "https://a.example"}]
"""
    assert "capture" not in _compiled(text)[0]["queues"][0]


def test_unused_emits_nothing():
    examples = sorted((Path(__file__).resolve().parents[1] / "examples").glob("*.yaml"))
    assert examples
    for path in examples:
        parsed = SpecParser(base_dir=path.parent).parse(path.read_text())
        for c in parsed.crawlers:
            for q in c.get("queues", []):
                for job in q["jobs"]:
                    names = [b["name"] for b in job.get("behaviors") or []]
                    assert "capture" not in names, path.name


def test_bad_value_reaches_errors_not_an_exception():
    text = """
version: "1.0"
experiment: {name: T}
crawlers:
  - name: a
    session:
      workflow: [{visit: "https://a.example", capture: "html,screenshot"}]
"""
    parsed = SpecParser().parse(text)
    assert any("comma" in e for e in parsed.errors)


def test_runs_spec(tmp_path):
    from pmspec.tests.test_lock_runs import FLEET_SPEC

    (tmp_path / "fleet.yaml").write_text(FLEET_SPEC)
    fleet = compile_spec(
        FLEET_SPEC, base_dir=tmp_path, spec_path="fleet.yaml", seed=7, generator="test"
    )
    assert fleet.lock is not None, fleet.errors
    (tmp_path / "fleet.lock.yaml").write_text(dump_lock(fleet.lock))
    runs = """
version: "1.0"
runs_for: fleet.lock.yaml
defaults: {capture: [html]}
crawlers:
  - from_base: true
    name: "{base.name}"
    session:
      start: "2026-10-01T10:00:00"
      workflow:
        - visit: https://example.com/day1
        - {wait: 5s, capture: none}
"""
    result = compile_spec(runs, base_dir=tmp_path, spec_path="day.yaml", seed=11)
    assert result.lock is not None, result.errors
    caps = _lock_caps(result)
    assert caps, "the runs lock appends no queue"
    assert set(caps.values()) == {("html", "none")}, caps


def test_lock_roundtrip(tmp_path):
    text = """
version: "1.0"
experiment: {name: T}
defaults: {capture: none}
crawlers:
  - name: a
    session:
      start: "+5m"
      capture: [html]
      workflow:
        - visit: https://a.example
        - {wait: 5s, capture: [screenshot, har]}
        - {type: visitjob, behaviors: {url: "https://b.example", capture: all}}
"""
    (tmp_path / "spec.yaml").write_text(text)
    result = compile_spec(text, base_dir=tmp_path, spec_path="spec.yaml", seed=3)
    assert result.lock is not None, result.errors
    dumped = dump_lock(result.lock)
    assert validate_lock_dict(yaml.safe_load(dumped)) == []
    again = load_lock(dumped)
    assert dump_lock(again) == dumped
    assert _lock_caps(result) == {("a", "Session"): ("html", "screenshot,har", "all")}
    assert _lock_caps(again) == _lock_caps(result)


# --- byte-identity: a spec that does not use capture compiles as it always did -----------------

import hashlib  # noqa: E402
import json  # noqa: E402

_NO_CAPTURE_SPEC = """
version: "1.0"
experiment:
  name: No capture
design:
  factors:
    arm:
      levels: [control, treated]
      maps_to:
        configuration.params.pi: {control: 0, treated: 1}
  replications: 2
templates:
  search:
    - visit: https://www.bing.com
    - type: {selector: "#q", text: "${term}", submit: true}
    - wait: 3s
  outer:
    - template: search
      with: {term: news}
    - repeat: 2
      jobs:
        - scroll: 2s
crawlers:
  - from_design: true
    name: "bot_{arm}_{replica:02d}"
    session:
      start: "+5m"
      workflow:
        - visit: https://example.com
        - template: search
          with: {term: weather}
        - repeat: 2
          template: search
          with: {term: sports}
        - repeat: 2
          jobs:
            - wait: 2s
            - click: "//a"
        - template: outer
        - type: visitjob
          name: Full dict
          behaviors: {url: "https://a.example", captchaMode: never}
        - type: waitjob
          name: Full list
          behaviors:
            - {name: seconds, value: 5, description: "", active: true}
    additional_sessions:
      - start: "+1h"
        name: Second
        workflow:
          - visit: https://b.example
          - wait: 2s
  - name: raw
    session:
      start: "+10m"
      jobs:
        - type: visitjob
          name: Raw job
          behaviors: {url: "https://c.example", captchaMode: never}
  - name: queued
    queues:
      - start: "+20m"
        name: Q1
        workflow:
          - visit: https://d.example
"""


def test_spec_without_capture_compiles_to_the_bytes_it_always_did(tmp_path):
    # Pinned on 1a58de6, before the capture setting existed. Queues only, so a change to
    # profile or proxy defaults does not move it. An edit to this constant is a failed change.
    result = compile_spec(_NO_CAPTURE_SPEC, base_dir=tmp_path, spec_path="spec.yaml", seed=42)
    assert result.lock is not None, result.errors
    blob = json.dumps(
        [c.get("queues", []) for c in result.lock.crawlers], sort_keys=True, ensure_ascii=False
    )
    assert "capture" not in blob
    assert (
        hashlib.sha256(blob.encode()).hexdigest()
        == "51a9ff3e09bb83615f69c0fbff8c5d47184f1e38e0af12d736c1f82ad9b4e933"  # pragma: allowlist secret
    )


# --- review fixes: session.jobs, duplicate entries, treatment keys, hints, schema, parser ------


def _raw_jobs(job_yaml: str, *, queues: bool = False) -> str:
    """A crawler whose session (or first queue) holds hand-written full jobs."""
    head = '    queues:\n      - start: "+5m"\n' if queues else '    session:\n      start: "+5m"\n'
    indent = "        " if queues else "      "
    body = "".join(indent + line + "\n" for line in job_yaml.strip("\n").splitlines())
    return (
        'version: "1.0"\nexperiment: {name: V}\ncrawlers:\n  - name: a\n'
        + head
        + indent
        + "jobs:\n"
        + body
    )


_SIBLING_JOB = """
  - type: visitjob
    name: raw
    capture: none
    behaviors: {url: "https://x.example"}
"""


@pytest.mark.parametrize(
    "queues, where", [(False, "crawler[0].session.jobs[0]"), (True, "crawler[0].queues[0].jobs[0]")]
)
def test_sibling_capture_on_a_hand_written_job_is_a_drop(queues, where):
    text = _raw_jobs(_SIBLING_JOB, queues=queues)
    strict = _check(text)
    assert any(
        f"{where}.capture" in e
        and "key not read by a job definition" in e
        and "set capture inside the job's behaviors" in e
        for e in strict.errors
    ), strict.errors
    lax = _check(text, lax=True)
    assert lax.errors == [] and lax.dropped == 1
    assert any(f"{where}.capture" in w for w in lax.warnings), lax.warnings


def test_sibling_capture_on_a_hand_written_job_fails_compile(tmp_path):
    text = _raw_jobs(_SIBLING_JOB)
    result = compile_spec(text, base_dir=tmp_path, spec_path="v.yaml", seed=42)
    assert result.lock is None
    assert any("crawler[0].session.jobs[0].capture" in e for e in result.errors), result.errors
    lax = compile_spec(text, base_dir=tmp_path, spec_path="v.yaml", seed=42, lax=True)
    assert lax.lock is not None, lax.errors
    assert lax.dropped == 1
    assert any("crawler[0].session.jobs[0].capture" in w for w in lax.warnings), lax.warnings


def test_other_stray_keys_on_a_hand_written_job_are_still_not_reported():
    text = _raw_jobs("""
  - type: visitjob
    name: raw
    weight: 1
    behaviors: {url: "https://x.example"}
""")
    result = _check(text)
    assert result.errors == [] and result.dropped == 0, result.errors


@pytest.mark.parametrize(
    "job, where",
    [
        (
            '  - {type: visitjob, name: raw, behaviors: {url: "https://x.example", capture: banana}}',
            "crawler[0].session.jobs[0].behaviors.capture",
        ),
        (
            "  - type: visitjob\n    name: raw\n    behaviors:\n"
            "      - {name: capture, value: banana}",
            "crawler[0].session.jobs[0].behaviors[0].capture",
        ),
    ],
)
def test_bad_value_in_a_hand_written_jobs_behaviours_names_its_path(job, where):
    for lax in (False, True):
        result = _check(_raw_jobs(job), lax=lax)
        assert any(where in e and "banana" in e for e in result.errors), result.errors


_TWO_CAPTURES = (
    "behaviors:\n" "  - {name: capture, value: [html]}\n" "  - {name: capture, value: all}\n"
)


def test_two_capture_entries_in_a_workflow_job_are_an_error():
    step = "        - type: visitjob\n          " + _TWO_CAPTURES.replace("\n  ", "\n            ")
    for lax in (False, True):
        result = _check(_step(step), lax=lax)
        assert any(
            "workflow[0].behaviors" in e and "more than one" in e for e in result.errors
        ), result.errors


def test_two_capture_entries_in_a_hand_written_job_are_an_error():
    job = "  - type: waitjob\n    " + _TWO_CAPTURES.replace("\n  ", "\n      ")
    result = _check(_raw_jobs(job))
    assert any(
        "crawler[0].session.jobs[0].behaviors" in e and "more than one" in e for e in result.errors
    ), result.errors


@pytest.mark.parametrize("strategy", ["", "strategy: s, "])
def test_capture_as_a_treatment_key_is_an_error(strategy):
    step = (
        "        - lambda_select: {task: t, function: f, "
        + strategy
        + "treatment: {capture: banana}}\n"
    )
    text = "strategy_schemas:\n  s: {type: object}\n" + _step(step) if strategy else _step(step)
    for lax in (False, True):
        result = _check(text, lax=lax)
        assert any(
            "workflow[0]" in e
            and "capture is a job setting, not a treatment key" in e
            and "sibling key of the step" in e
            for e in result.errors
        ), result.errors


def test_sibling_capture_on_a_full_job_hint_says_behaviors():
    result = _check(_step("        - {type: visitjob, capture: none, behaviors: {}}\n"))
    assert any(
        "workflow[0].capture" in e and "set capture inside behaviors" in e for e in result.errors
    ), result.errors


def test_capture_as_a_click_option_hint_says_sibling():
    result = _check(_step('        - click: {selector: "//a", capture: none}\n'))
    assert any(
        "workflow[0].click.capture" in e
        and "capture is a sibling key of the step, not an option of click" in e
        for e in result.errors
    ), result.errors


def _one_step_spec(step: str) -> str:
    return (
        'version: "1.0"\nexperiment: {name: T}\ntemplates:\n  t:\n    - wait: 1s\n'
        'crawlers:\n  - name: a\n    session:\n      start: "+5m"\n      workflow:\n' + step
    )


@pytest.mark.parametrize(
    "spelling, expected",
    [("None", "none"), ("ALL", "all"), ("[HTML, Screenshot]", "html,screenshot")],
)
def test_capture_case_follows_canonical_capture_in_compile(tmp_path, spelling, expected):
    text = _one_step_spec(f'        - {{visit: "https://a.example", capture: {spelling}}}\n')
    result = compile_spec(text, base_dir=tmp_path, spec_path="spec.yaml", seed=1)
    assert result.lock is not None, result.errors
    assert _lock_caps(result) == {("a", "Session"): (expected,)}


@pytest.mark.parametrize(
    "where, text",
    [
        ("step", _one_step_spec('        - {visit: "https://a.example", capture: banana}\n')),
        (
            "session",
            _one_step_spec('        - visit: "https://a.example"\n').replace(
                'start: "+5m"\n', 'start: "+5m"\n      capture: banana\n'
            ),
        ),
        ("defaults", "defaults: {capture: banana}\n" + _one_step_spec("        - wait: 1s\n")),
        (
            "template step",
            _one_step_spec("        - template: t\n").replace(
                "    - wait: 1s\n", "    - {wait: 1s, capture: banana}\n"
            ),
        ),
        ("template item", _one_step_spec("        - {template: t, capture: banana}\n")),
        (
            "full job sibling",
            _one_step_spec(
                "        - {type: visitjob, capture: banana, behaviors: {url: 'https://a.example'}}\n"
            ),
        ),
    ],
)
def test_bad_capture_value_gets_the_validators_message_not_the_schemas(tmp_path, where, text):
    for lax in (False, True):
        result = compile_spec(text, base_dir=tmp_path, spec_path="spec.yaml", seed=1, lax=lax)
        assert result.lock is None, where
        assert not any("Schema validation error" in e for e in result.errors), result.errors
        assert any("banana" in e and "capture" in e for e in result.errors), result.errors


@pytest.mark.parametrize(
    "step",
    [
        "        - {template: t, capture: none}\n",
        "        - {repeat: 2, jobs: [{wait: 1s}], capture: none}\n",
        "        - {type: visitjob, capture: none, behaviors: {url: 'https://a.example'}}\n",
    ],
)
def test_parser_alone_reports_a_misplaced_capture(step):
    parsed = SpecParser().parse(_one_step_spec(step))
    assert parsed.dropped == 1, parsed.errors
    assert any("capture" in e for e in parsed.errors), parsed.errors
    quiet = SpecParser(report_unknown_items=False).parse(_one_step_spec(step))
    assert quiet.dropped == 0 and quiet.errors == [], quiet.errors


def test_parser_alone_reports_a_sibling_capture_on_a_hand_written_job():
    parsed = SpecParser().parse(_raw_jobs(_SIBLING_JOB))
    assert parsed.dropped == 1 and any("capture" in e for e in parsed.errors), parsed.errors


@pytest.mark.parametrize(
    "step",
    [
        "        - {template: t, capture: none}\n",
        "        - {type: visitjob, capture: none, behaviors: {url: 'https://a.example'}}\n",
    ],
)
def test_compile_reports_a_misplaced_capture_once(tmp_path, step):
    result = compile_spec(
        _one_step_spec(step), base_dir=tmp_path, spec_path="spec.yaml", seed=1, lax=True
    )
    assert result.lock is not None, result.errors
    assert result.dropped == 1
    assert sum("capture" in w for w in result.warnings) == 1, result.warnings


def test_bad_value_on_an_additional_session_is_an_error():
    text = VALID["additional_session"].replace("capture: all", "capture: banana")
    for lax in (False, True):
        result = _check(text, lax=lax)
        assert any(
            "crawler[0].additional_sessions[0].capture" in e and "banana" in e
            for e in result.errors
        ), result.errors


def test_bad_value_in_runs_defaults_is_an_error():
    text = "runs_for: fleet.lock.yaml\ndefaults:\n  capture: banana\n" + _BASE.replace(
        "experiment:\n  name: Capture\n", ""
    )
    for lax in (False, True):
        result = _check(text, lax=lax, runs=True)
        assert any("defaults.capture" in e and "banana" in e for e in result.errors), result.errors


_LEVELS_SPEC = """
version: "1.0"
experiment:
  name: Levels
templates:
  search:
    - visit: https://www.bing.com
      capture: [screenshot, html]
    - wait: 3s
  outer:
    - template: search
    - repeat: 2
      jobs:
        - scroll: 2s
          capture: all
        - wait: 1s
defaults:
  capture: none
crawlers:
  - name: a
    session:
      start: "+5m"
      capture: [html]
      workflow:
        - visit: https://example.com
        - visit: https://example.org
          capture: [storage, cookies, har, screenshot, html]
        - wait: 2s
          capture: none
        - template: search
        - repeat: 2
          template: search
        - template: outer
        - type: visitjob
          name: Full dict own
          behaviors: {url: "https://a.example", capture: [cookies, html], captchaMode: never}
        - type: visitjob
          name: Full dict none
          behaviors: {url: "https://a.example"}
        - type: waitjob
          name: Full list own
          behaviors:
            - {name: capture, value: [har], description: "", active: true}
            - {name: seconds, value: 5, description: "", active: true}
        - type: waitjob
          name: Full list none
          behaviors:
            - {name: seconds, value: 5, description: "", active: true}
        - type: waitjob
          name: Full nobeh
    additional_sessions:
      - start: "+1h"
        name: SecondInherits
        workflow:
          - visit: https://b.example
          - wait: 2s
            capture: all
      - start: "+2h"
        name: ThirdOwn
        capture: all
        workflow:
          - visit: https://b.example
  - name: rawjobs
    session:
      start: "+10m"
      capture: [screenshot]
      jobs:
        - type: visitjob
          name: Raw dict own
          behaviors: {url: "https://c.example", capture: [storage, html]}
        - type: visitjob
          name: Raw dict none
          behaviors: {url: "https://c.example"}
        - type: waitjob
          name: Raw list own
          behaviors:
            - {name: seconds, value: 5, description: "", active: true}
            - {name: capture, value: all, description: "", active: true}
        - type: waitjob
          name: Raw nobeh
  - name: queued
    queues:
      - start: "+20m"
        name: Q1
        capture: [cookies]
        workflow:
          - visit: https://d.example
      - start: "+30m"
        name: Q2
        workflow:
          - visit: https://d.example
"""


def test_every_route_compiles_to_one_capture_behaviour_per_job(tmp_path):
    result = compile_spec(_LEVELS_SPEC, base_dir=tmp_path, spec_path="spec.yaml", seed=42)
    assert result.lock is not None, result.errors
    search = ("html,screenshot", "html")
    outer = (*search, "all", "html", "all", "html")
    assert _lock_caps(result) == {
        ("a", "Session"): (
            "html",
            "html,screenshot,har,cookies,storage",
            "none",
            *search,
            *search,
            *search,
            *outer,
            "html,cookies",
            "html",
            "har",
            "html",
            "html",
        ),
        ("a", "SecondInherits"): ("none", "all"),
        ("a", "ThirdOwn"): ("all",),
        ("rawjobs", "Session"): ("html,storage", "screenshot", "all", "screenshot"),
        ("queued", "Q1"): ("cookies",),
        ("queued", "Q2"): ("none",),
    }


@pytest.mark.parametrize(
    "step",
    [
        "        - {template: t, jobs: [{wait: 1s, capture: banana}]}\n",
        "        - {visit: 'https://a.example', jobs: [{wait: 1s, capture: banana}]}\n",
    ],
)
def test_schema_still_reports_a_capture_the_validator_never_walks(tmp_path, step):
    # `jobs:` beside anything but `repeat:` is never walked by the validator, so
    # _validate_capture does not run there; the schema's error must stay.
    for lax in (False, True):
        result = compile_spec(
            _one_step_spec(step), base_dir=tmp_path, spec_path="spec.yaml", seed=1, lax=lax
        )
        assert result.lock is None
        assert any(
            "Schema validation error" in e and "jobs.0.capture" in e for e in result.errors
        ), result.errors


def test_a_template_named_jobs_gets_the_validators_message(tmp_path):
    text = _one_step_spec("        - template: jobs\n").replace(
        "  t:\n    - wait: 1s\n", "  jobs:\n    - {wait: 1s, capture: banana}\n"
    )
    result = compile_spec(text, base_dir=tmp_path, spec_path="spec.yaml", seed=1)
    assert result.lock is None
    assert not any("Schema validation error" in e for e in result.errors), result.errors
    assert any("template.jobs[0].capture" in e for e in result.errors), result.errors
