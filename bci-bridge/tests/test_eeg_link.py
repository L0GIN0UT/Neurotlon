"""Связь BrainBit: доля доставки по номерам и по часам, расписание по часам, самовосстановление.

Дефект стенда (0.7.1): BrainBit доходил наполовину (~125 из 250 отсчётов в секунду), мост этого не
видел, блоки калибровки по 15 с длились ~29 с по часам, отсчёт на экране шёл медленнее секунд.
"""

import time
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest

from neurotlon_bridge.config import BridgeConfig, parse_config
from neurotlon_bridge.devices.fakes import FakeBackend, FakeClock, FakeRawSensor, brainbit_rows
from neurotlon_bridge.devices.recovery import LinkRecovery, RecoveryConfig
from neurotlon_bridge.devices.sdk_sensor import SdkSensor
from neurotlon_bridge.hardware_source import HardwareSource
from neurotlon_bridge.processing.alpha import AlphaConfig, AlphaEngine
from neurotlon_bridge.processing.link import (
    EegLink,
    FlatDetector,
    Gap,
    LinkConfig,
    Samples,
    link_reason,
)
from neurotlon_bridge.recording import FileRecorder
from neurotlon_bridge.source import CalibrationRefused, LinkStatus
from neurotlon_contracts.eeg_blocks import BLOCK_S, BLOCKS, PREP_S
from neurotlon_contracts.sensor_devices import DeviceRef

FS = 250
BATCH = 10  # отсчётов в пачке колбэка: 40 мс
TOTAL_S = len(BLOCKS) * (BLOCK_S + PREP_S)

Keep = Callable[[int], bool]


def everything(_index: int) -> bool:
    return True


def runs(kept: int, lost: int) -> Keep:
    """Потери кусками: `kept` пачек доходят, `lost` пропадают (как на стенде)."""
    return lambda index: index % (kept + lost) < kept


def wait_idle(sensor: SdkSensor) -> None:
    thread = sensor._connect_thread
    if thread is not None:
        thread.join(timeout=5)


class Eeg:
    def __init__(self, recorder: FileRecorder | None = None, **link: float) -> None:
        self.raw = FakeRawSensor("brainbit", "BB-1")
        self.clock = FakeClock(10.0)
        devices = {"eeg": DeviceRef(serial="BB-1"), "emg": DeviceRef(serial="CA-1")}
        config = BridgeConfig(devices=devices, link=LinkConfig(**link))  # type: ignore[arg-type]
        self.backend = FakeBackend([self.raw, FakeRawSensor("callibri", "CA-1")])
        self.src = HardwareSource(
            "darts",
            config,
            self.backend,
            self.clock,
            threaded=False,
            recorder=recorder,
        )
        self.src.start()
        deadline = time.monotonic() + 3
        while self.src.state("eeg") != "connected" and time.monotonic() < deadline:
            time.sleep(0.01)
        self.sent = 0  # отсчётов «датчик» уже снял, в том числе потерянных
        self.batches = 0

    @property
    def sensor(self) -> SdkSensor:
        return self.src._channels["eeg"].sensor

    def run(self, seconds: float, keep: Keep = everything, numbered: bool = True) -> None:
        for _ in range(round(seconds * FS / BATCH)):
            self.clock.advance(BATCH / FS)
            if keep(self.batches):
                rows = brainbit_rows(self.sent, BATCH)
                first = self.sent // 2  # пакеты BrainBit по два отсчёта, номер 11-битный
                packets = [((first + i) % 2048, 2) for i in range(BATCH // 2)]
                marks = packets if numbered else None
                self.raw.emit_samples(rows, marks)
            self.sent += BATCH
            self.batches += 1
            self.src.step()
            wait_idle(self.sensor)

    def silence(self, seconds: float) -> None:
        self.run(seconds, lambda _i: False)

    def progress(self) -> float:
        status = self.src.calibration_status("eeg")
        assert status is not None
        return status.progress


def test_half_delivery_in_runs_is_seen_by_numbers_and_refuses_calibration() -> None:
    rig = Eeg()
    rig.run(7.0, runs(5, 5))  # до самовосстановления: оно начинается через 8 с плохой связи
    status = rig.src.link("eeg")
    assert status is not None and status.quality == "bad"
    assert status.delivery == pytest.approx(0.5, abs=0.06)
    with pytest.raises(CalibrationRefused, match=r"Плохая связь с датчиком ЭЭГ: доходит \d+ %"):
        rig.src.start_blocks("attention")


def test_half_delivery_without_numbers_is_seen_by_the_clock() -> None:
    rig = Eeg()
    rig.run(9.0, runs(5, 5), numbered=False)  # по часам «bad» виден через 3 с
    status = rig.src.link("eeg")
    assert status is not None and status.quality == "bad"
    assert status.delivery == pytest.approx(0.5, abs=0.06)


def test_link_going_bad_stops_running_calibration_with_a_clear_reason() -> None:
    rig = Eeg()
    rig.run(3.0)
    rig.src.start_blocks("attention")
    rig.run(10.0, runs(5, 5))
    status = rig.src.calibration_status("eeg")
    assert status is not None and status.status == "failed"
    assert status.reason is not None and "Плохая связь с датчиком ЭЭГ" in status.reason


def test_blocks_follow_the_clock_through_losses_and_silence() -> None:
    """Раньше отсчёт шёл по числу пришедших отсчётов: при потерях блоки растягивались."""
    rig = Eeg()
    rig.run(3.0)
    rig.src.start_blocks("attention")
    rig.run(10.0, runs(9, 1))  # 10 % пропадает кусками по 40 мс: связь ещё годится
    rig.silence(2.0)  # поток встал и пошёл
    rig.run(10.0)
    assert rig.progress() == pytest.approx(22.0 / TOTAL_S, abs=0.4 / TOTAL_S)
    rig.run(TOTAL_S - 22.0 + 0.2)
    status = rig.src.calibration_status("eeg")
    assert status is not None and status.status != "running"  # шаг кончился вовремя


def test_full_link_is_ok_and_fills_nothing() -> None:
    rig = Eeg()
    rig.run(12.0)
    status = rig.src.link("eeg")
    assert status is not None and status.quality == "ok"
    assert rig.src._channels["eeg"]._link.filled == 0  # type: ignore[attr-defined]


def test_recorder_writes_eeg_packet_numbers_and_keeps_one_file(tmp_path: Path) -> None:
    recorder = FileRecorder(tmp_path, threaded=False)
    rig = Eeg(recorder)
    rig.run(6.0, runs(5, 5))
    recorder.close()
    folder = next(tmp_path.iterdir())
    header = (folder / "eeg.csv").read_text(encoding="utf-8").splitlines()[0]
    assert header.endswith(",pack")
    assert len(list(folder.glob("eeg_*.bdf"))) == 1  # потери заполнены, а не «разрывы» по 2 с


# --- самовосстановление ---


def test_bad_delivery_restarts_stream_then_reconnects_then_recovers() -> None:
    rig = Eeg()
    rig.run(3.0)
    starts = rig.raw.start_calls
    rig.run(14.0, runs(5, 5))  # 5 с до «bad», ещё 8 с - перезапуск потока
    assert rig.raw.stop_calls >= 1 and rig.raw.start_calls > starts
    assert rig.src.link("eeg") == LinkStatus("recovering", rig.src.link("eeg").delivery)  # type: ignore[union-attr]
    assert link_reason(LinkStatus("recovering"), "ЭЭГ") == "Восстанавливаем связь с датчиком ЭЭГ…"
    opens = len(rig.backend.open_calls)
    rig.run(30.0, runs(5, 5))  # перезапуск не помог: переподключение только этого датчика
    assert len(rig.backend.open_calls) > opens
    rig.run(12.0)
    status = rig.src.link("eeg")
    assert status is not None and status.quality == "ok"


def test_recovery_gives_up_after_the_limit_and_resets_after_good_link() -> None:
    clock = FakeClock()
    policy = LinkRecovery(RecoveryConfig(max_attempts=2, pause_s=1.0), clock)
    actions = []
    for _ in range(600):
        clock.advance(0.1)
        found = policy.update(True, False, 0.0)
        if found is not None:
            actions.append(found.action)
    assert actions == ["restart", "reconnect"] and policy.exhausted
    for _ in range(310):
        clock.advance(0.1)
        policy.update(True, True, 0.0)
    assert policy.attempts == 0 and not policy.exhausted


def test_silent_sensor_is_restarted_without_volunteer() -> None:
    clock = FakeClock()
    policy = LinkRecovery(RecoveryConfig(), clock)
    clock.advance(1.0)
    assert policy.update(True, True, 3.0) is None
    policy.update(True, True, 4.5)
    clock.advance(4.1)
    found = policy.update(True, True, 8.6)
    assert found is not None and found.action == "restart" and found.why == "silence"


def test_recovery_can_be_switched_off_in_settings() -> None:
    config = parse_config({"recovery": {"enabled": False, "bad_hold_s": 5.0}})
    assert config.recovery == RecoveryConfig(enabled=False, bad_hold_s=5.0)


# --- чистые части ---


def test_link_fills_short_losses_and_marks_long_ones_as_gaps() -> None:
    clock = FakeClock()
    link = EegLink(LinkConfig(), clock, FS)
    rows = np.array(brainbit_rows(0, 30))
    clock.advance(0.04)
    link.ingest(rows[:10], [(i, 1) for i in range(10)], clock())
    clock.advance(0.04)
    short = link.ingest(rows[12:20], [(i, 1) for i in range(12, 20)], clock())
    assert [type(p) for p in short] == [Samples] and len(short[0].data) == 10  # type: ignore[union-attr]
    clock.advance(0.2)
    long = link.ingest(rows[29:30], [(29, 1)], clock())
    assert isinstance(long[0], Gap) and long[0].samples == 9


def test_stuck_packet_numbers_fall_back_to_the_clock_and_keep_samples() -> None:
    clock = FakeClock()
    link = EegLink(LinkConfig(), clock, FS)
    kept = 0
    for _ in range(40):
        clock.advance(0.04)
        pieces = link.ingest(np.array(brainbit_rows(0, BATCH)), [(0, BATCH)], clock())
        kept += sum(len(p.data) for p in pieces if isinstance(p, Samples))
    assert not link.numbered and kept == 40 * BATCH


def test_rail_state_does_not_blink_at_the_threshold() -> None:
    """Запись 160406: насыщение около 60 % окна мигало flat/ok каждые несколько секунд."""
    detector = FlatDetector(LinkConfig())
    rng = np.random.default_rng(0)
    seen = []
    for second in range(20):
        share = 0.65 if second % 2 == 0 else 0.5  # то выше порога, то чуть ниже
        for _ in range(10):
            block = rng.normal(5000, 2000, 100)
            block[: int(share * 100)] = 12603.8
            detector.push(block, 1000)
            seen.append(detector.fault)
    assert set(seen[20:]) == {"rail"}
    assert link_reason(LinkStatus("rail")) is not None
    assert "пересох" in (link_reason(LinkStatus("rail")) or "")


def test_heavy_losses_fail_blocks_with_a_link_reason() -> None:
    now = [0.0]
    engine = AlphaEngine(AlphaConfig(), FS, lambda: now[0])
    engine.start_blocks("attention")
    rng = np.random.default_rng(0)
    step = 0
    while engine.blocks_status().status == "running":
        now[0] += BATCH / FS
        if step % 3 == 0:
            engine.gap(BATCH)
        else:
            engine.push(rng.normal(0.25, 1e-5, (BATCH, 4)))
        step += 1
    status = engine.blocks_status()
    assert status.status == "failed" and status.reason is not None
    assert "связь с датчиком ЭЭГ" in status.reason
    assert now[0] == pytest.approx(TOTAL_S, abs=0.1)  # по часам, пустые отсчёты в счёте
