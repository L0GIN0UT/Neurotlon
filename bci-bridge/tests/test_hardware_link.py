"""Мост на подделке Callibri с номерами пакетов: потери, негодная связь, плоский сигнал."""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import pytest

from neurotlon_bridge.config import BridgeConfig, ConfigError, parse_config
from neurotlon_bridge.devices.base import PACKET_MODULUS
from neurotlon_bridge.devices.fakes import FakeBackend, FakeClock, FakeRawSensor
from neurotlon_bridge.hardware_source import HardwareSource
from neurotlon_bridge.processing.emg import EmgConfig
from neurotlon_bridge.processing.link import LinkConfig
from neurotlon_bridge.source import BurstEvent, CalibrationRefused, LinkStatus, StrikeEvent
from neurotlon_contracts.sensor_devices import DeviceRef

FAST_EMG = EmgConfig(
    settle_s=0.0,
    calib_rest_s=2.0,
    calib_contractions=1,
    calib_contraction_s=1.0,
    calib_pause_s=0.5,
)
REST = 3.0
STRONG = 100.0
SIZE = 9

Keep = Callable[[int], bool]


def everything(_index: int) -> bool:
    return True


def share(part: float, seed: int = 3) -> Keep:
    rng = np.random.default_rng(seed)
    return lambda _index: bool(rng.random() < part)


@dataclass
class Rig:
    link: LinkConfig = field(default_factory=LinkConfig)

    def __post_init__(self) -> None:
        self.raw = FakeRawSensor("callibri", "CA-1")
        self.clock = FakeClock(10.0)
        config = BridgeConfig(
            devices={"emg": DeviceRef(serial="CA-1")}, emg=FAST_EMG, link=self.link
        )
        self.src = HardwareSource(
            "football",
            config,
            FakeBackend([self.raw]),
            self.clock,
            threaded=False,
            signals=("emg",),
        )
        self.rng = np.random.default_rng(7)
        self.index = 0  # сколько пакетов «датчик» уже отправил, в том числе потерянные
        self.src.start()
        deadline = time.monotonic() + 3
        while self.src.state("emg") != "connected" and time.monotonic() < deadline:
            time.sleep(0.01)
        self.bursts: list[BurstEvent] = []
        self.strikes: list[StrikeEvent] = []

    def run(self, seconds: float, sigma: float, keep: Keep = everything) -> None:
        for _ in range(round(seconds / (SIZE / 1000))):
            samples = self.rng.normal(0, sigma, SIZE) * 1e-6
            self.clock.advance(SIZE / 1000)
            if keep(self.index):
                number = (65400 + self.index) % PACKET_MODULUS[
                    "callibri"
                ]  # по дороге оборот счётчика
                self.raw.emit_samples([[v] for v in samples.tolist()], [(number, SIZE)])
            self.index += 1
            self.src.step()
            self.strikes += self.src.drain_strikes("emg")
            self.bursts += self.src.drain_bursts("emg")

    def calibrate(self) -> None:
        self.run(0.5, REST)
        self.src.start_calibration("emg", "rest")
        self.run(2.2, REST)
        self.src.start_calibration("emg", "contract")
        self.run(1.0, STRONG)
        self.run(0.7, REST)
        assert self.src.is_calibrated("emg")
        self.run(1.0, REST)
        self.bursts.clear()
        self.strikes.clear()

    def throws(self, count: int, keep: Keep = everything) -> tuple[float, list[float], list[float]]:
        start = self.clock()
        for _ in range(count):
            self.run(1.0, STRONG, keep)
            self.run(1.5, REST, keep)
        return (
            start,
            [b.t_s - start for b in self.bursts],
            [s.force for s in self.strikes],
        )


def test_rare_short_losses_do_not_move_or_weaken_bursts() -> None:
    clean, lossy = Rig(), Rig()
    clean.calibrate()
    lossy.calibrate()
    _, times, forces = clean.throws(4)
    _, lost_times, lost_forces = lossy.throws(4, lambda i: i % 37 not in (0, 1))
    assert len(times) == 4
    assert lost_times == pytest.approx(times, abs=0.05)
    assert lost_forces == pytest.approx(forces, abs=0.12)
    assert lossy.src.link("emg").quality == "ok"  # type: ignore[union-attr]
    assert lossy.src.read(0)["emg"].valid


def test_half_delivery_makes_the_level_unusable_and_gives_no_bursts() -> None:
    rig = Rig()
    rig.calibrate()
    rig.run(7.0, REST, share(0.48))
    status = rig.src.link("emg")
    assert status is not None and status.quality == "bad"
    assert status.delivery == pytest.approx(0.48, abs=0.07)
    rig.throws(4, share(0.48))
    assert rig.bursts == [] and rig.strikes == []
    reading = rig.src.read(0)["emg"]
    assert not reading.valid and reading.reason == "artifact"
    assert rig.src.is_calibrated("emg")  # прежняя шкала цела


def test_link_recovers_and_bursts_return() -> None:
    rig = Rig()
    rig.calibrate()
    rig.run(7.0, REST, share(0.5))
    rig.run(8.0, REST)
    assert rig.src.link("emg").quality == "ok"  # type: ignore[union-attr]
    rig.bursts.clear()
    rig.throws(2)
    assert len(rig.bursts) == 2


def test_calibration_is_interrupted_by_a_bad_link_and_the_scale_is_not_kept() -> None:
    rig = Rig()
    rig.run(1.0, REST)
    rig.src.start_calibration("emg", "cycle")
    rig.run(3.0, REST)
    rig.run(20.0, STRONG, share(0.5))
    status = rig.src.calibration_status("emg")
    assert status is not None and status.status == "failed"
    assert status.reason is not None
    assert status.reason.startswith("Плохая связь с датчиком ЭМГ: доходит ")
    assert not rig.src.is_calibrated("emg")
    with pytest.raises(CalibrationRefused, match="Плохая связь"):
        rig.src.start_calibration("emg", "cycle")


def test_switched_off_blocking_only_warns() -> None:
    rig = Rig(LinkConfig(block_on_bad=False))
    rig.calibrate()
    rig.run(7.0, REST, share(0.5))
    assert rig.src.link("emg").quality == "bad"  # type: ignore[union-attr]
    assert rig.src.read(0)["emg"].valid
    rig.src.start_calibration("emg", "rest")
    rig.run(2.5, REST, share(0.5))
    status = rig.src.calibration_status("emg")
    assert status is not None and status.status == "done"


def test_long_loss_cancels_the_pending_strike() -> None:
    rig = Rig()
    rig.calibrate()
    onset = rig.index
    lost = range(onset + 30, onset + 60)  # через 0,27 с после начала, на 0,27 с
    rig.run(1.0, STRONG, lambda i: i not in lost)
    assert len(rig.bursts) <= 1
    assert rig.strikes == []


def test_flat_signal_is_reported_and_blocks(caplog: pytest.LogCaptureFixture) -> None:
    rig = Rig()
    rig.calibrate()
    with caplog.at_level(logging.WARNING):
        for _ in range(250):
            rig.clock.advance(0.009)
            rig.raw.emit_samples([[-0.0126041682]] * SIZE, [(rig.index, SIZE)])
            rig.index += 1
            rig.src.step()
    status = rig.src.link("emg")
    assert status is not None and status.quality == "flat"
    reading = rig.src.read(0)["emg"]
    assert not reading.valid and reading.reason == "no_contact"
    assert "Сигнал ЭМГ плоский" in caplog.text
    with pytest.raises(CalibrationRefused, match="плоский"):
        rig.src.start_calibration("emg", "cycle")


def test_reconnect_forgets_the_link_history() -> None:
    rig = Rig()
    rig.run(7.0, REST, share(0.5))
    rig.raw.emit_state(False)
    rig.src.step()
    assert rig.src.link("emg") == LinkStatus("recovering")  # прежней доли доставки нет
    rig.raw.emit_state(True)
    rig.index = 0
    rig.run(0.2, REST)
    assert rig.src.link("emg").quality == "ok"  # type: ignore[union-attr]


def test_link_section_of_the_config() -> None:
    config = parse_config({"link": {"block_on_bad": False, "warn_share": 0.95}})
    assert config.link.block_on_bad is False and config.link.warn_share == 0.95
    assert parse_config({}).link.block_on_bad is True
    with pytest.raises(ConfigError, match="true или false"):
        parse_config({"link": {"block_on_bad": 1}})
    with pytest.raises(ConfigError):
        parse_config({"link": {"window_s": True}})
