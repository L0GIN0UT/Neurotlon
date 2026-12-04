"""Запасная шкала ЭЭГ: разрешается волонтёром, когда все круги калибровки кончились без
подтверждения."""

from __future__ import annotations

import logging
import uuid
from pathlib import Path

import pytest

from neurotlon_contracts.eeg_blocks import ROUNDS_MAX
from neurotlon_launcher.calibration import (
    BLOCKS_GRACE_S,
    BLOCKS_TOTAL_S,
    COUNTDOWN_S,
    ROUNDS_EXHAUSTED,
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

FEATURES = ("calibration_state", "eeg_blocks", "eeg_rounds")
DARTS_DONE = Finished((GameEntry("NT07", "completed", 4),))
REASON = "нет разницы между покоем и задачей"


def go_live(rig: Rig, calibrated: tuple[str, ...] = (), focused: tuple[str, ...] = ()) -> None:
    rig.link.go_live(
        DARTS_STATES, calibrated=calibrated, eeg_method="alpha", features=FEATURES, focused=focused
    )


def to_eeg(rig: Rig) -> None:
    """ЭМГ пройдена, «Начать» нажато, блоки ушли в мост."""
    rig.to_calibrating()
    go_live(rig)
    rig.tick()
    rig.tick(COUNTDOWN_S)
    rig.link.finish("emg", "cycle")
    rig.tick(1)
    rig.machine.calibration_begin()
    assert rig.link.calls[-1] == ("calibrate", "eeg", "blocks")


def fail_blocks(rig: Rig, *, fallback: bool = True, verdict: str | None = "weak") -> None:
    """Круг дошёл до конца без подтверждения; `verdict=None` - прерван."""
    rig.link.running("eeg", "blocks", 0.9, segment=4, phase="task")
    rig.link.fail_blocks(REASON, fallback=fallback, verdict=verdict, auc=0.6)
    rig.tick(1)


def retry_eeg(rig: Rig) -> None:
    rig.machine.calibration_retry("eeg")


def next_round(rig: Rig) -> None:
    """«Продолжить» на паузе между кругами."""
    rig.machine.calibration_begin()


def rounds(rig: Rig, count: int, *, fallback: bool = True) -> None:
    """`count` кругов без подтверждения, начиная с уже идущего."""
    for number in range(count):
        if number:
            next_round(rig)
        fail_blocks(rig, fallback=fallback)


def exhaust(rig: Rig, *, fallback: bool = True) -> None:
    to_eeg(rig)
    rounds(rig, ROUNDS_MAX, fallback=fallback)


def counted(rig: Rig) -> int:
    return len(rig.machine._eeg.rounds)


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


@pytest.mark.parametrize("count", [1, 2, 3])
def test_not_offered_before_the_limit(count: int) -> None:
    rig = Rig("darts")
    to_eeg(rig)
    rounds(rig, count)
    assert not can_simplify(rig) and counted(rig) == count
    assert step_status(rig, "eeg") == "pending"
    rig.machine.calibration_simplified()
    assert step_status(rig, "eeg") == "pending"


def test_not_offered_without_a_spare_scale_and_a_new_series_can_start() -> None:
    rig = Rig("darts")
    exhaust(rig, fallback=False)
    assert not can_simplify(rig) and step_status(rig, "eeg") == "failed"
    retry_eeg(rig)
    assert counted(rig) == 0 and step_status(rig, "eeg") == "running"
    assert rig.link.rounds[-1] == (1, False)


def test_the_limit_offers_the_spare_scale_and_the_result_is_marked() -> None:
    rig = Rig("darts", DARTS_DONE)
    exhaust(rig)
    assert can_simplify(rig)
    screen = state_view(rig.machine)
    assert screen["steps"][1]["exhausted"] and screen["steps"][1]["reason_text"] == ROUNDS_EXHAUSTED
    calls = list(rig.link.calls)
    retry_eeg(rig)  # пятого круга нет
    assert rig.link.calls == calls and counted(rig) == ROUNDS_MAX
    rig.machine.calibration_simplified()
    assert step_status(rig, "eeg") == "skipped"
    screen = rig.machine.calibration_screen()
    assert screen is not None and screen.run.ready and screen.run.stage == "review"
    assert not can_simplify(rig)
    rig.tick(COUNTDOWN_S * 2)
    assert rig.link.calls == calls  # ни блоков, ни `reset`
    assert play(rig) == {
        "participant_code": "NT07",
        "outcome": "completed",
        "points": 4,
        "eeg_scale": "alpha",
    }
    assert "aim_speed" not in str(rig.runner.requests[0])  # по запасной шкале прицел обычный


def test_session_with_a_confirmed_calibration_has_no_mark() -> None:
    rig = Rig("darts", DARTS_DONE)
    to_eeg(rig)
    rounds(rig, 2)
    next_round(rig)
    rig.link.finish("eeg", "blocks")
    rig.tick(1)
    assert "eeg_scale" not in play(rig)


def test_failures_other_than_a_finished_round_do_not_count() -> None:
    rig = Rig("darts")
    to_eeg(rig)
    rig.tick(10)  # мост не прислал ничего: «нет данных»
    assert step_status(rig, "eeg") == "failed"
    retry_eeg(rig)
    rig.link.running("eeg", "blocks", 0.5)
    rig.tick(BLOCKS_TOTAL_S + BLOCKS_GRACE_S + 1)  # мост не уложился в расписание
    assert step_status(rig, "eeg") == "failed"
    retry_eeg(rig)
    fail_blocks(rig, verdict=None)  # прерван мостом
    retry_eeg(rig)
    fail_blocks(rig, verdict="link")  # дошло слишком мало данных
    retry_eeg(rig)
    rig.link.drop()  # обрыв связи
    rig.tick()
    go_live(rig, calibrated=("emg", "eeg"))
    rig.tick()
    assert step_status(rig, "eeg") == "failed"
    assert counted(rig) == 0 and rig.link.rounds[-1] == (1, False)


def test_round_after_a_lost_sensor_does_not_count() -> None:
    rig = Rig("darts")
    to_eeg(rig)
    rig.link.states["eeg"] = "disconnected"
    rig.tick(1)
    rig.link.states["eeg"] = "connected"
    fail_blocks(rig)
    assert counted(rig) == 0 and step_status(rig, "eeg") == "failed"


@pytest.mark.parametrize("reason", ["метод не умеет blocks", "внутренняя ошибка"])
def test_refusal_without_running_does_not_count(reason: str) -> None:
    rig = Rig("darts")
    to_eeg(rig)
    rig.link.fail("eeg", "blocks", reason)  # мост отказал сразу: блоки не шли
    rig.tick(1)
    assert step_status(rig, "eeg") == "failed"
    assert counted(rig) == 0


def test_not_offered_while_the_bridge_holds_a_task_scale() -> None:
    rig = Rig("darts")
    to_eeg(rig)
    rig.link.finish("eeg", "blocks")
    rig.tick(1)
    rig.link.states["eeg"] = "disconnected"
    retry_eeg(rig)
    rig.tick()
    rig.tick(SENSOR_WAIT_S)  # повтор не дошёл до моста: прежняя шкала задачи цела
    assert step_status(rig, "eeg") == "failed"
    assert "eeg" in rig.link.focused
    assert not can_simplify(rig)
    rig.machine.calibration_simplified()
    assert step_status(rig, "eeg") == "failed"


def test_calibrating_again_after_success_starts_a_new_series() -> None:
    rig = Rig("darts")
    to_eeg(rig)
    rounds(rig, 1)
    next_round(rig)
    rig.link.finish("eeg", "blocks")
    rig.tick(1)
    retry_eeg(rig)
    assert counted(rig) == 0 and rig.link.rounds[-1] == (1, False)
    assert rig.link.dot_speeds["eeg"] == 0.48


def test_restart_between_rounds_keeps_the_counted_ones() -> None:
    rig = Rig("darts")
    to_eeg(rig)
    rounds(rig, 2)
    rig.machine.calibration_restart()
    assert counted(rig) == 2


def test_skipped_eeg_cannot_be_retried_and_restart_runs_it_again() -> None:
    rig = Rig("darts")
    exhaust(rig)
    rig.machine.calibration_simplified()
    calls = list(rig.link.calls)
    retry_eeg(rig)
    assert step_status(rig, "eeg") == "skipped" and rig.link.calls == calls
    rig.machine.calibration_restart()  # всё стёрто: запасной шкалы у моста больше нет
    assert step_status(rig, "eeg") == "pending" and counted(rig) == 0


def test_muscle_cannot_be_skipped() -> None:
    rig = Rig("darts")
    exhaust(rig)
    rig.machine.calibration_simplified()
    rig.machine.calibration_restart()
    go_live(rig)
    rig.tick()
    rig.machine.calibration_continue()
    assert isinstance(rig.state, Calibrating)


def test_retry_of_the_same_session_keeps_the_flag() -> None:
    rig = Rig("darts", Aborted("игра упала"), DARTS_DONE)
    exhaust(rig)
    rig.machine.calibration_simplified()
    rig.machine.calibration_continue()
    rig.tick()
    assert isinstance(rig.state, TechnicalProblem)
    rig.machine.retry()
    rig.tick()
    go_live(rig, calibrated=("emg", "eeg"))
    rig.tick()
    assert step_status(rig, "eeg") == "skipped"
    assert play(rig)["eeg_scale"] == "alpha"


def test_next_session_starts_from_scratch() -> None:
    rig = Rig("darts", DARTS_DONE, DARTS_DONE)
    exhaust(rig)
    rig.machine.calibration_simplified()
    play(rig)
    rig.tick(60)
    assert isinstance(rig.state, Idle)
    to_eeg(rig)
    fail_blocks(rig)
    assert not can_simplify(rig) and counted(rig) == 1
    next_round(rig)
    rig.link.finish("eeg", "blocks")
    rig.tick(1)
    assert "eeg_scale" not in play(rig)


def test_back_starts_a_new_session_without_the_flag() -> None:
    rig = Rig("darts")
    exhaust(rig)
    rig.machine.calibration_simplified()
    rig.machine.back()
    rig.tick()
    rig.machine.confirm()
    rig.tick()
    go_live(rig)
    rig.tick()
    assert step_status(rig, "eeg") == "pending"


def test_log_names_no_participant(caplog: pytest.LogCaptureFixture) -> None:
    rig = Rig("darts")
    exhaust(rig)
    with caplog.at_level(logging.INFO, logger="neurotlon_launcher.machine"):
        rig.machine.calibration_simplified()
    assert "fallback EEG scale" in caplog.text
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
    exhaust(rig)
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
    exhaust(rig)
    station = Station(rig.machine, lambda: StationStatus(0, 0, True, ()))
    assert station.command("calibration_simplified", None)
    assert step_status(rig, "eeg") == "skipped"
