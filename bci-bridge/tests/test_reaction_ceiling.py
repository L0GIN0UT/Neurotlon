"""Потолок значения ЭЭГ по силе реакции, его снятие временем, откат и защита по бете."""

import importlib.util
import math
import sys
from pathlib import Path

import pytest

from neurotlon_bridge.config import ConfigError, parse_config
from neurotlon_bridge.devices.fakes import EEG_FS as FS
from neurotlon_bridge.devices.fakes import FakeClock, synthetic_eeg_uv
from neurotlon_bridge.processing.eeg import EegProcessor
from neurotlon_bridge.processing.eyes import EyesConfig
from neurotlon_bridge.processing.reaction import CeilingRelease, ScaleConfig, base_ceiling
from neurotlon_contracts.eeg_blocks import BLOCK_S, PREP_S

CHUNK_S = 0.04
SLOT_S = PREP_S + BLOCK_S
STRONG_UV = 12.0  # Δ около 0,9
WEAK_UV = 4.7  # Δ около 0,3
OPEN_UV = 3.0


class Rig:
    def __init__(self, scale: ScaleConfig | None = None) -> None:
        self.clock = FakeClock(100.0)
        self.proc = EegProcessor(EyesConfig(), FS, self.clock, None, scale)
        self.sent = 0
        self.alpha = {False: OPEN_UV, True: STRONG_UV}

    def feed(
        self, seconds: float, closed: bool, alpha_uv: float | None = None, beta_uv: float = 0.0
    ) -> None:
        chunk = round(CHUNK_S * FS)
        amplitude = self.alpha[closed] if alpha_uv is None else alpha_uv
        for _ in range(round(seconds / CHUNK_S)):
            data = synthetic_eeg_uv(
                CHUNK_S, closed, start=self.sent, alpha_uv=amplitude, beta_uv=beta_uv
            )
            self.sent += chunk
            self.clock.advance(CHUNK_S)
            self.proc.push(data)

    def calibrate(self, closed_uv: float, beta_uv: float = 0.0) -> None:
        self.alpha[True] = closed_uv
        self.proc.start_calibration()
        for closed in (False, True, False, True):
            self.feed(SLOT_S, closed, beta_uv=beta_uv if closed else 0.0)

    def value(self) -> float:
        reading = self.proc.reading()
        assert reading.valid
        return reading.value


def reaction_of(rig: Rig) -> float:
    scale = rig.proc.export_scale()
    assert scale is not None and scale.accepted
    return scale.high - scale.low


# --- формулы ---


@pytest.mark.parametrize(
    ("delta", "expected"),
    [(1.2, 1.0), (0.8, 1.0), (0.5, 0.885), (0.2, 0.77), (0.0, 0.77), (-1.0, 0.77)],
)
def test_ceiling_is_linear_between_the_weak_and_the_strong_reaction(
    delta: float, expected: float
) -> None:
    assert base_ceiling(delta, ScaleConfig()) == pytest.approx(expected)


def test_the_weakest_ceiling_matches_the_radius_of_the_research() -> None:
    # радиус круга линеен по значению: 0,3969 * (1 - N) + 0,080 * N при N = 0,77 даёт 0,153
    radius = 0.3608 * 1.1 * (1 - 0.77) + 0.080 * 0.77
    assert radius == pytest.approx(0.153, abs=0.001)


def test_release_lifts_the_ceiling_smoothly_to_one() -> None:
    release = CeilingRelease(ScaleConfig(), 0.2)
    assert release.ceiling == pytest.approx(0.77)
    for _ in range(30):  # 6 с
        assert not release.update(0.9, True, 0.2)
    assert release.ceiling == pytest.approx(0.885)
    freed = [release.update(0.9, True, 0.2) for _ in range(31)]
    assert freed.count(True) == 1  # момент снятия сообщается один раз
    assert release.ceiling == 1.0


def test_release_only_counts_steady_closed_eyes() -> None:
    release = CeilingRelease(ScaleConfig(), 0.2)
    for _ in range(100):
        release.update(0.7, True, 0.2)  # закрыты, но значение ниже 0,8
        release.update(0.95, False, 0.2)  # значение высокое, но глаза открыты
    assert release.held_s == 0.0 and release.ceiling == pytest.approx(0.77)


def test_reached_ceiling_stays_while_open_and_restarts_with_the_next_closing() -> None:
    release = CeilingRelease(ScaleConfig(), 0.2)
    for _ in range(40):
        release.update(0.9, True, 0.2)
    reached = release.ceiling
    release.update(0.1, False, 0.2)
    assert release.ceiling == reached
    release.update(0.9, True, 0.2)
    assert release.ceiling < reached


def test_strong_reaction_has_no_ceiling_to_release() -> None:
    release = CeilingRelease(ScaleConfig(), 1.2)
    assert release.ceiling == 1.0
    assert not release.update(0.9, True, 100.0)


def test_scale_without_measured_reaction_has_no_ceiling() -> None:
    assert CeilingRelease(ScaleConfig(), None).ceiling == 1.0


@pytest.mark.parametrize("cfg", [ScaleConfig(delta_ref=0.0), ScaleConfig(release_s=0.0)])
def test_zero_reference_or_zero_release_switches_the_ceiling_off(cfg: ScaleConfig) -> None:
    assert not cfg.enabled and cfg.beta_check == 0.0
    release = CeilingRelease(cfg, 0.2)
    assert release.ceiling == 1.0 and base_ceiling(0.0, cfg) == 1.0


@pytest.mark.parametrize(
    "kwargs",
    [
        {"delta_lo": 0.9},
        {"ceiling_min": 0.0},
        {"ceiling_min": 1.5},
        {"release_s": -1.0},
        {"release_level": 0.0},
        {"mean_s": -1.0},
        {"delta_ref": math.nan},
    ],
)
def test_bad_numbers_are_refused(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        ScaleConfig(**kwargs)


# --- в процессоре ---


def test_strong_reaction_reaches_one_as_before() -> None:
    rig = Rig()
    rig.calibrate(STRONG_UV)
    assert reaction_of(rig) > 0.8
    rig.feed(4, True)
    assert rig.value() > 0.95


def test_weak_reaction_is_capped_and_then_released_by_the_closed_eyes() -> None:
    rig = Rig()
    rig.calibrate(WEAK_UV)
    delta = reaction_of(rig)
    assert 0.2 < delta < 0.8
    ceiling = base_ceiling(delta, ScaleConfig())
    rig.feed(3, True, alpha_uv=WEAK_UV * 3)  # личное значение у единицы
    assert rig.proc.reading().eyes_closed is True
    early = rig.value()
    # потолок снимается плавно: за 3 с закрытых глаз он поднялся не больше чем на четверть пути
    assert ceiling - 0.01 <= early <= ceiling + (1 - ceiling) * 0.3
    rig.feed(6, True, alpha_uv=WEAK_UV * 3)
    middle = rig.value()
    assert early < middle < 0.97
    rig.feed(12, True, alpha_uv=WEAK_UV * 3)
    assert rig.value() > 0.97


def test_weak_reaction_does_not_get_the_ceiling_without_the_hold() -> None:
    rig = Rig()
    rig.calibrate(WEAK_UV)
    ceiling = base_ceiling(reaction_of(rig), ScaleConfig())
    for _ in range(5):  # короткие закрытия: каждое начинает отсчёт заново
        rig.feed(3, True, alpha_uv=WEAK_UV * 3)
        rig.feed(3, False)
    rig.feed(3, True, alpha_uv=WEAK_UV * 3)
    assert rig.value() <= ceiling + (1 - ceiling) * 0.3


def test_eyes_closed_follows_the_personal_value_not_the_capped_one() -> None:
    rig = Rig()
    rig.calibrate(WEAK_UV)
    rig.feed(3, True, alpha_uv=WEAK_UV * 3)
    assert rig.proc.reading().eyes_closed is True
    rig.feed(3, False)
    assert rig.proc.reading().eyes_closed is False


@pytest.mark.parametrize("cfg", [ScaleConfig(delta_ref=0.0), ScaleConfig(release_s=0.0)])
def test_switched_off_the_weak_reaction_reaches_one_at_once(cfg: ScaleConfig) -> None:
    rig = Rig(cfg)
    rig.calibrate(WEAK_UV)
    rig.feed(4, True, alpha_uv=WEAK_UV * 3)
    assert rig.value() > 0.95


def test_the_weak_scale_is_restored_with_its_ceiling() -> None:
    rig = Rig()
    rig.calibrate(WEAK_UV)
    scale = rig.proc.export_scale()
    assert scale is not None
    other = Rig()
    other.proc.restore_scale(scale)
    other.feed(5, True, alpha_uv=WEAK_UV * 3)
    assert other.value() < 0.9


def test_the_simplified_scale_has_no_ceiling() -> None:
    rig = Rig()
    rig.calibrate(OPEN_UV)  # разницы нет: упрощённая шкала
    status = rig.proc.status()
    assert status is not None and status.fallback and status.reaction is None
    rig.feed(4, True, alpha_uv=30.0)
    assert rig.value() == 1.0


def test_accepted_calibration_reports_the_reaction_and_marks_the_numbers() -> None:
    rig = Rig()
    rig.calibrate(WEAK_UV)
    status = rig.proc.status()
    assert status is not None and status.status == "done"
    assert status.reaction == pytest.approx(reaction_of(rig))
    result = next(m for m in rig.proc.drain_marks() if m.name == "blocks_result")
    assert result.numbers["reaction"] == pytest.approx(status.reaction)
    assert 0.77 <= result.numbers["ceiling"] < 1.0
    assert "beta_rise" in result.numbers


def test_the_release_moment_goes_to_the_marks(caplog: pytest.LogCaptureFixture) -> None:
    rig = Rig()
    rig.calibrate(WEAK_UV)
    rig.proc.drain_marks()
    with caplog.at_level("INFO"):
        rig.feed(20, True, alpha_uv=WEAK_UV * 3)
    released = [m for m in rig.proc.drain_marks() if m.name == "ceiling_release"]
    assert len(released) == 1
    assert released[0].numbers["held_s"] == pytest.approx(12.0, abs=0.5)
    assert "потолок ЭЭГ снят" in caplog.text


def test_the_value_is_the_mean_over_a_second_and_lags_the_median_after_a_jump() -> None:
    def after_jump(cfg: ScaleConfig) -> float:
        rig = Rig(cfg)
        rig.calibrate(STRONG_UV)
        rig.feed(3, False)
        rig.feed(0.8, True)
        return rig.value()

    assert after_jump(ScaleConfig()) < after_jump(ScaleConfig(mean_s=0.0))


# --- защита по бете ---


def test_neck_tension_in_the_closed_blocks_refuses_the_calibration() -> None:
    rig = Rig()
    rig.calibrate(STRONG_UV, beta_uv=8.0)
    status = rig.proc.status()
    assert status is not None and status.status == "failed"
    assert status.reason is not None and "шея" in status.reason
    assert status.reaction is None and status.fallback  # запасная шкала по открытым глазам
    assert not rig.proc.focused


def test_the_beta_check_can_be_loosened_or_switched_off() -> None:
    for cfg in (ScaleConfig(beta_rise_max=3.0), ScaleConfig(delta_ref=0.0)):
        rig = Rig(cfg)
        rig.calibrate(STRONG_UV, beta_uv=8.0)
        status = rig.proc.status()
        assert status is not None and status.status == "done"


def test_a_calm_calibration_passes_the_beta_check() -> None:
    rig = Rig()
    rig.calibrate(STRONG_UV)
    status = rig.proc.status()
    assert status is not None and status.status == "done"
    result = next(m for m in rig.proc.drain_marks() if m.name == "blocks_result")
    assert abs(result.numbers["beta_rise"]) < 0.2


# --- настройки ---


def test_section_overrides_numbers() -> None:
    config = parse_config({"eeg_scale": {"delta_ref": 0, "release_s": 15}})
    assert (config.eeg_scale.delta_ref, config.eeg_scale.release_s) == (0.0, 15.0)
    assert not config.eeg_scale.enabled


def test_old_keys_of_the_section_are_ignored_not_fatal() -> None:
    config = parse_config({"eeg_scale": {"window_s": 3, "release_s": 9}})
    assert config.eeg_scale.release_s == 9.0


def test_wrong_number_in_the_section_is_a_config_error() -> None:
    with pytest.raises(ConfigError):
        parse_config({"eeg_scale": {"delta_lo": 2.0}})


# --- записи участника 1 (только чтение, в репозитории их нет) ---

TOOL = Path(__file__).parents[1] / "tools" / "eeg_offline.py"
RECORDINGS = sorted(Path.home().glob("EEG-Lab/recordings/*glaza-otkryty-zakryty*ivan"))


@pytest.mark.skipif(not RECORDINGS, reason="записей EEG-Lab нет")
@pytest.mark.parametrize("folder", RECORDINGS)
def test_recordings_of_participant_one_have_the_ceiling_of_one(folder: Path) -> None:
    spec = importlib.util.spec_from_file_location("eeg_offline", TOOL)
    assert spec is not None and spec.loader is not None
    eeg_offline = importlib.util.module_from_spec(spec)
    sys.modules["eeg_offline"] = eeg_offline  # dataclass ищет свой модуль здесь
    spec.loader.exec_module(eeg_offline)
    rec = eeg_offline.load(folder)
    found = eeg_offline.calibrate(rec, EyesConfig())
    assert found.scale is not None and found.failure is None
    delta = found.scale.high - found.scale.low
    assert base_ceiling(delta, ScaleConfig()) == 1.0
    assert found.beta_rise < ScaleConfig().beta_rise_max / 2
