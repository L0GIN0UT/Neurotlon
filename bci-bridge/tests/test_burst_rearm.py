"""Рывок относительно фонового напряжения: повторный бросок при остаточном напряжении без ложных
срабатываний на удержании, медленном нарастании и шуме покоя. Детектор один у дартса и футбола."""

import numpy as np
import pytest

from neurotlon_bridge.processing.burst import BurstConfig, BurstDetector, BurstHit, StrikeHit
from neurotlon_bridge.processing.emg import EmgConfig, EmgProcessor

STEP_MS = 20.0
QUIET = 60
HOLD_JITTER = 0.08
FIVE_MINUTES = 15_000  # точек по 20 мс
REST_SIGMA = 3.0
STRONG_SIGMA = 100.0


def run(levels: list[float], **over: float) -> tuple[list[BurstHit], list[StrikeHit]]:
    detector = BurstDetector(BurstConfig(**over), STEP_MS)  # type: ignore[arg-type]
    hits = detector.push(levels)
    return hits, detector.take_strikes()


def jittered(level: float, points: int, amp: float, seed: int = 1) -> list[float]:
    noise = np.random.default_rng(seed).uniform(-amp, amp, points)
    return [float(v) for v in np.clip(level + noise, 0.0, 1.0)]


def ramp(start: float, stop: float, seconds: float) -> list[float]:
    return [float(v) for v in np.linspace(start, stop, round(seconds * 1000 / STEP_MS))]


def throws(residual: float, peak: float, count: int, rest_points: int = 40) -> list[float]:
    """Бросок из покоя и повторные рывки, между которыми мышца осталась напряжённой."""
    levels = [0.02] * QUIET
    for i in range(count):
        levels += [peak] * 20 + jittered(residual, rest_points, 0.03, seed=i)
    return levels


# --- повторный рывок при остаточном напряжении ---


@pytest.mark.parametrize("residual", [0.2, 0.25, 0.3, 0.35, 0.4])
@pytest.mark.parametrize("peak", [0.85, 1.0])
def test_every_jerk_over_residual_tension_counts(residual: float, peak: float) -> None:
    hits, strikes = run(throws(residual, peak, count=5))
    assert len(hits) == 5
    assert [s.force for s in strikes] == pytest.approx([peak] * 5)


@pytest.mark.parametrize(("peak", "count"), [(0.65, 4), (0.55, 1)])
def test_jerk_over_residual_needs_the_background_rise(peak: float, count: int) -> None:
    """Над остаточным напряжением 0,2 нужен прирост `background_rise` (0,4) над фоном."""
    assert len(run(throws(0.2, peak, count=4))[0]) == count


def test_weak_jerks_from_calm_still_count() -> None:
    assert len(run(throws(0.02, 0.33, count=4))[0]) == 4


def test_first_jerk_counts_even_if_the_muscle_never_relaxed() -> None:
    hits, strikes = run(jittered(0.3, 80, 0.03) + [0.8] * 30)
    assert len(hits) == len(strikes) == 1


def test_force_is_the_share_of_the_maximum_and_not_the_rise() -> None:
    _, strikes = run(throws(0.3, 0.75, count=2))
    assert [s.force for s in strikes] == pytest.approx([0.75, 0.75])


def test_short_pause_with_deep_relaxation_gives_two_events() -> None:
    levels = [0.0] * QUIET + [1.0] * 25 + [0.0] * 15 + [1.0] * 25
    assert len(run(levels)[0]) == 2


def test_drop_shorter_than_rearm_time_does_not_rearm() -> None:
    levels = [0.0] * QUIET + [1.0] * 25 + [0.3] * 3 + [1.0] * 25
    assert len(run(levels)[0]) == 1


def test_shallow_drop_does_not_rearm() -> None:
    levels = [0.0] * QUIET + [0.7] * 25 + [0.55] * 40 + [1.0] * 25
    assert len(run(levels)[0]) == 1
    assert len(run(levels, rearm_drop=0.1)[0]) == 2


def test_drop_before_min_interval_is_remembered() -> None:
    levels = [0.0] * QUIET + [1.0] * 5 + [0.2] * 8 + [0.5] * 40 + [1.0] * 20
    assert len(run(levels)[0]) == 2
    assert len(run(levels, rearm_ms=2000.0)[0]) == 1


def test_background_thresholds_are_configurable() -> None:
    levels = throws(0.4, 0.75, count=3)
    assert len(run(levels)[0]) == 1
    assert len(run(levels, background_rise=0.3)[0]) == 3


# --- удержание ---


@pytest.mark.parametrize("level", [0.35, 0.45, 0.6, 0.75, 0.9, 1.0])
@pytest.mark.parametrize("seed", range(3))
def test_held_tension_with_jitter_gives_no_second_event(level: float, seed: int) -> None:
    levels = [0.0] * QUIET + [level] * 10 + jittered(level, 3000, HOLD_JITTER, seed)
    assert len(run(levels)[0]) == 1


@pytest.mark.parametrize("period", [8, 13, 25, 60])
def test_held_tension_with_slow_wobble_gives_no_second_event(period: int) -> None:
    wobble = [0.8 + HOLD_JITTER * float(np.sin(2 * np.pi * i / period)) for i in range(3000)]
    assert len(run([0.0] * QUIET + wobble)[0]) == 1


def test_overshoot_followed_by_a_lower_plateau_gives_one_event() -> None:
    levels = [0.0] * QUIET + [1.0] * 10 + jittered(0.55, 1000, HOLD_JITTER)
    assert len(run(levels)[0]) == 1


@pytest.mark.parametrize("level", [0.25, 0.4, 0.8])
def test_start_while_holding_gives_nothing(level: float) -> None:
    assert run(jittered(level, 3000, HOLD_JITTER))[0] == []


# --- медленное нарастание ---


@pytest.mark.parametrize("seconds", [1.0, 1.5, 3.0])
@pytest.mark.parametrize("start", [0.0, 0.2, 0.35])
@pytest.mark.parametrize("seed", range(3))
def test_slow_rise_over_background_gives_nothing(seconds: float, start: float, seed: int) -> None:
    noise = np.random.default_rng(seed).uniform(-0.02, 0.02, round(seconds * 50))
    climb = [float(v + n) for v, n in zip(ramp(start, 0.98, seconds), noise, strict=True)]
    assert run(jittered(start, 80, 0.02) + climb + [0.98] * 50)[0] == []


def test_slow_rise_after_a_throw_gives_nothing() -> None:
    levels = throws(0.3, 0.9, count=1) + ramp(0.3, 1.0, 1.0) + [1.0] * 50
    assert len(run(levels)[0]) == 1


# --- покой ---


def rest_levels(kind: str, seed: int) -> list[float]:
    rng = np.random.default_rng(seed)
    if kind == "uniform":
        return [float(v) for v in rng.uniform(0.0, 0.2, FIVE_MINUTES)]
    if kind == "residual":
        return [float(v) for v in rng.uniform(0.2, 0.4, FIVE_MINUTES)]
    base = np.convolve(np.abs(rng.normal(0.0, 0.08, FIVE_MINUTES + 4)), np.ones(5) / 5, "valid")
    for start in rng.choice(np.arange(0, FIVE_MINUTES - 2, 40), 150, replace=False):  # 1-2 точки
        base[start : start + int(rng.integers(1, 3))] = rng.uniform(0.4, 1.0)
    return [float(v) for v in np.clip(base, 0.0, 1.0)]


@pytest.mark.parametrize("kind", ["uniform", "residual", "spikes"])
@pytest.mark.parametrize("seed", range(3))
def test_five_minutes_of_rest_noise_give_no_events(kind: str, seed: int) -> None:
    assert run(rest_levels(kind, seed))[0] == []


# --- синтетический ЭМГ: тот же канал у дартса и футбола ---


class Rig:
    def __init__(self, fs: int, seed: int) -> None:
        self.fs = fs
        self.proc = EmgProcessor(EmgConfig(fs_nominal=fs, settle_s=0.0, transition_s=0.5), fs)
        self.rng = np.random.default_rng(seed)
        self.t = 0.0
        self.proc.start_calibration("cycle", self.t)
        for sigma in (REST_SIGMA, STRONG_SIGMA) * 2:
            self.feed(5.0, sigma)
        self.feed(0.1, REST_SIGMA)
        status = self.proc.calibration_status()
        assert status is not None and status.status == "done"
        self.feed(1.5, REST_SIGMA)

    def feed(self, seconds: float, sigma: float) -> None:
        total = round(seconds * self.fs)
        done = 0
        while done < total:
            n = min(self.fs // 50, total - done)
            self.t += n / self.fs
            self.proc.push(self.rng.normal(0.0, sigma, n), self.t)
            done += n
        self.proc.update(self.t)


def sigma_of(level: float) -> float:
    """Сигма белого шума, дающая средний уровень `level` после калибровки."""
    return REST_SIGMA + level * (STRONG_SIGMA - REST_SIGMA)


@pytest.mark.parametrize("fs", [500, 1000])
@pytest.mark.parametrize("residual", [0.2, 0.3])
def test_synthetic_emg_repeated_jerks_over_residual_tension(fs: int, residual: float) -> None:
    rig = Rig(fs, seed=2)
    for _ in range(5):
        rig.feed(0.4, STRONG_SIGMA)
        rig.feed(1.2, sigma_of(residual))
    assert len(rig.proc.drain_bursts()) == 5
    assert all(s.force > 0.8 for s in rig.proc.drain_strikes())


@pytest.mark.parametrize("fs", [500, 1000])
def test_synthetic_emg_jerks_over_high_residual_are_near_the_limit(fs: int) -> None:
    """Остаточное 0,4: до максимума остаётся 0,6, шум RMS изредка не даёт набрать 0,4 над фоном."""
    count = 0
    for seed in range(5):
        rig = Rig(fs, seed=seed)
        for _ in range(5):
            rig.feed(0.4, STRONG_SIGMA)
            rig.feed(1.2, sigma_of(0.4))
        count += len(rig.proc.drain_bursts())
    assert 22 <= count <= 25


@pytest.mark.parametrize("fs", [500, 1000])
@pytest.mark.parametrize("level", [0.45, 0.7, 1.0])
def test_synthetic_emg_held_tension_gives_one_event(fs: int, level: float) -> None:
    rig = Rig(fs, seed=3)
    rig.feed(30.0, sigma_of(level))
    assert len(rig.proc.drain_bursts()) == 1


@pytest.mark.parametrize("fs", [500, 1000])
def test_synthetic_emg_five_minutes_of_rest_give_no_events(fs: int) -> None:
    rig = Rig(fs, seed=4)
    rig.feed(300.0, REST_SIGMA)
    assert rig.proc.drain_bursts() == []
