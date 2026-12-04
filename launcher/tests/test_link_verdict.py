"""Отказ моста восстанавливать связь и скорость точки: что лаунчер получает и что отправляет."""

import json

import pytest

from neurotlon_launcher.bridge_link import SignalQuality, parse_quality
from neurotlon_launcher.calibration import (
    LINK_GAVE_UP,
    CalibrationRun,
    PlanStep,
    late_reason,
    station_plan,
)
from neurotlon_launcher.snapshot import _sensor_view
from neurotlon_launcher.testing import FakeLink

from .test_eeg_blocks import machine_to_intro
from .test_machine_calibration import Rig

STEP = PlanStep("eeg", "blocks", ("eeg",), 72.0)


def test_gave_up_flag_is_read_from_the_sensor_message() -> None:
    assert parse_quality({"quality": "bad", "gave_up": True}) == SignalQuality("bad", None, True)
    assert parse_quality({"quality": "bad", "delivery": 0.5}) == SignalQuality("bad", 0.5)


def test_late_eeg_step_tells_to_power_cycle_the_sensor() -> None:
    reason = late_reason(STEP, SignalQuality("recovering", None, True))
    assert reason == LINK_GAVE_UP
    assert reason == "Связь с датчиком не восстановилась: выключите и включите датчик"


def test_calibration_screen_gets_the_verdict_only_for_the_lost_sensor() -> None:
    fake = FakeLink()
    fake.go_live({"emg": "connected", "eeg": "disconnected"})
    fake.quality = {"eeg": SignalQuality("bad", None, True)}
    run = CalibrationRun(station_plan("darts", ("eeg", "emg")))
    run.update(fake.view(), 0.0)
    shown = {s.signal: _sensor_view(s) for s in run.view(fake.view()).sensors}
    assert shown["eeg"]["gave_up"] is True
    assert "gave_up" not in shown["emg"]


@pytest.mark.parametrize(("task", "sent"), [("attention", 0.48), ("count", None)])
def test_blocks_command_carries_the_dot_speed_of_the_moving_dot(
    task: str, sent: float | None
) -> None:
    rig = Rig("darts", eeg_task=task, dot_speed="very_fast")
    machine_to_intro(rig)
    rig.machine.calibration_begin()
    assert rig.link.tasks["eeg"] == task
    assert rig.link.dot_speeds["eeg"] == sent


def test_socket_link_writes_the_dot_speed_into_the_calibrate_line() -> None:
    from neurotlon_launcher.bridge_link import SocketBridgeLink

    sent: list[bytes] = []

    class Sock:
        def sendall(self, data: bytes) -> None:
            sent.append(data)

        def shutdown(self, how: int) -> None:
            pass

        def close(self) -> None:
            pass

    bridge = SocketBridgeLink("127.0.0.1", 1, reconnect_s=60)
    try:
        bridge._sock = Sock()  # type: ignore[assignment]
        assert bridge.calibrate("eeg", "blocks", "attention", 0.816, 2, True)
        assert bridge.calibrate("emg", "cycle")
    finally:
        bridge.close()
    first = json.loads(sent[0])
    assert (first["dot_speed"], first["round"], first["verify"]) == (0.816, 2, True)
    assert "dot_speed" not in json.loads(sent[1])
