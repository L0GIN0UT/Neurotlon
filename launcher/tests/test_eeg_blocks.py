"""Калибровка ЭЭГ дартса одним шагом `blocks`: план, кнопка «Начать», ход от моста, счёт,
тайм-ауты, настройки стенда, отметки записи и прогон на эмуляторе моста."""

from __future__ import annotations

import logging
import re
import time
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from neurotlon_bridge.emulator import EmulatedSource
from neurotlon_bridge.emulator_rounds import parse_script
from neurotlon_bridge.server import BridgeServer, BridgeThread
from neurotlon_contracts.eeg_blocks import BLOCK_S, BLOCKS, PREP_S
from neurotlon_launcher.bridge_link import SignalQuality, SocketBridgeLink, parse_progress
from neurotlon_launcher.calibration import (
    BLOCKS_GRACE_S,
    BLOCKS_TOTAL_S,
    BRIDGE_OUTDATED,
    BRIDGE_SILENT,
    COUNT_STARTS,
    COUNTDOWN_S,
    EEG_LATE,
    EEG_NO_DATA_S,
    NO_EEG_DATA,
    Calibrate,
    CalibrationRun,
    EegRecord,
    Reset,
    late_reason,
    station_plan,
)
from neurotlon_launcher.config import (
    SETTINGS_VERSION,
    ConfigError,
    load_config,
    log_replaced_settings,
    parse_config,
)
from neurotlon_launcher.machine import Calibrating
from neurotlon_launcher.setup import SetupForm, SetupService
from neurotlon_launcher.setup_station import form_from
from neurotlon_launcher.snapshot import state_view
from neurotlon_launcher.status import StationStatus
from neurotlon_launcher.testing import FakeLink, default_plan
from neurotlon_launcher.web_bridge import Station

from .test_machine_calibration import DARTS_STATES, Rig

CD = float(COUNTDOWN_S)
FEATURES = ("calibration_state", "emg_cycle", "eeg_blocks", "eeg_trial", "eeg_rounds")
REASON = "нет разницы между покоем и задачей"
ATTENTION = Calibrate("eeg", "blocks", "attention", 0.48, 1)
COUNT = Calibrate("eeg", "blocks", "count", None, 1)


def live(calibrated: tuple[str, ...] = ("emg",), focused: tuple[str, ...] = ()) -> FakeLink:
    link = FakeLink()
    link.go_live(DARTS_STATES, calibrated, "alpha", FEATURES, focused)
    return link


class Driver:
    def __init__(self, link: FakeLink, **options: Any) -> None:
        options.setdefault("fresh", False)
        self.link, self.now = link, 0.0
        self.run = CalibrationRun(default_plan("darts"), **options)

    def tick(self, after: float = 0.0) -> list[object]:
        self.now += after
        commands = self.run.update(self.link.view(), self.now)
        for command in commands:
            if isinstance(command, Reset):
                self.link.reset()
            else:
                self.link.calibrate(command.signal, command.step, command.task)
        return list(commands)

    def begin(self) -> list[object]:
        self.tick()
        assert self.run.begin(self.link.view(), self.now)
        return self.tick()

    def eeg(self) -> Any:
        return self.run.view(self.link.view()).steps[1]

    def fail(self, *, fallback: bool) -> None:
        self.link.running("eeg", "blocks", 0.9, segment=4, phase="task")
        self.link.fail_blocks(REASON, fallback=fallback)
        self.tick(0.1)

    def retry(self) -> list[object]:
        self.run.retry("eeg", self.link.view(), self.now)
        return self.tick()


# --- план и кнопка «Начать» ---


def test_darts_plan_is_emg_then_one_blocks_step() -> None:
    emg, eeg = default_plan("darts")
    assert (emg.id, emg.kind) == ("emg", "cycle")
    assert (eeg.id, eeg.kind, eeg.signals, eeg.title) == (
        "eeg",
        "blocks",
        ("eeg",),
        "Калибровка ЭЭГ",
    )
    assert eeg.requires == "eeg_rounds"
    assert eeg.duration_s == len(BLOCKS) * (BLOCK_S + PREP_S) == BLOCKS_TOTAL_S


def test_eeg_waits_on_the_explanation_until_begin_and_starts_without_a_countdown() -> None:
    driver = Driver(live())
    assert driver.tick() == []
    assert driver.tick(600) == []  # сам шаг не начинается
    view = driver.run.view(driver.link.view())
    assert (view.stage, view.current, view.ready) == ("intro", "eeg", False)
    assert (driver.eeg().stage, driver.eeg().countdown_s) == ("intro", None)
    assert driver.run.begin(driver.link.view(), driver.now)
    assert driver.tick() == [ATTENTION]
    assert driver.run.view(driver.link.view()).stage == "running"


def test_begin_is_refused_outside_the_explanation() -> None:
    driver = Driver(live(calibrated=()))
    driver.tick()
    assert not driver.run.begin(driver.link.view(), driver.now)  # идёт отсчёт ЭМГ
    driver = Driver(live())
    driver.begin()
    assert not driver.run.begin(driver.link.view(), driver.now)  # шаг уже идёт


def test_ready_needs_the_signal_in_focused_not_only_calibrated() -> None:
    driver = Driver(live(calibrated=("emg", "eeg")))
    driver.tick()
    assert driver.run.view(driver.link.view()).stage == "intro"
    driver = Driver(live(calibrated=("emg", "eeg"), focused=("eeg",)))
    driver.tick()
    assert driver.run.view(driver.link.view()).ready


def test_old_bridge_fails_the_eeg_step_with_a_clear_text_and_never_skips_it() -> None:
    link = FakeLink()
    link.go_live(
        DARTS_STATES, ("emg", "eeg"), "alpha", ("calibration_state", "eeg_focus"), ("eeg",)
    )
    driver = Driver(link)
    driver.tick()
    assert (driver.eeg().status, driver.eeg().reason_text) == ("failed", BRIDGE_OUTDATED)
    assert "Мост датчиков устарел" in BRIDGE_OUTDATED
    view = driver.run.view(link.view())
    assert not view.ready and not view.can_simplify and len(view.steps) == 2
    assert not driver.run.begin(link.view(), driver.now)
    assert driver.retry() == []
    assert driver.eeg().status == "failed"


def test_progress_comes_from_the_bridge() -> None:
    driver = Driver(live())
    driver.begin()
    driver.link.running(
        "eeg", "blocks", 0.02, segment=1, phase="rest", phase_left_s=15.0, prep_left_s=2.5
    )
    step = driver.eeg()
    assert (step.segment, step.segments_total, step.phase) == (1, 4, "rest")
    assert (step.prep_left_s, step.phase_left_s, step.progress) == (2.5, 15.0, 0.02)
    driver.link.running("eeg", "blocks", 0.4, segment=2, phase="task", phase_left_s=7.2)
    driver.tick(20)
    step = driver.eeg()
    assert (step.phase, step.prep_left_s, step.progress) == ("task", None, 0.4)
    driver.link.finish("eeg", "blocks")
    driver.tick(0.1)
    assert driver.run.view(driver.link.view()).ready


def test_parse_progress_reads_prep_and_fallback() -> None:
    message = {
        "type": "calibration",
        "signal": "eeg",
        "step": "blocks",
        "status": "running",
        "segment": 1,
        "phase": "rest",
        "prep_left_s": 1.5,
    }
    parsed = parse_progress(message)
    assert parsed is not None and parsed[1].prep_left_s == 1.5 and not parsed[1].fallback
    parsed = parse_progress({**message, "status": "failed", "fallback": True})
    assert parsed is not None and parsed[1].fallback


@pytest.mark.parametrize(
    ("message", "calibrated", "focused"),
    [
        ({"status": "running"}, False, False),
        ({"status": "done"}, True, True),
        ({"status": "failed"}, False, False),
        ({"status": "failed", "fallback": True}, True, False),
    ],
)
def test_link_follows_the_blocks_scales(
    message: dict[str, Any], calibrated: bool, focused: bool
) -> None:
    link = SocketBridgeLink("127.0.0.1", 1)
    try:
        link._apply(
            {
                "type": "hello",
                "signals": [{"name": "eeg", "state": "connected"}],
                "calibrated": ["eeg"],
                "focused": ["eeg"],
            }
        )
        link._apply({"type": "calibration", "signal": "eeg", "step": "blocks", **message})
        view = link.view()
        assert (("eeg" in view.calibrated), ("eeg" in view.focused)) == (calibrated, focused)
    finally:
        link.close()


# --- тайм-ауты ---


def test_silence_after_the_start_fails_the_step() -> None:
    driver = Driver(live())
    driver.begin()
    driver.tick(EEG_NO_DATA_S + 0.1)
    assert driver.eeg().reason_text == NO_EEG_DATA


def test_bridge_that_stops_reporting_times_out() -> None:
    driver = Driver(live())
    driver.begin()
    driver.link.running("eeg", "blocks", 0.1, segment=1, phase="task")
    driver.tick(1)
    driver.tick(25)
    assert driver.eeg().reason_text == BRIDGE_SILENT


def test_the_whole_step_has_a_limit_from_the_contract() -> None:
    driver = Driver(live())
    driver.begin()
    step = 0
    while driver.now + 5 < BLOCKS_TOTAL_S + BLOCKS_GRACE_S:
        step += 1
        driver.link.running("eeg", "blocks", 0.5, segment=2, phase="task", phase_left_s=step % 9)
        driver.tick(5)
        assert driver.eeg().status == "running"
    driver.link.running("eeg", "blocks", 0.6, segment=2, phase="task")
    driver.tick(10)
    # не общий «не откалибровалась», а что случилось: шаг не кончился вовремя
    assert driver.eeg().reason_text == EEG_LATE.format(limit=round(BLOCKS_TOTAL_S + BLOCKS_GRACE_S))


def test_late_step_names_the_bad_eeg_link() -> None:
    step = station_plan("darts", ("emg", "eeg"))[-1]
    assert late_reason(step, SignalQuality("bad", 0.5)) == (
        "Калибровка ЭЭГ прервана: плохая связь с датчиком ЭЭГ: доходит 50 %. Повторите"
    )
    assert "восстанавливает связь" in late_reason(step, SignalQuality("recovering"))


# --- счёт ---


def test_count_pairs_share_no_terms() -> None:
    assert COUNT_STARTS == ((100, 92), (90, 82), (110, 103))
    for first, second in COUNT_STARTS:
        assert (first - second) % 3 != 0


def starts_of_attempt(driver: Driver) -> list[int | None]:
    seen = []
    for segment, phase in enumerate(("rest", "task", "rest", "task"), start=1):
        driver.link.running("eeg", "blocks", segment / 5, segment=segment, phase=phase)
        seen.append(driver.eeg().count_start)
    return seen


def test_each_attempt_counts_from_the_next_pair() -> None:
    driver = Driver(live(), eeg_task="count")
    assert driver.begin() == [COUNT]
    assert starts_of_attempt(driver) == [100, 100, 92, 92]
    later = ([90, 90, 82, 82], [110, 110, 103, 103], [100, 100, 92, 92])
    for expected in later:
        driver.fail(fallback=False)
        assert driver.retry() == [COUNT]
        assert starts_of_attempt(driver) == expected


def test_attention_has_no_count_start_and_a_lost_command_does_not_burn_a_pair() -> None:
    driver = Driver(live())
    driver.begin()
    assert starts_of_attempt(driver) == [None] * 4
    record = EegRecord()
    driver = Driver(live(), eeg_task="count", record=record)
    driver.tick()
    driver.run.begin(driver.link.view(), driver.now)
    (command,) = driver.run.update(driver.link.view(), driver.now)
    driver.run.command_failed(command)
    assert record.attempts == 0
    assert driver.tick() == [COUNT]
    assert record.attempts == 1


# --- запасная шкала ---


def test_retry_restarts_all_blocks_at_once() -> None:
    driver = Driver(live())
    driver.begin()
    driver.fail(fallback=False)  # прерванный круг: без решения моста
    assert (driver.eeg().status, driver.eeg().reason_text) == ("failed", REASON)
    assert driver.tick(600) == []
    assert driver.retry() == [ATTENTION]


def test_fresh_run_keeps_its_own_spare_scale_after_a_new_hello() -> None:
    driver = Driver(live(calibrated=()), fresh=True)
    driver.tick()
    driver.tick(CD)
    driver.link.finish("emg", "cycle")
    driver.tick(1)
    driver.begin()
    driver.fail(fallback=True)
    driver.link.go_live(DARTS_STATES, ("emg", "eeg"), "alpha", FEATURES)
    assert Reset() not in driver.tick(1)


def test_passed_blocks_withdraw_the_permission() -> None:
    record = EegRecord(simplified=True)
    driver = Driver(live(focused=("eeg",), calibrated=("emg", "eeg")), record=record)
    driver.tick()
    assert not record.simplified and driver.eeg().status == "done"


def test_lost_spare_scale_runs_the_blocks_again_and_skips_when_it_is_back() -> None:
    record = EegRecord(simplified=True)
    driver = Driver(live(), record=record)
    driver.tick()
    assert driver.run.view(driver.link.view()).stage == "intro"
    driver.run.begin(driver.link.view(), driver.now)
    driver.tick()
    driver.fail(fallback=True)
    assert driver.eeg().status == "skipped"


# --- машина, снимок, отметки записи ---


def machine_to_intro(rig: Rig) -> None:
    rig.to_calibrating()
    rig.link.go_live(DARTS_STATES, ("emg",), "alpha", FEATURES)
    rig.machine._run.fresh = False  # type: ignore[union-attr]
    rig.tick()


@pytest.mark.parametrize("task", ["attention", "count"])
def test_begin_command_starts_the_blocks(task: str) -> None:
    rig = Rig("darts", eeg_task=task)
    machine_to_intro(rig)
    view = state_view(rig.machine)
    assert (view["stage"], view["eeg_task"]) == ("intro", task)
    assert "attention_dot" not in view
    station = Station(rig.machine, lambda: StationStatus(0, 0, True, ()))
    assert station.command("calibration_begin", None)
    assert rig.link.calls[-1] == ("calibrate", "eeg", "blocks")
    assert rig.link.tasks["eeg"] == task
    rig.link.running("eeg", "blocks", 0.1, segment=2, phase="task", prep_left_s=1.0)
    step = state_view(rig.machine)["steps"][1]
    assert (step["step"], step["prep_left_s"]) == ("blocks", 1.0)
    assert step["count_start"] == (100 if task == "count" else None)
    assert isinstance(rig.state, Calibrating)


# --- настройки стенда ---


BASE: dict[str, Any] = {"server_url": "https://x", "token_file": "t", "game": {"command": ["g"]}}


def test_new_stand_defaults_to_attention(tmp_path: Path) -> None:
    assert parse_config(BASE, tmp_path).eeg_task == "attention"


@pytest.mark.parametrize("saved", ["still", "moving", "spinning", 1])
def test_the_retired_dot_setting_is_ignored(tmp_path: Path, saved: object) -> None:
    config = parse_config({**BASE, "station": {"attention_dot": saved}}, tmp_path)
    assert config.eeg_task == "attention"


@pytest.mark.parametrize(
    ("version", "saved", "expected"),
    [
        (None, "gaze", "attention"),
        (None, "count", "attention"),
        (SETTINGS_VERSION, "gaze", "attention"),
        (SETTINGS_VERSION, "count", "count"),
        (SETTINGS_VERSION, "attention", "attention"),
    ],
)
def test_old_tasks_move_to_attention_with_a_log_line(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    version: int | None,
    saved: str,
    expected: str,
) -> None:
    data = {**BASE, "station": {"eeg_task": saved}}
    if version is not None:
        data["settings_version"] = version
    config = parse_config(data, tmp_path)
    assert config.eeg_task == expected
    with caplog.at_level(logging.INFO, logger="neurotlon_launcher.config"):
        log_replaced_settings(config)
    assert (f'eeg_task = "{saved}"' in caplog.text) is (saved != expected)


@pytest.mark.parametrize(
    "broken",
    [
        {"station": {"eeg_task": "sleep"}},
        {"settings_version": "2"},
    ],
)
def test_broken_settings_are_rejected(tmp_path: Path, broken: dict[str, Any]) -> None:
    with pytest.raises(ConfigError):
        parse_config({**BASE, **broken}, tmp_path)


def test_saved_choice_of_counting_is_respected(tmp_path: Path) -> None:
    game = tmp_path / "game.exe"
    game.write_bytes(b"")
    service = SetupService(tmp_path / "launcher.toml")
    form = SetupForm(
        server_url="https://hall",
        token="t" * 32,
        game_path=str(game),
        eeg_task="count",
    )
    service.save(form)
    written = tomllib.loads((tmp_path / "launcher.toml").read_text(encoding="utf-8"))
    assert written["settings_version"] == SETTINGS_VERSION
    config = load_config(tmp_path / "launcher.toml")
    assert "attention_dot" not in written["station"]
    assert config.eeg_task == "count"
    assert service.defaults()["eeg_task"] == "count"


def test_the_window_form_defaults_to_attention() -> None:
    form = form_from({"attention_dot": "still"})  # поле прежнего окна пропускается
    assert form is not None and form.eeg_task == "attention"


def test_example_settings_are_current() -> None:
    example = Path(__file__).resolve().parents[1] / "launcher.example.toml"
    config = load_config(example)
    assert config.replaced_eeg_task is None
    assert config.eeg_task == "attention"


def test_the_window_counts_blocks_like_the_contract() -> None:
    web = Path(__file__).resolve().parents[2] / "web" / "src" / "station" / "eegDot.ts"
    source = web.read_text(encoding="utf-8")
    assert re.search(rf"export const BLOCK_S = {BLOCK_S}$", source, re.MULTILINE)
    assert re.search(rf"export const BLOCKS_TOTAL = {len(BLOCKS)}$", source, re.MULTILINE)


# --- эмулятор моста: новый сценарий целиком по сокету ---


def wait_for(check: Callable[[], bool], tick: Callable[[], None], timeout: float = 20.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        tick()
        if check():
            return
        time.sleep(0.02)
    raise AssertionError("не дождались")


@pytest.mark.parametrize(
    ("task", "paused"),
    [("attention", ["faster", "faster", "verify"]), ("count", ["again", "again", "verify"])],
)
def test_emulator_bridge_walks_through_four_rounds(task: str, paused: list[str]) -> None:
    rounds = parse_script("0.52,0.66,0.74,0.71")
    source = EmulatedSource("darts", time.monotonic, speed=40.0, rounds=rounds)
    pauses: list[str | None] = []
    server = BridgeServer(source, port=0, eeg_method="alpha")
    thread = BridgeThread(server)
    thread.start()
    link = SocketBridgeLink("127.0.0.1", server.port)
    run = CalibrationRun(default_plan("darts"), fresh=True, eeg_task=task)  # type: ignore[arg-type]
    phases: set[tuple[int, str, bool]] = set()

    def tick() -> None:
        view = link.view()
        for command in run.update(view, time.monotonic()):
            if isinstance(command, Reset):
                link.reset()
            else:
                assert isinstance(command, Calibrate)
                link.calibrate(
                    command.signal,
                    command.step,
                    command.task,
                    command.dot_speed,
                    command.round,
                    command.verify,
                )
        shown = run.view(link.view())
        if shown.stage == "pause":  # волонтёр жмёт «Продолжить»
            pauses.append(shown.steps[1].pause)
            run.begin(link.view(), time.monotonic())
        progress = link.view().progress.get("eeg")
        if progress is not None and progress.segment is not None and progress.phase:
            phases.add((progress.segment, progress.phase, progress.prep_left_s is not None))

    try:
        wait_for(lambda: run.view(link.view()).stage == "intro", tick, 30.0)
        assert run.begin(link.view(), time.monotonic())
        wait_for(lambda: run.view(link.view()).ready, tick, 60.0)
        assert {(s, p) for s, p, _ in phases} == set(enumerate(BLOCKS, start=1))
        assert any(prep for _, _, prep in phases)
        assert pauses and list(dict.fromkeys(pauses)) == list(dict.fromkeys(paused))
        assert [r.verdict for r in run.record.rounds] == ["weak", "weak", "candidate", "confirmed"]
        speeds = [r.speed for r in run.record.rounds]
        expected = [0.48, 0.816, 0.8976, 0.8976] if task == "attention" else speeds
        assert speeds == pytest.approx(expected)
        assert run.record.accepted_speed == pytest.approx(speeds[-1])
    finally:
        link.close()
        thread.stop()
