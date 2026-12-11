"""Калибровка ЭЭГ по глазам: один шаг `blocks`, кнопка «Начать», ход от моста, тайм-ауты,
настройки круга прицела в `launch.rules`."""

from __future__ import annotations

import time
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from neurotlon_bridge.emulator import EmulatedSource
from neurotlon_bridge.server import BridgeServer, BridgeThread
from neurotlon_contracts.eeg_blocks import BLOCK_S, BLOCKS, PREP_S
from neurotlon_launcher.bridge_link import SignalQuality, SocketBridgeLink, parse_progress
from neurotlon_launcher.calibration import (
    BLOCKS_GRACE_S,
    BLOCKS_TOTAL_S,
    BRIDGE_OUTDATED,
    BRIDGE_SILENT,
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
from neurotlon_launcher.config import ConfigError, load_config, parse_config
from neurotlon_launcher.machine import Calibrating, Playing
from neurotlon_launcher.setup import SetupForm, SetupService
from neurotlon_launcher.setup_station import form_from
from neurotlon_launcher.snapshot import state_view
from neurotlon_launcher.status import StationStatus
from neurotlon_launcher.testing import FakeLink, default_plan
from neurotlon_launcher.web_bridge import Station

from .test_machine_calibration import DARTS_STATES, Rig

CD = float(COUNTDOWN_S)
FEATURES = ("calibration_state", "emg_cycle", "eeg_blocks", "eyes_closed")
REASON = "мало чистого сигнала"
BLOCKS_CALL = Calibrate("eeg", "blocks")


def live(calibrated: tuple[str, ...] = ("emg",), focused: tuple[str, ...] = ()) -> FakeLink:
    link = FakeLink()
    link.go_live(DARTS_STATES, calibrated, FEATURES, focused)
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
                self.link.calibrate(command.signal, command.step)
        return list(commands)

    def begin(self) -> list[object]:
        self.tick()
        assert self.run.begin(self.link.view(), self.now)
        return self.tick()

    def eeg(self) -> Any:
        return self.run.view(self.link.view()).steps[1]

    def fail(self, *, fallback: bool) -> None:
        self.link.running("eeg", "blocks", 0.9, segment=4, phase="closed")
        self.link.fail_blocks(REASON, fallback=fallback)
        self.tick(0.1)

    def retry(self) -> list[object]:
        self.run.retry("eeg", self.link.view(), self.now)
        return self.tick()


def test_darts_plan_is_emg_then_the_eyes_step() -> None:
    emg, eeg = default_plan("darts")
    assert (emg.id, emg.kind) == ("emg", "cycle")
    assert (eeg.id, eeg.kind, eeg.signals) == ("eeg", "blocks", ("eeg",))
    assert eeg.requires == "eyes_closed"
    assert eeg.duration_s == len(BLOCKS) * (BLOCK_S + PREP_S) == BLOCKS_TOTAL_S


def test_eeg_waits_on_the_explanation_until_begin_and_starts_without_a_countdown() -> None:
    driver = Driver(live())
    assert driver.tick() == []
    assert driver.tick(600) == []
    view = driver.run.view(driver.link.view())
    assert (view.stage, view.current, view.ready) == ("intro", "eeg", False)
    assert driver.run.begin(driver.link.view(), driver.now)
    assert driver.tick() == [BLOCKS_CALL]
    assert driver.run.view(driver.link.view()).stage == "running"


def test_begin_is_refused_outside_the_explanation() -> None:
    driver = Driver(live(calibrated=()))
    driver.tick()
    assert not driver.run.begin(driver.link.view(), driver.now)  # идёт отсчёт ЭМГ
    driver = Driver(live())
    driver.begin()
    assert not driver.run.begin(driver.link.view(), driver.now)


def test_ready_needs_the_signal_in_focused_not_only_calibrated() -> None:
    driver = Driver(live(calibrated=("emg", "eeg")))
    driver.tick()
    assert driver.run.view(driver.link.view()).stage == "intro"
    driver = Driver(live(calibrated=("emg", "eeg"), focused=("eeg",)))
    driver.tick()
    assert driver.run.view(driver.link.view()).ready


def test_bridge_without_eyes_fails_the_step_and_never_skips_it() -> None:
    link = FakeLink()
    link.go_live(DARTS_STATES, ("emg", "eeg"), ("calibration_state", "eeg_blocks"), ("eeg",))
    driver = Driver(link)
    driver.tick()
    assert (driver.eeg().status, driver.eeg().reason_text) == ("failed", BRIDGE_OUTDATED)
    view = driver.run.view(link.view())
    assert not view.ready and not view.can_simplify
    assert not driver.run.begin(link.view(), driver.now)
    assert driver.retry() == []


def test_progress_comes_from_the_bridge() -> None:
    driver = Driver(live())
    driver.begin()
    driver.link.running(
        "eeg", "blocks", 0.02, segment=1, phase="open", phase_left_s=15.0, prep_left_s=2.5
    )
    step = driver.eeg()
    assert (step.segment, step.segments_total, step.phase) == (1, 4, "open")
    assert (step.prep_left_s, step.phase_left_s, step.progress) == (2.5, 15.0, 0.02)
    driver.link.running("eeg", "blocks", 0.4, segment=2, phase="closed", phase_left_s=7.2)
    driver.tick(20)
    step = driver.eeg()
    assert (step.phase, step.prep_left_s, step.progress) == ("closed", None, 0.4)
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
        "phase": "open",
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


def test_the_command_carries_only_the_signal_and_the_step() -> None:
    link = SocketBridgeLink("127.0.0.1", 1)
    sent: list[dict[str, Any]] = []

    def send(message: dict[str, Any]) -> bool:
        sent.append(message)
        return True

    link._send = send  # type: ignore[method-assign]
    try:
        assert link.calibrate("eeg", "blocks")
        assert sent == [{"type": "calibrate", "signal": "eeg", "step": "blocks"}]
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
    driver.link.running("eeg", "blocks", 0.1, segment=1, phase="open")
    driver.tick(1)
    driver.tick(25)
    assert driver.eeg().reason_text == BRIDGE_SILENT


def test_the_whole_step_has_a_limit_from_the_contract() -> None:
    driver = Driver(live())
    driver.begin()
    step = 0
    while driver.now + 5 < BLOCKS_TOTAL_S + BLOCKS_GRACE_S:
        step += 1
        driver.link.running("eeg", "blocks", 0.5, segment=2, phase="closed", phase_left_s=step % 9)
        driver.tick(5)
        assert driver.eeg().status == "running"
    driver.link.running("eeg", "blocks", 0.6, segment=2, phase="closed")
    driver.tick(10)
    assert driver.eeg().reason_text == EEG_LATE.format(limit=round(BLOCKS_TOTAL_S + BLOCKS_GRACE_S))


def test_late_step_names_the_bad_eeg_link() -> None:
    step = station_plan("darts", ("emg", "eeg"))[-1]
    assert late_reason(step, SignalQuality("bad", 0.5)) == (
        "Калибровка ЭЭГ прервана: плохая связь с датчиком ЭЭГ: доходит 50 %. Повторите"
    )
    assert "восстанавливает связь" in late_reason(step, SignalQuality("recovering"))


# --- повтор и упрощённая шкала ---


def test_retry_restarts_all_blocks_at_once() -> None:
    driver = Driver(live())
    driver.begin()
    driver.fail(fallback=False)
    assert (driver.eeg().status, driver.eeg().reason_text) == ("failed", REASON)
    assert driver.tick(600) == []
    assert driver.retry() == [BLOCKS_CALL]


def test_a_lost_command_arms_the_step_again() -> None:
    driver = Driver(live())
    driver.tick()
    driver.run.begin(driver.link.view(), driver.now)
    (command,) = driver.run.update(driver.link.view(), driver.now)
    driver.run.command_failed(command)
    assert driver.tick() == [BLOCKS_CALL]


def test_fresh_run_keeps_its_own_spare_scale_after_a_new_hello() -> None:
    driver = Driver(live(calibrated=()), fresh=True)
    driver.tick()
    driver.tick(CD)
    driver.link.finish("emg", "cycle")
    driver.tick(1)
    driver.begin()
    driver.fail(fallback=True)
    driver.link.go_live(DARTS_STATES, ("emg", "eeg"), FEATURES)
    assert Reset() not in driver.tick(1)


def test_passed_blocks_withdraw_the_permission() -> None:
    record = EegRecord(failures=2, simplified=True)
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


# --- машина, снимок, настройки ---


def machine_to_intro(rig: Rig) -> None:
    rig.to_calibrating()
    rig.link.go_live(DARTS_STATES, ("emg",), FEATURES)
    rig.machine._run.fresh = False  # type: ignore[union-attr]
    rig.tick()


def test_begin_command_starts_the_blocks_and_the_snapshot_has_no_task() -> None:
    rig = Rig("darts")
    machine_to_intro(rig)
    view = state_view(rig.machine)
    assert view["stage"] == "intro"
    assert not {"eeg_task", "dot_speed"} & set(view)
    station = Station(rig.machine, lambda: StationStatus(0, 0, True, ()))
    assert station.command("calibration_begin", None)
    assert rig.link.calls[-1] == ("calibrate", "eeg", "blocks")
    rig.link.running("eeg", "blocks", 0.1, segment=2, phase="closed", prep_left_s=1.0)
    step = state_view(rig.machine)["steps"][1]
    assert (step["step"], step["phase"], step["prep_left_s"]) == ("blocks", "closed", 1.0)
    assert not {"count_start", "round", "pause", "dot_speed"} & set(step)
    assert isinstance(rig.state, Calibrating)


def test_darts_launch_carries_the_circle_settings_of_the_stand() -> None:
    rig = Rig("darts", circle_hold_s=2.0, circle_expand_s=4.5)
    machine_to_intro(rig)
    rig.machine.calibration_begin()
    rig.link.finish("eeg", "blocks")
    rig.tick(1)
    rig.machine.calibration_continue()
    assert isinstance(rig.state, Playing)
    rules = rig.runner.requests[0].rules
    assert rules is not None
    assert (rules["circle_hold_s"], rules["circle_expand_s"]) == (2.0, 4.5)
    assert "aim_speed" not in rules


BASE: dict[str, Any] = {"server_url": "https://x", "token_file": "t", "game": {"command": ["g"]}}


def test_new_stand_defaults(tmp_path: Path) -> None:
    config = parse_config(BASE, tmp_path)
    assert (config.circle_hold_s, config.circle_expand_s) == (1.0, 3.0)
    assert config.neuroplay_path.endswith("NeuroPlayPro.exe")


def test_settings_of_the_previous_version_are_ignored(tmp_path: Path) -> None:
    old = {
        **BASE,
        "settings_version": 3,
        "station": {"eeg_task": "count", "dot_speed": "calm"},
        "bridge": {"mode": "hardware", "eeg_method": "alpha"},
    }
    assert parse_config(old, tmp_path).circle_hold_s == 1.0


@pytest.mark.parametrize(
    "station",
    [
        {"circle_hold_s": -1},
        {"circle_hold_s": 6},
        {"circle_expand_s": 0.5},
        {"circle_expand_s": "3"},
        {"neuroplay_path": ""},
    ],
)
def test_broken_settings_are_rejected(tmp_path: Path, station: dict[str, Any]) -> None:
    with pytest.raises(ConfigError):
        parse_config({**BASE, "station": station}, tmp_path)


def test_circle_and_program_are_saved_and_read_back(tmp_path: Path) -> None:
    game = tmp_path / "game.exe"
    game.write_bytes(b"")
    service = SetupService(tmp_path / "launcher.toml")
    program = str(tmp_path / "NeuroPlayPro.exe")
    form = SetupForm(
        server_url="https://hall",
        token="t" * 32,
        game_path=str(game),
        circle_hold_s=0.0,
        circle_expand_s=5.0,
        neuroplay_path=program,
    )
    service.save(form)
    written = tomllib.loads((tmp_path / "launcher.toml").read_text(encoding="utf-8"))
    assert "eeg_task" not in written["station"]
    config = load_config(tmp_path / "launcher.toml")
    assert (config.circle_hold_s, config.circle_expand_s, config.neuroplay_path) == (
        0.0,
        5.0,
        program,
    )
    assert service.defaults()["circle_expand_s"] == 5.0


def test_the_window_form_takes_the_circle_settings() -> None:
    form = form_from({"circle_hold_s": 2, "circle_expand_s": 4, "neuroplay_path": "x.exe"})
    assert form is not None
    assert (form.circle_hold_s, form.circle_expand_s, form.neuroplay_path) == (2.0, 4.0, "x.exe")
    assert form_from({"circle_hold_s": "2"}) is None


def test_example_settings_load() -> None:
    config = load_config(Path(__file__).resolve().parents[1] / "launcher.example.toml")
    assert config.circle_expand_s == 3.0


# --- эмулятор моста: весь сценарий дартса по сокету ---


def wait_for(check: Callable[[], bool], tick: Callable[[], None], timeout: float = 30.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        tick()
        if check():
            return
        time.sleep(0.02)
    raise AssertionError("не дождались")


def test_emulator_bridge_walks_through_the_whole_darts_calibration() -> None:
    source = EmulatedSource("darts", time.monotonic, speed=40.0)
    server = BridgeServer(source, port=0)
    thread = BridgeThread(server)
    thread.start()
    link = SocketBridgeLink("127.0.0.1", server.port)
    run = CalibrationRun(default_plan("darts"), fresh=True)
    phases: set[tuple[int, str, bool]] = set()

    def tick() -> None:
        for command in run.update(link.view(), time.monotonic()):
            if isinstance(command, Reset):
                link.reset()
            else:
                link.calibrate(command.signal, command.step)
        progress = link.view().progress.get("eeg")
        if progress is not None and progress.segment is not None and progress.phase:
            phases.add((progress.segment, progress.phase, progress.prep_left_s is not None))

    try:
        wait_for(lambda: run.view(link.view()).stage == "intro", tick)
        assert run.begin(link.view(), time.monotonic())
        wait_for(lambda: run.view(link.view()).ready, tick, 60.0)
        assert {(s, p) for s, p, _ in phases} == set(enumerate(BLOCKS, start=1))
        assert any(prep for _, _, prep in phases)
    finally:
        link.close()
        thread.stop()
