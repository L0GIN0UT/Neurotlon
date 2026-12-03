"""Личная шкала ЭЭГ: построение, уточнение по пробе и значение в игре."""

from __future__ import annotations

import math

import pytest

from neurotlon_bridge.processing.eeg_blocks import EmgLimit, Window
from neurotlon_bridge.processing.eeg_scale import (
    DIRTY_TRIAL_REASON,
    SHORT_TRIAL_REASON,
    EegScaleConfig,
    GameMeter,
    PersonalScale,
    TrialCollector,
    build_scale,
)

CFG = EegScaleConfig()
LIMIT = EmgLimit(0.0, 0.1, 3.0)  # окна с E выше 0.3 мышечные
REST = [0.9, 1.0, 1.1] * 10  # медиана 1.0, разброс 1.4826 * 0.1
SIGMA = 0.14826


def scale_for(task_z: float, k: int = -1) -> PersonalScale:
    scale = build_scale(REST, [1.0 + k * task_z * SIGMA] * 20, k, LIMIT, CFG)
    assert scale is not None
    return scale


def at(z: float, scale: PersonalScale) -> Window:
    return Window(scale.rest_median + scale.k * z * scale.rest_sigma, 0.0)


@pytest.mark.parametrize("k", [-1, 1])
def test_scale_is_built_from_rest_and_task(k: int) -> None:
    scale = scale_for(2.0, k)
    assert scale.rest_median == pytest.approx(1.0)
    assert scale.rest_sigma == pytest.approx(SIGMA)
    assert scale.z_hi == pytest.approx(2.0) and scale.task_z_hi == pytest.approx(2.0)
    assert scale.focused
    assert scale.level(1.0) == 0
    assert scale.level(1.0 + k * SIGMA) == pytest.approx(0.5)
    assert scale.level(1.0 + k * 10 * SIGMA) == 1
    assert scale.level(1.0 - k * SIGMA) == 0


@pytest.mark.parametrize(("task_z", "z_hi"), [(-1.0, 1.0), (0.3, 1.0), (3.0, 3.0), (9.0, 5.0)])
def test_upper_point_is_bounded(task_z: float, z_hi: float) -> None:
    assert scale_for(task_z).z_hi == pytest.approx(z_hi)


def test_upper_point_is_the_ninetieth_percentile() -> None:
    task = [1.0 - z * SIGMA for z in [1.0] * 80 + [3.0] * 20]
    scale = build_scale(REST, task, -1, LIMIT, CFG)
    assert scale is not None and scale.z_hi == pytest.approx(3.0)


def test_rest_spread_has_a_floor() -> None:
    scale = build_scale([1.0] * 20, [0.9] * 20, -1, LIMIT, CFG)
    assert scale is not None and scale.rest_sigma == CFG.sigma_min


def test_fallback_scale_has_no_task() -> None:
    scale = build_scale(REST, None, -1, LIMIT, CFG)
    assert scale is not None
    assert not scale.focused and scale.z_hi == 1.0


def test_not_enough_data() -> None:
    assert build_scale(REST[:9], None, -1, LIMIT, CFG) is None
    assert build_scale(REST, [], -1, LIMIT, CFG) is None
    with pytest.raises(ValueError):
        build_scale(REST, None, 0, LIMIT, CFG)


def trial(scale: PersonalScale, z: float, n: int) -> TrialCollector:
    collector = TrialCollector(scale, CFG)
    for _ in range(n):
        collector.add(at(z, scale))
    return collector


@pytest.mark.parametrize(("trial_z", "z_hi"), [(0.2, 2.0), (3.5, 3.5), (20.0, 5.0)])
def test_trial_raises_the_upper_point_but_not_below_the_task(trial_z: float, z_hi: float) -> None:
    outcome = trial(scale_for(2.0), trial_z, 100).finish(60)
    assert outcome.applied and outcome.reason is None
    assert outcome.scale.z_hi == pytest.approx(z_hi)
    assert outcome.scale.focused and outcome.scale.task_z_hi == pytest.approx(2.0)


@pytest.mark.parametrize(("trial_z", "z_hi"), [(0.2, 1.0), (2.5, 2.5)])
def test_trial_sets_the_upper_point_of_the_fallback_scale(trial_z: float, z_hi: float) -> None:
    fallback = build_scale(REST, None, -1, LIMIT, CFG)
    assert fallback is not None
    outcome = trial(fallback, trial_z, 100).finish(45)
    assert outcome.applied and not outcome.scale.focused
    assert outcome.scale.z_hi == pytest.approx(z_hi)


@pytest.mark.parametrize("duration", [0.0, 29.9, math.nan])
def test_short_trial_is_ignored(duration: float) -> None:
    scale = scale_for(2.0)
    outcome = trial(scale, 4.0, 200).finish(duration)
    assert not outcome.applied and outcome.reason == SHORT_TRIAL_REASON
    assert outcome.scale == scale


@pytest.mark.parametrize(("windows", "applied"), [(74, False), (75, True)])
def test_trial_needs_15_seconds_of_clean_signal(windows: int, applied: bool) -> None:
    scale = scale_for(2.0)
    collector = trial(scale, 4.0, windows)
    collector.add(Window(0.0, 9.0))  # мышцы
    collector.add(Window(0.0, 0.0, "ptp"))
    assert collector.clean_s == pytest.approx(windows * 0.2)
    outcome = collector.finish(30)
    assert outcome.applied == applied
    assert outcome.reason == (None if applied else DIRTY_TRIAL_REASON)


def test_meter_smooths_with_one_second_time_constant() -> None:
    scale = scale_for(2.0)
    meter = GameMeter(scale, CFG)
    assert meter.push(at(0.0, scale)).value == 0
    values = [meter.push(at(2.0, scale)).value for _ in range(5)]  # 1 с
    assert values[-1] == pytest.approx(1 - math.exp(-1))
    assert values == sorted(values, key=lambda v: v or 0)


def test_artifact_window_holds_the_value() -> None:
    scale = scale_for(2.0)
    meter = GameMeter(scale, CFG)
    first = meter.push(Window(0.0, 0.0, "jump"))
    assert first.value is None and first.artifact
    assert meter.push(at(1.0, scale)).value == pytest.approx(0.5)
    for window in (Window(-5.0, 0.0, "ptp"), Window(-5.0, 0.31), Window(math.nan, 0.0, "invalid")):
        held = meter.push(window)
        assert held.artifact and held.value == pytest.approx(0.5)
    assert meter.push(at(1.0, scale)).value == pytest.approx(0.5)


def test_new_scale_keeps_the_smoothed_value() -> None:
    scale = scale_for(2.0)
    meter = GameMeter(scale, EegScaleConfig(ema_tau_s=0))
    assert meter.push(at(1.0, scale)).value == pytest.approx(0.5)
    meter.scale = trial(scale, 4.0, 100).finish(60).scale
    assert meter.push(at(1.0, scale)).value == pytest.approx(0.25)


@pytest.mark.parametrize(
    "bad",
    [
        {"step_s": 0.0},
        {"step_s": 3.0},
        {"sigma_min": 0.0},
        {"z_hi_percentile": 0.0},
        {"z_hi_percentile": 101.0},
        {"z_hi_min": 0.0},
        {"z_hi_max": 0.5},
        {"ema_tau_s": -1.0},
        {"min_rest_windows": 0},
        {"trial_min_clean_s": 0.0},
        {"window_s": math.inf},
    ],
)
def test_bad_config_is_rejected(bad: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        EegScaleConfig(**bad)  # type: ignore[arg-type]
