"""
Schema Generator - Build the experiment-spec JSON Schema from the code that
actually reads a spec, so the checked-in schema cannot drift from it again.

Before this module, `pmspec/schema/experiment-spec.schema.json`
was hand-written and had drifted: it lacked `data_pools`, `strategy_schemas`,
`additional_sessions`, several proxy/agent/configuration/defaults keys, and its
`job.type` enum was missing two job types
(`tryscrollbydurationjob`/`tryscrollbylengthjob`). `additionalProperties` was
therefore never set to `false` anywhere (see
docs/superpowers/plans/2026-09-12-pmspec-strict-contract-phase2.md's deviation
note) -- doing so against a drifted schema would have rejected every real spec.

`build_schema()` instead reads the same key sets `SpecValidator` uses for its
own "unknown key" checks (`_KEYS_ROOT` .. `_KEYS_SESSION`, `_KEYS_FACTOR`,
`_OPTION_KEYS`, `_KNOWN_PARAMS`) and `JobRegistry.list_all()`, and turns each
into a `type: object, additionalProperties: false` definition. The two
descriptions cannot disagree anymore: change a key set in validator.py, run
`make schema`, and the checked-in file picks it up automatically.
`test_schema_gen.py::test_checked_in_schema_is_generated` fails CI if the file
on disk stops matching `build_schema()`'s output.

Usage:
    python -m pmspec.spec.schema_gen   # regenerate the checked-in file
    make schema                                      # same, via the Makefile
"""

import json
from pathlib import Path
from typing import Any

from .assign import ASSIGN_SELECTS
from .capture import ARTIFACTS
from .distributions import DistributionFactory
from .job_registry import JobRegistry
from .validator import SpecValidator

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schema" / "experiment-spec.schema.json"

# The API's Proxy::TYPES (primemover_api/app/Modules/Proxy/Model/Proxy.php:30).
# Verified directly against that PHP source, not derived from anything in this
# repo -- "socks5" in the old hand-written schema was never a real API value.
_PROXY_TYPES = ["http", "brightdata", "oxylabs"]

_BROWSER_TYPES = ["mlx", "chrome", "firefox"]
_CAPTCHA_MODES = ["never", "always", "ondemand"]


def _capture_fragment(where: str) -> dict[str, Any]:
    """`capture`: which artifacts a job stores (see pmspec/spec/capture.py)."""
    return {
        "description": (
            f"Which artifacts {where} stores: none, all, one artifact name, or a list of "
            f"{', '.join(ARTIFACTS)}. A step overrides its session, which overrides defaults."
        ),
        "oneOf": [
            {"enum": ["none", "all", *ARTIFACTS]},
            {
                "type": "array",
                "items": {"enum": list(ARTIFACTS)},
                "minItems": 1,
                "uniqueItems": True,
            },
        ],
    }


_SELECTION_TYPES = ["XPATH", "CSS", "ID", "NAME"]

# The runner's enum constants, verified against primemover_runner's
# `primemover/model/TypingModeType.java` and `ScrollDirection.java`
# (2026-09-13). PrimemoverApiConverter.java reads both with `Enum.valueOf`,
# which is exact and case-sensitive. The parser passes `typing_mode` through
# verbatim, so only the runner's own spelling is valid; it upper-cases
# `direction` (`_expand_shorthand`), so both cases of the runner's two values
# are honoured. The old hand-written `INSTANT`/`SIMULATED` and `LEFT`/`RIGHT`
# were never runner values: a spec using them validated here and then failed
# `valueOf` on the box.
_TYPING_MODES = ["DIRECT", "SIMULATED_KEEPINGTYPOS", "SIMULATED_FIXINGTYPOS", "SIMULATED_NOTYPOS"]
_SCROLL_DIRECTIONS = ["UP", "DOWN", "up", "down"]


def _object(
    keys: frozenset[str],
    description: str,
    fragments: dict[str, Any],
    *,
    required: list[str] | None = None,
) -> dict[str, Any]:
    """A `type: object, additionalProperties: false` definition whose property
    set is exactly `keys` (a validator `_KEYS_*`/`_OPTION_KEYS` frozenset) --
    the whitelist *is* the schema now, so this can never list a key the
    validator's own "unknown key" check would reject, or vice versa.

    `fragments` supplies the per-key schema (type/enum/description/...) for
    keys worth documenting; a key present in `keys` but absent from
    `fragments` gets `{}` (accept anything) rather than being silently
    dropped, so a new validator key always appears here even before its
    schema fragment is written.
    """
    props = {key: fragments.get(key, {}) for key in sorted(keys)}
    schema: dict[str, Any] = {
        "type": "object",
        "description": description,
        "properties": props,
        "additionalProperties": False,
    }
    if required:
        schema["required"] = required
    return schema


def _shorthand_options(
    yaml_name: str,
    description: str,
    fragments: dict[str, Any],
    *,
    required: list[str] | None = None,
) -> dict[str, Any]:
    """The dict-form options object for one job shorthand, from
    `SpecValidator._OPTION_KEYS[yaml_name]`.

    Deliberately `additionalProperties: true`, unlike the structural `_object`
    definitions above: an option key outside this set is the *validator's*
    drop to report (phase 5 task 2, `_OPTION_KEYS`-driven), not a hard schema
    rejection here -- matching how `params` treats `_KNOWN_PARAMS` (see
    `_params_schema` below).
    """
    keys = SpecValidator._OPTION_KEYS[yaml_name]
    props = {key: fragments.get(key, {}) for key in sorted(keys)}
    schema: dict[str, Any] = {
        "type": "object",
        "description": description,
        "properties": props,
        "additionalProperties": True,
    }
    if required:
        schema["required"] = required
    return schema


def _params_schema() -> dict[str, Any]:
    """`configuration.params`: keys from `SpecValidator._KNOWN_PARAMS`, with
    `additionalProperties: true` -- an unknown param is the validator's drop
    (`_validate_treatment_params`), not the schema's rejection.

    `pi`/`psi`/`kappa`/`tau`/`alpha`/`beta` carry no `type`/`enum` restriction
    on purpose: pre-expansion, a raw spec legitimately holds an unresolved
    `"{pi}"` template placeholder (no shipped example does so today, but a spec
    whose design supplies the value is entitled to) or, for a hand-authored
    crawler with no design, a literal number outside {0, 1} that only
    `_validate_treatment_params`'s `_is_switch_value` check -- a semantic rule,
    not a structural one -- is positioned to catch.
    """
    fragments = {
        "pi": {"description": "Treatment switch; see docs/integration-contract.md and CLAUDE.md"},
        "psi": {"description": "Treatment switch; see docs/integration-contract.md and CLAUDE.md"},
        "kappa": {
            "description": "Treatment switch; see docs/integration-contract.md and CLAUDE.md"
        },
        "tau": {"description": "Treatment switch; see docs/integration-contract.md and CLAUDE.md"},
        "alpha": {"description": "Alpha parameter"},
        "beta": {"description": "Beta parameter"},
        "active": {"type": "boolean", "description": "Whether the configuration is active"},
        "search_terms": {
            "description": "Search terms with weights, or an unresolved data-pool reference",
            "oneOf": [
                {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"term": {"type": "string"}, "pi": {"type": "number"}},
                    },
                },
                {"type": "object", "required": ["from_pool"]},
            ],
        },
        "media_outlet_urls": {
            "description": "Media outlet URLs with weights, or an unresolved data-pool reference",
            "oneOf": [
                {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "domain": {"type": "string"},
                            "url": {"type": "string"},
                            "pi": {"type": "number"},
                        },
                    },
                },
                {"type": "object", "required": ["from_pool"]},
            ],
        },
    }
    props = {key: fragments.get(key, {}) for key in sorted(SpecValidator._KNOWN_PARAMS)}
    return {
        "type": "object",
        "description": "Algorithm parameters read by the runner/decision function",
        "properties": props,
        "additionalProperties": True,
    }


def build_schema() -> dict[str, Any]:
    """Build the full experiment-spec JSON Schema from the validator's key
    sets, the job registry, and the parser's shorthand option keys."""
    sv = SpecValidator

    root_fragments = {
        "version": {
            "type": "string",
            "description": "Specification version",
            "default": "1.0",
            "examples": ["1.0"],
        },
        "experiment": {"$ref": "#/definitions/experiment"},
        "defaults": {"$ref": "#/definitions/defaults"},
        "templates": {
            "type": "object",
            "description": "Reusable workflow templates",
            "additionalProperties": {
                "type": "array",
                "items": {"$ref": "#/definitions/workflowItem"},
            },
        },
        "design": {"$ref": "#/definitions/design"},
        "data_pools": {
            "type": "object",
            "description": ("External data pools (CSV/JSON/YAML) referenced by from_pool draws"),
            "additionalProperties": {
                "oneOf": [
                    {"type": "string", "description": "Shorthand: just the source path"},
                    {"$ref": "#/definitions/dataPool"},
                ]
            },
        },
        "strategy_schemas": {
            "type": "object",
            "description": (
                "Per-strategy JSON Schema for a lambda_select job's treatment block: an "
                "inline schema, or a path resolved against the spec's directory"
            ),
            "additionalProperties": {"oneOf": [{"type": "object"}, {"type": "string"}]},
        },
        "crawlers": {
            "type": "array",
            "description": "Crawler definitions",
            "items": {"$ref": "#/definitions/crawler"},
            "minItems": 1,
        },
        "seed": {
            "type": "integer",
            "description": (
                "Runs spec only: the seed every draw derives from, when --seed is not passed "
                "(a runs spec has no design: block to hold design.seed). Never inherited from "
                "the base lock."
            ),
        },
        "runs_for": {
            "type": "string",
            "description": (
                "Path to the fleet lock this spec adds sessions to, relative to the spec. "
                "Its presence makes this a runs spec: no design, no experiment, and no "
                "agent/proxy/configuration on a crawler."
            ),
        },
    }

    experiment_fragments = {
        "name": {"type": "string", "description": "Experiment name", "minLength": 1},
        "description": {"type": "string", "description": "Experiment description"},
        "contact": {"type": "string", "description": "Contact info for the experiment owner"},
        "runner_user_id": {
            "type": "integer",
            "description": (
                "Runner account that executes this experiment; omit for the default "
                "runner (1 = ex63). 3 = the runner-only VM."
            ),
        },
        "generator": {
            "type": "string",
            "description": "Free-text provenance: what produced this spec",
        },
    }

    defaults_fragments = {
        "location": {
            "type": "string",
            "description": "Default location code",
            "examples": ["US-IL-CHICAGO", "US-CA-LOS_ANGELES", "DE-BE-BERLIN"],
        },
        "browser": {
            "type": "string",
            "description": "Browser identification",
            "enum": _BROWSER_TYPES,
            "default": "mlx",
        },
        "timezone": {
            "type": "string",
            "description": "Timezone identifier",
            "examples": ["America/Chicago", "America/New_York", "Europe/Berlin"],
        },
        "timezone_utc_offset": {
            "type": "string",
            "description": "UTC offset",
            "pattern": r"^[+-]\d{2}:\d{2}$",
            "examples": ["-06:00", "+01:00"],
        },
        "captcha_mode": {
            "type": "string",
            "description": "Captcha handling mode",
            "enum": _CAPTCHA_MODES,
            "default": "never",
        },
        "capture": _capture_fragment("a job"),
        "proxy_type": {
            "type": "string",
            "description": "Default proxy type",
            "enum": _PROXY_TYPES,
            "default": "http",
        },
        "typing_mode": {
            "type": "string",
            "description": "Text input simulation mode",
            "enum": _TYPING_MODES,
            "default": "SIMULATED_FIXINGTYPOS",
        },
        "selection_type": {
            "type": "string",
            "description": "Default element selection type",
            "enum": _SELECTION_TYPES,
            "default": "XPATH",
        },
        "active": {"type": "boolean", "description": "Default active flag"},
        "proxy": {"$ref": "#/definitions/proxy"},
    }

    proxy_fragments = {
        "name": {"type": "string", "description": "Proxy name"},
        "description": {"type": "string", "description": "Proxy description"},
        "hostname": {"type": "string", "description": "Proxy hostname or IP"},
        "host": {"type": "string", "description": "Alias for hostname"},
        "port": {"type": "integer", "description": "Proxy port", "minimum": 1, "maximum": 65535},
        "username": {"type": "string", "description": "Proxy username"},
        "password": {"type": "string", "description": "Proxy password"},
        "type": {"type": "string", "description": "Proxy type", "enum": _PROXY_TYPES},
        "active": {"type": "boolean", "description": "Whether the proxy is active"},
        "location": {"type": "string", "description": "Geo-targeting location code"},
        "from_pool": {
            "type": "boolean",
            "description": "Assign this crawler its own row of a data pool (needs pool/match_field)",
        },
        "pool": {"type": "string", "description": "Pool name to draw a proxy row from"},
        "match_field": {
            "type": "string",
            "description": "Pool column to match against the agent's location",
        },
    }

    agent_fragments = {
        "name": {"type": "string", "description": "Agent name"},
        "description": {"type": "string", "description": "Agent description"},
        "identification": {
            "type": "string",
            "description": "Browser identification type",
            "enum": _BROWSER_TYPES,
        },
        "location": {"type": "string", "description": "Agent location code"},
        "multilogin_id": {"type": "string", "description": "Existing Multilogin profile ID"},
        "multilogin_profile": {
            "type": "object",
            "description": "Multilogin profile configuration overrides",
        },
        "active": {"type": "boolean", "description": "Whether the agent is active"},
        "custom_start_urls": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Startup URLs; switches the profile to a custom startup behaviour",
        },
    }

    configuration_fragments = {
        "name": {"type": "string", "description": "Configuration name"},
        "description": {"type": "string", "description": "Configuration description"},
        "params": {"$ref": "#/definitions/params"},
        "preferences": {
            "type": "array",
            "description": "Preference settings",
            "items": {"$ref": "#/definitions/preference"},
        },
        "active": {"type": "boolean", "description": "Whether the configuration is active"},
    }

    session_fragments = {
        "name": {"type": "string", "description": "Session name"},
        "description": {"type": "string", "description": "Session description"},
        "start": {
            "oneOf": [{"type": "string"}, {"$ref": "#/definitions/startJitter"}],
            "description": (
                "Start time: 'now', relative offset (+5m, +1h, +1d), ISO 8601 timestamp, "
                "or {from, jitter} for a seeded start within a window"
            ),
            "examples": ["now", "+5m", "+1h", "+1d", "2025-02-01T10:00:00Z"],
        },
        "start_at": {
            "oneOf": [{"type": "string"}, {"$ref": "#/definitions/startJitter"}],
            "description": (
                "Alias for start: 'now', relative offset (+5m, +1h, +1d), ISO 8601 timestamp, "
                "or {from, jitter} for a seeded start within a window"
            ),
            "examples": ["now", "+5m", "+1h", "+1d", "2025-02-01T10:00:00Z"],
        },
        "capture": _capture_fragment("this session's jobs"),
        "timezone": {"type": "string", "description": "Session timezone"},
        "timezone_utc_offset": {"type": "string", "description": "UTC offset"},
        "active": {
            "type": "boolean",
            "description": "Whether the session is active",
            "default": True,
        },
        "workflow": {
            "type": "array",
            "description": "Workflow steps",
            "items": {"$ref": "#/definitions/workflowItem"},
        },
        "jobs": {
            "type": "array",
            "description": "Full job definitions (alternative to workflow)",
            "items": {"$ref": "#/definitions/job"},
        },
    }

    crawler_fragments = {
        "from_design": {
            "type": "boolean",
            "description": "Whether to expand this crawler using the factorial design",
            "default": False,
        },
        "name": {"type": "string", "description": "Crawler name (supports variable substitution)"},
        "description": {"type": "string", "description": "Crawler description"},
        "active": {"type": "boolean", "description": "Whether crawler is active", "default": True},
        "testing": {
            "type": "boolean",
            "description": "Whether crawler is in testing mode",
            "default": False,
        },
        "configuration": {"$ref": "#/definitions/configuration"},
        "proxy": {"$ref": "#/definitions/proxy"},
        "agent": {"$ref": "#/definitions/agent"},
        "session": {"$ref": "#/definitions/session"},
        "additional_sessions": {
            "type": "array",
            "description": "Further sessions beyond the first (converted to extra queues)",
            "items": {"$ref": "#/definitions/session"},
        },
        "queues": {
            "type": "array",
            "description": "Queue definitions (alternative to session/additional_sessions)",
            "items": {"$ref": "#/definitions/session"},
        },
        "from_base": {
            "type": "boolean",
            "description": (
                "Runs spec only: write one copy of this block per crawler of the base "
                "fleet lock, with {base.name} / {base.location} / {base.<preference>} "
                "substituted"
            ),
            "default": False,
        },
        "assign": {
            "type": "object",
            "description": (
                "Per-crawler pool draws: each name takes one row of a pool, without "
                "replacement across crawlers, and exposes its columns as "
                "{name.column} placeholders anywhere in this crawler"
            ),
            "additionalProperties": {"$ref": "#/definitions/assignment"},
        },
        "updates": {
            "type": "object",
            "description": (
                "Runs spec only: preference values to change on the existing bot when "
                "this lock is uploaded"
            ),
            "properties": {
                "preferences": {
                    "type": "object",
                    "description": "Preference name -> new value",
                    "additionalProperties": {"type": ["string", "number", "boolean"]},
                }
            },
            "additionalProperties": False,
        },
    }

    assignment_fragments = {
        "from_pool": {"type": "string", "description": "Name of a declared data pool"},
        "match_field": {
            "type": "string",
            "description": (
                "Pool column compared with the crawler's agent.location (or with "
                "match_value); omit to draw from any row"
            ),
        },
        "match_value": {
            "type": "string",
            "description": "What match_field is compared with, instead of agent.location",
        },
        "select": {
            "type": "string",
            "description": "How a row is chosen among the free matching ones",
            "enum": sorted(ASSIGN_SELECTS),
            "default": "random",
        },
    }

    design_fragments = {
        "type": {
            "type": "string",
            "description": "Design type",
            "enum": ["factorial"],
            "default": "factorial",
        },
        "seed": {
            "type": "integer",
            "description": "Random seed for reproducible sampling/design expansion",
        },
        "factors": {
            "type": "object",
            "description": "Factor definitions",
            "additionalProperties": {"$ref": "#/definitions/factor"},
            "minProperties": 1,
        },
        "parameters": {
            "type": "object",
            "description": "Parameter distributions sampled once per crawler",
            "additionalProperties": {"$ref": "#/definitions/designParameter"},
        },
        "replications": {
            "type": "integer",
            "description": "Number of replications per cell",
            "minimum": 1,
            "default": 1,
        },
        "total_crawlers": {
            "type": "integer",
            "description": "Total crawlers for a stratified design (proportional factor levels)",
            "minimum": 1,
        },
    }

    factor_fragments = {
        "levels": {
            "type": "array",
            "description": "Factor levels",
            "items": {
                "oneOf": [
                    {"type": "string"},
                    {"type": "number"},
                    {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "name": {"type": "string"},
                            "value": {},
                            "proportion": {
                                "type": "number",
                                "description": "Stratified-sampling weight for this level",
                            },
                        },
                    },
                ]
            },
            "minItems": 1,
        },
        "maps_to": {
            "type": "object",
            "description": "Parameter path -> {level: value} mapping",
            "additionalProperties": {"type": "object", "description": "Level-to-value mapping"},
        },
    }

    definitions: dict[str, Any] = {
        "experiment": _object(
            sv._KEYS_EXPERIMENT, "Experiment metadata", experiment_fragments, required=["name"]
        ),
        "defaults": _object(
            sv._KEYS_DEFAULTS, "Default values inherited by all crawlers", defaults_fragments
        ),
        "design": _object(sv._KEYS_DESIGN, "Factorial experimental design", design_fragments),
        "factor": _object(
            sv._KEYS_FACTOR,
            "A factor in the experimental design",
            factor_fragments,
            required=["levels"],
        ),
        "crawler": _object(
            sv._KEYS_CRAWLER | sv._KEYS_CRAWLER_RUNS,
            "Crawler definition (a fleet spec's, or a runs spec's)",
            crawler_fragments,
        ),
        "assignment": _object(
            sv._KEYS_ASSIGN,
            "One pool row drawn for this crawler, substitutable as {name.column}",
            assignment_fragments,
            required=["from_pool"],
        ),
        "configuration": _object(
            sv._KEYS_CONFIGURATION, "Crawler configuration", configuration_fragments
        ),
        "params": _params_schema(),
        "preference": {
            "type": "object",
            "description": "A configuration preference",
            "required": ["name", "value"],
            "properties": {
                "name": {"type": "string", "description": "Preference name"},
                "value": {"description": "Preference value (string or JSON)"},
                "description": {"type": "string", "description": "Preference description"},
                "active": {
                    "type": "boolean",
                    "description": "Whether preference is active",
                    "default": True,
                },
            },
        },
        "proxy": _object(sv._KEYS_PROXY, "Proxy configuration", proxy_fragments),
        "agent": _object(sv._KEYS_AGENT, "Browser agent configuration", agent_fragments),
        "session": _object(sv._KEYS_SESSION, "Session/queue definition", session_fragments),
        "startJitter": _object(
            sv._KEYS_START_AT,
            "A session start drawn from the lock's seed: from + U(0, jitter)",
            {
                "from": {
                    "type": "string",
                    "description": "The earliest start: 'now', a relative offset, or ISO 8601",
                },
                "jitter": {
                    "type": "string",
                    "description": "Width of the window the start is drawn from (e.g. '6h')",
                },
            },
            required=["from", "jitter"],
        ),
        "dataPool": {
            "type": "object",
            "description": "A data pool loaded from an external file (CSV/JSON/YAML)",
            "properties": {
                "source": {
                    "type": "string",
                    "description": "File path, relative to the spec",
                },
                "format": {
                    "type": "string",
                    "description": "File format; auto-detected from source if omitted",
                    "enum": ["csv", "json", "yaml"],
                },
                "columns": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Expected columns (for documentation/validation)",
                },
                "column_mapping": {
                    "type": "object",
                    "description": "Rename source columns on load",
                },
            },
            "required": ["source"],
            # Loose on purpose: `type`/`description` appear on shipped pool
            # definitions (see websearch-polarization-study.yaml) but are not
            # read by DataPoolManager.load_pool -- documentary-only keys, not a
            # drop, and not this task's problem to newly flag.
            "additionalProperties": True,
        },
        "designParameter": {
            "description": (
                "A parameter distribution (design.parameters.<name>): a `distribution:` "
                "object, a fixed `value:` shorthand with no 'distribution' key, or a bare "
                "scalar (DistributionFactory.create wraps a non-dict in FixedValue)"
            ),
            # The scalar branch is the YAML scalar types. A list would also be
            # wrapped in FixedValue and land in params verbatim, but no spec
            # has used that and it is not modelled here.
            "oneOf": [
                {
                    "type": "object",
                    "properties": {
                        "distribution": {
                            "type": "string",
                            "enum": DistributionFactory.list_types(),
                        },
                        "value": {"description": "Fixed value shorthand"},
                    },
                    "additionalProperties": True,
                },
                {"type": ["number", "string", "boolean"]},
            ],
        },
        "workflowItem": {
            "type": "object",
            "description": "A workflow step (job shorthand, template reference, or repeat block)",
            "properties": {
                "visit": {"type": "string", "description": "URL to visit"},
                "wait": {
                    # A single {"type": ["integer", "number"]} branch, not two
                    # separate oneOf alternatives: "integer" is a subset of
                    # "number", so a plain int like `wait: 5` would satisfy
                    # both and fail oneOf's "valid under exactly one" rule.
                    "oneOf": [
                        {"type": ["integer", "number"]},
                        {"type": "string", "pattern": r"^\d+(\.\d+)?\s*[a-z]*$"},
                        _shorthand_options(
                            "wait",
                            "A wait drawn from the lock's seed: U(min, max) seconds",
                            {
                                "min": {
                                    "type": ["integer", "number", "string"],
                                    "description": "Shortest wait (e.g. '30s')",
                                },
                                "max": {
                                    "type": ["integer", "number", "string"],
                                    "description": "Longest wait (e.g. '60s')",
                                },
                            },
                            required=["min", "max"],
                        ),
                    ],
                    "description": "Wait duration (e.g., 10, '10s', '5m') or a {min, max} range",
                },
                "click": {
                    "oneOf": [
                        {"type": "string"},
                        _shorthand_options(
                            "click",
                            "Click options",
                            {
                                "selector": {"type": "string"},
                                "selection_type": {"type": "string", "enum": _SELECTION_TYPES},
                                "task": {"type": "string"},
                                "flag": {"type": "string"},
                                "captcha_mode": {"type": "string", "enum": _CAPTCHA_MODES},
                            },
                            required=["selector"],
                        ),
                    ],
                    "description": "Element selector or click options",
                },
                "try_click": {
                    "oneOf": [
                        {"type": "string"},
                        _shorthand_options(
                            "try_click",
                            "Try-click options",
                            {
                                "selector": {"type": "string"},
                                "selection_type": {"type": "string", "enum": _SELECTION_TYPES},
                                "task": {"type": "string"},
                                "flag": {"type": "string"},
                                "captcha_mode": {"type": "string", "enum": _CAPTCHA_MODES},
                            },
                            required=["selector"],
                        ),
                    ],
                    "description": "Try to click (continues on failure)",
                },
                "type": {
                    # `type` is overloaded: it is the shorthand key for the
                    # `type:` (enter text) job (an object), and it is also
                    # the key a *full* job definition uses to name its API
                    # job type (a string such as "visitjob") --
                    # JobRegistry.is_api_type is what SpecParser and
                    # SpecValidator use to tell the two apart at runtime, so
                    # the schema must accept both shapes here.
                    "anyOf": [
                        {
                            "type": "string",
                            "enum": sorted(j.api_type for j in JobRegistry.list_all()),
                            "description": (
                                "Full job definition: a registered API job type. See the "
                                "`job` definition for the other allowed keys (name, "
                                "description, active, behaviors)."
                            ),
                        },
                        _shorthand_options(
                            "type",
                            "Type text into field",
                            {
                                "text": {"type": "string"},
                                "selector": {"type": "string"},
                                "selection_type": {"type": "string", "enum": _SELECTION_TYPES},
                                "typing_mode": {"type": "string", "enum": _TYPING_MODES},
                                "submit": {"type": "boolean"},
                                "captcha_mode": {"type": "string", "enum": _CAPTCHA_MODES},
                            },
                            required=["text", "selector"],
                        ),
                    ],
                },
                "try_type": {
                    **_shorthand_options(
                        "try_type",
                        "Try to type (continues on failure)",
                        {
                            "text": {"type": "string"},
                            "selector": {"type": "string"},
                            "selection_type": {"type": "string", "enum": _SELECTION_TYPES},
                            "typing_mode": {"type": "string", "enum": _TYPING_MODES},
                            "submit": {"type": "boolean"},
                            "captcha_mode": {"type": "string", "enum": _CAPTCHA_MODES},
                        },
                        required=["text", "selector"],
                    ),
                },
                "scroll": {
                    # No "number" branch: unlike wait/_parse_duration, the
                    # scalar-form scroll/try_scroll branch in
                    # _expand_shorthand only special-cases `isinstance(value,
                    # (str, int))`; a bare float falls into the `else` branch
                    # and calls `.get()` on it, raising AttributeError. A
                    # float scalar was never a supported value, so the schema
                    # must not accept it either.
                    "oneOf": [
                        {"type": "integer"},
                        {"type": "string"},
                        _shorthand_options(
                            "scroll",
                            "Scroll options",
                            {
                                "duration": {"type": ["integer", "number", "string"]},
                                "direction": {"type": "string", "enum": _SCROLL_DIRECTIONS},
                            },
                        ),
                    ],
                    "description": "Scroll duration or options",
                },
                "try_scroll": {
                    "oneOf": [
                        {"type": "integer"},
                        {"type": "string"},
                        _shorthand_options(
                            "try_scroll",
                            "Best-effort scroll options",
                            {
                                "duration": {"type": ["integer", "number", "string"]},
                                "direction": {"type": "string", "enum": _SCROLL_DIRECTIONS},
                            },
                        ),
                    ],
                    "description": (
                        "Best-effort scroll by duration (does not fail the job on error)"
                    ),
                },
                "scroll_length": {
                    "oneOf": [
                        {"type": "integer"},
                        _shorthand_options(
                            "scroll_length",
                            "Scroll-by-length options",
                            {
                                "pixels": {"type": ["integer", "number"]},
                                "length": {"type": ["integer", "number"]},
                                "direction": {"type": "string", "enum": _SCROLL_DIRECTIONS},
                            },
                        ),
                    ],
                    "description": "Scroll by pixel amount",
                },
                "try_scroll_length": {
                    "oneOf": [
                        {"type": "integer"},
                        _shorthand_options(
                            "try_scroll_length",
                            "Best-effort scroll-by-length options",
                            {
                                "pixels": {"type": ["integer", "number"]},
                                "length": {"type": ["integer", "number"]},
                                "direction": {"type": "string", "enum": _SCROLL_DIRECTIONS},
                            },
                        ),
                    ],
                    "description": (
                        "Best-effort scroll by pixel amount (does not fail the job on error)"
                    ),
                },
                "lambda_select": {
                    **_shorthand_options(
                        "lambda_select",
                        "AWS Lambda element selection",
                        {
                            "task": {"type": "string"},
                            "function": {"type": "string"},
                            "link_value": {"type": "string"},
                            "link_type": {
                                "type": "string",
                                "enum": ["FUNCTION_NAME", "FUNCTION_ARN"],
                            },
                            "captcha_mode": {"type": "string", "enum": _CAPTCHA_MODES},
                            "strategy": {
                                "type": "string",
                                "description": "Decision strategy selector; see strategy_schemas",
                            },
                            "treatment": {
                                "type": "object",
                                "description": "Strategy-specific treatment config, validated against strategy_schemas",
                            },
                        },
                        required=["task"],
                    ),
                },
                "single_select": {
                    "oneOf": [
                        {"type": "string"},
                        _shorthand_options(
                            "single_select",
                            "Select single element",
                            {
                                "selector": {"type": "string"},
                                "target": {"type": "string", "description": "Alias for selector"},
                                "selection_type": {"type": "string", "enum": _SELECTION_TYPES},
                                "captcha_mode": {"type": "string", "enum": _CAPTCHA_MODES},
                            },
                        ),
                    ],
                    "description": "Select single element",
                },
                "single_select_url": {
                    "oneOf": [
                        {"type": "string"},
                        _shorthand_options(
                            "single_select_url",
                            "Select single URL element",
                            {
                                "selector": {"type": "string"},
                                "target": {"type": "string", "description": "Alias for selector"},
                                "selection_type": {"type": "string", "enum": _SELECTION_TYPES},
                                "captcha_mode": {"type": "string", "enum": _CAPTCHA_MODES},
                            },
                        ),
                    ],
                    "description": "Select single URL element",
                },
                "capture": _capture_fragment("this step"),
                "template": {"type": "string", "description": "Template name to expand"},
                "with": {"type": "object", "description": "Variables to pass to the template"},
                "repeat": {
                    "type": "integer",
                    "description": "Number of times to repeat",
                    "minimum": 1,
                },
                "jobs": {
                    "type": "array",
                    "description": "Workflow items to repeat (alternative to template, with repeat:)",
                    "items": {"$ref": "#/definitions/workflowItem"},
                },
                "clear_storage": {
                    "oneOf": [
                        {"type": "string"},
                        _shorthand_options(
                            "clear_storage",
                            "Web-storage clearing options",
                            {
                                "scope": {
                                    "type": "string",
                                    "description": "none, local, session or all; a design may map it per arm",
                                },
                                "captcha_mode": {"type": "string", "enum": _CAPTCHA_MODES},
                            },
                        ),
                    ],
                    "description": "Clear the current origin's cookies and web storage",
                },
                "assert_proxy": {
                    # Mapping only: a bare string would have to guess whether it named a
                    # country, a city or an IP, and guessing wrong turns a check into a
                    # check-shaped no-op.
                    "oneOf": [
                        _shorthand_options(
                            "assert_proxy",
                            "Exit-geography expectations; at least one is required",
                            {
                                "ip": {"type": "string", "description": "Exact exit IP"},
                                "country": {
                                    "type": "string",
                                    "description": "ISO country code, judged strictly",
                                },
                                "city": {
                                    "type": "string",
                                    "description": "City name, judged best-effort",
                                },
                                "captcha_mode": {"type": "string", "enum": _CAPTCHA_MODES},
                            },
                        ),
                    ],
                    "description": "Fail the session unless the proxy exit matches",
                },
                "handle_alert": {
                    "oneOf": [
                        {"type": "string", "enum": ["accept", "dismiss"]},
                        _shorthand_options(
                            "handle_alert",
                            "Handle browser alert options",
                            {
                                "action": {"type": "string", "enum": ["accept", "dismiss"]},
                            },
                        ),
                    ],
                    "description": "Handle browser alert",
                },
                "try_handle_alert": {
                    "oneOf": [
                        {"type": "string", "enum": ["accept", "dismiss"]},
                        _shorthand_options(
                            "try_handle_alert",
                            "Try-handle browser alert options",
                            {"action": {"type": "string", "enum": ["accept", "dismiss"]}},
                        ),
                    ],
                    "description": "Try to handle alert",
                },
                "switch": {
                    "oneOf": [
                        {"type": "string"},
                        _shorthand_options(
                            "switch",
                            "Switch to frame/window options",
                            {
                                "selector": {"type": "string"},
                                "target": {"type": "string", "description": "Alias for selector"},
                                "selection_type": {"type": "string", "enum": _SELECTION_TYPES},
                                "captcha_mode": {"type": "string", "enum": _CAPTCHA_MODES},
                            },
                        ),
                    ],
                    "description": "Switch to frame/window",
                },
                "try_switch": {
                    "oneOf": [
                        {"type": "string"},
                        _shorthand_options(
                            "try_switch",
                            "Try-switch options",
                            {
                                "selector": {"type": "string"},
                                "target": {"type": "string", "description": "Alias for selector"},
                                "selection_type": {"type": "string", "enum": _SELECTION_TYPES},
                                "captcha_mode": {"type": "string", "enum": _CAPTCHA_MODES},
                            },
                        ),
                    ],
                    "description": "Try to switch",
                },
            },
            "additionalProperties": False,
        },
        "job": {
            "type": "object",
            "description": "Full job definition",
            "required": ["type"],
            "properties": {
                "name": {"type": "string"},
                "type": {
                    "type": "string",
                    "enum": sorted(j.api_type for j in JobRegistry.list_all()),
                },
                "description": {"type": "string"},
                "active": {"type": "boolean", "default": True},
                "behaviors": {
                    "oneOf": [
                        {"type": "array", "items": {"$ref": "#/definitions/behavior"}},
                        {"type": "object", "additionalProperties": True},
                    ]
                },
            },
        },
        "behavior": {
            "type": "object",
            "description": "Job behavior parameter",
            "required": ["name", "value"],
            "properties": {
                "name": {"type": "string"},
                "value": {},
                "description": {"type": "string"},
                "active": {"type": "boolean", "default": True},
            },
        },
    }

    return {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "$id": "https://primemover.io/schemas/experiment-spec.schema.json",
        "title": "PrimeMover Experiment Specification",
        "description": "YAML/JSON schema for defining PrimeMover browser automation experiments",
        "type": "object",
        # `experiment` is NOT required here, though a fleet spec must carry
        # one: a *runs* spec (`runs_for:`) takes its experiment from the base
        # lock and is refused if it declares one. Which of the two is required
        # therefore depends on the spec kind, which jsonschema would express
        # only as an `anyOf` whose failure message names neither. The
        # lax-aware Python check says it precisely instead
        # (`_validate_required_fields`), as it already did for `experiment.name`.
        "required": ["crawlers"],
        # One schema documents both spec kinds; the per-kind whitelists in
        # `_validate_unknown_keys` are what actually refuses a key in the wrong
        # one. Same reason `crawler` below is the union of the two key sets.
        "properties": {
            key: root_fragments[key] for key in sorted(sv._KEYS_ROOT | sv._KEYS_ROOT_RUNS)
        },
        "additionalProperties": False,
        "definitions": definitions,
    }


def main() -> None:
    """Regenerate the checked-in schema file (`make schema`)."""
    schema = build_schema()
    SCHEMA_PATH.write_text(json.dumps(schema, indent=2, sort_keys=False) + "\n")
    print(f"Wrote {SCHEMA_PATH}")


if __name__ == "__main__":
    main()
