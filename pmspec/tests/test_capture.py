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
