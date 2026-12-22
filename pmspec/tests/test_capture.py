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
    assert "no" in str(exc.value) and "yes" in str(exc.value)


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
    text = dump_lock(result.lock)
    assert "name: capture" in text and "value: html" in text and "value: none" in text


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
    assert validate_lock_dict(__import__("yaml").safe_load(dumped)) == []
    again = load_lock(dumped)
    assert dump_lock(again) == dumped
    assert "value: html,screenshot" not in dumped  # screenshot,har -> "screenshot,har"
    assert "screenshot,har" in dumped
