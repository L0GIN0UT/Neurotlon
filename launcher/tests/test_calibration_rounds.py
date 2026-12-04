"""Круги калибровки ЭЭГ в лаунчере: что уходит мосту, паузы, номер круга и `aim_speed` игре."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

from neurotlon_launcher.calibration import COUNTDOWN_S
from neurotlon_launcher.game import Aborted, Finished, GameEntry
from neurotlon_launcher.outbox import ActiveSession, Outbox
from neurotlon_launcher.snapshot import state_view

from .test_machine_calibration import DARTS_STATES, Rig

FEATURES = ("calibration_state", "eeg_blocks", "eeg_rounds")
DONE = Finished((GameEntry("NT07", "completed", 4),))


def to_first_round(rig: Rig) -> None:
    rig.to_calibrating()
    rig.link.go_live(DARTS_STATES, eeg_method="alpha", features=FEATURES)
    rig.tick()
    rig.tick(COUNTDOWN_S)
    rig.link.finish("emg", "cycle")
    rig.tick(1)
    rig.machine.calibration_begin()


def end_round(rig: Rig, verdict: str, auc: float | None = None, reason: str = "x") -> None:
    rig.link.running("eeg", "blocks", 0.9, segment=4, phase="task")
    if verdict == "confirmed":
        rig.link.finish("eeg", "blocks")
    else:
        rig.link.fail_blocks(reason, fallback=True, verdict=verdict, auc=auc)
    rig.tick(1)


def eeg(rig: Rig) -> dict[str, Any]:
    step: dict[str, Any] = state_view(rig.machine)["steps"][1]
    return step


def sent(rig: Rig) -> tuple[int | None, bool, float | None]:
    number, verify = rig.link.rounds[-1]
    return number, verify, rig.link.dot_speeds["eeg"]


def aim_of_the_game(rig: Rig) -> object:
    rig.machine.calibration_continue()
    rules = rig.runner.requests[-1].rules or {}
    return rules.get("aim_speed")


def test_the_first_round_goes_out_at_the_start_speed() -> None:
    rig = Rig("darts")
    to_first_round(rig)
    assert sent(rig) == (1, False, 0.48)
    step = eeg(rig)
    assert (step["round"], step["rounds_total"], step["dot_speed"]) == (1, 4, 0.48)
    assert step["pause"] is None


def test_a_good_round_pauses_before_the_verification_at_the_same_speed() -> None:
    rig = Rig("darts", DONE)
    to_first_round(rig)
    end_round(rig, "candidate", 0.76)
    view = state_view(rig.machine)
    assert (view["stage"], view["ready"], view["current"]) == ("pause", False, "eeg")
    assert (eeg(rig)["pause"], eeg(rig)["round"], eeg(rig)["status"]) == ("verify", 2, "pending")
    calls = len(rig.link.calls)
    rig.tick(600)  # без «Продолжить» ничего не уходит и ничего не истекает
    assert len(rig.link.calls) == calls and state_view(rig.machine)["stage"] == "pause"
    rig.machine.calibration_begin()
    assert sent(rig) == (2, True, 0.48)
    end_round(rig, "confirmed")
    assert state_view(rig.machine)["ready"]
    assert aim_of_the_game(rig) is None  # на «очень быстрой» прицел обычный


def test_weak_rounds_speed_the_dot_up_and_the_game_gets_the_aim_speed() -> None:
    rig = Rig("darts", DONE)
    to_first_round(rig)
    end_round(rig, "weak", 0.52)
    assert (eeg(rig)["pause"], eeg(rig)["dot_speed"]) == ("faster", 0.816)
    rig.machine.calibration_begin()
    assert sent(rig) == (2, False, 0.816)
    end_round(rig, "weak", 0.66)
    rig.machine.calibration_begin()
    assert sent(rig) == (3, False, 0.8976)
    end_round(rig, "candidate", 0.74)
    rig.machine.calibration_begin()
    assert sent(rig) == (4, True, 0.8976)
    end_round(rig, "confirmed")
    assert aim_of_the_game(rig) == pytest.approx(1.435, abs=1e-3)


def test_a_spoiled_round_keeps_the_speed_and_names_the_reason() -> None:
    rig = Rig("darts")
    to_first_round(rig)
    end_round(rig, "disturbed", reason="много помех")
    assert (eeg(rig)["pause"], eeg(rig)["pause_reason"], eeg(rig)["dot_speed"]) == (
        "disturbed",
        "много помех",
        0.48,
    )


def test_counting_has_rounds_without_speed() -> None:
    rig = Rig("darts", DONE, eeg_task="count")
    to_first_round(rig)
    assert sent(rig) == (1, False, None)
    end_round(rig, "weak", 0.52)
    assert eeg(rig)["pause"] == "again"
    rig.machine.calibration_begin()
    assert sent(rig) == (2, False, None) and eeg(rig)["count_start"] is None
    rig.link.running("eeg", "blocks", 0.3, segment=2, phase="task")
    assert eeg(rig)["count_start"] == 90  # следующая пара чисел
    end_round(rig, "candidate", 0.8)
    rig.machine.calibration_begin()
    end_round(rig, "confirmed")
    assert aim_of_the_game(rig) is None


def test_a_calm_start_is_kept_and_does_not_slow_the_aim() -> None:
    rig = Rig("darts", DONE, dot_speed="calm")
    to_first_round(rig)
    assert sent(rig) == (1, False, 0.16)
    end_round(rig, "candidate", 0.8)
    rig.machine.calibration_begin()
    end_round(rig, "confirmed")
    assert aim_of_the_game(rig) is None


def test_the_aim_speed_survives_a_repeated_game_and_a_launcher_restart(tmp_path: Path) -> None:
    rig = Rig("darts", Aborted("игра упала"), DONE)
    to_first_round(rig)
    end_round(rig, "weak", 0.4)
    rig.machine.calibration_begin()
    end_round(rig, "candidate", 0.8)
    rig.machine.calibration_begin()
    end_round(rig, "confirmed")
    first = aim_of_the_game(rig)
    assert first == pytest.approx(1.35, abs=1e-3)
    active = rig.queue.active
    assert active is not None and active.eeg_speed == pytest.approx(0.816)
    outbox = Outbox(tmp_path / "outbox.db")
    outbox.set_active(active)
    assert outbox.get_active() == active
    outbox.close()
    rig.tick()
    rig.machine.retry()
    rig.tick()
    rig.link.go_live(DARTS_STATES, ("emg", "eeg"), "alpha", FEATURES, ("eeg",))
    rig.tick()
    assert aim_of_the_game(rig) == first


def test_an_old_active_session_is_read(tmp_path: Path) -> None:
    outbox = Outbox(tmp_path / "outbox.db")
    outbox.set_active(ActiveSession("00000000-0000-0000-0000-000000000001", "darts", 90, ()))
    found = outbox.get_active()
    assert found is not None and found.eeg_speed is None
    outbox.close()


def test_every_round_goes_to_the_log_without_the_participant(
    caplog: pytest.LogCaptureFixture,
) -> None:
    rig = Rig("darts")
    to_first_round(rig)
    with caplog.at_level(logging.INFO, logger="neurotlon_launcher.calibration"):
        end_round(rig, "weak", 0.52)
    assert "круг ЭЭГ 1" in caplog.text and "AUC 0.52" in caplog.text
    assert "search, скорость 0.816" in caplog.text
    assert "NT07" not in caplog.text
