"""Чистый расчёт по глазам: метрика окна, артефакты, приём, шкала, гистерезис."""

import math

import numpy as np
import pytest

from neurotlon_bridge.devices.fakes import EEG_FS as FS
from neurotlon_bridge.devices.fakes import synthetic_eeg_uv as eeg_uv
from neurotlon_bridge.processing.eyes import (
    BandFilter,
    EyesConfig,
    EyesGate,
    EyesScale,
    Window,
    auc,
    evaluate,
    window_features,
)

CFG = EyesConfig()


def window_of(samples: np.ndarray) -> Window:
    filtered = BandFilter(FS, CFG).push(samples)
    n = round(FS)
    return window_features(samples[-n:], filtered[-n:], FS, CFG)


def blocks(open_s: list[float], closed_s: list[float], n: int = 20) -> list[list[Window]]:
    """Блоки open, closed, open, closed с заданными значениями метрики."""
    a, b = open_s
    c, d = closed_s
    rng = np.random.default_rng(0)
    return [[Window(m + rng.normal(0, 0.05)) for _ in range(n)] for m in (a, c, b, d)]


def test_alpha_raises_the_metric_about_tenfold_in_log_units() -> None:
    quiet, loud = window_of(eeg_uv(3, False)), window_of(eeg_uv(3, True))
    assert quiet.artifact is None and loud.artifact is None
    assert loud.s - quiet.s > 0.7


def test_metric_does_not_depend_on_the_sampling_rate() -> None:
    n = 250
    samples = eeg_uv(3, True, fs=250.0, noise_uv=0.0)
    filtered = BandFilter(250.0, CFG).push(samples)
    high = window_features(samples[-n:], filtered[-n:], 250.0, CFG)
    assert high.s == pytest.approx(window_of(eeg_uv(3, True, noise_uv=0.0)).s, abs=0.05)


def test_mains_is_removed() -> None:
    samples = eeg_uv(3, False)
    t = np.arange(len(samples)) / FS
    hum = samples + 40.0 * np.sin(2 * np.pi * 50 * t)[:, None]
    assert window_of(hum).s == pytest.approx(window_of(samples).s, abs=0.15)


@pytest.mark.parametrize(
    ("spoil", "artifact"),
    [
        (lambda x: x + np.linspace(0, 1, len(x))[:, None] * 0 + _spike(len(x), 400.0), "ptp"),
        (lambda x: x * 0.0, "flat"),
        (lambda x: np.where(np.arange(len(x))[:, None] == len(x) - 10, np.nan, x), "invalid"),
    ],
)
def test_bad_windows_are_rejected(spoil: object, artifact: str) -> None:
    samples = spoil(eeg_uv(3, False))  # type: ignore[operator]
    assert window_of(samples).artifact == artifact


def _spike(n: int, height: float) -> np.ndarray:
    out = np.zeros((n, 2))
    out[n - 40 : n - 20] = height
    return out


def test_separate_eyes_pass_with_medians_as_the_scale() -> None:
    result = evaluate(blocks([1.0, 1.0], [2.0, 2.0]), CFG)
    assert result.failure is None
    assert result.scale is not None and result.scale.accepted
    assert result.scale.low == pytest.approx(1.0, abs=0.05)
    assert result.scale.high == pytest.approx(2.0, abs=0.05)
    assert result.auc == pytest.approx(1.0)


def test_one_pair_in_the_wrong_direction_is_not_accepted() -> None:
    result = evaluate(blocks([1.0, 2.0], [2.6, 1.8]), CFG)
    assert result.failure == "no_difference"
    assert result.scale is not None and not result.scale.accepted


def test_weak_separation_falls_back_to_the_open_level() -> None:
    result = evaluate(blocks([1.0, 1.0], [1.03, 1.03]), CFG)
    assert result.failure == "no_difference"
    scale = result.scale
    assert scale is not None and not scale.accepted
    assert scale.low == pytest.approx(1.0, abs=0.05)
    assert scale.high == pytest.approx(scale.low + CFG.fallback_span)


def test_noisy_closed_blocks_still_allow_the_fallback() -> None:
    data = blocks([1.0, 1.0], [2.0, 2.0])
    data[1] = [Window(math.nan, "ptp")] * 20
    result = evaluate(data, CFG)
    assert result.failure == "noise"
    assert result.scale is not None and not result.scale.accepted


def test_noisy_open_blocks_leave_no_scale() -> None:
    data = blocks([1.0, 1.0], [2.0, 2.0])
    data[0] = data[2] = [Window(math.nan, "ptp")] * 20
    result = evaluate(data, CFG)
    assert result.failure == "noise" and result.scale is None


def test_auc_counts_pairs_and_ties() -> None:
    assert auc([1.0, 2.0], [3.0, 4.0]) == 1.0
    assert auc([1.0], [1.0]) == 0.5
    assert math.isnan(auc([], [1.0]))


def test_scale_maps_open_to_zero_and_closed_to_one() -> None:
    scale = EyesScale(1.0, 2.0, True)
    assert [scale.value(s) for s in (0.5, 1.0, 1.5, 2.0, 3.0)] == [0.0, 0.0, 0.5, 1.0, 1.0]


@pytest.mark.parametrize("bad", [(1.0, 1.0), (2.0, 1.0), (math.nan, 1.0)])
def test_scale_needs_closed_above_open(bad: tuple[float, float]) -> None:
    with pytest.raises(ValueError):
        EyesScale(bad[0], bad[1], True)


def test_eyes_gate_has_hysteresis() -> None:
    gate = EyesGate(0.6, 0.4)
    states = [gate.update(v) for v in (0.5, 0.59, 0.6, 0.5, 0.41, 0.4, 0.5, 0.9)]
    assert states == [False, False, True, True, True, False, False, True]


@pytest.mark.parametrize(
    "bad",
    [
        {"step_s": 0.3},
        {"auc_min": 0.4},
        {"open_at": 0.7},
        {"band_high_hz": 12.0},
        {"smooth_n": 0},
        {"min_clean_share": 0.0},
    ],
)
def test_config_rejects_nonsense(bad: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        EyesConfig(**bad)  # type: ignore[arg-type]
