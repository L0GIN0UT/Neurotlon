"""Просадка альфы при закрытых глазах: лобный всплеск отличает открытие глаз от просадки."""

import numpy as np
import pytest
from numpy.typing import NDArray

from neurotlon_bridge.config import ConfigError, parse_config
from neurotlon_bridge.devices.fakes import EEG_FS as FS
from neurotlon_bridge.devices.fakes import FakeClock, synthetic_eeg_uv
from neurotlon_bridge.processing.dip import DipGuard
from neurotlon_bridge.processing.eeg import EegProcessor
from neurotlon_bridge.processing.eyes import EyesConfig
from neurotlon_bridge.processing.frontal import BurstCheck, FrontalBurst
from neurotlon_bridge.processing.reaction import ScaleConfig
from neurotlon_contracts.eeg_blocks import BLOCK_S, PREP_S

CHUNK_S = 0.04
SLOT_S = PREP_S + BLOCK_S
STEP_S = 0.2
CHECK = BurstCheck(55.0, 0.9)


def frontal_uv(
    seconds: float, *, start: int = 0, burst: bool = False, anti: bool = False, amp_uv: float = 60.0
) -> NDArray[np.float64]:
    """(n, 2) Fp1 и Fp2: шум; с `burst` - волна 3 Гц на весь кусок, синфазная или противофазная."""
    n = round(seconds * FS)
    rng = np.random.default_rng(7 + start)
    out = rng.normal(0.0, 3.0, (n, 2))
    if burst:
        t = (np.arange(n) + start) / FS
        wave = amp_uv * np.sin(2 * np.pi * 3.0 * t)
        out[:, 0] += wave
        out[:, 1] += -wave if anti else wave
    return out


# --- лобный признак ---


def run_frontal(parts: list[NDArray[np.float64]]) -> bool | None:
    detector = FrontalBurst(FS, CHECK)
    for part in parts:
        detector.push(part)
    return detector.state()


def test_quiet_frontal_channels_are_not_a_burst() -> None:
    assert run_frontal([frontal_uv(3.0)]) is False


def test_in_phase_burst_is_detected() -> None:
    assert run_frontal([frontal_uv(3.0), frontal_uv(0.5, start=375, burst=True)]) is True


def test_small_wave_is_not_a_burst() -> None:
    parts = [frontal_uv(3.0), frontal_uv(0.5, start=375, burst=True, amp_uv=12.0)]
    assert run_frontal(parts) is False


def test_opposite_phase_wave_is_not_a_burst() -> None:
    parts = [frontal_uv(3.0), frontal_uv(0.5, start=375, burst=True, anti=True)]
    assert run_frontal(parts) is False


def test_missing_channels_or_gap_make_the_feature_unavailable() -> None:
    assert run_frontal([np.full((500, 2), np.nan)]) is None
    assert run_frontal([frontal_uv(3.0), np.full((10, 2), np.nan)]) is None


def test_feature_needs_warmup_after_start() -> None:
    assert run_frontal([frontal_uv(0.5, burst=True)]) is None


# --- сторож просадки ---


def guard(**kw: float) -> DipGuard:
    return DipGuard(ScaleConfig(**kw), STEP_S, 0.4)


def feed(g: DipGuard, quick: float, burst: bool | None, steps: int, closed: bool = True) -> str:
    verdict = "normal"
    for _ in range(steps):
        g.watch(quick, burst)
        verdict = g.judge(closed, quick)
    return verdict


def test_guard_holds_a_dip_without_a_burst_then_gives_up() -> None:
    g = guard()
    feed(g, 0.9, False, 10)
    assert feed(g, 0.2, False, 10) == "hold"  # 2 с
    assert g.held == pytest.approx(0.9)
    assert feed(g, 0.2, False, 5) == "open"  # 3 с набрались
    assert g.last_end is not None and g.last_end.expired


def test_guard_releases_when_a_burst_confirms_the_opening() -> None:
    g = guard()
    feed(g, 0.9, False, 10)
    assert feed(g, 0.2, True, 1) == "open"
    assert feed(g, 0.2, False, 5) == "open"  # всплеск не старше 1,5 с


def test_guard_ignores_an_old_burst() -> None:
    g = guard()
    feed(g, 0.9, True, 1)
    feed(g, 0.9, False, 10)  # 2 с
    assert feed(g, 0.2, False, 1) == "hold"


def test_guard_reports_a_dip_that_recovered() -> None:
    g = guard()
    feed(g, 0.9, False, 10)
    feed(g, 0.2, False, 8)
    feed(g, 0.9, False, 1)
    assert g.last_end is not None
    assert g.last_end.expired is False
    assert g.last_end.duration_s == pytest.approx(8 * STEP_S, abs=0.01)


def test_guard_switched_off_never_holds() -> None:
    g = guard(dip_hold_s=0.0)
    feed(g, 0.9, False, 10)
    assert feed(g, 0.1, False, 10) == "normal"


def test_without_frontal_data_only_short_dips_are_ignored() -> None:
    g = guard(dip_debounce_s=0.7)
    feed(g, 0.9, None, 10)
    assert feed(g, 0.2, None, 3) == "hold"  # 0,6 с
    assert feed(g, 0.2, None, 1) == "open"  # 0,8 с: считаем открытием


def test_without_frontal_data_and_debounce_nothing_changes() -> None:
    g = guard()
    feed(g, 0.9, None, 10)
    assert feed(g, 0.2, None, 10) == "normal"


def test_no_dip_when_eyes_are_not_closed() -> None:
    g = guard()
    assert feed(g, 0.1, False, 10, closed=False) == "normal"


# --- всё вместе на процессоре ---

OPEN_UV = 3.0
STRONG_UV = 12.0


class Rig:
    def __init__(self, scale: ScaleConfig | None = None) -> None:
        self.clock = FakeClock(100.0)
        self.proc = EegProcessor(EyesConfig(), FS, self.clock, None, scale)
        self.sent = 0
        self.closed_log: list[bool] = []
        self.value_log: list[float] = []
        self.marks: list[tuple[str, dict[str, float]]] = []
        self.proc.start_calibration()
        for closed in (False, True, False, True):
            self.feed(SLOT_S, closed, OPEN_UV if not closed else STRONG_UV, calibrating=True)
        assert self.proc.focused
        self.closed_log.clear()
        self.value_log.clear()

    def feed(
        self,
        seconds: float,
        closed: bool,
        alpha_uv: float,
        *,
        burst: bool = False,
        frontal: bool = True,
        calibrating: bool = False,
    ) -> None:
        chunk = round(CHUNK_S * FS)
        for _ in range(round(seconds / CHUNK_S)):
            data = synthetic_eeg_uv(CHUNK_S, closed, start=self.sent, alpha_uv=alpha_uv)
            fp = frontal_uv(CHUNK_S, start=self.sent, burst=burst) if frontal else None
            self.sent += chunk
            self.clock.advance(CHUNK_S)
            self.proc.push(data, fp)
            self.marks.extend((m.name, m.numbers) for m in self.proc.drain_marks())
            if not calibrating:
                reading = self.proc.reading()
                self.closed_log.append(bool(reading.eyes_closed))
                self.value_log.append(reading.value if reading.valid else float("nan"))

    def settle(self, seconds: float = 14.0) -> None:
        """Закрытые глаза с тихим лбом: значение и гейт устоялись."""
        self.feed(seconds, True, STRONG_UV)
        assert self.closed_log[-1]

    def open_after(self) -> float | None:
        """Через сколько секунд от начала лога `eyes_closed` снят; None - не снят."""
        for index, closed in enumerate(self.closed_log):
            if not closed:
                return index * CHUNK_S
        return None


def test_a_dip_without_a_frontal_burst_keeps_eyes_closed_and_the_value() -> None:
    rig = Rig()
    rig.settle()
    rig.closed_log.clear()
    rig.value_log.clear()
    rig.feed(2.0, True, OPEN_UV)  # альфа упала, глаза закрыты
    rig.feed(2.0, True, STRONG_UV)
    assert all(rig.closed_log)
    assert min(rig.value_log[int(1.0 / CHUNK_S) :]) > 0.7
    dips = [numbers for name, numbers in rig.marks if name == "dip_ignored"]
    assert len(dips) == 1 and dips[0]["duration_s"] >= 1.0 and dips[0]["expired"] == 0.0


def test_the_old_behaviour_opens_the_eyes_on_the_same_dip() -> None:
    rig = Rig(ScaleConfig(dip_hold_s=0.0))
    rig.settle()
    rig.closed_log.clear()
    rig.feed(2.0, True, OPEN_UV)
    assert not all(rig.closed_log)
    assert not [1 for name, _ in rig.marks if name == "dip_ignored"]


def test_a_long_dip_falls_honestly_after_the_hold() -> None:
    rig = Rig()
    rig.settle()
    rig.closed_log.clear()
    rig.value_log.clear()
    rig.feed(8.0, True, OPEN_UV)
    opened = rig.open_after()
    assert opened is not None and 3.0 <= opened <= 5.0
    assert rig.value_log[-1] < 0.2
    dips = [numbers for name, numbers in rig.marks if name == "dip_ignored"]
    assert dips and dips[-1]["expired"] == 1.0
    assert rig.value_log[int(2.0 / CHUNK_S)] > 0.7  # первые секунды значение держится


def test_a_real_opening_with_a_burst_is_as_fast_as_before() -> None:
    def latency(cfg: ScaleConfig) -> float:
        rig = Rig(cfg)
        rig.settle()
        rig.closed_log.clear()
        rig.feed(0.5, False, OPEN_UV, burst=True)
        rig.feed(4.0, False, OPEN_UV)
        found = rig.open_after()
        assert found is not None
        return found

    new, old = latency(ScaleConfig()), latency(ScaleConfig(dip_hold_s=0.0))
    assert new <= old + 0.2
    assert new <= 1.5


def test_without_frontal_channels_the_opening_is_late_only_by_the_debounce_if_set() -> None:
    def latency(cfg: ScaleConfig) -> float:
        rig = Rig(cfg)
        rig.settle()
        rig.closed_log.clear()
        rig.feed(4.0, False, OPEN_UV, frontal=False)
        found = rig.open_after()
        assert found is not None
        return found

    old = latency(ScaleConfig(dip_hold_s=0.0))
    assert latency(ScaleConfig()) == pytest.approx(old)  # по умолчанию выдержки нет
    late = latency(ScaleConfig(dip_debounce_s=0.7))
    assert 0.0 < late - old <= 0.7 + 0.3


# --- настройки ---


def test_dip_settings_come_from_the_eeg_scale_section() -> None:
    config = parse_config({"eeg_scale": {"dip_hold_s": 0, "burst_uv": 70}})
    assert config.eeg_scale.dip_hold_s == 0
    assert config.eeg_scale.burst_uv == 70


@pytest.mark.parametrize(
    "bad",
    [{"dip_hold_s": -1}, {"burst_uv": 0}, {"burst_corr": 2}, {"dip_start": 0}, {"dip_start": 1.5}],
)
def test_bad_dip_settings_are_rejected(bad: dict[str, float]) -> None:
    with pytest.raises(ConfigError):
        parse_config({"eeg_scale": bad})
