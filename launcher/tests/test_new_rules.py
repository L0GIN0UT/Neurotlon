"""Новая методика (`docs/rules.md`): шаги калибровки по дисциплинам, настройки, launch.json,
подробности результата, замечания сервера, понг без ограничения по времени."""

from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any

import httpx2
import pytest

from neurotlon_contracts.sensor_devices import DeviceRef
from neurotlon_launcher import texts
from neurotlon_launcher.api import DisciplineConfig, HttpStationApi, Offline, ReceiptWarning
from neurotlon_launcher.bridge_link import LinkView, SocketBridgeLink, parse_hello
from neurotlon_launcher.calibration import (
    COUNTDOWN_S,
    EEG_NO_DATA_S,
    FOCUS_FAILED,
    NO_EEG_DATA,
    Calibrate,
    CalibrationRun,
    Reset,
    sensor_titles,
    station_plan,
)
from neurotlon_launcher.config import ConfigError, LauncherConfig, parse_config
from neurotlon_launcher.disciplines import (
    launch_rules,
    session_duration,
    signals_for,
    single_sensor,
)
from neurotlon_launcher.game import (
    GRACE_S,
    PONG_LIMIT_S,
    Crashed,
    Finished,
    GameEntry,
    GameRequest,
    Player,
    SubprocessGameRunner,
    launch_document,
    parse_result,
)
from neurotlon_launcher.machine import (
    Calibrating,
    Confirm,
    Done,
    Playing,
    StationMachine,
)
from neurotlon_launcher.outbox import Outbox
from neurotlon_launcher.runtime import StationRuntime
from neurotlon_launcher.schema import launch_validator
from neurotlon_launcher.sender import Sender
from neurotlon_launcher.sensors import BridgeStatus, SensorService, StationBridge
from neurotlon_launcher.signal_stream import SignalCursor, next_frame
from neurotlon_launcher.snapshot import snapshot
from neurotlon_launcher.status import StationStatus
from neurotlon_launcher.testing import (
    FakeApi,
    FakeLink,
    FakeQueue,
    FakeRunner,
    Ids,
    SyncExecutor,
    Time,
    eligibility,
)

CD = float(COUNTDOWN_S)
FEATURES = ("calibration_state", "baseline_duration", "emg_cycle", "eeg_focus")
DARTS = {"eeg": "connected", "emg": "connected"}
FOOTBALL = {"emg_left": "connected", "emg_right": "connected"}
FOOTBALL_RULES: dict[str, Any] = {"goal_balls": 3, "element_limit_s": 90, "single_sensor": False}


# --- помощники ---


def live(
    states: dict[str, str],
    features: tuple[str, ...] = FEATURES,
    calibrated: tuple[str, ...] = (),
    focused: tuple[str, ...] = (),
) -> FakeLink:
    link = FakeLink()
    link.go_live(states, calibrated, "alpha", features, focused)
    return link


def run_for(discipline: str, *, single: bool = False, fresh: bool = True) -> CalibrationRun:
    return CalibrationRun(
        station_plan(discipline, signals_for(discipline, single)),
        fresh=fresh,
        titles=sensor_titles(discipline),
    )


class Driver:
    def __init__(self, run: CalibrationRun, link: FakeLink) -> None:
        self.run, self.link, self.now = run, link, 0.0

    def tick(self, after: float = 0.0) -> list[object]:
        self.now += after
        commands = self.run.update(self.link.view(), self.now)
        for command in commands:
            if isinstance(command, Reset):
                self.link.reset()
            else:
                self.link.calibrate(command.signal, command.step, command.duration_s)
        return list(commands)

    def start_step(self) -> list[object]:
        """Заметить текущий шаг, дождаться отсчёта и вернуть то, что ушло в мост."""
        self.tick()
        return [c for c in self.tick(CD + 0.01) if isinstance(c, Calibrate)]

    def complete(self, signal: str, step: str) -> None:
        self.link.finish(signal, step)
        self.tick(0.1)

    def statuses(self) -> list[str]:
        return [s.status for s in self.run.view(self.link.view()).steps]


def through_baseline() -> Driver:
    driver = Driver(run_for("darts"), live(DARTS))
    assert driver.start_step() == [Calibrate("emg", "cycle")]
    driver.complete("emg", "cycle")
    assert driver.start_step() == [Calibrate("eeg", "baseline", 20.0)]
    driver.complete("eeg", "baseline")
    return driver


# --- планы шагов ---


def test_plans_per_discipline() -> None:
    def plan(discipline: str, single: bool = False) -> list[tuple[str, str, tuple[str, ...], str]]:
        steps = station_plan(discipline, signals_for(discipline, single))
        return [(s.id, s.kind, s.signals, s.title) for s in steps]

    assert plan("darts") == [
        ("emg", "cycle", ("emg",), "Калибровка ЭМГ"),
        ("eeg", "baseline", ("eeg",), "Калибровка ЭЭГ: покой"),
        ("eeg_focus", "focus", ("eeg",), "Калибровка ЭЭГ: задача"),
    ]
    assert plan("football") == [
        ("emg_left", "cycle", ("emg_left",), "Датчик 1 (влево)"),
        ("emg_right", "cycle", ("emg_right",), "Датчик 2 (вправо)"),
    ]
    assert plan("football", True) == [("emg", "cycle", ("emg",), "Калибровка ЭМГ")]
    assert plan("pong") == [("emg", "cycle", ("emg_left", "emg_right"), "Калибровка ЭМГ")]


def test_darts_runs_emg_then_rest_then_task_each_after_its_countdown() -> None:
    driver = through_baseline()
    # `eeg` уже в `calibrated` после покоя, но задача не пройдена: игру пускать нельзя
    assert "eeg" in driver.link.calibrated
    assert not driver.run.view(driver.link.view()).ready
    assert driver.tick() == []  # отсчёт задачи только начался
    assert driver.run.view(driver.link.view()).stage == "countdown"
    assert driver.tick(CD + 0.01) == [Calibrate("eeg", "focus", 20.0)]
    assert driver.statuses() == ["done", "done", "running"]
    driver.complete("eeg", "focus")
    view = driver.run.view(driver.link.view())
    assert view.ready and view.stage == "review"
    assert [s.id for s in view.steps] == ["emg", "eeg", "eeg_focus"]


@pytest.mark.parametrize("features", [("calibration_state",), ()])
def test_without_eeg_focus_there_is_no_second_phase(features: tuple[str, ...]) -> None:
    driver = Driver(run_for("darts"), live(DARTS, features))
    driver.start_step()
    driver.complete("emg", "cycle")
    assert driver.start_step()[0] == Calibrate("eeg", "baseline", None)
    driver.complete("eeg", "baseline")
    view = driver.run.view(driver.link.view())
    assert view.ready and [s.id for s in view.steps] == ["emg", "eeg"]


def test_failed_task_shows_bridge_reason_and_repeats_only_the_task() -> None:
    driver = through_baseline()
    driver.start_step()
    driver.link.fail("eeg", "focus", "задача не выше покоя")
    driver.tick(0.1)
    task = driver.run.view(driver.link.view()).steps[2]
    assert (task.status, task.reason_text) == ("failed", "задача не выше покоя")
    assert driver.tick(60) == []  # само не повторяется и не пропускается
    assert not driver.run.view(driver.link.view()).ready
    driver.run.retry("eeg_focus", driver.link.view(), driver.now)
    assert driver.start_step() == [Calibrate("eeg", "focus", 20.0)]
    assert driver.statuses() == ["done", "done", "running"]


def test_rest_can_be_redone_from_a_failed_task_and_the_task_follows() -> None:
    driver = through_baseline()
    driver.start_step()
    driver.link.fail("eeg", "focus", "мало чистых окон")
    driver.tick(0.1)
    driver.run.retry("eeg", driver.link.view(), driver.now)
    assert driver.statuses() == ["done", "pending", "pending"]
    assert driver.start_step() == [Calibrate("eeg", "baseline", 20.0)]
    driver.complete("eeg", "baseline")
    assert driver.start_step() == [Calibrate("eeg", "focus", 20.0)]


def test_redoing_rest_after_review_repeats_the_task_too() -> None:
    driver = through_baseline()
    driver.start_step()
    driver.complete("eeg", "focus")
    driver.run.retry("eeg", driver.link.view(), driver.now)
    assert driver.statuses() == ["done", "pending", "pending"]
    assert driver.start_step() == [Calibrate("eeg", "baseline", 20.0)]


def test_task_without_any_message_from_the_bridge_times_out() -> None:
    driver = through_baseline()
    driver.start_step()
    driver.tick(EEG_NO_DATA_S + 0.1)
    assert driver.run.view(driver.link.view()).steps[2].reason_text == NO_EEG_DATA


def test_task_that_does_not_fit_its_window_fails_with_its_own_text() -> None:
    driver = through_baseline()
    driver.start_step()
    for _ in range(40):
        driver.link.running("eeg", "focus", 0.5, phase_left_s=float(_ % 7))
        driver.tick(1.0)
    assert driver.run.view(driver.link.view()).steps[2].reason_text == FOCUS_FAILED


def test_bridge_restart_after_rest_runs_only_the_task() -> None:
    driver = through_baseline()
    driver.start_step()
    driver.link.drop()
    driver.tick(0.1)
    assert driver.statuses()[2] == "failed"
    driver.link.go_live(DARTS, ("emg", "eeg"), "alpha", FEATURES)  # шкалы восстановлены с диска
    driver.tick(0.1)
    driver.run.retry("eeg_focus", driver.link.view(), driver.now)
    assert driver.start_step() == [Calibrate("eeg", "focus", 20.0)]


def test_restored_task_scale_is_trusted_only_when_retrying_the_session() -> None:
    link = live(DARTS, calibrated=("emg", "eeg"), focused=("eeg",))
    retried = Driver(run_for("darts", fresh=False), link)
    retried.tick()
    assert retried.run.view(link.view()).ready
    fresh = Driver(run_for("darts"), live(DARTS, calibrated=("emg", "eeg"), focused=("eeg",)))
    assert fresh.tick() == [Reset()]  # новый участник: чужая калибровка стирается


def test_football_calibrates_the_sensors_one_after_another() -> None:
    driver = Driver(run_for("football"), live(FOOTBALL))
    assert driver.start_step() == [Calibrate("emg_left", "cycle")]
    assert driver.statuses() == ["running", "pending"]
    driver.complete("emg_left", "cycle")
    assert driver.run.view(driver.link.view()).stage == "countdown"  # свой отсчёт
    assert driver.start_step() == [Calibrate("emg_right", "cycle")]
    driver.complete("emg_right", "cycle")
    view = driver.run.view(driver.link.view())
    assert view.ready
    assert [s.title for s in view.sensors] == ["1 (влево)", "2 (вправо)"]


def test_football_second_sensor_can_be_redone_alone() -> None:
    driver = Driver(run_for("football"), live(FOOTBALL))
    driver.start_step()
    driver.complete("emg_left", "cycle")
    driver.start_step()
    driver.link.fail("emg_right", "cycle", "нет данных в покое")
    driver.tick(0.1)
    assert driver.statuses() == ["done", "failed"]
    driver.run.retry("emg_right", driver.link.view(), driver.now)
    assert driver.start_step() == [Calibrate("emg_right", "cycle")]


def test_football_single_sensor_has_one_step() -> None:
    driver = Driver(run_for("football", single=True), live({"emg": "connected"}))
    assert driver.start_step() == [Calibrate("emg", "cycle")]
    driver.complete("emg", "cycle")
    assert driver.run.view(driver.link.view()).ready


# --- связь с мостом: focus и strike ---


def apply(link: SocketBridgeLink, *messages: dict[str, Any]) -> LinkView:
    for message in messages:
        link._on_line(json.dumps(message).encode())
    return link.view()


def calibration(step: str, status: str) -> dict[str, Any]:
    return {"type": "calibration", "signal": "eeg", "step": step, "status": status}


def test_hello_focused_and_task_events_follow_the_protocol() -> None:
    hello = {"type": "hello", "protocol": 1, "signals": [{"name": "eeg", "state": "connected"}]}
    assert parse_hello({**hello, "focused": ["eeg"]}).focused == ("eeg",)
    link = SocketBridgeLink("127.0.0.1", 1, reconnect_s=60)
    try:
        view = apply(link, {**hello, "calibrated": ["eeg"], "focused": ["eeg"]})
        assert view.focused == {"eeg"}
        view = apply(link, calibration("focus", "running"))
        assert view.focused == set() and view.calibrated == {"eeg"}
        view = apply(link, calibration("focus", "failed"))
        assert view.focused == set() and view.calibrated == {"eeg"}  # покой не стёрт
        view = apply(link, calibration("focus", "done"))
        assert view.focused == {"eeg"}
        link.calibrate("eeg", "focus")
        assert link.view().calibrated == {"eeg"} and link.view().focused == set()
        view = apply(link, calibration("focus", "done"), calibration("baseline", "running"))
        assert view.calibrated == set() and view.focused == set()
    finally:
        link.close()


def test_strikes_reach_the_signal_stream_once() -> None:
    link = SocketBridgeLink("127.0.0.1", 1, reconnect_s=60)
    try:
        apply(
            link,
            {"type": "hello", "protocol": 1, "signals": [{"name": "emg", "state": "connected"}]},
            {"type": "strike", "signal": "emg", "t_ms": 790, "seq": 1, "force": 0.64},
            {"type": "strike", "signal": "emg", "t_ms": 800, "seq": 2, "force": "x"},
        )
        cursor = SignalCursor()
        frame = next_frame(cursor, 1, link)
        assert frame is not None
        assert frame["strikes"] == [{"signal": "emg", "t_ms": 790, "force": 0.64}]
        assert next_frame(cursor, 1, link) is None
    finally:
        link.close()


# --- настройки, сигналы, правила ---


def test_server_single_sensor_wins_and_local_is_the_fallback() -> None:
    assert not single_sensor({}, False)
    assert single_sensor({}, True)
    assert single_sensor({"single_sensor": True}, False)
    assert single_sensor({"single_sensor": False}, True)  # `false` сервера: «не задано»
    assert signals_for("darts", True) == ("eeg", "emg")


def test_football_duration_covers_both_elements() -> None:
    assert session_duration("football", 180, FOOTBALL_RULES) == 180
    assert session_duration("football", 180, {**FOOTBALL_RULES, "element_limit_s": 120}) == 240
    assert session_duration("football", 400, FOOTBALL_RULES) == 400
    assert session_duration("football", 100, None) == 180
    assert session_duration("darts", 120, {"throws": 3}) == 120


def test_launch_rules_agree_with_signals() -> None:
    assert launch_rules("darts", {}, False) is None
    assert launch_rules("football", FOOTBALL_RULES, True) == {
        **FOOTBALL_RULES,
        "single_sensor": True,
    }


@pytest.mark.parametrize(
    ("discipline", "signals", "rules"),
    [
        ("darts", ("eeg", "emg"), {"throws": 3}),
        ("football", ("emg_left", "emg_right"), FOOTBALL_RULES),
        ("football", ("emg",), {**FOOTBALL_RULES, "single_sensor": True}),
        ("pong", ("emg_left", "emg_right"), {"points_to_win": 5, "sets": 3}),
    ],
)
def test_launch_json_with_signals_and_rules_passes_the_schema(
    tmp_path: Path, discipline: str, signals: tuple[str, ...], rules: dict[str, Any]
) -> None:
    codes = ("NT03", "NT14") if discipline == "pong" else ("NT03",)
    request = GameRequest(
        uuid.UUID(int=1),
        discipline,
        180,
        tuple(Player(c) for c in codes),
        None,
        signals,
        rules,
    )
    document = launch_document(request, tmp_path / "result.json", "127.0.0.1", 8765)
    launch_validator("Launch").validate(document)
    assert document["signals"] == list(signals)
    assert document["rules"] == rules


def test_station_settings_in_toml(tmp_path: Path) -> None:
    base = {"server_url": "https://x", "token_file": "t", "game": {"command": ["g"]}}
    config = parse_config(base, tmp_path)
    assert (config.eeg_task, config.single_sensor) == ("count", False)
    config = parse_config(
        {**base, "station": {"eeg_task": "gaze", "single_sensor": True}}, tmp_path
    )
    assert (config.eeg_task, config.single_sensor) == ("gaze", True)
    for broken in ({"eeg_task": "sleep"}, {"single_sensor": "yes"}):
        with pytest.raises(ConfigError):
            parse_config({**base, "station": broken}, tmp_path)


def test_config_cache_keeps_rules_for_offline_start(tmp_path: Path) -> None:
    body = {
        "discipline": "football",
        "section": "bci",
        "duration_s": 180,
        "max_points": 8,
        "rules": FOOTBALL_RULES,
    }
    up = [True]

    def handle(request: httpx2.Request) -> httpx2.Response:
        if not up[0]:
            raise httpx2.ConnectError("down")
        return httpx2.Response(200, json=body)

    api = HttpStationApi(
        "https://x",
        "token",
        client=httpx2.Client(base_url="https://x", transport=httpx2.MockTransport(handle)),
        cache_path=tmp_path / "cache.json",
    )
    assert api.get_config().rules == FOOTBALL_RULES
    up[0] = False
    assert api.get_config().rules == FOOTBALL_RULES


# --- машина ---


class Rig:
    def __init__(
        self,
        discipline: str,
        config: DisciplineConfig | Exception,
        **options: Any,
    ) -> None:
        self.api = FakeApi()
        self.api.config = config
        self.queue = FakeQueue()
        self.runner = FakeRunner()
        self.time = Time()
        self.link = FakeLink()
        self.machine = StationMachine(
            discipline,
            self.api,
            self.queue,
            self.runner,
            clock=self.time.clock,
            monotonic=self.time.monotonic,
            new_session_id=Ids(),
            executor=SyncExecutor(),
            bridge_link=lambda: self.link,
            **options,
        )

    def to_calibration(self) -> None:
        for code in ("NT03", "NT14")[: self.machine.players_needed]:
            self.api.people[code] = eligibility(code)
            self.machine.enter_code(code)
            self.machine.tick()
            self.machine.confirm()
        self.machine.tick()

    def pass_step(self, signal: str, step: str) -> None:
        self.machine.tick()
        self.time.mono += CD
        self.machine.tick()
        assert ("calibrate", signal, step) in self.link.calls
        self.link.finish(signal, step)
        self.machine.tick()


def test_game_starts_only_after_the_task_and_gets_signals_and_rules() -> None:
    rig = Rig("darts", DisciplineConfig("darts", "bci", 120, 6, {"throws": 3}), eeg_task="gaze")
    rig.to_calibration()
    rig.link.go_live(DARTS, (), "alpha", FEATURES)
    rig.pass_step("emg", "cycle")
    rig.pass_step("eeg", "baseline")
    rig.machine.calibration_continue()
    assert isinstance(rig.machine.state, Calibrating)
    view = snapshot(rig.machine, StationStatus())["state"]
    assert view["eeg_task"] == "gaze"
    rig.pass_step("eeg", "focus")
    rig.machine.calibration_continue()
    assert isinstance(rig.machine.state, Playing)
    request = rig.runner.requests[0]
    assert (request.signals, request.rules, request.max_points) == (
        ("eeg", "emg"),
        {"throws": 3},
        6,
    )


@pytest.mark.parametrize(
    ("server", "local", "signals"),
    [
        (False, False, ("emg_left", "emg_right")),
        (True, False, ("emg",)),
        (False, True, ("emg",)),
    ],
)
def test_football_session_signals_follow_the_settings(
    server: bool, local: bool, signals: tuple[str, ...]
) -> None:
    asked: list[tuple[str, ...]] = []

    def prepare(names: tuple[str, ...]) -> str | None:
        asked.append(names)
        return None

    rules = {**FOOTBALL_RULES, "single_sensor": server, "element_limit_s": 100}
    rig = Rig(
        "football",
        DisciplineConfig("football", "bci", 180, 8, rules),
        single_sensor=local,
        prepare_signals=prepare,
    )
    rig.to_calibration()
    state = rig.machine.state
    assert isinstance(state, Calibrating)
    assert state.signals == signals and asked == [signals]
    assert state.duration == 200
    assert state.rules == {**rules, "single_sensor": len(signals) == 1}


def test_offline_football_without_cache_uses_the_local_mode() -> None:
    rig = Rig("football", Offline("down"), single_sensor=True)
    rig.to_calibration()
    state = rig.machine.state
    assert isinstance(state, Calibrating)
    assert (state.signals, state.rules, state.max_points) == (("emg",), None, None)


def test_bridge_that_cannot_switch_returns_to_confirm_with_the_reason() -> None:
    rig = Rig(
        "football",
        DisciplineConfig("football", "bci", 180, 8, {**FOOTBALL_RULES, "single_sensor": True}),
        prepare_signals=lambda names: texts.sensors_changed("ЭМГ"),
    )
    rig.to_calibration()
    state = rig.machine.state
    assert isinstance(state, Confirm)
    assert state.notice == texts.sensors_changed("ЭМГ")
    assert rig.api.started == []


# --- результат ---


def result_file(tmp_path: Path, request: GameRequest, entries: list[dict[str, Any]]) -> Path:
    path = tmp_path / "result.json"
    path.write_text(
        json.dumps(
            {
                "protocol": 1,
                "session_id": str(request.session_id),
                "status": "finished",
                "entries": entries,
            }
        ),
        encoding="utf-8",
    )
    return path


FOOTBALL_ENTRY = {
    "participant_code": "NT03",
    "outcome": "completed",
    "points": 6,
    "components": {"snake": 4, "goal": 2},
}
PONG_ENTRIES = [
    {
        "participant_code": "NT03",
        "outcome": "completed",
        "points": 13,
        "wins": 1,
        "sets": [[5, 3], [3, 5], [5, 2]],
    },
    {
        "participant_code": "NT14",
        "outcome": "completed",
        "points": 10,
        "wins": 0,
        "sets": [[3, 5], [5, 3], [2, 5]],
    },
]


@pytest.mark.parametrize(
    ("discipline", "entries", "details"),
    [
        ("football", [FOOTBALL_ENTRY], ["Змейка: 4 · Ворота: 2"]),
        (
            "pong",
            PONG_ENTRIES,
            ["Победа · по сетам 5:3, 3:5, 5:2", "Поражение · по сетам 3:5, 5:3, 2:5"],
        ),
    ],
)
def test_result_details_are_queued_and_shown(
    tmp_path: Path, discipline: str, entries: list[dict[str, Any]], details: list[str]
) -> None:
    codes = [e["participant_code"] for e in entries]
    request = GameRequest(uuid.UUID(int=1), discipline, 180, tuple(Player(c) for c in codes))
    outcome = parse_result(result_file(tmp_path, request, entries), request)
    assert isinstance(outcome, Finished)
    rig = Rig(discipline, DisciplineConfig(discipline, "bci", 180))
    rig.machine._link_factory = None
    rig.runner.outcomes.append(outcome)
    rig.to_calibration()
    rig.machine.tick()
    state = rig.machine.state
    assert isinstance(state, Done) and list(state.details) == details
    assert rig.queue.items[0]["entries"] == entries
    assert snapshot(rig.machine, StationStatus())["state"]["details"] == details


def test_components_that_do_not_add_up_are_a_technical_problem(tmp_path: Path) -> None:
    request = GameRequest(uuid.UUID(int=1), "football", 180, (Player("NT03"),))
    broken = {**FOOTBALL_ENTRY, "points": 7}
    assert isinstance(parse_result(result_file(tmp_path, request, [broken]), request), Crashed)


def test_recovered_session_keeps_the_details(tmp_path: Path) -> None:
    rig = Rig("football", DisciplineConfig("football", "bci", 180))
    outbox = Outbox(tmp_path / "outbox.db")
    rig.machine._outbox = outbox
    entry = GameEntry("NT03", "completed", 6, None, None, {"snake": 4, "goal": 2})
    from neurotlon_launcher.outbox import ActiveSession

    active = ActiveSession(str(uuid.UUID(int=4)), "football", 180, (("NT03", None),), 8)
    rig.machine.recover(active, Finished((entry,)))
    assert outbox.pending()[0].payload["entries"][0]["components"] == {"snake": 4, "goal": 2}
    outbox.close()


# --- замечания квитанции ---


class WarningApi:
    def __init__(self, *warnings: ReceiptWarning) -> None:
        self.warnings = warnings

    def submit_result(self, payload: dict[str, Any]) -> tuple[ReceiptWarning, ...]:
        return self.warnings


def test_receipt_warnings_are_kept_until_dismissed(tmp_path: Path) -> None:
    path = tmp_path / "outbox.db"
    outbox = Outbox(path)
    outbox.add({"session_id": str(uuid.UUID(int=1)), "entries": []})
    api = WarningApi(
        ReceiptWarning("NT03", "not_opponents"),
        ReceiptWarning("NT14", "not_opponents"),
        ReceiptWarning("NT03", "sets_off_rules"),
        ReceiptWarning("NT03", "not_checked_in"),  # это волонтёр видел при проверке ID
    )
    Sender(outbox, api).send_pending()
    outbox.close()
    outbox = Outbox(path)  # перезапуск не теряет непрочитанное
    lines = texts.warning_lines(outbox.warnings())
    assert lines == (
        "NT03, NT14: игроки не из одной пары сетки. Результат принят, сообщите администратору",
        "NT03: счёт по сетам не по настройкам понга. Результат принят, сообщите администратору",
    )
    rig = Rig("pong", DisciplineConfig("pong", "bci", 240))
    rig.machine._outbox = outbox
    rig.machine.dismiss_warnings()
    assert outbox.warnings() == []
    outbox.close()


def test_buffer_of_the_previous_launcher_gains_the_warnings_column(tmp_path: Path) -> None:
    path = tmp_path / "outbox.db"
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE outbox (session_id TEXT PRIMARY KEY, payload TEXT NOT NULL, "
        "attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT, "
        "state TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL)"
    )
    db.execute("INSERT INTO outbox (session_id, payload, created_at) VALUES ('s', '{}', 'now')")
    db.commit()
    db.close()
    outbox = Outbox(path)
    outbox.mark_sent("s", [("NT03", "sets_off_rules")])
    assert outbox.warnings() == [("NT03", "sets_off_rules")]
    outbox.close()


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (
            {"warnings": [{"participant_code": "NT03", "code": "sets_off_rules"}]},
            (ReceiptWarning("NT03", "sets_off_rules"),),
        ),
        ({"warnings": "?"}, ()),
        ({}, ()),
    ],
)
def test_receipt_is_read_from_the_server_answer(
    body: dict[str, Any], expected: tuple[ReceiptWarning, ...]
) -> None:
    transport = httpx2.MockTransport(lambda request: httpx2.Response(201, json=body))
    api = HttpStationApi(
        "https://x", "t", client=httpx2.Client(base_url="https://x", transport=transport)
    )
    assert api.submit_result({}) == expected


# --- понг без ограничения по времени ---


@pytest.mark.parametrize(
    ("discipline", "limit", "alive_at", "dead_at"),
    [
        ("pong", PONG_LIMIT_S, 240 + GRACE_S + 60, PONG_LIMIT_S + GRACE_S + 1),
        ("darts", PONG_LIMIT_S, 240 + GRACE_S - 1, 240 + GRACE_S + 1),
        ("pong", None, 240 + GRACE_S - 1, 240 + GRACE_S + 1),  # проверка игр: как раньше
    ],
)
def test_pong_is_not_killed_by_the_game_time(
    tmp_path: Path, discipline: str, limit: float | None, alive_at: float, dead_at: float
) -> None:
    import sys

    time = Time()
    start = time.mono
    runner = SubprocessGameRunner(
        (sys.executable, "-c", "import time; time.sleep(60)"),
        None,
        tmp_path,
        "127.0.0.1",
        8765,
        monotonic=time.monotonic,
        pong_limit_s=limit,
    )
    codes = ("NT03", "NT14") if discipline == "pong" else ("NT03",)
    runner.start(GameRequest(uuid.uuid4(), discipline, 240, tuple(Player(c) for c in codes)))
    try:
        time.mono = start + alive_at
        assert runner.poll() is None
        time.mono = start + dead_at
        assert isinstance(runner.poll(), Crashed)
    finally:
        runner.stop()


# --- мост станции ---


class FakeProcess:
    def __init__(self, signals: tuple[str, ...], log: list[str]) -> None:
        self.name, self.log = ",".join(signals), log

    def start(self) -> None:
        self.log.append(f"start {self.name}")

    def stop(self) -> None:
        self.log.append(f"stop {self.name}")

    def status(self) -> BridgeStatus:
        return BridgeStatus("hardware", True, self.name)


def test_station_bridge_restarts_only_when_signals_change() -> None:
    log: list[str] = []
    refuse = {"value": ""}
    bridge = StationBridge(
        lambda names: FakeProcess(names, log),  # type: ignore[arg-type, return-value]
        ("emg_left", "emg_right"),
        lambda names: refuse["value"] or None,
    )
    bridge.start()
    assert bridge.use(("emg_left", "emg_right")) is None
    refuse["value"] = "назначьте"
    assert bridge.use(("emg",)) == "назначьте"
    refuse["value"] = ""
    assert bridge.use(("emg",)) is None
    assert bridge.status().error == "emg"
    bridge.stop()
    assert bridge.use(("emg_left", "emg_right")) is None  # после остановки не оживает
    assert log == [
        "start emg_left,emg_right",
        "stop emg_left,emg_right",
        "start emg",
        "stop emg",
    ]


def football_config(tmp_path: Path, mode: str, single: bool = False) -> LauncherConfig:
    return parse_config(
        {
            "server_url": "https://x",
            "token_file": "t",
            "game": {"command": ["g"]},
            "bridge": {"mode": mode, "port": 9100},
            "station": {"single_sensor": single},
        },
        tmp_path,
    )


@pytest.mark.parametrize("mode", ["hardware", "emulate"])
@pytest.mark.parametrize(("single", "signals"), [(False, "emg_left,emg_right"), (True, "emg")])
def test_football_bridge_gets_its_signals_and_no_eeg_method(
    tmp_path: Path, mode: str, single: bool, signals: str
) -> None:
    bridge = StationRuntime._make_bridge(
        football_config(tmp_path, mode, single), "football", "bridge.exe"
    )
    assert bridge is not None
    assert bridge._args[1:3] == ["--profile", "football"]
    assert bridge._args[bridge._args.index("--signals") + 1] == signals
    assert "--eeg-method" not in bridge._args


def test_football_with_old_sensor_roles_asks_to_assign_new_ones(tmp_path: Path) -> None:
    config = football_config(tmp_path, "hardware")
    SensorService(tmp_path).save_devices(
        {"eeg": DeviceRef(serial="BB-1"), "emg": DeviceRef(serial="C-1")}
    )
    with pytest.raises(ConfigError, match=r"датчик 1 \(влево\), датчик 2 \(вправо\)"):
        StationRuntime._station_bridge(config, "football", ("emg_left", "emg_right"), "b.exe")
    # запасной режим: прежняя роль `emg` годится
    assert StationRuntime._station_bridge(config, "football", ("emg",), "b.exe") is not None
