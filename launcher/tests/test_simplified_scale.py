"""Упрощённая шкала ЭЭГ: разрешается волонтёром после двух неудач задачи `focus`."""

from __future__ import annotations

import logging
import uuid
from pathlib import Path

import pytest

from neurotlon_launcher.calibration import (
    COUNTDOWN_S,
    EEG_GRACE_S,
    FOCUS_DURATION_S,
    SENSOR_WAIT_S,
)
from neurotlon_launcher.game import Aborted, Finished, GameEntry
from neurotlon_launcher.machine import (
    Calibrating,
    Done,
    Idle,
    Playing,
    StationMachine,
    TechnicalProblem,
)
from neurotlon_launcher.outbox import ActiveSession, Outbox, ResultQueue
from neurotlon_launcher.snapshot import state_view
from neurotlon_launcher.status import StationStatus
from neurotlon_launcher.testing import (
    FakeApi,
    FakeQueue,
    FakeRunner,
    Ids,
    SyncExecutor,
    Time,
)
from neurotlon_launcher.web_bridge import Station

from .test_machine_calibration import DARTS_STATES, Rig

FEATURES = ("calibration_state", "eeg_focus")
DARTS_DONE = Finished((GameEntry("NT07", "completed", 4),))
REASON = "задача не выше покоя"


def go_live(rig: Rig, calibrated: tuple[str, ...] = ()) -> None:
    rig.link.go_live(DARTS_STATES, calibrated=calibrated, eeg_method="alpha", features=FEATURES)


def to_focus(rig: Rig) -> None:
    """ЭМГ и покой пройдены, задача ушла в мост."""
    rig.to_calibrating()
    go_live(rig)
    rig.tick()
    rig.tick(COUNTDOWN_S)
    rig.link.finish("emg", "cycle")
    rig.tick(1)
    rig.tick(COUNTDOWN_S)
    rig.link.finish("eeg", "baseline")
    rig.tick(1)
    rig.tick(COUNTDOWN_S)
    assert rig.link.calls[-1] == ("calibrate", "eeg", "focus")


def fail_focus(rig: Rig) -> None:
    rig.link.running("eeg", "focus", 0.9)
    rig.link.fail("eeg", "focus", REASON)
    rig.tick(1)


def retry_focus(rig: Rig) -> None:
    rig.machine.calibration_retry("eeg_focus")
    rig.tick(COUNTDOWN_S)


def fail_twice(rig: Rig) -> None:
    to_focus(rig)
    fail_focus(rig)
    retry_focus(rig)
    fail_focus(rig)


def step_status(rig: Rig, step_id: str) -> str:
    screen = rig.machine.calibration_screen()
    assert screen is not None
    return next(s.status for s in screen.run.steps if s.id == step_id)


def can_simplify(rig: Rig) -> bool:
    screen = rig.machine.calibration_screen()
    assert screen is not None
    shown: bool = state_view(rig.machine)["can_simplify"]
    assert shown == screen.run.can_simplify
    return shown


def play(rig: Rig) -> dict[str, object]:
    rig.machine.calibration_continue()
    assert isinstance(rig.state, Playing)
    rig.tick()
    assert isinstance(rig.state, Done)
    entry: dict[str, object] = rig.queue.items[-1]["entries"][0]
    return entry


def test_one_failure_is_not_enough() -> None:
    rig = Rig("darts")
    to_focus(rig)
    fail_focus(rig)
    assert not can_simplify(rig)
    rig.machine.calibration_simplified()
    assert step_status(rig, "eeg_focus") == "failed"


def test_two_failures_offer_the_simplified_scale_and_the_result_is_marked() -> None:
    rig = Rig("darts", DARTS_DONE)
    fail_twice(rig)
    assert can_simplify(rig)
    calls = list(rig.link.calls)
    rig.machine.calibration_simplified()
    assert step_status(rig, "eeg_focus") == "skipped"
    screen = rig.machine.calibration_screen()
    assert screen is not None and screen.run.ready and screen.run.stage == "review"
    assert not can_simplify(rig)
    rig.tick(COUNTDOWN_S * 2)
    assert rig.link.calls == calls  # ни `focus`, ни `reset`
    assert play(rig) == {
        "participant_code": "NT07",
        "outcome": "completed",
        "points": 4,
        "eeg_scale": "alpha",
    }
    assert "alpha" not in str(rig.runner.requests[0])  # игра ничего не знает


def test_session_with_a_passed_task_has_no_mark() -> None:
    rig = Rig("darts", DARTS_DONE)
    to_focus(rig)
    fail_focus(rig)
    retry_focus(rig)
    rig.link.finish("eeg", "focus")
    rig.tick(1)
    assert "eeg_scale" not in play(rig)


def test_failures_other_than_the_task_do_not_count() -> None:
    rig = Rig("darts")
    to_focus(rig)
    rig.tick(10)  # мост не прислал ничего: «нет данных»
    assert step_status(rig, "eeg_focus") == "failed"
    retry_focus(rig)
    rig.link.running("eeg", "focus", 0.5)
    rig.tick(FOCUS_DURATION_S + EEG_GRACE_S + 1)  # мост не уложился в окно
    assert step_status(rig, "eeg_focus") == "failed"
    retry_focus(rig)
    rig.link.drop()  # обрыв связи
    rig.tick()
    go_live(rig, calibrated=("emg", "eeg"))
    rig.tick()
    assert step_status(rig, "eeg_focus") == "failed"
    assert not can_simplify(rig)


def test_failure_after_a_lost_sensor_does_not_count() -> None:
    rig = Rig("darts")
    to_focus(rig)
    fail_focus(rig)
    retry_focus(rig)
    rig.link.states["eeg"] = "disconnected"
    rig.tick(1)
    rig.link.states["eeg"] = "connected"
    fail_focus(rig)  # «связь с датчиком прервалась»
    assert not can_simplify(rig)


@pytest.mark.parametrize("reason", ["сначала baseline", "внутренняя ошибка"])
def test_refusal_without_running_does_not_count(reason: str) -> None:
    rig = Rig("darts")
    to_focus(rig)
    fail_focus(rig)
    retry_focus(rig)
    rig.link.fail("eeg", "focus", reason)  # мост отказал сразу: задача не шла
    rig.tick(1)
    assert step_status(rig, "eeg_focus") == "failed"
    assert not can_simplify(rig)


def test_not_offered_while_the_bridge_holds_a_task_scale() -> None:
    rig = Rig("darts")
    fail_twice(rig)
    retry_focus(rig)
    rig.link.finish("eeg", "focus")
    rig.tick(1)
    rig.link.states["eeg"] = "disconnected"
    rig.machine.calibration_retry("eeg_focus")
    rig.tick()
    rig.tick(SENSOR_WAIT_S)  # повтор не дошёл до моста: прежняя шкала задачи цела
    assert step_status(rig, "eeg_focus") == "failed"
    assert "eeg" in rig.link.focused
    assert not can_simplify(rig)
    rig.machine.calibration_simplified()
    assert step_status(rig, "eeg_focus") == "failed"


def test_button_stays_after_a_later_failure_without_data() -> None:
    rig = Rig("darts")
    fail_twice(rig)
    retry_focus(rig)
    assert not can_simplify(rig)  # задача идёт
    rig.tick(10)
    assert can_simplify(rig)


def test_bridge_restart_does_not_bring_the_task_back() -> None:
    rig = Rig("darts")
    fail_twice(rig)
    rig.machine.calibration_simplified()
    rig.link.drop()
    rig.tick()
    go_live(rig)  # мост потерял всё: ЭМГ и покой проходят заново, задача нет
    rig.tick()
    rig.tick(COUNTDOWN_S)
    rig.link.finish("emg", "cycle")
    rig.tick(1)
    rig.tick(COUNTDOWN_S)
    assert rig.link.calls[-1] == ("calibrate", "eeg", "baseline")
    rig.link.finish("eeg", "baseline")
    rig.tick(1)
    rig.tick(COUNTDOWN_S * 2)
    assert rig.link.calls[-1] == ("calibrate", "eeg", "baseline")
    assert step_status(rig, "eeg_focus") == "skipped"


def test_redoing_rest_or_everything_keeps_the_task_skipped() -> None:
    rig = Rig("darts")
    fail_twice(rig)
    rig.machine.calibration_simplified()
    rig.machine.calibration_retry("eeg")
    rig.tick(COUNTDOWN_S)
    assert rig.link.calls[-1] == ("calibrate", "eeg", "baseline")
    assert step_status(rig, "eeg_focus") == "skipped"
    rig.machine.calibration_retry("eeg_focus")
    assert step_status(rig, "eeg_focus") == "skipped"
    rig.machine.calibration_restart()
    assert step_status(rig, "eeg_focus") == "skipped"


def test_rest_and_muscle_cannot_be_skipped() -> None:
    rig = Rig("darts")
    fail_twice(rig)
    rig.machine.calibration_simplified()
    rig.machine.calibration_restart()
    go_live(rig)
    rig.tick()
    rig.machine.calibration_continue()
    assert isinstance(rig.state, Calibrating)


def test_retry_of_the_same_session_keeps_the_flag() -> None:
    rig = Rig("darts", Aborted("игра упала"), DARTS_DONE)
    fail_twice(rig)
    rig.machine.calibration_simplified()
    rig.machine.calibration_continue()
    rig.tick()
    assert isinstance(rig.state, TechnicalProblem)
    rig.machine.retry()
    rig.tick()
    go_live(rig, calibrated=("emg", "eeg"))
    rig.tick()
    assert step_status(rig, "eeg_focus") == "skipped"
    assert play(rig)["eeg_scale"] == "alpha"


def test_retry_of_the_same_session_keeps_the_failure_count() -> None:
    rig = Rig("darts", Aborted("игра упала"))
    to_focus(rig)
    fail_focus(rig)
    retry_focus(rig)
    rig.link.finish("eeg", "focus")
    rig.tick(1)
    rig.machine.calibration_continue()
    rig.tick()
    rig.machine.retry()
    rig.tick()
    go_live(rig, calibrated=("emg", "eeg"))
    rig.tick()
    rig.tick(COUNTDOWN_S)
    fail_focus(rig)
    assert can_simplify(rig)


def test_next_session_starts_from_scratch() -> None:
    rig = Rig("darts", DARTS_DONE, DARTS_DONE)
    fail_twice(rig)
    rig.machine.calibration_simplified()
    play(rig)
    rig.tick(60)
    assert isinstance(rig.state, Idle)
    to_focus(rig)
    fail_focus(rig)
    assert not can_simplify(rig)
    retry_focus(rig)
    rig.link.finish("eeg", "focus")
    rig.tick(1)
    assert "eeg_scale" not in play(rig)


def test_back_starts_a_new_session_without_the_flag() -> None:
    rig = Rig("darts")
    fail_twice(rig)
    rig.machine.calibration_simplified()
    rig.machine.back()
    rig.tick()
    rig.machine.confirm()
    rig.tick()
    go_live(rig)
    rig.tick()
    assert step_status(rig, "eeg_focus") == "pending"


def test_log_names_no_participant(caplog: pytest.LogCaptureFixture) -> None:
    rig = Rig("darts")
    fail_twice(rig)
    with caplog.at_level(logging.INFO, logger="neurotlon_launcher.machine"):
        rig.machine.calibration_simplified()
    assert "simplified EEG scale" in caplog.text
    assert "NT07" not in caplog.text


def machine_without_bridge(queue: ResultQueue, runner: FakeRunner) -> StationMachine:
    time = Time()
    return StationMachine(
        "darts",
        FakeApi(),
        queue,
        runner,
        clock=time.clock,
        monotonic=time.monotonic,
        new_session_id=Ids(),
        executor=SyncExecutor(),
    )


def test_flag_survives_a_launcher_restart(tmp_path: Path) -> None:
    rig = Rig("darts")
    fail_twice(rig)
    rig.machine.calibration_simplified()
    rig.machine.calibration_continue()
    active = rig.queue.active
    assert active is not None and active.eeg_scale == "alpha"
    outbox = Outbox(tmp_path / "outbox.db")
    outbox.set_active(active)
    stored = outbox.get_active()
    assert stored == active

    machine_without_bridge(outbox, FakeRunner()).recover(active, DARTS_DONE)
    assert outbox.pending()[0].payload["entries"][0]["eeg_scale"] == "alpha"
    outbox.close()

    queue, runner = FakeQueue(), FakeRunner(DARTS_DONE)
    crashed = machine_without_bridge(queue, runner)
    crashed.recover(active, Aborted("перезапуск"))
    crashed.retry()
    crashed.tick()  # без моста калибровки нет: сразу игра
    assert queue.active is not None and queue.active.eeg_scale == "alpha"
    crashed.tick()
    assert queue.items[0]["entries"][0]["eeg_scale"] == "alpha"


def test_active_session_without_the_flag_is_read(tmp_path: Path) -> None:
    outbox = Outbox(tmp_path / "outbox.db")
    outbox.set_active(ActiveSession(str(uuid.UUID(int=1)), "darts", 90, (("NT07", None),)))
    stored = outbox.get_active()
    assert stored is not None and stored.eeg_scale is None
    outbox.close()


def test_command_is_whitelisted() -> None:
    rig = Rig("darts")
    fail_twice(rig)
    station = Station(rig.machine, lambda: StationStatus(0, 0, True, ()))
    assert station.command("calibration_simplified", None)
    assert step_status(rig, "eeg_focus") == "skipped"
