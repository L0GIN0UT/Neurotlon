"""Самовосстановление после потери датчика: попытки, отказ с понятным текстом, редкие повторы.

Дефект стенда (04.12.2026): после перезапуска потока датчик ЭЭГ пропал со связи, и мост 38 минут
не делал и не писал ничего: SDK пометил датчик «вне зоны», объект остался занят, переподключения
не начинал никто, а самовосстановление считало, что этим занят `SdkSensor`.
"""

import itertools
import logging
import threading
import time
from functools import partial
from pathlib import Path

import pytest

from neurotlon_bridge import protocol
from neurotlon_bridge.config import BridgeConfig
from neurotlon_bridge.devices.fakes import FakeBackend, FakeClock, FakeRawSensor, brainbit_rows
from neurotlon_bridge.devices.recovery import LinkRecovery, RecoveryConfig
from neurotlon_bridge.devices.sdk_sensor import SdkSensor
from neurotlon_bridge.hardware_source import HardwareSource
from neurotlon_bridge.processing.link import GAVE_UP_REASON, link_reason
from neurotlon_bridge.recording import FileRecorder
from neurotlon_bridge.server import BridgeServer, _Tracking
from neurotlon_bridge.source import CalibrationRefused, LinkStatus
from neurotlon_contracts.sensor_devices import DeviceRef

TEXT = "Связь с датчиком не восстановилась: выключите и включите датчик"
BATCH = 10


def wait_idle(sensor: SdkSensor) -> None:
    thread = sensor._connect_thread
    if thread is not None:
        thread.join(timeout=5)


class Stand:
    def __init__(self, recorder: FileRecorder | None = None) -> None:
        self.eeg = FakeRawSensor("brainbit", "BB-1")
        self.emg = FakeRawSensor("callibri", "CA-1")
        self.clock = FakeClock(10.0)
        devices = {"eeg": DeviceRef(serial="BB-1"), "emg": DeviceRef(serial="CA-1")}
        self.backend = FakeBackend([self.eeg, self.emg])
        self.src = HardwareSource(
            "darts",
            BridgeConfig(devices=devices),
            self.backend,
            self.clock,
            threaded=False,
            recorder=recorder,
        )
        self.src.start()
        deadline = time.monotonic() + 3
        while self.src.state("eeg") != "connected" and time.monotonic() < deadline:
            time.sleep(0.01)
        self.sent = 0

    @property
    def sensor(self) -> SdkSensor:
        return self.src._channels["eeg"].sensor

    def run(self, seconds: float, data: bool = True, step_s: float = BATCH / 250) -> None:
        for _ in range(round(seconds / step_s)):
            self.clock.advance(step_s)
            if data and self.sensor.state == "connected":
                count = round(step_s * 250)
                packets = [((self.sent + i) // 2 % 2048, 2) for i in range(0, count, 2)]
                self.eeg.emit_samples(brainbit_rows(self.sent, count), packets)
                self.sent += count
            self.src.step()
            wait_idle(self.sensor)

    def vanish(self) -> None:
        """Датчик выключили или унесли: SDK сообщает «вне зоны», поиск его не находит."""
        self.eeg.emit_state(False)
        del self.backend.sensors["BB-1"]

    def attempts(self) -> int:
        return self.backend.open_calls.count("BB-1")


def hold(gate: threading.Event) -> None:
    gate.wait(10)


def messages(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if "датчик eeg" in r.getMessage()]


def test_sensor_reported_out_of_range_is_reconnected(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    rig = Stand()
    rig.run(3.0)
    before = rig.attempts()
    rig.eeg.emit_state(False)  # SDK: вне зоны, обратно он сам не сообщит
    rig.run(3.0, data=False, step_s=0.2)
    assert rig.attempts() == before  # несколько секунд ждём, что SDK вернёт его сам
    status = rig.src.link("eeg")
    assert status is not None and status.quality == "recovering" and not status.gave_up
    rig.run(10.0)
    assert rig.attempts() > before and rig.src.state("eeg") == "connected"
    status = rig.src.link("eeg")
    assert status is not None and status.quality == "ok"
    text = "\n".join(messages(caplog))
    assert "связь с датчиком пропала" in text
    assert "переподключаем датчик, попытка 1" in text
    assert "связь восстановлена" in text


def test_lost_sensor_gives_up_loudly_and_keeps_retrying(
    caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    caplog.set_level(logging.INFO)
    recorder = FileRecorder(tmp_path, threaded=False)
    rig = Stand(recorder)
    rig.run(3.0)
    rig.vanish()
    rig.run(200.0, data=False, step_s=0.5)
    status = rig.src.link("eeg")
    assert status is not None and status.gave_up
    assert link_reason(status, "ЭЭГ") == TEXT == GAVE_UP_REASON
    with pytest.raises(CalibrationRefused, match=TEXT):
        rig.src.start_blocks("attention")
    text = messages(caplog)
    assert [m for m in text if TEXT in m]
    for number in range(1, 5):
        assert any(f"попытка {number}" in m for m in text)
    caplog.clear()
    rig.run(190.0, data=False, step_s=0.5)  # редкие повторы: раз в минуту, не тишина
    slow = [m for m in messages(caplog) if "медленный повтор" in m]
    assert 2 <= len(slow) <= 4
    assert not any(TEXT in m for m in messages(caplog))  # отказ объявляется один раз
    recorder.drain()
    events = (next(tmp_path.iterdir()) / "events.csv").read_text(encoding="utf-8")
    assert ",recovery,eeg,,lost," in events and ",recovery,eeg,,gave_up," in events
    # датчик включили снова: следующий повтор его находит, сообщение снимается
    rig.backend.sensors["BB-1"] = rig.eeg
    rig.run(75.0, step_s=0.2)
    status = rig.src.link("eeg")
    assert rig.src.state("eeg") == "connected"
    assert status is not None and status.quality == "ok" and not status.gave_up
    assert any("связь восстановлена" in m for m in messages(caplog))


def test_silent_connected_sensor_also_ends_with_the_message() -> None:
    rig = Stand()
    rig.run(3.0)
    rig.run(250.0, data=False, step_s=0.5)  # на связи, но отсчётов нет и после переподключений
    status = rig.src.link("eeg")
    assert status is not None and status.gave_up


def test_never_connected_sensor_is_left_to_the_startup_search() -> None:
    policy = LinkRecovery(RecoveryConfig(), clock := FakeClock())
    for _ in range(600):
        clock.advance(0.5)
        assert policy.update(False, True, 0.0) is None
    assert not policy.lost and not policy.gave_up


def test_policy_retries_slowly_after_giving_up() -> None:
    policy = LinkRecovery(RecoveryConfig(slow_pause_s=60.0), clock := FakeClock())
    policy.update(True, True, 0.0)
    found: list[tuple[float, str]] = []
    for _ in range(1000):
        clock.advance(0.5)
        decision = policy.update(False, True, 0.0)
        if decision is not None:
            found.append((clock(), decision.action))
    assert {action for _, action in found} == {"reconnect"}
    assert policy.gave_up and len(found) >= 8
    gaps = [b[0] - a[0] for a, b in itertools.pairwise(found[4:])]
    assert gaps and all(g == pytest.approx(60.0, abs=1.0) for g in gaps)


def test_stuck_sdk_command_does_not_stop_the_processing_thread() -> None:
    """На стенде перезапуск потока ждал SDK 6 с, и всё это время поток канала стоял."""
    raw = FakeRawSensor("brainbit", "BB-1")
    clock = FakeClock(10.0)
    sensor = SdkSensor("BB-1", "brainbit", FakeBackend([raw]), clock)
    sensor.connect()
    gate = threading.Event()
    raw.on_start = partial(hold, gate)
    try:
        assert sensor.restart_stream()
        clock.advance(5.0)  # тишина: `poll` хотел бы повторить StartSignal
        started = time.monotonic()
        assert sensor.poll() is False
        assert time.monotonic() - started < 1.0
    finally:
        gate.set()
        wait_idle(sensor)
        sensor.close()


def test_hanging_start_signal_from_poll_does_not_hold_the_caller() -> None:
    raw = FakeRawSensor("brainbit", "BB-1")
    clock = FakeClock(10.0)
    sensor = SdkSensor("BB-1", "brainbit", FakeBackend([raw]), clock)
    sensor.connect()
    gate = threading.Event()
    raw.on_start = partial(hold, gate)
    try:
        clock.advance(5.0)
        started = time.monotonic()
        assert sensor.poll() is False
        assert time.monotonic() - started < 2.0
        assert not sensor.reconnect()  # команда ещё идёт
    finally:
        gate.set()
        wait_idle(sensor)
        sensor.close()


def test_sensor_message_carries_the_gave_up_flag() -> None:
    rig = Stand()
    rig.run(3.0)
    server = BridgeServer(rig.src)
    tracking = _Tracking(states={}, calibrations={})
    server._sensor_messages(tracking, 0.0)
    rig.vanish()
    rig.run(200.0, data=False, step_s=0.5)
    sent = [protocol.decode(m) for m in server._sensor_messages(tracking, 100.0)]
    eeg = next(m for m in sent if isinstance(m, protocol.Sensor) and m.signal == "eeg")
    assert eeg.gave_up and eeg.state != "connected"
    assert protocol.to_dict(eeg)["gave_up"] is True
    assert "gave_up" not in protocol.to_dict(protocol.Sensor("eeg", "connected"))
    assert link_reason(LinkStatus("bad", None, True)) == TEXT
