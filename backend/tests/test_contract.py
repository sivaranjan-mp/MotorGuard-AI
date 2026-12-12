"""Contract validation tests ensuring JSON Schema and Pydantic v2 agree."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import ValidationError as JsonSchemaValidationError
from pydantic import ValidationError as PydanticValidationError

from app.schemas.telemetry import (
    MEASUREMENT_UNITS,
    MeasurementKey,
    TelemetryPayload,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPO_ROOT / "contracts" / "telemetry.schema.json"
EXAMPLES_DIR = REPO_ROOT / "contracts" / "examples"

EXPECTED_INVALID_REASONS: dict[str, tuple[str, str]] = {
    "invalid_schema_version.json": ("const", "schema_version"),
    "invalid_device_id.json": ("pattern", "device_id"),
    "invalid_motor_profile_id.json": ("pattern", "motor_profile_id"),
    "invalid_timestamp_not_utc_z.json": ("pattern", "timestamp"),
    "invalid_firmware_semver.json": ("pattern", "firmware_version"),
    "invalid_unknown_measurement_key.json": ("additionalProperties", "measurements"),
    "invalid_wrong_unit.json": ("const", "unit"),
    "invalid_ok_with_null_value.json": ("type", "value"),
    "invalid_fault_with_numeric_value.json": ("type", "value"),
    "invalid_additional_property.json": ("additionalProperties", "relay_command"),
    "invalid_empty_measurements.json": ("minProperties", "measurements"),
}


def _load_schema() -> dict[str, Any]:
    with SCHEMA_PATH.open("r", encoding="utf-8") as handle:
        data: dict[str, Any] = json.load(handle)
    return data


def _build_validator() -> Draft202012Validator:
    schema = _load_schema()
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=FormatChecker())


def _load_example(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        data: dict[str, Any] = json.load(handle)
    return data


def _discover_examples(prefix: str) -> list[Path]:
    return sorted(EXAMPLES_DIR.glob(f"{prefix}*.json"))


VALID_EXAMPLES = _discover_examples("valid_")
INVALID_EXAMPLES = _discover_examples("invalid_")


def test_schema_is_valid_draft_2020_12() -> None:
    """Schema file itself must be a valid JSON Schema Draft 2020-12 document."""
    schema = _load_schema()
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    Draft202012Validator.check_schema(schema)


def test_example_inventory_meets_minimums() -> None:
    """Verify minimum required valid (3) and invalid (8) examples exist."""
    assert len(VALID_EXAMPLES) >= 3
    assert len(INVALID_EXAMPLES) >= 8
    assert set(EXPECTED_INVALID_REASONS) == {p.name for p in INVALID_EXAMPLES}


def test_measurement_units_match_schema() -> None:
    """Every measurement key in the schema must match MEASUREMENT_UNITS exactly."""
    schema = _load_schema()
    schema_props = schema["properties"]["measurements"]["properties"]
    assert set(schema_props.keys()) == {k.value for k in MeasurementKey}
    for key_str, prop_schema in schema_props.items():
        unit_const = prop_schema["allOf"][1]["properties"]["unit"]["const"]
        assert unit_const == MEASUREMENT_UNITS[MeasurementKey(key_str)].value


@pytest.mark.parametrize("example_path", VALID_EXAMPLES, ids=lambda p: p.name)
def test_valid_examples_pass_both_validators(example_path: Path) -> None:
    """Every valid example must pass both JSON Schema and Pydantic v2 validation."""
    payload = _load_example(example_path)
    validator = _build_validator()

    validator.validate(payload)
    parsed = TelemetryPayload.model_validate(payload)
    assert parsed.schema_version == "1.0"


@pytest.mark.parametrize("example_path", INVALID_EXAMPLES, ids=lambda p: p.name)
def test_invalid_examples_fail_both_validators_for_intended_reason(
    example_path: Path,
) -> None:
    """Every invalid example must fail both validators for the documented reason."""
    payload = _load_example(example_path)
    validator = _build_validator()
    expected_keyword, expected_term = EXPECTED_INVALID_REASONS[example_path.name]

    errors = list(validator.iter_errors(payload))
    assert errors, f"{example_path.name} unexpectedly passed JSON Schema validation"
    assert any(
        err.validator == expected_keyword
        and (
            expected_term in [str(part) for part in err.absolute_path]
            or expected_term in err.message
        )
        for err in errors
    ), f"Unexpected JSON Schema errors for {example_path.name}: {errors}"

    with pytest.raises(PydanticValidationError) as exc_info:
        TelemetryPayload.model_validate(payload)

    pydantic_errors = exc_info.value.errors()
    assert any(
        expected_term in [str(part) for part in err["loc"]]
        or expected_term in err["msg"]
        for err in pydantic_errors
    ), f"Unexpected Pydantic errors for {example_path.name}: {pydantic_errors}"


@pytest.mark.parametrize(
    ("mutator", "should_pass"),
    [
        (lambda d: d, True),
        (lambda d: {**d, "state": "tripped"}, True),
        (lambda d: {**d, "state": "starting"}, True),
        (lambda d: {**d, "state": "idle"}, False),
        (lambda d: {**d, "alarm_state": "emergency"}, False),
        (lambda d: {**d, "timestamp": "2026-02-30T12:00:00Z"}, False),
        (
            lambda d: {
                **d,
                "measurements": {
                    "temperature_c": {"value": True, "unit": "C", "status": "ok"}
                },
            },
            False,
        ),
        (
            lambda d: {
                **d,
                "measurements": {
                    "temperature_c": {"value": 45.0, "unit": "C", "status": "missing"}
                },
            },
            False,
        ),
        (
            lambda d: {
                **d,
                "measurements": {
                    "temperature_c": {
                        "value": 45.0,
                        "unit": "C",
                        "status": "ok",
                        "extra": 1,
                    }
                },
            },
            False,
        ),
    ],
)
def test_schema_and_pydantic_agreement_on_edge_cases(
    mutator: Any,
    should_pass: bool,
) -> None:
    """JSON Schema and Pydantic must always agree on edge-case payloads."""
    base = _load_example(EXAMPLES_DIR / "valid_single_phase.json")
    payload = mutator(base)
    validator = _build_validator()

    try:
        validator.validate(payload)
        schema_ok = True
    except JsonSchemaValidationError:
        schema_ok = False

    try:
        TelemetryPayload.model_validate(payload)
        pydantic_ok = True
    except PydanticValidationError:
        pydantic_ok = False

    assert schema_ok is should_pass
    assert pydantic_ok is should_pass
    assert schema_ok == pydantic_ok
