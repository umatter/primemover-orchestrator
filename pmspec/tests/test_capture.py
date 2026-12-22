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
