from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator, ValidationError
from openapi_spec_validator import validate

SPEC_PATH = Path(__file__).parent.parent / "openapi.yaml"


@pytest.fixture(scope="module")
def spec() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(SPEC_PATH.read_text(encoding="utf-8"))
    return data


def schema_validator(spec: dict[str, Any], name: str) -> Draft202012Validator:
    schema = {"$ref": f"#/components/schemas/{name}", "components": spec["components"]}
    return Draft202012Validator(schema)


def test_spec_is_valid_openapi(spec: dict[str, Any]) -> None:
    validate(spec)


def test_result_examples_match_schema(spec: dict[str, Any]) -> None:
    validator = schema_validator(spec, "ResultSubmission")
    examples = spec["paths"]["/results"]["post"]["requestBody"]["content"]["application/json"][
        "examples"
    ]
    for example in examples.values():
        validator.validate(example["value"])


@pytest.mark.parametrize(
    "entry",
    [
        {"participant_code": "NT01", "outcome": "completed"},
        {"participant_code": "NT01", "outcome": "completed", "points": 5, "reason": "health"},
        {"participant_code": "NT01", "outcome": "not_completed"},
        {"participant_code": "NT01", "outcome": "not_completed", "reason": "health", "points": 1},
        {"participant_code": "nt01", "outcome": "completed", "points": 5},
        {"participant_code": "NT01", "outcome": "completed", "points": -1},
        {"participant_code": "NT01", "outcome": "completed", "points": 4.5},
        {"participant_code": "NT01", "outcome": "completed", "points": 5, "category": "x"},
    ],
)
def test_invalid_entries_rejected(spec: dict[str, Any], entry: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        schema_validator(spec, "ResultEntry").validate(entry)


def test_category_is_never_exposed(spec: dict[str, Any]) -> None:
    assert "category" not in SPEC_PATH.read_text(encoding="utf-8")


def test_schema_examples_match_schema(spec: dict[str, Any]) -> None:
    for name, schema in spec["components"]["schemas"].items():
        for example in schema.get("examples", []):
            schema_validator(spec, name).validate(example)


def test_issue_codes_include_not_opponents(spec: dict[str, Any]) -> None:
    assert "not_opponents" in spec["components"]["schemas"]["IssueCode"]["enum"]


def test_eligibility_takes_the_second_player_and_reports_photo(spec: dict[str, Any]) -> None:
    operation = spec["paths"]["/participants/{code}/eligibility"]["get"]
    names = [p["name"] for p in operation["parameters"] if "name" in p]
    assert "with" in names
    eligibility = spec["components"]["schemas"]["Eligibility"]
    assert {"has_photo", "photo_version"} <= set(eligibility["required"])


def test_station_photo_is_station_only_jpeg(spec: dict[str, Any]) -> None:
    operation = spec["paths"]["/station/participants/{code}/photo"]["get"]
    assert operation["security"] == [{"stationToken": []}]
    assert "image/jpeg" in operation["responses"]["200"]["content"]


COMPLETED = {"participant_code": "NT01", "outcome": "completed", "points": 5}
NOT_COMPLETED = {"participant_code": "NT01", "outcome": "not_completed", "reason": "health"}


@pytest.mark.parametrize(
    "fields",
    [{"components": {"snake": 3, "goal": 2}}, {"sets": [[5, 3], [4, 5], [5, 4]]}],
)
def test_entry_accepts_details(spec: dict[str, Any], fields: dict[str, Any]) -> None:
    schema_validator(spec, "ResultEntry").validate({**COMPLETED, **fields})


@pytest.mark.parametrize(
    "entry",
    [
        {**COMPLETED, "components": {"snake": 6, "goal": 0}},
        {**COMPLETED, "sets": [[100, 0]]},
        {**NOT_COMPLETED, "components": {"snake": 0, "goal": 0}},
        {**NOT_COMPLETED, "sets": [[1, 5]]},
    ],
)
def test_entry_rejects_bad_details(spec: dict[str, Any], entry: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        schema_validator(spec, "ResultEntry").validate(entry)


def settings(code: str, **fields: Any) -> dict[str, Any]:
    return {
        "code": code,
        "game_duration_s": 120,
        "physical_duration_s": 120,
        "win_points": 10,
        "max_section_points": 10,
        **fields,
    }


def config(discipline: str, **fields: Any) -> dict[str, Any]:
    base = {"discipline": discipline, "section": "bci", "duration_s": 120, "max_points": None}
    return {**base, **fields}


@pytest.mark.parametrize(
    ("discipline", "rules"),
    [
        ("pong", {"points_to_win": 7, "sets": 3}),
        ("darts", {"throws": 3}),
        ("football", {"goal_balls": 3, "element_limit_s": 90, "single_sensor": False}),
    ],
)
def test_rules_in_settings_and_config(
    spec: dict[str, Any], discipline: str, rules: dict[str, Any]
) -> None:
    schema_validator(spec, "DisciplineSettings").validate(settings(discipline, rules=rules))
    schema_validator(spec, "DisciplineConfig").validate(config(discipline, rules=rules))
    schema_validator(spec, "DisciplineSettings").validate(settings(discipline))
    schema_validator(spec, "DisciplineConfig").validate(config(discipline))


@pytest.mark.parametrize(
    ("discipline", "rules"),
    [
        ("pong", {"points_to_win": 6}),
        ("pong", {"sets": 4}),
        ("darts", {"goal_balls": 3}),
        ("football", {"element_limit_s": 10}),
    ],
)
def test_bad_rules_in_settings_and_config(
    spec: dict[str, Any], discipline: str, rules: dict[str, Any]
) -> None:
    with pytest.raises(ValidationError):
        schema_validator(spec, "DisciplineSettings").validate(settings(discipline, rules=rules))
    with pytest.raises(ValidationError):
        schema_validator(spec, "DisciplineConfig").validate(config(discipline, rules=rules))
