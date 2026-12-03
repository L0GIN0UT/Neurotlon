"""Калибровка ЭЭГ блоками на синтетическом сигнале: ложный приём, приём эффекта, помехи.

Сигнал: розовый шум, белый шум датчика, альфа около 10 Гц на O1 и O2 с модуляцией по блокам,
наводка 50 Гц, вставки мышечного шума 20-100 Гц и всплески от движений глаз. Постоянная
составляющая как у настоящего BrainBit. Это модель, а не запись: пороги подтверждаются стендом.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import cache

import numpy as np
import pytest
from numpy.typing import NDArray
from scipy import signal as sps

from neurotlon_bridge.processing.eeg_blocks import (
    BandFilter,
    BlockEvaluation,
    BlockSchedule,
    EegBlocksConfig,
    Window,
    block_windows,
    evaluate_blocks,
    window_features,
)
from neurotlon_bridge.processing.eeg_scale import (
    CalibrationOutcome,
    EegScaleConfig,
    calibrate_blocks,
)
from neurotlon_contracts.eeg_blocks import BLOCKS, EegTask

FS = 250.0
CFG = EegBlocksConfig()
SCHEDULE = BlockSchedule(FS, CFG.skip_s)
# множители амплитуды альфы на задаче, дающие d' около 1.5 по окнам 1 с
FALL = 0.60
RISE = 1 / 0.64
NULL_SEEDS = 200
DRIFT_SEEDS = 200
POWER_SEEDS = 60
MUSCLE_SEEDS = 20
TASKS: tuple[EegTask, ...] = ("attention", "count")


@dataclass(frozen=True)
class Scene:
    alpha_uv: float = 6.0
    task_gain: float = 1.0  # множитель амплитуды альфы в блоках задачи
    pink_uv: float = 8.0
    white_uv: float = 1.0
    line_uv: float = 5.0
    task_emg_uv: float = 0.0  # мышечный шум в блоках задачи
    emg_low_hz: float = 20.0
    eye_bursts: int = 0
    drift: float = 0.0  # разброс медленного блуждания логарифма амплитуды альфы
    drift_tau_s: float = 10.0


def _unit(x: NDArray[np.float64]) -> NDArray[np.float64]:
    return np.asarray(x / np.std(x, axis=0), dtype=np.float64)


def _pink(rng: np.random.Generator, n: int) -> NDArray[np.float64]:
    spectrum = np.fft.rfft(rng.standard_normal((n, 4)), axis=0)
    freqs = np.fft.rfftfreq(n, 1 / FS)
    spectrum *= (1 / np.sqrt(np.maximum(freqs, 0.5)))[:, None]
    spectrum[0] = 0
    return _unit(np.fft.irfft(spectrum, n=n, axis=0))


def _band(rng: np.random.Generator, n: int, low: float, high: float) -> NDArray[np.float64]:
    sos = sps.butter(4, [low, high], btype="bandpass", fs=FS, output="sos")
    noise = sps.sosfilt(sos, rng.standard_normal((n + 500, 4)), axis=0)[500:]
    return _unit(noise)


def _task_mask() -> NDArray[np.bool_]:
    mask = np.zeros(SCHEDULE.total_n, dtype=bool)
    for block, phase in enumerate(BLOCKS):
        if phase == "task":
            mask[block * SCHEDULE.slot_n : (block + 1) * SCHEDULE.slot_n] = True
    return mask


def synthesize(seed: int, scene: Scene) -> NDArray[np.float64]:
    """Запись шага `blocks` целиком, (n, 4) в мкВ."""
    rng = np.random.default_rng(seed)
    n = SCHEDULE.total_n
    t = np.arange(n) / FS
    task = _task_mask()
    x = scene.pink_uv * _pink(rng, n) + scene.white_uv * rng.standard_normal((n, 4))
    envelope = np.where(task, scene.task_gain, 1.0)
    if scene.drift:
        keep = math.exp(-1 / (scene.drift_tau_s * FS))
        steps = rng.standard_normal(n) * scene.drift * math.sqrt(1 - keep**2)
        start = [keep * scene.drift * rng.standard_normal()]
        walk, _ = sps.lfilter([1.0], [1.0, -keep], steps, zi=start)
        envelope = envelope * np.exp(walk)
    alpha = scene.alpha_uv * _band(rng, n, 9.0, 11.0) * envelope[:, None]
    x += alpha * np.array([1.0, 1.0, 0.3, 0.3])
    phase = rng.uniform(0, 2 * np.pi, 4)
    x += scene.line_uv * np.sin(2 * np.pi * 50.07 * t[:, None] + phase)
    if scene.task_emg_uv:
        x += scene.task_emg_uv * _band(rng, n, scene.emg_low_hz, 100.0) * task[:, None]
    for _ in range(scene.eye_bursts):
        centre = rng.uniform(1, t[-1] - 1)
        pulse = 220.0 * np.exp(-0.5 * ((t - centre) / 0.12) ** 2)
        x += pulse[:, None] * rng.choice([-1.0, 1.0])
    return np.asarray(x + rng.uniform(1e5, 3e5, 4), dtype=np.float64)


def windows(raw: NDArray[np.float64]) -> tuple[tuple[Window, ...], ...]:
    filtered = BandFilter(FS, CFG).push(raw)
    return block_windows(raw, filtered, SCHEDULE, CFG, CFG.window_s, CFG.window_s)


@cache
def evaluations(scene: Scene, seeds: int) -> dict[EegTask, tuple[BlockEvaluation, ...]]:
    blocks = [windows(synthesize(seed, scene)) for seed in range(seeds)]
    return {task: tuple(evaluate_blocks(b, task, CFG) for b in blocks) for task in TASKS}


def accepted(results: Sequence[BlockEvaluation]) -> float:
    return sum(r.passed for r in results) / len(results)


def d_prime(scene: Scene, seeds: int = 20) -> float:
    rest: list[float] = []
    task: list[float] = []
    for seed in range(seeds):
        for phase, block in zip(BLOCKS, windows(synthesize(seed, scene)), strict=True):
            (rest if phase == "rest" else task).extend(w.s for w in block)
    pooled = math.sqrt((np.var(rest) + np.var(task)) / 2)
    return float((np.mean(task) - np.mean(rest)) / pooled)


NULL = Scene()
SUPPRESSION = Scene(task_gain=FALL)
GROWTH = Scene(task_gain=RISE)


def test_windows_shape() -> None:
    blocks = windows(synthesize(0, NULL))
    assert [len(block) for block in blocks] == [12, 12, 12, 12]
    assert all(math.isfinite(w.s) and math.isfinite(w.emg) for b in blocks for w in b)


@pytest.mark.parametrize("task", TASKS)
def test_null_false_acceptance_is_at_most_five_percent(task: EegTask) -> None:
    results = evaluations(NULL, NULL_SEEDS)[task]
    assert accepted(results) <= 0.05


@pytest.mark.parametrize("task", TASKS)
def test_slightly_wandering_alpha_without_effect_is_rarely_accepted(task: EegTask) -> None:
    results = evaluations(Scene(drift=0.1), DRIFT_SEEDS)[task]
    assert accepted(results) <= 0.05


@pytest.mark.parametrize("task", TASKS)
def test_known_limit_strongly_wandering_alpha(task: EegTask) -> None:
    """Известное ограничение, а не цель: медленные колебания альфы масштаба блока похожи на эффект.

    Блуждание логарифма амплитуды с разбросом 0.2 (время корреляции 10 с) на 3000 зёрен даёт
    ложный приём 5,4 % («Внимание») и 7,2 % («Счёт»), выше цели 5 %. Пороги под это не менялись;
    тест следит, чтобы не стало хуже.
    """
    results = evaluations(Scene(drift=0.2), DRIFT_SEEDS)[task]
    assert accepted(results) <= 0.12


def test_effect_size_of_the_model() -> None:
    assert d_prime(SUPPRESSION) == pytest.approx(-1.5, abs=0.15)
    assert d_prime(GROWTH) == pytest.approx(1.5, abs=0.15)


@pytest.mark.parametrize(
    ("scene", "task", "k"),
    [(SUPPRESSION, "attention", -1), (SUPPRESSION, "count", -1), (GROWTH, "count", 1)],
    ids=["attention", "count-falls", "count-grows"],
)
def test_real_effect_is_accepted(scene: Scene, task: EegTask, k: int) -> None:
    results = evaluations(scene, POWER_SEEDS)[task]
    assert accepted(results) >= 0.90
    assert {r.k for r in results if r.passed} == {k}


def test_attention_rejects_growing_alpha() -> None:
    results = evaluations(GROWTH, POWER_SEEDS)["attention"]
    assert accepted(results) == 0
    # в узкой полосе помех 70-90 Гц порог покоя изредка срабатывает и без мышц
    assert sum(r.failure == "no_difference" for r in results) >= 0.95 * len(results)


@pytest.mark.parametrize("task", TASKS)
def test_effect_is_still_found_with_eye_movements(task: EegTask) -> None:
    results = evaluations(replace(SUPPRESSION, eye_bursts=5), POWER_SEEDS)[task]
    assert accepted(results) >= 0.85
    assert any(sum(r.clean) < 48 for r in results)


@pytest.mark.parametrize("task", TASKS)
@pytest.mark.parametrize(
    ("low_hz", "uv"), [(20.0, 8.0), (8.0, 28.0)], ids=["emg-20-100", "emg-into-alpha"]
)
def test_muscle_only_effect_is_rejected(task: EegTask, low_hz: float, uv: float) -> None:
    """Мышцы на задаче: даже если они заодно меняют альфу, калибровка не принимается."""
    scene = Scene(task_emg_uv=uv, emg_low_hz=low_hz)
    results = evaluations(scene, MUSCLE_SEEDS)[task]
    assert accepted(results) == 0
    assert {r.failure for r in results} == {"muscle"}
    assert all(r.fallback_possible for r in results)


def test_muscle_in_alpha_band_would_pass_without_the_muscle_check() -> None:
    open_gate = replace(CFG, emg_max_delta=100.0, emg_sigma_k=1000.0)
    scene = Scene(task_emg_uv=28.0, emg_low_hz=8.0)
    passed = [
        evaluate_blocks(windows(synthesize(seed, scene)), "count", open_gate).passed
        for seed in range(MUSCLE_SEEDS)
    ]
    assert sum(passed) >= MUSCLE_SEEDS * 3 / 4


def test_eye_movements_everywhere_are_reported_as_noise() -> None:
    results = evaluations(replace(SUPPRESSION, eye_bursts=60), 20)["attention"]
    assert {r.failure for r in results} == {"noise"}
    assert not any(r.fallback_possible for r in results)


@pytest.mark.parametrize("line_uv", [100.0, 1000.0])
def test_strong_mains_hum_does_not_change_the_muscle_index(line_uv: float) -> None:
    for seed in range(3):
        quiet = windows(synthesize(seed, replace(NULL, line_uv=0.0)))
        loud = windows(synthesize(seed, replace(NULL, line_uv=line_uv)))
        delta = [
            a.emg - b.emg
            for q, n in zip(quiet, loud, strict=True)
            for a, b in zip(n, q, strict=True)
        ]
        assert max(abs(d) for d in delta) < 0.05


def test_non_finite_sample_spoils_only_its_window() -> None:
    raw = synthesize(1, NULL)
    spoiled = SCHEDULE.counted_range(0).start + 10
    raw[spoiled, 3] = np.nan
    first = windows(raw)[0]
    assert first[0].artifact == "invalid"
    assert all(w.artifact is None and math.isfinite(w.s) for w in first[1:])


def test_flat_signal_is_invalid() -> None:
    raw = np.zeros((250, 4))
    assert window_features(raw, raw[:, :2], FS, CFG).artifact == "invalid"


def calibrate(seed: int, scene: Scene, task: EegTask) -> CalibrationOutcome:
    return calibrate_blocks(synthesize(seed, scene), FS, task, CFG, EegScaleConfig())


@pytest.mark.parametrize(
    ("scene", "task", "k"), [(SUPPRESSION, "attention", -1), (GROWTH, "count", 1)]
)
def test_calibration_gives_a_scale_towards_the_task(scene: Scene, task: EegTask, k: int) -> None:
    outcome = calibrate(4, scene, task)
    assert outcome.passed and not outcome.fallback
    scale = outcome.scale
    assert scale is not None and scale.focused and scale.k == k
    assert 1.0 <= scale.z_hi <= 5.0
    assert scale.level(scale.rest_median) == 0.0
    assert scale.level(scale.rest_median + k * scale.z_hi * scale.rest_sigma) == pytest.approx(1)


def test_failed_calibration_offers_the_rest_scale() -> None:
    outcome = calibrate(3, GROWTH, "attention")
    assert not outcome.passed and outcome.fallback
    scale = outcome.scale
    assert scale is not None and not scale.focused
    assert (scale.k, scale.z_hi, scale.task_z_hi) == (-1, 1.0, None)


def test_noisy_rest_leaves_no_scale() -> None:
    outcome = calibrate(3, replace(NULL, eye_bursts=60), "attention")
    assert not outcome.passed and not outcome.fallback
    assert outcome.scale is None


def test_truncated_recording_is_not_accepted() -> None:
    raw = synthesize(3, SUPPRESSION)[: SCHEDULE.counted_range(3).start]
    outcome = calibrate_blocks(raw, FS, "attention", CFG, EegScaleConfig())
    assert not outcome.passed
    assert outcome.evaluation.failure == "noise"
