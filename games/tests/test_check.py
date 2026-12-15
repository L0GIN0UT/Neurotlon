import argparse
import json
import sys
import time
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

from neurotlon_bridge.client import BridgeClient
from neurotlon_bridge.emulator import EmulatedSource
from neurotlon_bridge.scripted import CYCLE_S, TICK_S, keys_at
from neurotlon_games.check import football_input
from neurotlon_games.check.__main__ import main, parse_rule, parse_signals, split_command
from neurotlon_games.check.checks import (
    Options,
    Report,
    launch_problem,
    resolve_command,
    run_check,
)
from neurotlon_games.check.harness import CheckBridge
from neurotlon_games.sdk.launch import REACH_FORCE_DEFAULT
from neurotlon_launcher.game import DETAIL_TIMEOUT, Crashed, GameRequest, Player

FAKE = [sys.executable, str(Path(__file__).with_name("fake_game.py"))]
STUB = [sys.executable, "-m", "neurotlon_games.stub", "--connect", "--seconds", "0"]
TEMPLATE = [sys.executable, "-m", "neurotlon_games.template"]


def check(discipline: str, command: list[str], **kwargs: object) -> Report:
    options = Options(discipline, tuple(command), **kwargs)  # type: ignore[arg-type]
    return run_check(options)


def statuses(report: Report) -> dict[str, str]:
    return {c.name: c.status for c in report.checks}


def details(report: Report, name: str) -> str:
    return next(c.detail for c in report.checks if c.name == name)


# --- мелочи ---


def test_split_command() -> None:
    assert split_command(["--discipline", "pong", "--", "python", "-m", "g"]) == (
        ["--discipline", "pong"],
        ["python", "-m", "g"],
    )
    assert split_command(["--discipline", "pong"]) == (["--discipline", "pong"], [])


def test_resolve_command_replaces_python() -> None:
    assert resolve_command(["python", "-m", "x"]) == (sys.executable, "-m", "x")
    assert resolve_command(["game.exe", "--fast"]) == ("game.exe", "--fast")


def test_scripted_input_moves_signals() -> None:
    held = [keys_at("darts", t / 10) for t in range(0, 70)]
    assert any("emg" in k for k in held) and any("emg" not in k for k in held)
    eyes = ["eeg_hold_closed" in k for k in held]
    assert any(eyes) and not all(eyes)
    pong = [keys_at("pong", t / 10) for t in range(0, 32)]
    assert any("emg_left" in k and "emg_right" not in k for k in pong)
    assert any("emg_right" in k and "emg_left" not in k for k in pong)


def test_scripted_input_has_a_steady_tension_phase_for_braking() -> None:
    """После импульсов идёт ровное напряжение (около 0,3): им останавливают мяч в зоне."""
    from neurotlon_bridge import scripted

    steady_from = scripted.PULSE_PHASE_S
    ticks = [
        "emg" in keys_at("darts", steady_from + i * scripted.TICK_S)
        for i in range(int(scripted.STEADY_PHASE_S / scripted.TICK_S))
    ]
    duty = sum(ticks) / len(ticks)
    assert 0.1 < duty < 0.3, "ключ включён на малую долю времени: сглаженное значение около 0,3"
    # импульсная фаза начинается снова после круга
    pulses = [keys_at("darts", scripted.CYCLE_S + t / 10) for t in range(0, 12)]
    assert any("emg" in k for k in pulses) and any("emg" not in k for k in pulses)


def test_bridge_records_what_the_game_does() -> None:
    with CheckBridge("pong", speed=100) as bridge:
        client = BridgeClient("127.0.0.1", bridge.port)
        try:
            deadline = time.monotonic() + 5
            while not (client.connected and bridge.source.reads) and time.monotonic() < deadline:
                time.sleep(0.01)
            assert bridge.source.reads > 0
            assert client.calibrated("emg_left") and client.calibrated("emg_right")
            assert client.sensor_state("emg_left") == "connected"
            client.calibrate("emg_left", "rest")
            deadline = time.monotonic() + 5
            while not bridge.source.calibrations and time.monotonic() < deadline:
                time.sleep(0.01)
            assert bridge.source.calibrations == [("emg_left", "rest")]
            seen: set[float] = set()
            end = time.monotonic() + 1.6
            while time.monotonic() < end:
                reading = client.latest("emg_left")
                if reading is not None:
                    seen.add(round(reading.value, 1))
                time.sleep(0.02)
            assert min(seen) < 0.3 < 0.7 < max(seen)
        finally:
            client.close()


def test_report_format_and_verdict() -> None:
    report = Report()
    report.add("PASS", "запуск", "ок")
    report.add("WARN", "калибровка", "нет")
    assert report.passed
    assert "ИТОГ: PASS (1 PASS, 0 FAIL, 1 WARN, 0 SKIP)" in report.format()
    report.add("FAIL", "result.json", "нет файла")
    assert not report.passed
    assert "ИТОГ: FAIL" in report.format()


# --- настоящие игры ---


@pytest.mark.parametrize("discipline", ["darts", "pong"])
def test_stub_passes(discipline: str) -> None:
    report = check(discipline, STUB)
    assert report.passed, report.format()
    assert statuses(report)["мост"] == "PASS"
    assert statuses(report)["калибровка"] == "PASS"  # заглушка сама не калибруется
    assert statuses(report)["без калибровки"] == "PASS"  # заглушка без калибровки прерывается


def test_template_darts_passes_with_calibration() -> None:
    report = check("darts", TEMPLATE, time_scale=20, bridge_speed=50)
    assert report.passed, report.format()
    assert statuses(report)["калибровка"] == "PASS"
    assert statuses(report)["без калибровки"] == "PASS"
    assert statuses(report)["записи"] == "PASS"


def test_template_pong_passes_with_one_winner() -> None:
    report = check("pong", TEMPLATE, time_scale=20, bridge_speed=50)
    assert report.passed, report.format()
    assert statuses(report)["победитель"] == "PASS"
    assert "WARN" not in statuses(report).values()


def test_template_abort_test_sees_aborted_result() -> None:
    report = check(
        "darts", TEMPLATE, time_scale=30, bridge_speed=50, duration_s=600, abort_test=True
    )
    assert report.passed, report.format()
    assert statuses(report)["потеря датчиков"] == "PASS"


def test_abort_test_warns_when_game_ignores_lost_sensors() -> None:
    cmd = [*FAKE, "--mode", "hang"]
    report = check("darts", cmd, abort_test=True, abort_wait_s=1.0, duration_s=600)
    assert report.passed, report.format()
    assert statuses(report)["потеря датчиков"] == "WARN"


# --- сломанные игры ---


@pytest.mark.parametrize(
    ("mode", "discipline", "failed", "text"),
    [
        ("no-result", "darts", "result.json", "не записав"),
        ("garbage", "darts", "result.json", "не читается"),
        ("crash", "darts", "выход", "кодом 3"),
        ("wrong-session", "darts", "session_id", "00000000"),
        ("two-winners", "pong", "победитель", "ровно у одного"),
        ("no-winner", "pong", "победитель", "ровно у одного"),
        ("wins-outside-pong", "darts", "записи", "wins допустимы только в понге"),
        ("wrong-participant", "darts", "записи", "не соответствуют"),
        ("points-too-big", "darts", "result.json", "схем"),
        ("fractional-points", "darts", "result.json", "integer"),
        ("self-abort", "darts", "статус", "сам прервался"),
    ],
)
def test_broken_game_fails_with_clear_message(
    mode: str, discipline: str, failed: str, text: str
) -> None:
    report = check(discipline, [*FAKE, "--mode", mode])
    assert not report.passed
    assert statuses(report)[failed] == "FAIL", report.format()
    assert text in details(report, failed)
    assert "ИТОГ: FAIL" in report.format()


def test_hanging_game_is_killed_after_grace() -> None:
    started = time.monotonic()
    # срок выхода = duration_s + grace_s = 10 - 9.5 с; дольше нельзя ждать в тестах
    report = check(
        "darts", [*FAKE, "--mode", "hang"], grace_s=-9.5, duration_s=10, uncalibrated_test=False
    )
    assert time.monotonic() - started < 30
    assert statuses(report)["выход"] == "FAIL"
    assert "убита" in details(report, "выход")
    assert statuses(report)["result.json"] == "SKIP"


def test_game_that_never_connects_fails_bridge_check() -> None:
    report = check("darts", [*FAKE, "--no-bridge"])
    assert statuses(report)["мост"] == "FAIL"
    assert not report.passed


def test_missing_executable_fails() -> None:
    report = check("darts", ["definitely-not-a-game-binary"])
    assert not report.passed
    assert statuses(report) == {"запуск": "FAIL"}


# --- калибровка ---


@pytest.mark.parametrize("discipline", ["darts", "pong"])
def test_game_sees_calibrated_real_sensors_and_aborts_without_calibration(discipline: str) -> None:
    report = check(discipline, [*FAKE, "--mode", "strict"])
    assert report.passed, report.format()
    assert statuses(report)["статус"] == "PASS"  # с калибровкой игра дошла до конца
    assert statuses(report)["без калибровки"] == "PASS"
    assert "калибр" in details(report, "без калибровки")
    assert statuses(report)["калибровка"] == "PASS"


def test_game_that_calibrates_itself_gets_a_warning() -> None:
    report = check("darts", [*FAKE, "--mode", "calibrates"])
    assert statuses(report)["калибровка"] == "WARN"
    assert "emg/cycle" in details(report, "калибровка")
    assert "лаунчер" in details(report, "калибровка")


def test_uncalibrated_run_is_skipped_when_the_game_did_not_start() -> None:
    report = check("darts", ["definitely-not-a-game-binary"])
    assert "без калибровки" not in statuses(report)


def test_game_that_plays_without_calibration_fails() -> None:
    report = check("darts", [*FAKE, "--mode", "ok"])
    assert statuses(report)["без калибровки"] == "FAIL", report.format()
    assert not report.passed


def test_game_that_hangs_without_calibration_fails() -> None:
    report = check("darts", [*FAKE, "--mode", "strict-hang"], uncalibrated_wait_s=3.0)
    assert statuses(report)["без калибровки"] == "FAIL", report.format()
    assert "aborted" in details(report, "без калибровки")
    assert not report.passed


def test_game_that_crashes_without_calibration_fails() -> None:
    report = check("darts", [*FAKE, "--mode", "crash"], uncalibrated_test=True)
    assert statuses(report)["выход"] == "FAIL"
    assert statuses(report)["без калибровки"] == "FAIL"
    assert "упала" in details(report, "без калибровки")


def test_uncalibrated_test_can_be_turned_off() -> None:
    report = check("darts", STUB, uncalibrated_test=False)
    assert "без калибровки" not in statuses(report)


PLANS: list[tuple[str, tuple[str, ...], tuple[tuple[str, tuple[str, ...]], ...]]] = [
    ("darts", ("eeg", "emg"), (("cycle", ("emg",)), ("blocks", ("eeg",)))),
    ("football", ("emg_left", "emg_right"), (("cycle", ("emg_left",)), ("cycle", ("emg_right",)))),
    ("football", ("emg",), (("cycle", ("emg",)),)),
    ("pong", ("emg_left", "emg_right"), (("cycle", ("emg_left", "emg_right")),)),
]


@pytest.mark.parametrize(("discipline", "signals", "plan"), PLANS)
def test_calibration_plan_is_the_station_plan(
    discipline: str, signals: tuple[str, ...], plan: tuple[tuple[str, tuple[str, ...]], ...]
) -> None:
    from neurotlon_games.check.harness import calibration_plan

    assert calibration_plan(discipline, signals) == plan


def test_check_bridge_without_calibration_reports_not_calibrated() -> None:
    with CheckBridge("darts", speed=100, calibrate=False) as bridge:
        client = BridgeClient("127.0.0.1", bridge.port)
        try:
            deadline = time.monotonic() + 5
            while not (client.connected and client.latest("emg")) and time.monotonic() < deadline:
                time.sleep(0.01)
            assert not client.calibrated("emg") and not client.calibrated("eeg")
            reading = client.latest("emg")
            assert reading is not None and reading.reason == "not_calibrated"
        finally:
            client.close()


# --- CLI ---


def test_cli_exit_codes(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--discipline", "darts", "--", *STUB]) == 0
    assert "ИТОГ: PASS" in capsys.readouterr().out
    assert main(["--discipline", "darts", "--", *FAKE, "--mode", "no-result"]) == 1
    assert "ИТОГ: FAIL" in capsys.readouterr().out


def test_cli_requires_command_and_valid_duration() -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--discipline", "darts"])
    assert exc.value.code == 2
    with pytest.raises(SystemExit) as exc:
        main(["--discipline", "darts", "--duration-s", "3", "--", "x"])
    assert exc.value.code == 2


def test_points_above_max_points_fail_the_check() -> None:
    report = check("darts", [*FAKE, "--mode", "points-over-limit"], max_points=10, grace_s=20)
    assert statuses(report)["записи"] == "FAIL"
    assert "лимита" in details(report, "записи")


def test_points_over_limit_pass_with_a_higher_max_points() -> None:
    report = check("darts", [*FAKE, "--mode", "points-over-limit"], grace_s=20, max_points=100)
    assert statuses(report)["записи"] == "PASS"


def test_max_points_option_is_validated() -> None:
    with pytest.raises(SystemExit):
        main(["--discipline", "darts", "--max-points", "0", "--", *STUB])


# --- burst ---


def test_check_bridge_announces_cycle_and_burst() -> None:
    from neurotlon_bridge.server import FEATURES

    assert {"burst", "emg_cycle"} <= set(FEATURES)


def test_bridge_counts_bursts_given_to_the_game() -> None:
    with CheckBridge("darts", speed=100) as bridge:
        client = BridgeClient("127.0.0.1", bridge.port)
        try:
            start = time.monotonic()
            client.calibrate("emg", "cycle")
            deadline = time.monotonic() + 8
            while not bridge.source.burst_times and time.monotonic() < deadline:
                time.sleep(0.02)
            assert bridge.source.burst_times
            assert bridge.source.bursts_between(start, time.monotonic()) >= 1
            assert bridge.source.bursts_between(0.0, start - 1) == 0
        finally:
            client.close()


def burst_report(
    discipline: str,
    bursts: int,
    points: int,
    *,
    rules: Mapping[str, int | float] | None = None,
    goal: int | None = None,
) -> Report:
    from neurotlon_games.check.checks import _check_burst

    report = Report()
    entry: dict[str, object] = {"participant_code": "NT03", "outcome": "completed"}
    entry["points"] = points
    if goal is not None:
        entry["components"] = {"snake": points - goal, "goal": goal}
    _check_burst(report, Options(discipline, ("x",), rules=rules or {}), bursts, [entry])
    return report


def test_zero_points_in_a_short_darts_game_is_only_a_warning() -> None:
    """Три броска в случайную точку могут честно пройти мимо колец."""
    report = burst_report("darts", 4, 0)
    assert statuses(report)["burst"] == "WARN"
    assert "throws=10" in details(report, "burst")


def test_unfinished_darts_game_without_points_fails() -> None:
    from neurotlon_games.check.checks import _check_burst

    report = Report()
    entry = {"participant_code": "NT03", "outcome": "not_completed", "reason": "equipment"}
    _check_burst(report, Options("darts", ("x",)), 4, [entry])
    assert statuses(report)["burst"] == "FAIL"


def test_football_without_goals_gets_a_warning() -> None:
    assert statuses(burst_report("football", 4, 3, goal=0))["burst"] == "WARN"
    assert statuses(burst_report("football", 4, 3, goal=1))["burst"] == "PASS"


@pytest.mark.parametrize(("discipline", "rules"), [("darts", {"throws": 10}), ("football", {})])
def test_game_must_react_to_bursts(discipline: str, rules: dict[str, int]) -> None:
    assert statuses(burst_report(discipline, 4, 7))["burst"] == "PASS"
    report = burst_report(discipline, 4, 0, rules=rules)
    assert statuses(report)["burst"] == "FAIL"
    assert not report.passed
    assert "burst" in details(report, "burst")


@pytest.mark.parametrize("discipline", ["darts", "football"])
@pytest.mark.parametrize(("reach", "status"), [(0.35, "FAIL"), (0.6, "FAIL"), (0.9, "WARN")])
def test_zero_points_with_a_high_reach_force_is_only_a_warning(
    discipline: str, reach: float, status: str
) -> None:
    report = burst_report(discipline, 4, 0, rules={"throws": 10, "reach_force": reach})
    assert statuses(report)["burst"] == status


def test_burst_check_is_skipped_without_events_and_for_pong() -> None:
    assert statuses(burst_report("darts", 0, 0))["burst"] == "SKIP"
    assert burst_report("pong", 5, 0).checks == []


def entries_report(discipline: str, entry: dict[str, object]) -> Report:
    from neurotlon_games.check.checks import _check_entries

    request = GameRequest(uuid.uuid4(), discipline, 10, (Player("NT03"),))
    report = Report()
    _check_entries(report, Options(discipline, ("x",)), request, [entry])
    return report


@pytest.mark.parametrize(("goal", "status"), [(2, "PASS"), (3, "FAIL")])
def test_check_verifies_the_sum_of_components(goal: int, status: str) -> None:
    entry: dict[str, object] = {
        "participant_code": "NT03",
        "outcome": "completed",
        "points": 6,
        "components": {"snake": 4, "goal": goal},
    }
    report = entries_report("football", entry)
    assert statuses(report)["записи"] == status
    if status == "FAIL":
        assert "components" in details(report, "записи")


# --- signals, rules, подробности результата ---


@pytest.mark.parametrize(
    ("discipline", "signals"),
    [
        ("darts", ("eeg", "emg")),
        ("football", ("emg_left", "emg_right")),
        ("pong", ("emg_left", "emg_right")),
    ],
)
def test_default_signals(discipline: str, signals: tuple[str, ...]) -> None:
    options = Options(discipline, ("x",))
    assert options.launch_signals == signals
    assert launch_problem(options) is None


def test_the_check_bridge_offers_only_the_launch_signals() -> None:
    with CheckBridge("football", speed=100, signals=("emg",)) as bridge:
        assert bridge.source.signals() == ("emg",)


@pytest.mark.parametrize(
    ("discipline", "kwargs"),
    [
        ("darts", {"signals": ("emg",)}),
        ("pong", {"rules": {"sets": 2}}),
        ("darts", {"rules": {"throw": 3}}),
        ("football", {"rules": {"goal_balls": 99}}),
    ],
)
def test_wrong_signals_or_rules_are_rejected(discipline: str, kwargs: dict[str, object]) -> None:
    report = check(discipline, STUB, **kwargs)
    assert statuses(report) == {"launch.json": "FAIL"}


def test_game_receives_signals_rules_and_trial_argument(tmp_path: Path) -> None:
    report = check(
        "football",
        STUB,
        signals=("emg",),
        rules={"goal_balls": 5},
        trial_seconds=5.0,
        keep_dir=tmp_path,
        uncalibrated_test=False,
    )
    assert report.passed, report.format()
    launch = json.loads(next(tmp_path.glob("sessions/*/launch.json")).read_text("utf-8"))
    assert launch["signals"] == ["emg"]
    assert launch["rules"] == {"goal_balls": 5}


@pytest.mark.parametrize("discipline", ["darts", "football"])
@pytest.mark.parametrize("reach", [0.35, 0.6, 0.9])
def test_the_reach_force_goes_into_launch_rules(discipline: str, reach: float) -> None:
    options = Options(discipline, ("x",), rules={"reach_force": reach})
    assert launch_problem(options) is None
    assert options.launch_extra["rules"] == {"reach_force": reach}
    assert options.launch_rules.reach_force == reach


@pytest.mark.parametrize(
    ("profile", "signals", "keys"),
    [
        ("darts", None, lambda t: keys_at("darts", t)),
        ("football", ("emg",), lambda t: keys_at("football", t, ("emg",))),
        ("pong", None, football_input.keys_at),
    ],
    ids=["darts", "football-one-sensor", "football-two-sensors"],
)
def test_emulator_scripts_give_strikes_that_reach_by_default(
    profile: str,
    signals: tuple[str, ...] | None,
    keys: Callable[[float], set[str]],
) -> None:
    """Проверка игры ждёт очков, значит в сценарии должны быть рывки не слабее порога долёта."""
    now = 0.0
    source = EmulatedSource(profile, lambda: now, signals=signals)
    forces: list[float] = []
    for _ in range(int(CYCLE_S / TICK_S)):
        now += TICK_S
        source.set_keys(keys(now))
        source.tick(TICK_S)
        for signal in source.signals():
            if signal != "eeg":
                forces += [event.force for event in source.drain_strikes(signal)]
    assert sum(force >= REACH_FORCE_DEFAULT for force in forces) >= 3, forces


def test_template_accepts_the_trial_argument() -> None:
    report = check("darts", TEMPLATE, time_scale=20, bridge_speed=50, trial_seconds=5.0)
    assert report.passed, report.format()


def test_template_football_passes_with_two_sensors() -> None:
    report = check("football", TEMPLATE, time_scale=20, bridge_speed=50, duration_s=60)
    assert report.passed, report.format()
    assert statuses(report)["components"] == "SKIP"  # шаблон частей не пишет
    assert statuses(report)["без калибровки"] == "PASS"


def details_report(discipline: str, entries: list[dict[str, object]], **rules: int) -> Report:
    from neurotlon_games.check.checks import _check_details

    report = Report()
    _check_details(report, Options(discipline, ("x",), rules=rules), entries)
    return report


def football_entry(snake: int, goal: int) -> dict[str, object]:
    parts = {"snake": snake, "goal": goal}
    return {"outcome": "completed", "points": snake + goal, "components": parts}


def pong_entries(sets: list[list[int]]) -> list[dict[str, object]]:
    mirrored = [[b, a] for a, b in sets]
    return [{"outcome": "completed", "sets": s} for s in (sets, mirrored)]


def test_football_components_are_reported() -> None:
    assert statuses(details_report("football", [football_entry(4, 2)])) == {"components": "PASS"}
    bare: dict[str, object] = {"outcome": "completed", "points": 3}
    assert statuses(details_report("football", [bare])) == {"components": "SKIP"}


def test_pong_sets_are_compared_with_the_rules() -> None:
    one = pong_entries([[5, 3]])
    assert statuses(details_report("pong", one)) == {"sets": "PASS"}
    assert statuses(details_report("pong", one, points_to_win=7)) == {"sets": "WARN"}
    three = pong_entries([[3, 1], [1, 3], [3, 2]])
    assert statuses(details_report("pong", three, points_to_win=3, sets=3)) == {"sets": "PASS"}
    assert statuses(details_report("pong", three, points_to_win=3)) == {"sets": "WARN"}


def test_darts_has_no_details_check() -> None:
    assert details_report("darts", [{"outcome": "completed", "points": 3}]).checks == []


def test_cli_parses_signals_and_rules() -> None:
    assert parse_signals("emg_left, emg_right") == ("emg_left", "emg_right")
    assert parse_rule("throws=10") == ("throws", 10)
    assert parse_rule("single_sensor=true") == ("single_sensor", True)
    assert parse_rule("reach_force=0.35") == ("reach_force", 0.35)
    assert parse_rule("circle_hold_s=2.5") == ("circle_hold_s", 2.5)
    for bad in ("throws", "throws=много", "=1", "reach_force=nan", "reach_force=inf"):
        with pytest.raises(argparse.ArgumentTypeError):
            parse_rule(bad)


@pytest.mark.parametrize(
    "argv",
    [
        ["--discipline", "football", "--duration-s", "30"],
        ["--discipline", "darts", "--signals", "emg"],
        ["--discipline", "pong", "--rules", "sets=2"],
        ["--discipline", "darts", "--trial-seconds", "-1"],
    ],
)
def test_cli_rejects_bad_options(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main([*argv, "--", *STUB])
    assert exc.value.code == 2


def test_cli_football_defaults_to_two_sensors_and_long_duration(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["--discipline", "football", "--no-uncalibrated-test", "--", *STUB]) == 0
    out = capsys.readouterr().out
    assert 'duration_s=60, {"signals": ["emg_left", "emg_right"], "max_points": 8}' in out


def test_two_sensor_football_has_its_own_emulator_input() -> None:
    """Мяч должен уходить в обе стороны и подолгу стоять в стороне от конуса, а напряжения
    давать `burst` обоих датчиков. Те же числа руления, что в игре (два датчика)."""
    now = 0.0
    source = EmulatedSource("pong", lambda: now)
    bursts = {"emg_left": 0, "emg_right": 0}
    x, track = 0.0, []
    for _ in range(int(3 * football_input.CYCLE_S / TICK_S)):
        now += TICK_S
        source.set_keys(football_input.keys_at(now))
        source.tick(TICK_S)
        for signal in bursts:
            bursts[signal] += len(source.drain_bursts(signal))
        levels = source.read(0)
        left, right = (max(0.0, (levels[s].value - 0.1) / 0.9) for s in bursts)
        x = max(-1.4, min(1.4, x + (right - left) * 1.2 * TICK_S))
        track.append(x)
    settled = track[len(track) // 3 :]
    assert min(settled) < -0.7 and max(settled) > 0.7
    assert sum(abs(v) > 0.3 for v in settled) > 0.6 * len(settled)
    assert all(count >= 2 for count in bursts.values()), bursts


# --- лимит секции по правилам, ворота, техническая победа ---


@pytest.mark.parametrize(
    ("discipline", "rules", "limit"),
    [
        ("darts", {}, 6),
        ("darts", {"throws": 10}, 20),
        ("football", {}, 8),
        ("football", {"goal_balls": 10}, 15),
        ("pong", {}, None),
    ],
)
def test_default_section_limit(discipline: str, rules: dict[str, int], limit: int | None) -> None:
    options = Options(discipline, ("x",), rules=rules)
    assert options.section_limit == limit
    assert launch_problem(options) is None


def test_explicit_max_points_wins() -> None:
    assert Options("darts", ("x",), max_points=50).section_limit == 50


def test_darts_points_above_two_per_throw_fail() -> None:
    report = check("darts", [*FAKE, "--mode", "points-over-limit"], grace_s=20)
    assert statuses(report)["записи"] == "FAIL"
    assert "лимита секции 6" in details(report, "записи")


@pytest.mark.parametrize(("goal", "status"), [(3, "PASS"), (4, "FAIL")])
def test_goals_cannot_exceed_goal_balls(goal: int, status: str) -> None:
    parts = {"snake": 1, "goal": goal}
    entry: dict[str, object] = {"participant_code": "NT03", "outcome": "completed"}
    entry.update(points=1 + goal, components=parts)
    report = entries_report("football", entry)
    assert statuses(report)["записи"] == status, report.format()
    if status == "FAIL":
        assert "goal_balls" in details(report, "записи")


@pytest.mark.parametrize("sets", [[[2, 1]], [[0, 2]], [[5, 3], [1, 2]]])
def test_technical_win_with_unfinished_sets_is_accepted(sets: list[list[int]]) -> None:
    """Соперник не завершил: сеты не обязаны давать победителю большинство."""
    from neurotlon_games.check.checks import _check_details, _check_entries

    request = GameRequest(uuid.uuid4(), "pong", 10, (Player("NT03"), Player("NT14")))
    own = sum(mine for mine, _ in sets)
    winner = {"participant_code": "NT03", "outcome": "completed", "points": own}
    winner.update(wins=1, sets=sets)
    gone = {"participant_code": "NT14", "outcome": "not_completed", "reason": "health"}
    options = Options("pong", ("x",), rules={"sets": 3})
    report = Report()
    assert _check_entries(report, options, request, [winner, gone]), report.format()
    _check_details(report, options, [winner, gone])
    assert report.passed and "WARN" not in statuses(report).values(), report.format()


def test_check_has_its_own_timeout_for_a_hanging_game() -> None:
    """Даже если лаунчер ждёт игру дольше (понг), проверка сама прерывает зависшую."""
    from neurotlon_games.check.checks import _wait

    class Endless:
        stopped = False

        def start(self, request: GameRequest) -> None: ...

        def poll(self) -> None:
            return None

        def stop(self) -> None:
            self.stopped = True

    runner = Endless()
    options = Options("pong", ("x",), duration_s=10, grace_s=-9.8)
    with CheckBridge("pong", speed=100) as bridge:
        outcome, _ = _wait(runner, bridge, options)
    assert runner.stopped
    assert isinstance(outcome, Crashed) and outcome.detail.startswith(DETAIL_TIMEOUT)
