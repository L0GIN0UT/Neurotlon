import json
import sys
from pathlib import Path

import pytest

from neurotlon_bridge.protocol import Burst, Strike
from neurotlon_bridge.source import Reading
from neurotlon_contracts.contract import schema_problem, shared_dir
from neurotlon_games.sdk import (
    Components,
    LaunchError,
    LaunchInfo,
    LaunchRules,
    ResultError,
    ResultWriter,
    Timer,
    completed,
    not_completed,
)
from neurotlon_games.sdk.testing import SESSION_ID, FakeBridge, make_launch, make_signals


def launch_dict(discipline: str = "darts", **over: object) -> dict[str, object]:
    people: list[dict[str, object]] = [{"code": "NT07", "display_name": None}]
    if discipline == "pong":
        people = [
            {"code": "NT03", "display_name": "Аня", "side": "left"},
            {"code": "NT14", "display_name": None, "side": "right"},
        ]
    data: dict[str, object] = {
        "protocol": 1,
        "session_id": SESSION_ID,
        "discipline": discipline,
        "duration_s": 60,
        "participants": people,
        "bridge": {"host": "127.0.0.1", "port": 9000},
        "result_path": "res/result.json",
        "language": "ru",
    }
    return {**data, **over}


# --- LaunchInfo ---


def test_launch_parses_darts() -> None:
    info = LaunchInfo.from_dict(launch_dict())
    assert info.signals == ("eeg", "emg")
    assert info.bridge_port == 9000
    assert info.fullscreen is True
    assert info.result_path == Path("res/result.json")


def test_launch_parses_pong_sides() -> None:
    info = LaunchInfo.from_dict(launch_dict("pong"))
    assert info.by_side("right").code == "NT14"
    assert info.signal_of(info.by_side("left")) == "emg_left"
    assert info.signals == ("emg_left", "emg_right")


def test_launch_from_args_and_file(tmp_path: Path) -> None:
    path = tmp_path / "launch.json"
    path.write_text(json.dumps(launch_dict()), encoding="utf-8")
    assert LaunchInfo.from_args(["game.exe", "--launch", str(path)]).session_id == SESSION_ID
    assert LaunchInfo.from_args([f"--launch={path}"]).discipline == "darts"


@pytest.mark.parametrize("argv", [[], ["--launch"], ["--other", "x"]])
def test_launch_from_args_missing(argv: list[str]) -> None:
    with pytest.raises(LaunchError):
        LaunchInfo.from_args(argv)


def test_launch_file_unreadable(tmp_path: Path) -> None:
    with pytest.raises(LaunchError):
        LaunchInfo.from_file(tmp_path / "none.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    with pytest.raises(LaunchError):
        LaunchInfo.from_file(bad)


def test_launch_rejects_schema_violation() -> None:
    with pytest.raises(LaunchError, match="схем"):
        LaunchInfo.from_dict(launch_dict(duration_s=1))


def test_launch_rejects_wrong_participant_count() -> None:
    two = launch_dict("pong")
    with pytest.raises(LaunchError):
        LaunchInfo.from_dict({**two, "discipline": "darts"})
    one = launch_dict("pong", participants=[{"code": "NT03", "display_name": None, "side": "left"}])
    with pytest.raises(LaunchError):
        LaunchInfo.from_dict(one)


def test_pong_needs_distinct_sides() -> None:
    same = launch_dict(
        "pong",
        participants=[
            {"code": "NT03", "display_name": None, "side": "left"},
            {"code": "NT14", "display_name": None, "side": "left"},
        ],
    )
    with pytest.raises(LaunchError, match="left и right"):
        LaunchInfo.from_dict(same)


# --- Timer ---


def test_timer_counts_down_and_expires() -> None:
    timer = Timer(10)
    assert timer.label() == "0:10"
    timer.tick(2.5)
    assert timer.remaining_s == 7.5
    assert timer.label() == "0:08"
    assert not timer.expired
    timer.tick(100)
    assert timer.expired
    assert timer.remaining_s == 0
    assert timer.elapsed_s == 10
    assert timer.label() == "0:00"


def test_timer_ignores_negative_dt_and_rejects_zero_duration() -> None:
    timer = Timer(60)
    timer.tick(-5)
    assert timer.elapsed_s == 0
    assert timer.label() == "1:00"
    with pytest.raises(ValueError):
        Timer(0)


# --- ResultWriter ---


def test_writer_finished_is_atomic_and_valid(tmp_path: Path) -> None:
    launch = make_launch("pong", tmp_path / "out" / "result.json")
    ResultWriter(launch).write_finished(
        [completed("NT03", 12, wins=1), completed("NT14", 7, wins=0)]
    )
    data = json.loads((tmp_path / "out" / "result.json").read_text(encoding="utf-8"))
    assert data["status"] == "finished"
    assert data["entries"][0] == {
        "participant_code": "NT03",
        "outcome": "completed",
        "points": 12,
        "wins": 1,
    }
    assert not list((tmp_path / "out").glob("*.tmp"))


def test_writer_aborted(tmp_path: Path) -> None:
    launch = make_launch("darts", tmp_path / "result.json")
    ResultWriter(launch).write_aborted("х" * 500)
    data = json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))
    assert data["status"] == "aborted"
    assert data["entries"] == []
    assert len(data["reason"]) == 200


def test_writer_not_completed(tmp_path: Path) -> None:
    launch = make_launch("darts", tmp_path / "result.json")
    ResultWriter(launch).write_finished([not_completed("NT07", "health")])
    entry = json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))["entries"][0]
    assert entry == {"participant_code": "NT07", "outcome": "not_completed", "reason": "health"}


@pytest.mark.parametrize(
    "entries",
    [
        [completed("NT03", 1, wins=1), completed("NT14", 1, wins=1)],  # два победителя
        [completed("NT03", 1, wins=0), completed("NT14", 1, wins=0)],  # нет победителя
        [completed("NT03", 1, wins=1)],  # не хватает участника
        [completed("NT03", 1, wins=1), completed("NT99", 1, wins=0)],  # чужой код
        [completed("NT03", 5000, wins=1), completed("NT14", 1, wins=0)],  # points > 1000
    ],
)
def test_writer_refuses_invalid_pong(tmp_path: Path, entries: list) -> None:  # type: ignore[type-arg]
    launch = make_launch("pong", tmp_path / "result.json")
    with pytest.raises(ResultError):
        ResultWriter(launch).write_finished(entries)
    assert not (tmp_path / "result.json").exists()


def test_writer_refuses_wins_in_darts(tmp_path: Path) -> None:
    launch = make_launch("darts", tmp_path / "result.json")
    with pytest.raises(ResultError):
        ResultWriter(launch).write_finished([completed("NT07", 5, wins=1)])


# --- Signals ---


def test_value_is_none_when_invalid_or_missing() -> None:
    signals, bridge = make_signals(make_launch("darts"))
    bridge.set_value("emg", 0.7)
    assert signals.value("emg") == 0.7
    bridge.readings["emg"] = Reading(0.0, False, "artifact")
    assert signals.value("emg") is None
    bridge.readings["eeg"] = None
    assert signals.value("eeg") is None


def test_lost_signals() -> None:
    signals, bridge = make_signals(make_launch("darts"))
    assert signals.lost_signals() == []
    bridge.readings["emg"] = Reading(0.0, False, "artifact")  # артефакт не потеря
    assert signals.lost_signals() == []
    bridge.readings["emg"] = Reading(0.0, False, "stale")
    assert signals.lost_signals() == ["emg"]
    bridge.readings["emg"] = Reading(0.3)
    bridge.states["eeg"] = "disconnected"
    assert signals.lost_signals() == ["eeg"]
    bridge.is_connected = False
    assert signals.lost_signals() == ["eeg", "emg"]


def test_wait_connected_times_out_then_succeeds() -> None:
    signals, bridge = make_signals(make_launch("darts"))
    now = [0.0]

    def sleep(s: float) -> None:
        now[0] += s

    bridge.is_connected = False
    assert signals.wait_connected(0.1, clock=lambda: now[0], sleep=sleep) is False
    bridge.is_connected = True
    assert signals.wait_connected(0.1, clock=lambda: now[0], sleep=sleep) is True
    bridge.states["emg"] = None  # hello ещё не пришёл
    assert signals.wait_connected(0.1, clock=lambda: now[0], sleep=sleep) is False


# --- готовность калибровки ---


def test_signals_supports_reads_bridge_features() -> None:
    signals, _ = make_signals(make_launch("darts"), features=("burst",))
    assert signals.supports("burst")
    assert not signals.supports("emg_cycle")


def test_emulated_sensors_need_no_calibration() -> None:
    signals, bridge = make_signals(make_launch("darts"))
    assert bridge.states == {"eeg": "emulated", "emg": "emulated"}
    assert not signals.calibrated("emg")
    assert signals.uncalibrated() == []


def test_real_sensors_are_ready_only_when_calibrated() -> None:
    signals, bridge = make_signals(make_launch("darts"))
    bridge.make_real(calibrated=False)
    assert signals.uncalibrated() == ["eeg", "emg"]
    bridge.calibrated_names = {"emg"}
    assert signals.calibrated("emg")
    assert signals.uncalibrated() == ["eeg"]
    bridge.make_real(calibrated=True)
    assert signals.uncalibrated() == []


def test_pong_needs_both_emg_signals_calibrated() -> None:
    signals, bridge = make_signals(make_launch("pong"))
    bridge.make_real(calibrated=False)
    bridge.calibrated_names = {"emg_left"}
    assert signals.uncalibrated() == ["emg_right"]


def test_old_bridge_without_calibration_state_is_not_checked() -> None:
    signals, bridge = make_signals(make_launch("darts"), features=())
    bridge.make_real(calibrated=False)
    assert signals.uncalibrated() == []


def test_calibration_lost_follows_not_calibrated_readings() -> None:
    signals, bridge = make_signals(make_launch("darts"))
    assert signals.calibration_lost() == []
    bridge.readings["emg"] = Reading(0.0, False, "artifact")
    assert signals.calibration_lost() == []
    bridge.readings["emg"] = Reading(0.0, False, "not_calibrated")
    assert signals.calibration_lost() == ["emg"]
    assert signals.lost_signals() == []  # это не потеря датчика


def test_sdk_import_does_not_load_pygame() -> None:
    import subprocess

    code = "import sys, neurotlon_games.sdk; sys.exit('pygame' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0


def test_fake_bridge_is_a_bridge() -> None:
    assert FakeBridge(("emg",)).connected


def test_launch_reads_max_points() -> None:
    assert LaunchInfo.from_dict(launch_dict(max_points=10)).max_points == 10
    assert LaunchInfo.from_dict(launch_dict()).max_points is None


# --- launch.signals и launch.rules ---


@pytest.mark.parametrize(
    ("signals", "expected"),
    [
        (["emg_right", "emg_left"], ("emg_left", "emg_right")),
        (["emg"], ("emg",)),
        (["emg", "eeg"], ("eeg", "emg")),
    ],
)
def test_launch_reads_signals(signals: list[str], expected: tuple[str, ...]) -> None:
    info = LaunchInfo.from_dict(launch_dict("football", signals=signals))
    assert info.signals == expected
    game_signals, bridge = make_signals(info)
    assert game_signals.names == expected
    assert bridge.names == expected


def test_launch_without_signals_uses_the_discipline_set() -> None:
    info = LaunchInfo.from_dict(launch_dict("football"))
    assert info.declared_signals is None
    assert info.signals == ("eeg", "emg")


def test_launch_rejects_forbidden_signals() -> None:
    with pytest.raises(LaunchError):
        LaunchInfo.from_dict(launch_dict("darts", signals=["emg"]))


@pytest.mark.parametrize(
    ("discipline", "schema_name"),
    [("pong", "PongRules"), ("darts", "DartsRules"), ("football", "FootballRules")],
)
def test_rule_defaults_match_schema(discipline: str, schema_name: str) -> None:
    schema = json.loads((shared_dir() / "game-launch.schema.json").read_text(encoding="utf-8"))
    rules = LaunchInfo.from_dict(launch_dict(discipline)).rules
    for name, spec in schema["$defs"][schema_name]["properties"].items():
        if "$ref" in spec:  # поле может ссылаться на общее определение
            spec = schema["$defs"][spec["$ref"].rsplit("/", 1)[1]]
        # игры уже держат круг дартса 2 с; в схеме пока может стоять прежнее значение 1
        allowed = (1.0, 2.0) if name == "circle_hold_s" else (getattr(rules, name),)
        assert spec["default"] in allowed, name


def test_launch_reads_rules_of_its_discipline_only() -> None:
    info = LaunchInfo.from_dict(launch_dict("darts", rules={"throws": 5.0, "sets": "?", "x": 1}))
    assert info.rules == LaunchRules(throws=5)
    assert isinstance(info.rules.throws, int)
    football = LaunchInfo.from_dict(
        launch_dict("football", rules={"goal_balls": 7, "single_sensor": True})
    )
    assert football.rules == LaunchRules(goal_balls=7, single_sensor=True)


def test_launch_rejects_bad_rules() -> None:
    with pytest.raises(LaunchError):
        LaunchInfo.from_dict(launch_dict("pong", rules={"sets": 2}))


@pytest.mark.parametrize("discipline", ["darts", "football"])
@pytest.mark.parametrize("value", [0.35, 0.6, 0.9])
def test_launch_reads_the_reach_force(discipline: str, value: float) -> None:
    info = LaunchInfo.from_dict(launch_dict(discipline, rules={"reach_force": value}))
    assert info.rules.reach_force == value


@pytest.mark.parametrize("extra", [{}, {"rules": {}}])
def test_launch_without_the_reach_force_uses_the_default(extra: dict[str, object]) -> None:
    assert LaunchInfo.from_dict(launch_dict("darts", **extra)).rules.reach_force == 0.6


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, 0.35),
        (0.0, 0.35),
        (-1, 0.35),
        (0.34, 0.35),
        (0.91, 0.9),
        (45, 0.9),
        (10**400, 0.9),
        (float("inf"), 0.9),
        (float("-inf"), 0.35),
        (float("nan"), 0.6),
        (None, 0.6),
        ("0.8", 0.6),
        (True, 0.6),
        ([0.8], 0.6),
    ],
)
def test_the_reach_force_is_normalized(value: object, expected: float) -> None:
    # напрямую, без схемы: после изменения контракта она сама может отклонять такие значения
    assert LaunchRules(reach_force=value).reach_force == expected  # type: ignore[arg-type]


@pytest.mark.parametrize(("hold", "expand"), [(0.0, 1.0), (1.0, 3.0), (2.5, 4.5), (5.0, 10.0)])
def test_launch_reads_the_circle_times(hold: float, expand: float) -> None:
    rules = {"circle_hold_s": hold, "circle_expand_s": expand}
    info = LaunchInfo.from_dict(launch_dict("darts", rules=rules))
    assert (info.rules.circle_hold_s, info.rules.circle_expand_s) == (hold, expand)


@pytest.mark.parametrize("extra", [{}, {"rules": {}}])
def test_launch_without_the_circle_times_uses_the_defaults(extra: dict[str, object]) -> None:
    rules = LaunchInfo.from_dict(launch_dict("darts", **extra)).rules
    assert (rules.circle_hold_s, rules.circle_expand_s) == (2.0, 3.0)


def test_only_darts_reads_the_circle_times() -> None:
    info = LaunchInfo.from_dict(launch_dict("football", rules={"circle_hold_s": 4}))
    assert info.rules.circle_hold_s == 2.0


@pytest.mark.parametrize(
    ("value", "hold", "expand"),
    [
        (-1, 0.0, 1.0),
        (0, 0.0, 1.0),
        (7, 5.0, 7.0),
        (45, 5.0, 10.0),
        (float("inf"), 5.0, 10.0),
        (float("-inf"), 0.0, 1.0),
        (float("nan"), 2.0, 3.0),
        (None, 2.0, 3.0),
        ("2", 2.0, 3.0),
        (True, 2.0, 3.0),
        ([2], 2.0, 3.0),
    ],
)
def test_the_circle_times_are_normalized(value: object, hold: float, expand: float) -> None:
    rules = LaunchRules(circle_hold_s=value, circle_expand_s=value)  # type: ignore[arg-type]
    assert (rules.circle_hold_s, rules.circle_expand_s) == (hold, expand)


# --- подробности результата и strike ---


def test_writer_writes_football_components(tmp_path: Path) -> None:
    launch = make_launch("football", tmp_path / "result.json")
    ResultWriter(launch).write_finished([completed("NT07", 6, components=Components(4, 2))])
    entry = json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))["entries"][0]
    assert entry["components"] == {"snake": 4, "goal": 2}


def test_writer_writes_pong_sets(tmp_path: Path) -> None:
    launch = make_launch("pong", tmp_path / "result.json")
    ResultWriter(launch).write_finished(
        [
            completed("NT03", 8, wins=1, sets=[(5, 3), (3, 1)]),
            completed("NT14", 4, wins=0, sets=[(3, 5), (1, 3)]),
        ]
    )
    entries = json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))["entries"]
    assert entries[0]["sets"] == [[5, 3], [3, 1]]


@pytest.mark.parametrize(
    ("discipline", "entries"),
    [
        ("football", [completed("NT07", 6, components=Components(4, 1))]),  # сумма не та
        ("darts", [completed("NT07", 6, components=Components(4, 2))]),  # не футбол
        (
            "pong",
            [
                completed("NT03", 5, wins=1, sets=[(5, 3)]),
                completed("NT14", 3, wins=0, sets=[(3, 4)]),  # не зеркально
            ],
        ),
    ],
)
def test_writer_refuses_bad_details(
    tmp_path: Path,
    discipline: str,
    entries: list,  # type: ignore[type-arg]
) -> None:
    launch = make_launch(discipline, tmp_path / "result.json")
    with pytest.raises(ResultError):
        ResultWriter(launch).write_finished(entries)
    assert not (tmp_path / "result.json").exists()


def test_signals_pass_bursts_and_strikes_once() -> None:
    signals, bridge = make_signals(make_launch("darts"), features=("burst", "strike"))
    bridge.pending_bursts = [Burst("emg", 10, 1)]
    bridge.pending_strikes = [Strike("emg", 310, 1, 0.6)]
    assert signals.supports("strike")
    assert [b.seq for b in signals.bursts()] == [1]
    assert [s.force for s in signals.strikes()] == [0.6]
    assert signals.bursts() == [] and signals.strikes() == []


def test_launch_rejects_bad_max_points() -> None:
    for bad in (0, 1001):
        with pytest.raises(LaunchError):
            LaunchInfo.from_dict(launch_dict(max_points=bad))


def test_writer_refuses_points_above_max_points(tmp_path: Path) -> None:
    launch = make_launch("darts", tmp_path / "result.json", max_points=10)
    with pytest.raises(ResultError, match="лимита"):
        ResultWriter(launch).write_finished([completed("NT07", 11)])
    assert not (tmp_path / "result.json").exists()
    ResultWriter(launch).write_finished([completed("NT07", 10)])
    assert (tmp_path / "result.json").exists()


def test_writer_pong_points_ignore_max_points(tmp_path: Path) -> None:
    launch = make_launch("pong", tmp_path / "result.json", max_points=10)
    ResultWriter(launch).write_finished(
        [completed("NT03", 50, wins=1), completed("NT14", 7, wins=0)]
    )


def test_completed_requires_whole_points(tmp_path: Path) -> None:
    for bad in (4.5, 0.1, True):
        with pytest.raises(ResultError, match="целым"):
            completed("NT07", bad)  # type: ignore[arg-type]
    assert completed("NT07", 7.0).points == 7  # type: ignore[arg-type]
    assert isinstance(completed("NT07", 7.0).points, int)  # type: ignore[arg-type]


def test_writer_refuses_more_goals_than_balls(tmp_path: Path) -> None:
    launch = make_launch("football", tmp_path / "result.json")
    writer = ResultWriter(launch)
    with pytest.raises(ResultError, match="goal_balls"):
        writer.write_finished([completed("NT07", 4, components=Components(0, 4))])
    writer.write_finished([completed("NT07", 3, components=Components(0, 3))])


@pytest.mark.parametrize("sets", [[(2, 1)], [(0, 2)], [(5, 3), (1, 2)]])
def test_writer_accepts_a_technical_win(tmp_path: Path, sets: list[tuple[int, int]]) -> None:
    launch = make_launch("pong", tmp_path / "result.json")
    first, second = (p.code for p in launch.participants)
    own = sum(mine for mine, _ in sets)
    entries = [completed(first, own, 1, sets=sets), not_completed(second, "health")]
    ResultWriter(launch).write_finished(entries)
    data = json.loads(launch.result_path.read_text(encoding="utf-8"))
    assert [e["outcome"] for e in data["entries"]] == ["completed", "not_completed"]
    assert schema_problem("Result", data) is None
