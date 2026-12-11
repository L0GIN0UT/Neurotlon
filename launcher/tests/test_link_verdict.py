"""Отказ моста восстанавливать связь: что получает лаунчер."""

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
