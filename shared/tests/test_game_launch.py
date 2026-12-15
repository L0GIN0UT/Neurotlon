import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator, ValidationError

SHARED = Path(__file__).parent.parent
SCHEMA = json.loads((SHARED / "game-launch.schema.json").read_text(encoding="utf-8"))
OPENAPI = yaml.safe_load((SHARED / "openapi.yaml").read_text(encoding="utf-8"))


def validator(name: str) -> Draft202012Validator:
    return Draft202012Validator({"$ref": f"#/$defs/{name}", "$defs": SCHEMA["$defs"]})


def doc_examples() -> list[dict[str, Any]]:
    text = (SHARED / "game-launch.md").read_text(encoding="utf-8")
    return [json.loads(block) for block in re.findall(r"```json\n(.*?)\n```", text, re.S)]


def test_schema_is_valid() -> None:
    Draft202012Validator.check_schema(SCHEMA)


def doc_launches() -> list[dict[str, Any]]:
    return [e for e in doc_examples() if "bridge" in e]


def doc_results() -> list[dict[str, Any]]:
    return [e for e in doc_examples() if "status" in e]


def test_doc_examples_match_schema() -> None:
    launches, results = doc_launches(), doc_results()
    assert len(launches) + len(results) == len(doc_examples())
    assert len(launches) >= 2
    assert len(results) >= 3
    for launch in launches:
        validator("Launch").validate(launch)
    for result in results:
        validator("Result").validate(result)


def test_doc_examples_show_the_new_fields() -> None:
    assert any("signals" in launch and "rules" in launch for launch in doc_launches())
    entries = [entry for result in doc_results() for entry in result["entries"]]
    assert any("components" in entry for entry in entries)
    assert any("sets" in entry for entry in entries)


def test_result_entries_follow_station_api() -> None:
    entry_schema = {
        "$ref": "#/components/schemas/ResultEntry",
        "components": OPENAPI["components"],
    }
    for result in doc_results():
        for entry in result["entries"]:
            Draft202012Validator(entry_schema).validate(entry)


def test_participant_code_pattern_matches_api() -> None:
    api_pattern = OPENAPI["components"]["schemas"]["ParticipantCode"]["pattern"]
    assert SCHEMA["$defs"]["ParticipantCode"]["pattern"] == api_pattern


@pytest.mark.parametrize(
    "result",
    [
        {
            "protocol": 1,
            "session_id": "7b1d3e00-5a4f-4c2b-8e7a-91c0d2f3a4b5",
            "status": "finished",
            "entries": [],
        },
        {
            "protocol": 1,
            "session_id": "7b1d3e00-5a4f-4c2b-8e7a-91c0d2f3a4b5",
            "status": "aborted",
            "entries": [],
        },
        {
            "protocol": 1,
            "session_id": "7b1d3e00-5a4f-4c2b-8e7a-91c0d2f3a4b5",
            "status": "aborted",
            "reason": "sensor lost",
            "entries": [{"participant_code": "NT01", "outcome": "completed", "points": 1}],
        },
        {
            "protocol": 2,
            "session_id": "7b1d3e00-5a4f-4c2b-8e7a-91c0d2f3a4b5",
            "status": "aborted",
            "reason": "x",
            "entries": [],
        },
        {
            "protocol": 1,
            "session_id": "7b1d3e00-5a4f-4c2b-8e7a-91c0d2f3a4b5",
            "status": "finished",
            "entries": [{"participant_code": "NT01", "outcome": "completed", "points": 4.5}],
        },
    ],
)
def test_invalid_results_rejected(result: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        validator("Result").validate(result)


def test_aborted_result_accepted() -> None:
    validator("Result").validate(
        {
            "protocol": 1,
            "session_id": "7b1d3e00-5a4f-4c2b-8e7a-91c0d2f3a4b5",
            "status": "aborted",
            "reason": "оператор прервал игру",
            "entries": [],
        }
    )


def launch_with(**fields: Any) -> dict[str, Any]:
    launch = dict(doc_examples()[0])
    launch["discipline"] = "darts"
    launch["participants"] = [{"code": "NT07", "display_name": None}]
    return {**launch, **fields}


@pytest.mark.parametrize("max_points", [1, 10, 1000])
def test_launch_accepts_max_points(max_points: int) -> None:
    validator("Launch").validate(launch_with(max_points=max_points))


def test_launch_max_points_is_optional() -> None:
    validator("Launch").validate(launch_with())


@pytest.mark.parametrize("max_points", [0, 1001, 2.5, "10"])
def test_launch_rejects_bad_max_points(max_points: object) -> None:
    with pytest.raises(ValidationError):
        validator("Launch").validate(launch_with(max_points=max_points))


def test_max_points_range_matches_api() -> None:
    api = OPENAPI["components"]["schemas"]["DisciplineSettings"]["properties"]["max_section_points"]
    launch = SCHEMA["$defs"]["Launch"]["properties"]["max_points"]
    assert (launch["minimum"], launch["maximum"]) == (api["minimum"], api["maximum"])


def launch_for(discipline: str, **fields: Any) -> dict[str, Any]:
    launch = launch_with(discipline=discipline, **fields)
    if discipline == "pong":
        launch["participants"] = doc_examples()[0]["participants"]
    return launch


@pytest.mark.parametrize(
    ("discipline", "rules"),
    [
        ("pong", {}),
        ("pong", {"points_to_win": 3, "sets": 1}),
        ("pong", {"points_to_win": 21, "sets": 9}),
        # будущие поля не ломают выпущенный SDK
        ("pong", {"serve_pause_s": 2}),
        ("darts", {"throws": 3, "time_limit_s": 120}),
        ("football", {"cones": 5}),
        ("darts", {"throws": 1}),
        ("darts", {"throws": 10}),
        ("football", {"goal_balls": 1, "element_limit_s": 30, "single_sensor": True}),
        ("football", {"goal_balls": 10, "element_limit_s": 300, "single_sensor": False}),
    ],
)
def test_launch_accepts_rules(discipline: str, rules: dict[str, Any]) -> None:
    validator("Launch").validate(launch_for(discipline, rules=rules))


@pytest.mark.parametrize(
    ("discipline", "rules"),
    [
        ("pong", {"points_to_win": 4}),
        ("pong", {"points_to_win": 1}),
        ("pong", {"points_to_win": 23}),
        ("pong", {"points_to_win": 5.5}),
        ("pong", {"sets": 2}),
        ("pong", {"sets": 0}),
        ("pong", {"sets": 11}),
        ("darts", {"throws": 0}),
        ("darts", {"throws": 11}),
        ("football", {"goal_balls": 0}),
        ("football", {"goal_balls": 11}),
        ("football", {"element_limit_s": 29}),
        ("football", {"element_limit_s": 301}),
        ("football", {"single_sensor": 1}),
    ],
)
def test_launch_rejects_bad_rules(discipline: str, rules: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        validator("Launch").validate(launch_for(discipline, rules=rules))


@pytest.mark.parametrize(
    ("discipline", "signals"),
    [
        ("pong", ["emg_left", "emg_right"]),
        ("pong", ["emg_right", "emg_left"]),
        ("darts", ["eeg", "emg"]),
        ("football", ["eeg", "emg"]),
        ("football", ["emg_left", "emg_right"]),
        ("football", ["emg"]),
    ],
)
def test_launch_accepts_signals(discipline: str, signals: list[str]) -> None:
    validator("Launch").validate(launch_for(discipline, signals=signals))


@pytest.mark.parametrize(
    ("discipline", "signals"),
    [
        ("football", []),
        ("football", ["gsr"]),
        ("football", ["emg", "emg"]),
        ("football", "emg"),
        ("football", ["eeg"]),
        ("football", ["emg_left"]),
        ("football", ["eeg", "emg_left"]),
        ("football", ["emg", "emg_left"]),
        ("football", ["eeg", "emg_left", "emg_right"]),
        ("pong", ["emg"]),
        ("pong", ["emg_left"]),
        ("pong", ["eeg", "emg"]),
        ("darts", ["emg"]),
        ("darts", ["eeg"]),
        ("darts", ["emg_left", "emg_right"]),
    ],
)
def test_launch_rejects_bad_signals(discipline: str, signals: object) -> None:
    with pytest.raises(ValidationError):
        validator("Launch").validate(launch_for(discipline, signals=signals))


def test_launch_signal_names_match_bridge_protocol() -> None:
    bridge = json.loads((SHARED / "bridge-protocol.schema.json").read_text(encoding="utf-8"))
    assert SCHEMA["$defs"]["SignalName"] == bridge["$defs"]["SignalName"]


def without_descriptions(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: without_descriptions(v) for k, v in value.items() if k != "description"}
    if isinstance(value, list):
        return [without_descriptions(v) for v in value]
    return value


@pytest.mark.parametrize("name", ["PongRules", "DartsRules", "FootballRules", "Components", "Sets"])
def test_new_shapes_match_station_api(name: str) -> None:
    api_name = f"Result{name}" if name in ("Components", "Sets") else name
    api = without_descriptions(OPENAPI["components"]["schemas"][api_name])
    launch = without_descriptions(SCHEMA["$defs"][name])
    if name.endswith("Rules"):
        # настройки в API строгие, launch.json терпит будущие поля
        assert api.pop("additionalProperties") is False
        assert "additionalProperties" not in launch
    if name == "FootballRules":
        # режим с одним датчиком задаётся на стенде: его пишет лаунчер, сервер не хранит
        assert launch["properties"].pop("single_sensor")["type"] == "boolean"
        assert "single_sensor" not in api["properties"]
    if name in ("DartsRules", "FootballRules"):
        # порог долёта тоже настройка стенда
        assert launch["properties"].pop("reach_force") == {"$ref": "#/$defs/ReachForce"}
        assert "reach_force" not in api["properties"]
    if name == "DartsRules":
        # окружность прицела настраивается на стенде
        for field, ref in (("circle_hold_s", "CircleHold"), ("circle_expand_s", "CircleExpand")):
            assert launch["properties"].pop(field) == {"$ref": f"#/$defs/{ref}"}
            assert field not in api["properties"]
    assert api == launch


def entry_with(**fields: Any) -> dict[str, Any]:
    return {"participant_code": "NT07", "outcome": "completed", "points": 5, **fields}


@pytest.mark.parametrize(
    "fields",
    [
        {"components": {"snake": 0, "goal": 0}},
        {"components": {"snake": 5, "goal": 10}},
        {"sets": [[5, 3]]},
        {"sets": [[0, 99]] * 9},
    ],
)
def test_entry_accepts_details(fields: dict[str, Any]) -> None:
    validator("Entry").validate(entry_with(**fields))


@pytest.mark.parametrize(
    "fields",
    [
        {"components": {"snake": 6, "goal": 0}},
        {"components": {"snake": -1, "goal": 0}},
        {"components": {"snake": 0, "goal": 11}},
        {"components": {"snake": 1.5, "goal": 0}},
        {"components": {"snake": 1}},
        {"components": {"goal": 1}},
        {"components": {"snake": 1, "goal": 1, "dribble": 1}},
        {"sets": []},
        {"sets": [[5, 3]] * 10},
        {"sets": [[5]]},
        {"sets": [[5, 3, 1]]},
        {"sets": [[100, 3]]},
        {"sets": [[5, -1]]},
        {"sets": [5, 3]},
    ],
)
def test_entry_rejects_bad_details(fields: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        validator("Entry").validate(entry_with(**fields))
