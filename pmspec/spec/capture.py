"""The canonical form of a ``capture`` value: which artifacts a job stores."""

from typing import Any

ARTIFACTS: tuple[str, ...] = ("html", "screenshot", "har", "cookies", "storage")
BEHAVIOR = "capture"

_ACCEPTED = (
    "accepted: 'none', 'all', one artifact name, or a non-empty list of distinct "
    f"artifact names from {', '.join(ARTIFACTS)}"
)


def _norm(item: Any) -> str:
    if not isinstance(item, str):
        raise ValueError(f"capture entries must be strings, got {item!r}; {_ACCEPTED}")
    return item.strip().lower()


def canonical_capture(value: Any) -> str:
    """'none' | 'all' | names joined by ',' in ARTIFACTS order. Raises ValueError."""
    if value is None:
        raise ValueError(f"capture is empty; say `none` or remove the key; {_ACCEPTED}")
    if isinstance(value, bool):
        raise ValueError(
            f"capture is a boolean ({value}): YAML reads no/off/yes/on as a boolean; "
            f"write `none` or `all`; {_ACCEPTED}"
        )
    if isinstance(value, str):
        name = _norm(value)
        if "," in name:
            raise ValueError(
                f"capture {value!r} is a comma-separated string; write a list instead "
                f"(e.g. [html, screenshot]); {_ACCEPTED}"
            )
        if name in ("none", "all") or name in ARTIFACTS:
            return name
        raise ValueError(f"unknown capture value {value!r}; {_ACCEPTED}")
    if isinstance(value, list):
        if not value:
            raise ValueError(f"capture list is empty; {_ACCEPTED}")
        names = [_norm(v) for v in value]
        for n in names:
            if n not in ARTIFACTS:
                raise ValueError(
                    f"{n!r} is not an artifact name in a capture list "
                    f"('none' and 'all' stand alone); {_ACCEPTED}"
                )
        if len(set(names)) != len(names):
            raise ValueError(f"capture list repeats an artifact: {names}; {_ACCEPTED}")
        return ",".join(a for a in ARTIFACTS if a in names)
    raise ValueError(f"capture must be a string or a list, got {value!r}; {_ACCEPTED}")
