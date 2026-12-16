"""Unity-кит нельзя собрать в CI, поэтому сверяем его с контрактами по тексту .cs-файлов.

Имена полей классов сообщений, значения констант, причины и сроки проверки калибровки должны
совпадать со схемами в `shared/` и с Python-SDK. Расхождение значит, что игра на Unity перестанет
понимать мост или лаунчер.
"""

import json
import math
import re
from pathlib import Path
from typing import Any

import pytest

from neurotlon_bridge import client as bridge_client
from neurotlon_contracts.contract import result_problem
from neurotlon_games.sdk import app
from neurotlon_games.sdk.launch import (
    CIRCLE_EXPAND_DEFAULT,
    CIRCLE_EXPAND_MAX,
    CIRCLE_EXPAND_MIN,
    CIRCLE_HOLD_DEFAULT,
    CIRCLE_HOLD_MAX,
    CIRCLE_HOLD_MIN,
    REACH_FORCE_DEFAULT,
    REACH_FORCE_MAX,
    REACH_FORCE_MIN,
)

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / "games" / "unity" / "NeurotlonKit" / "Runtime"
LAUNCH = json.loads((ROOT / "shared" / "game-launch.schema.json").read_text(encoding="utf-8"))
BRIDGE = json.loads((ROOT / "shared" / "bridge-protocol.schema.json").read_text(encoding="utf-8"))
LD = LAUNCH["$defs"]
BD = BRIDGE["$defs"]


def source(name: str) -> str:
    text = (RUNTIME / name).read_text(encoding="utf-8")
    return re.sub(r"//[^\n]*", "", text)


def serializable_classes(text: str) -> dict[str, set[str]]:
    classes: dict[str, set[str]] = {}
    for name, body in re.findall(r"\[Serializable\]\s*public class (\w+)\s*\{([^{}]*)\}", text):
        classes[name] = set(re.findall(r"public\s+[\w\[\]]+\s+(\w+)\s*(?:=\s*[^;]+)?;", body))
    return classes


def result_entry_fields(text: str) -> set[str]:
    start = text.index("class ResultEntryData")
    end = text.index("public bool Has", start)
    return set(re.findall(r"public\s+[\w\[\]]+\s+(\w+)\s*(?:=\s*[^;]+)?;", text[start:end]))


def consts(text: str, kind: str) -> dict[str, str]:
    return dict(re.findall(rf"public const {kind} (\w+) = ([^;]+);", text))


def unquote(value: str) -> str:
    return value.strip().strip('"')


def props(schema: dict[str, Any]) -> set[str]:
    return set(schema["properties"])


LAUNCH_CS = serializable_classes(source("NeurotlonLaunch.cs"))
BRIDGE_CS = serializable_classes(source("NeurotlonBridge.cs"))
RESULT_CS = serializable_classes(source("NeurotlonResult.cs"))

# поля `launch.rules`, которые игры уже читают, а контракт получает отдельным изменением `shared/`
EXPECTED_IN_CONTRACT = {"reach_force"}

CLASS_TO_SCHEMA: dict[str, tuple[dict[str, set[str]], set[str]]] = {
    "LaunchFile": (LAUNCH_CS, props(LD["Launch"])),
    "LaunchParticipant": (LAUNCH_CS, props(LD["Launch"]["properties"]["participants"]["items"])),
    "LaunchBridge": (LAUNCH_CS, props(LD["Launch"]["properties"]["bridge"])),
    "BridgeEnvelope": (BRIDGE_CS, {"type"}),
    "HelloMessage": (BRIDGE_CS, props(BD["Hello"])),
    "HelloSignal": (BRIDGE_CS, props(BD["Hello"]["properties"]["signals"]["items"])),
    "ReadingData": (BRIDGE_CS, props(BD["Reading"])),  # eyes_closed только у eeg
    "SampleSignals": (BRIDGE_CS, set(BD["SignalName"]["enum"])),
    "SampleMessage": (BRIDGE_CS, props(BD["Sample"])),
    "SensorMessage": (BRIDGE_CS, props(BD["Sensor"])),
    "BurstMessage": (BRIDGE_CS, props(BD["Burst"])),
    "StrikeMessage": (BRIDGE_CS, props(BD["Strike"])),
    "LaunchRules": (
        LAUNCH_CS,
        props(LD["PongRules"])
        | props(LD["DartsRules"])
        | props(LD["FootballRules"])
        | EXPECTED_IN_CONTRACT,
    ),
    "ResultComponents": (RESULT_CS, props(LD["Components"])),
}


@pytest.mark.parametrize("name", sorted(CLASS_TO_SCHEMA))
def test_message_class_fields_match_schema(name: str) -> None:
    classes, expected = CLASS_TO_SCHEMA[name]
    assert name in classes, f"в .cs нет [Serializable] класса {name}"
    assert classes[name] == expected


def test_result_entry_fields_match_schema() -> None:
    assert result_entry_fields(source("NeurotlonResult.cs")) == props(LD["Entry"])


def test_result_json_keys_are_written_by_name() -> None:
    text = (RUNTIME / "NeurotlonResult.cs").read_text(encoding="utf-8")
    for name in props(LD["Result"]) | props(LD["Entry"]):
        assert f'\\"{name}\\"' in text, f"NeurotlonResult.cs не пишет ключ {name}"


def test_message_type_constants_match_schema() -> None:
    values = {
        v
        for k, v in (
            (k, unquote(v)) for k, v in consts(source("NeurotlonProtocol.cs"), "string").items()
        )
        if k.startswith("Message")
    }
    schema_types = {
        BD[name]["properties"]["type"]["const"]
        for name in [n.removeprefix("#/$defs/") for n in (r["$ref"] for r in BRIDGE["oneOf"])]
    }
    assert values == schema_types


ENUM_PREFIXES: list[tuple[str, set[str]]] = [
    ("SensorState", set(BD["SensorState"]["enum"])),
    ("LinkQuality", set(BD["LinkQuality"]["enum"])),
    ("Signal", set(BD["SignalName"]["enum"])),
    ("Step", set(BD["CalibrationStep"]["enum"])),
    ("Invalid", set(BD["InvalidReason"]["enum"])),
    ("Phase", set(BD["Phase"]["enum"])),
    ("Feature", set(BD["Feature"]["enum"])),
    ("CalibStatus", set(BD["Calibration"]["properties"]["status"]["enum"])),
    ("Discipline", set(LD["Discipline"]["enum"])),
    (
        "Side",
        set(LD["Launch"]["properties"]["participants"]["items"]["properties"]["side"]["enum"]),
    ),
    ("ResultStatus", set(LD["Result"]["properties"]["status"]["enum"])),
    ("Outcome", set(LD["Entry"]["properties"]["outcome"]["enum"])),
    ("NotDone", set(LD["Entry"]["properties"]["reason"]["enum"])),
]


@pytest.mark.parametrize(("prefix", "expected"), ENUM_PREFIXES, ids=[p for p, _ in ENUM_PREFIXES])
def test_enum_constants_match_schema(prefix: str, expected: set[str]) -> None:
    strings = {k: unquote(v) for k, v in consts(source("NeurotlonProtocol.cs"), "string").items()}
    # «Signal» не должен захватывать константы с более длинным общим префиксом
    longer = [p for p, _ in ENUM_PREFIXES if p != prefix and p.startswith(prefix)]
    found = {
        v
        for k, v in strings.items()
        if k.startswith(prefix) and not any(k.startswith(p) for p in longer)
    }
    assert found == expected


def test_every_protocol_constant_is_checked() -> None:
    strings = consts(source("NeurotlonProtocol.cs"), "string")
    known = [p for p, _ in ENUM_PREFIXES] + ["Message"]
    assert [k for k in strings if not any(k.startswith(p) for p in known)] == []


def test_numeric_limits_match_schema() -> None:
    ints = consts(source("NeurotlonProtocol.cs"), "int")
    assert int(ints["ProtocolVersion"]) == LD["Launch"]["properties"]["protocol"]["const"] == 1
    assert int(ints["ResultReasonMaxLength"]) == LD["Result"]["properties"]["reason"]["maxLength"]
    assert int(ints["ResultPointsMax"]) == LD["Entry"]["properties"]["points"]["maximum"]
    duration = LD["Launch"]["properties"]["duration_s"]
    assert int(ints["DurationMinSeconds"]) == duration["minimum"]
    assert int(ints["DurationMaxSeconds"]) == duration["maximum"]


def test_participant_code_pattern_matches_schema() -> None:
    text = (RUNTIME / "NeurotlonLaunch.cs").read_text(encoding="utf-8")
    assert f'new Regex("{LD["ParticipantCode"]["pattern"]}")' in text


def number(consts_map: dict[str, str], key: str) -> float:
    return float(consts_map[key].strip().rstrip("f"))


def test_game_does_not_calibrate_in_the_kit() -> None:
    """Калибровку проводит лаунчер: в ките нет шагов калибровки и команд `calibrate`."""
    assert not (RUNTIME / "NeurotlonCalibration.cs").exists()
    for name in sorted(p.name for p in RUNTIME.glob("*.cs")):
        text = source(name)
        assert "NeurotlonCalibration " not in text, name
        assert "CalibrateJson" not in text, name
        assert "Stage.Calibrating" not in text, name
    stages = re.search(r"enum Stage \{([^}]*)\}", source("NeurotlonGame.cs"))
    assert stages is not None
    order = [name.strip() for name in stages.group(1).split(",")]
    assert order == [
        "Connecting",
        "Tutorial",
        "Trial",
        "Countdown",
        "Playing",
        "SensorLost",
        "ConfirmAbort",
        "Finished",
    ]


def test_readiness_reasons_match_python_sdk() -> None:
    strings = {k: unquote(v) for k, v in consts(source("NeurotlonReadiness.cs"), "string").items()}
    assert strings == {
        "NotCalibratedReason": app.NOT_CALIBRATED_REASON,
        "CalibrationResetReason": app.CALIBRATION_RESET_REASON,
    }
    assert len(strings["NotCalibratedReason"]) <= LD["Result"]["properties"]["reason"]["maxLength"]


def test_readiness_follows_the_protocol_contract() -> None:
    """Готовность по `hello.calibrated` и `calibration_state`, потеря по `not_calibrated`."""
    text = source("NeurotlonReadiness.cs")
    for name in ("FeatureCalibrationState", "SensorStateEmulated", "InvalidNotCalibrated"):
        assert f"NeurotlonProtocol.{name}" in text
    assert "calibration_state" in BD["Feature"]["enum"]
    assert "calibrated" in props(BD["Hello"])
    assert "not_calibrated" in BD["InvalidReason"]["enum"]
    assert "NeurotlonReadiness.Uncalibrated(" in source("NeurotlonGame.cs")
    assert "bool Calibrated(string signal)" in source("NeurotlonBridge.cs")


def test_calibration_loss_timing_matches_python_game_app() -> None:
    floats = consts(source("NeurotlonReadiness.cs"), "float")
    assert number(floats, "CalibrationLostSeconds") == app.GameApp.calibration_lost_abort_s


def test_unity_texts_keep_only_shared_player_phrases() -> None:
    names = set(consts(source("NeurotlonTexts.cs"), "string"))
    assert {"Tense", "Relax", "RelaxShort"} <= names
    assert names.isdisjoint({"BaselineLook", "CycleWeak", "CycleNoSignal"})


def test_unity_kit_texts_do_not_name_body_parts() -> None:
    values = re.findall(r'const string \w+ = "([^"]*)"', source("NeurotlonTexts.cs"))
    assert values
    for word in ("рук", "кулак", "ног"):
        assert word not in " ".join(values).lower()


def test_unity_bridge_exposes_burst_api() -> None:
    text = source("NeurotlonBridge.cs")
    for member in (
        "bool TryTakeBurst(string signal)",
        "void DiscardBursts(string signal)",
        "bool BurstSupported",
        "bool Supports(string feature)",
    ):
        assert member in text
    assert int(consts(text, "int")["MaxBursts"]) == 8


def test_bridge_timings_match_python_client() -> None:
    floats = consts(source("NeurotlonBridge.cs"), "float")
    assert number(floats, "StaleSeconds") == bridge_client.STALE_AFTER_S
    assert number(floats, "ReconnectSeconds") == bridge_client.RECONNECT_S
    size = consts(source("NeurotlonBridge.cs"), "int")["MaxLineBytes"]
    assert math.prod(int(part) for part in size.split("*")) == bridge_client.MAX_LINE_BYTES


def test_game_timings_match_python_game_app() -> None:
    floats = consts(source("NeurotlonGame.cs"), "float")
    assert number(floats, "ConnectTimeoutSeconds") == app.GameApp.connect_timeout_s
    assert number(floats, "CountdownSeconds") == app.GameApp.countdown_s
    assert number(floats, "LostAbortSeconds") == app.GameApp.lost_abort_s
    assert number(floats, "FinishShowSeconds") == app.GameApp.finish_show_s


@pytest.mark.parametrize("name", sorted(p.name for p in RUNTIME.glob("*.cs")))
def test_braces_and_parentheses_are_balanced(name: str) -> None:
    text = source(name)
    text = re.sub(r"'(?:[^'\\\n]|\\.)'", "''", text)  # символы
    text = re.sub(r'@?"(?:[^"\\\n]|\\.)*"', '""', text)  # строки
    for opening, closing in ("{}", "()", "[]"):
        assert text.count(opening) == text.count(closing), f"{name}: {opening}{closing}"


def test_kit_package_files_exist() -> None:
    kit = RUNTIME.parent
    package = json.loads((kit / "package.json").read_text(encoding="utf-8"))
    assert package["name"] == "ru.neurotlon.kit"
    assert (kit / "README.md").exists()
    assert (RUNTIME / "Neurotlon.Kit.asmdef").exists()


def test_max_points_limit_matches_schema() -> None:
    ints = consts(source("NeurotlonProtocol.cs"), "int")
    assert int(ints["MaxPointsMax"]) == LD["Launch"]["properties"]["max_points"]["maximum"]


def test_unity_result_checks_max_points() -> None:
    text = source("NeurotlonResult.cs")
    assert "launch.MaxPoints" in text
    assert "!launch.IsPong" in text


def test_unity_points_are_whole_numbers() -> None:
    text = source("NeurotlonResult.cs")
    assert re.search(r"public int points;", text)
    assert "float points" not in text
    assert "float points" not in source("NeurotlonProtocol.cs")
    assert LD["Entry"]["properties"]["points"]["type"] == "integer"


def test_unity_result_writes_the_details_only_when_set() -> None:
    text = source("NeurotlonResult.cs")
    assert "if (e.components != null)" in text
    assert "if (e.sets != null)" in text
    for name in props(LD["Components"]):
        assert f'\\"{name}\\"' in text


@pytest.mark.parametrize(
    ("constant", "expected"),
    [
        ("SnakePointsMax", LD["Components"]["properties"]["snake"]["maximum"]),
        ("GoalPointsMax", LD["Components"]["properties"]["goal"]["maximum"]),
        ("SetsMax", LD["Sets"]["maxItems"]),
        ("SetScoreLength", LD["Sets"]["items"]["maxItems"]),
        ("SetScoreMax", LD["Sets"]["items"]["items"]["maximum"]),
    ],
)
def test_detail_limits_match_schema(constant: str, expected: int) -> None:
    assert int(consts(source("NeurotlonProtocol.cs"), "int")[constant]) == expected
    assert f"NeurotlonProtocol.{constant}" in source("NeurotlonResult.cs")


@pytest.mark.parametrize(
    "check",
    [
        "e.components != null || e.sets != null",  # запрет при not_completed
        "!launch.IsFootball",
        "e.components.snake + e.components.goal != e.points",
        "!launch.IsPong",
        "row == null || row.Length != NeurotlonProtocol.SetScoreLength",
        "own != e.points",
        "(e.wins == 1) != (won > lost)",
    ],
)
def test_unity_result_validates_the_details(check: str) -> None:
    assert check in source("NeurotlonResult.cs")


@pytest.mark.parametrize(
    ("prefix", "rules", "field"),
    [
        ("PongPointsToWin", "PongRules", "points_to_win"),
        ("PongSets", "PongRules", "sets"),
        ("DartsThrows", "DartsRules", "throws"),
        ("FootballGoalBalls", "FootballRules", "goal_balls"),
        ("FootballElementLimit", "FootballRules", "element_limit_s"),
    ],
)
def test_rule_limits_match_schema(prefix: str, rules: str, field: str) -> None:
    ints = consts(source("NeurotlonProtocol.cs"), "int")
    schema = LD[rules]["properties"][field]
    unit = "Seconds" if field.endswith("_s") else ""
    for bound, key in (("Min", "minimum"), ("Max", "maximum"), ("Default", "default")):
        assert int(ints[f"{prefix}{bound}{unit}"]) == schema[key]
        assert f"NeurotlonProtocol.{prefix}{bound}{unit}" in source("NeurotlonLaunch.cs")


def test_unity_bridge_exposes_strike_api() -> None:
    text = source("NeurotlonBridge.cs")
    for member in (
        "bool StrikeSupported",
        "bool TryTakeBurst(string signal, out int seq)",
        "float? StrikeForce(string signal, int seq)",
        "NeurotlonProtocol.MessageStrike",
    ):
        assert member in text


@pytest.mark.parametrize(
    ("game", "test_file", "discipline", "codes"),
    [
        ("Football", "FootballRulesTests.cs", "football", ["NT07"]),
        ("Pong", "PongMatchTests.cs", "pong", ["NT03", "NT14"]),
    ],
)
def test_result_json_written_by_unity_passes_the_contract(
    game: str, test_file: str, discipline: str, codes: list[str]
) -> None:
    """EditMode-тест игры сверяет записанный result.json с этой строкой, здесь проверка схемой."""
    path = ROOT / "games" / "unity" / game / "Assets" / "Tests" / "EditMode" / test_file
    literal = re.search(
        r'const string ExpectedResultJson = ("(?:[^"\\]|\\.)*");', path.read_text("utf-8")
    )
    assert literal is not None
    data = json.loads(json.loads(literal.group(1)))
    assert any("components" in e or "sets" in e for e in data["entries"])
    assert (
        result_problem(data, session_id=data["session_id"], discipline=discipline, codes=codes)
        is None
    )


def test_unity_result_does_not_truncate_set_rows() -> None:
    text = source("NeurotlonResult.cs")
    writer = text[text.index("static void AppendSets") : text.index("public static string Quote")]
    assert "sets[i][0]" not in writer
    assert "sets[i].Length" in writer


@pytest.mark.parametrize("rules", ["DartsRules", "FootballRules"])
def test_reach_force_limits_match_the_contract(rules: str) -> None:
    schema = LD[rules]["properties"].get("reach_force")
    if schema is None:
        pytest.skip(f"в схеме {rules} ещё нет reach_force: контракт меняется отдельно")
    if "$ref" in schema:  # границы могут лежать в общем определении
        schema = LD[schema["$ref"].rsplit("/", 1)[1]]
    floats = consts(source("NeurotlonProtocol.cs"), "float")
    for constant, python, key in (
        ("ReachForceMin", REACH_FORCE_MIN, "minimum"),
        ("ReachForceMax", REACH_FORCE_MAX, "maximum"),
        ("ReachForceDefault", REACH_FORCE_DEFAULT, "default"),
    ):
        assert number(floats, constant) == python == schema[key], key


def test_reach_force_of_the_kit_matches_the_python_sdk() -> None:
    floats = consts(source("NeurotlonProtocol.cs"), "float")
    assert number(floats, "ReachForceMin") == REACH_FORCE_MIN
    assert number(floats, "ReachForceMax") == REACH_FORCE_MAX
    assert number(floats, "ReachForceDefault") == REACH_FORCE_DEFAULT
    launch = source("NeurotlonLaunch.cs")
    for name in ("Min", "Max", "Default"):
        assert f"NeurotlonProtocol.ReachForce{name}" in launch


@pytest.mark.parametrize(
    ("tuning", "game"),
    [
        ("Darts/Assets/Scripts/Darts/DartsRules.cs", "Darts/Assets/Scripts/Darts/DartsGame.cs"),
        (
            "Football/Assets/Scripts/Football/FootballTuning.cs",
            "Football/Assets/Scripts/Football/FootballGame.cs",
        ),
    ],
)
def test_games_take_the_reach_force_from_the_launch(tuning: str, game: str) -> None:
    unity = ROOT / "games" / "unity"
    default = "float MinForce = NeurotlonProtocol.ReachForceDefault;"
    assert default in (unity / tuning).read_text(encoding="utf-8")
    assert "tuning.MinForce = Launch.ReachForce;" in (unity / game).read_text(encoding="utf-8")
    assert number(consts(source("NeurotlonStrike.cs"), "float"), "DefaultOnLevel") == 0.25


@pytest.mark.parametrize(
    ("field", "definition", "prefix", "limits", "contract_defaults"),
    [
        (
            "circle_hold_s",
            "CircleHold",
            "CircleHold",
            (CIRCLE_HOLD_MIN, CIRCLE_HOLD_MAX, CIRCLE_HOLD_DEFAULT),
            # игры уже держат круг 2 с; в схеме пока может стоять прежнее значение 1
            (1.0, 2.0),
        ),
        (
            "circle_expand_s",
            "CircleExpand",
            "CircleExpand",
            (CIRCLE_EXPAND_MIN, CIRCLE_EXPAND_MAX, CIRCLE_EXPAND_DEFAULT),
            (3.0,),
        ),
    ],
)
def test_circle_limits_match_the_contract_and_the_python_sdk(
    field: str,
    definition: str,
    prefix: str,
    limits: tuple[float, float, float],
    contract_defaults: tuple[float, ...],
) -> None:
    schema = LD[definition]
    assert LD["DartsRules"]["properties"][field] == {"$ref": f"#/$defs/{definition}"}
    floats = consts(source("NeurotlonProtocol.cs"), "float")
    launch = source("NeurotlonLaunch.cs")
    for name, python, key in zip(("Min", "Max"), limits[:2], ("minimum", "maximum"), strict=True):
        assert number(floats, f"{prefix}{name}") == python == schema[key], key
    assert number(floats, f"{prefix}Default") == limits[2]
    assert schema["default"] in contract_defaults
    for name in ("Min", "Max", "Default"):
        assert f"NeurotlonProtocol.{prefix}{name}" in launch


def test_darts_takes_the_circle_times_and_the_eyes_from_the_kit() -> None:
    darts = ROOT / "games" / "unity" / "Darts" / "Assets" / "Scripts" / "Darts"
    game = (darts / "DartsGame.cs").read_text("utf-8")
    assert "tuning.CircleHoldSeconds = Launch.CircleHoldSeconds;" in game
    assert "tuning.CircleExpandSeconds = Launch.CircleExpandSeconds;" in game
    assert "IgnoreWithEyesClosed = true" in game
    assert "Bridge.EyesClosed" in game


FORBIDDEN_ON_SCREEN = (
    "мозг",
    "рука",
    "руку",
    "внимани",
    "сосредоточ",
    "по ощущению",
    "когда почувствуете",
    "зачет",
    "зачёт",
)


def test_unity_player_texts_do_not_use_forbidden_words() -> None:
    games = ROOT / "games" / "unity"
    files = [*RUNTIME.glob("*.cs"), *games.glob("*/Assets/Scripts/**/*.cs")]
    for path in files:
        code = re.sub(r"//[^\n]*", "", path.read_text("utf-8-sig"))
        for text in re.findall(r'"((?:[^"\\\n]|\\.)*)"', code):
            for word in FORBIDDEN_ON_SCREEN:
                assert word not in text.lower(), f"{path.name}: {text}"


@pytest.mark.parametrize(("game", "shows"), [("Darts", True), ("Football", True), ("Pong", False)])
def test_darts_and_football_warn_about_the_muscle_sensor(game: str, shows: bool) -> None:
    path = ROOT / "games" / "unity" / game / "Assets" / "Scripts" / game / f"{game}Game.cs"
    assert ("bool ShowsSensorWarning { get { return true; } }" in path.read_text("utf-8")) is shows


def test_pong_has_no_time_limit() -> None:
    pong = ROOT / "games" / "unity" / "Pong" / "Assets" / "Scripts" / "Pong" / "PongGame.cs"
    assert "bool HasTimeLimit { get { return false; } }" in pong.read_text(encoding="utf-8")
    assert "if (!hasTimeLimit) return Fuse.None;" in source("NeurotlonGame.cs")


def test_football_has_no_argument_that_picks_the_sensors() -> None:
    """Режим одного датчика приходит только в `launch.json`; у сборки есть лишь служебные ключи."""
    scripts = ROOT / "games" / "unity" / "Football" / "Assets" / "Scripts"
    text = "".join(p.read_text(encoding="utf-8") for p in sorted(scripts.rglob("*.cs")))
    found = set(re.findall(r'"(--[a-z-]+)"', text))
    assert found == {
        "--debug-score",
        "--element",
        "--fps",
        "--keeper-seed",
        "--record",
        "--record-all",
        "--record-seconds",
    }


def test_keeper_picture_is_cut_by_the_collision_outline() -> None:
    """Щит на картинке и то, обо что бьётся мяч, — одни и те же многоугольники `KeeperShape`."""
    import pygame

    football = ROOT / "games" / "unity" / "Football" / "Assets"
    code = (football / "Scripts" / "Football" / "FootballKeeperShape.cs").read_text("utf-8")
    block = code[code.index("// outline-begin") : code.index("// outline-end")]
    polygons = []
    for body in re.findall(r"new\[\] \{([^}]*)\}", block):
        numbers = [float(v.strip().rstrip("f")) for v in body.split(",") if v.strip()]
        polygons.append(list(zip(numbers[::2], numbers[1::2], strict=True)))
    picture = pygame.image.load(football / "Art" / "Football" / "keeper.png")
    width, height = picture.get_size()
    assert (width, height) == (720, 1150)  # 1000 пикселей на метр силуэта

    def inside(x: float, y: float) -> bool:
        found = False
        for polygon in polygons:
            odd = False
            for (ax, ay), (bx, by) in zip(polygon, polygon[1:] + polygon[:1], strict=True):
                if (ay > y) != (by > y) and x < ax + (bx - ax) * (y - ay) / (by - ay):
                    odd = not odd
            found = found or odd
        return found

    wrong, total = 0, 0
    for row in range(5, height, 11):
        for column in range(5, width, 11):
            x, y = (column + 0.5) / 1000 - 0.36, 1.15 - (row + 0.5) / 1000
            total += 1
            wrong += (picture.get_at((column, row)).a > 127) != inside(x, y)
    assert wrong <= total * 0.005, f"{wrong} из {total} точек картинки расходятся с силуэтом"


def test_the_check_passes_the_tutorial_card_argument_of_the_kit() -> None:
    from neurotlon_games.check.checks import TUTORIAL_ARG

    strings = consts(source("NeurotlonTutorial.cs"), "string")
    assert unquote(strings["ReadSecondsArg"]) == TUTORIAL_ARG
    assert "tutorial.PressEnter()" in source("NeurotlonGame.cs")
