"""Расписание блоков, приём калибровки на заданных числах и проверки настроек."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pytest

from neurotlon_bridge.processing.eeg_blocks import (
    FAILURE_REASONS,
    BandFilter,
    BlockSchedule,
    EegBlocksConfig,
    Failure,
    Window,
    auc,
    check_sampling_rate,
    evaluate_blocks,
)

FS = 250.0
CFG = EegBlocksConfig()
SPREAD = (-0.02, -0.01, 0.0, 0.01, 0.02, -0.015, -0.005, 0.005, 0.015, -0.012, 0.012, 0.0)


def block(level: float, emg: float = 0.0, broken: int = 0, n: int = 12) -> tuple[Window, ...]:
    """Блок из `n` окон около `level`; первые `broken` - с амплитудным артефактом."""
    return tuple(
        Window(level + SPREAD[i % 12], emg + SPREAD[i % 12], "ptp" if i < broken else None)
        for i in range(n)
    )


def abab(a1: float, b1: float, a2: float, b2: float) -> list[tuple[Window, ...]]:
    return [block(a1), block(b1), block(a2), block(b2)]


# --- расписание ---


def test_schedule_length_and_progress() -> None:
    schedule = BlockSchedule(FS)
    assert schedule.total_n == 72 * 250
    assert schedule.progress(0) == 0
    assert schedule.progress(36 * 250) == pytest.approx(0.5)
    assert schedule.progress(10**9) == 1


@pytest.mark.parametrize(
    ("second", "segment", "phase", "prep", "left", "counted"),
    [
        (0.0, 1, "rest", 3.0, 15.0, False),
        (2.0, 1, "rest", 1.0, 15.0, False),
        (3.0, 1, "rest", None, 15.0, False),
        (5.996, 1, "rest", None, 12.004, False),
        (6.0, 1, "rest", None, 12.0, True),
        (17.996, 1, "rest", None, 0.004, True),
        (18.0, 2, "task", 3.0, 15.0, False),
        (36.0, 3, "rest", 3.0, 15.0, False),
        (71.996, 4, "task", None, 0.004, True),
    ],
)
def test_schedule_position(
    second: float, segment: int, phase: str, prep: float | None, left: float, counted: bool
) -> None:
    position = BlockSchedule(FS).position(round(second * FS))
    assert position is not None
    assert (position.segment, position.phase, position.counted) == (segment, phase, counted)
    assert position.prep_left_s == (None if prep is None else pytest.approx(prep))
    assert position.phase_left_s == pytest.approx(left)


def test_schedule_bounds() -> None:
    schedule = BlockSchedule(FS)
    assert schedule.position(schedule.total_n) is None
    with pytest.raises(ValueError):
        schedule.position(-1)
    with pytest.raises(ValueError):
        schedule.counted_range(4)
    with pytest.raises(ValueError):
        schedule.window_starts(0, 0, 1)
    with pytest.raises(ValueError):
        BlockSchedule(0)
    with pytest.raises(ValueError):
        BlockSchedule(FS, skip_s=15)


def test_counted_part_holds_12_short_and_51_game_windows() -> None:
    schedule = BlockSchedule(FS)
    for number in range(4):
        counted = schedule.counted_range(number)
        assert len(counted) == 12 * 250
        assert len(schedule.window_starts(number, 250, 250)) == 12
        game = schedule.window_starts(number, 500, 50)
        assert len(game) == 51
        assert game[0] == counted.start and game[-1] + 500 == counted.stop


# --- приём ---


def test_auc() -> None:
    assert auc([1, 2], [3, 4], 1) == 1
    assert auc([1, 2], [3, 4], -1) == 0
    assert auc([1, 1], [1, 1], 1) == 0.5
    assert math.isnan(auc([], [1], 1))


@pytest.mark.parametrize(
    ("levels", "task", "k"),
    [
        ((1.0, 0.7, 1.0, 0.7), "attention", -1),
        ((1.0, 0.7, 1.0, 0.7), "count", -1),
        ((1.0, 1.3, 1.0, 1.3), "count", 1),
    ],
)
def test_clear_difference_is_accepted(
    levels: tuple[float, float, float, float], task: Any, k: int
) -> None:
    result = evaluate_blocks(abab(*levels), task, CFG)
    assert result.passed and result.k == k
    assert result.auc == 1
    assert result.clean == (12, 12, 12, 12)
    assert result.fallback_possible


@pytest.mark.parametrize(
    ("levels", "task"),
    [
        ((1.0, 1.3, 1.0, 1.3), "attention"),  # альфа растёт, а ждали падения
        ((1.0, 0.7, 1.0, 1.3), "count"),  # направление не повторилось
        ((1.0, 1.3, 1.0, 0.7), "attention"),
        ((1.0, 1.0, 1.0, 1.0), "count"),  # разницы нет, знак не определён
    ],
)
def test_difference_must_repeat_in_the_expected_direction(
    levels: tuple[float, float, float, float], task: Any
) -> None:
    assert evaluate_blocks(abab(*levels), task, CFG).failure == "no_difference"


def test_overall_separation_must_reach_the_threshold() -> None:
    result = evaluate_blocks(abab(1.0, 0.996, 1.0, 0.996), "attention", CFG)
    assert result.failure == "no_difference"
    assert 0.5 < result.auc < CFG.auc_min


def test_count_checks_the_second_pair_on_its_own() -> None:
    blocks = abab(1.0, 0.5, 1.0, 0.996)
    assert evaluate_blocks(blocks, "attention", CFG).passed
    count = evaluate_blocks(blocks, "count", CFG)
    assert count.failure == "no_difference" and count.auc >= CFG.auc_min


@pytest.mark.parametrize("number", range(4))
def test_too_many_broken_windows_in_any_block_is_noise(number: int) -> None:
    blocks = abab(1.0, 0.7, 1.0, 0.7)
    blocks[number] = block(1.0 if number % 2 == 0 else 0.7, broken=5)
    result = evaluate_blocks(blocks, "attention", CFG)
    assert result.failure == "noise"
    assert result.clean[number] == 7
    assert result.fallback_possible == (number % 2 == 1)


def test_eight_clean_windows_are_enough() -> None:
    blocks = abab(1.0, 0.7, 1.0, 0.7)
    blocks[1] = block(0.7, broken=4)
    assert evaluate_blocks(blocks, "attention", CFG).passed


@pytest.mark.parametrize(("emg", "failure"), [(0.19, None), (0.21, "muscle")])
def test_muscle_level_on_task_is_limited(emg: float, failure: Failure | None) -> None:
    wide = EegBlocksConfig(emg_sigma_k=100)  # окна по порогу не отсеиваются
    blocks = [block(1.0), block(0.7, emg=emg), block(1.0), block(0.7, emg=emg)]
    result = evaluate_blocks(blocks, "attention", wide)
    assert result.failure == failure
    assert result.emg_delta == pytest.approx(emg)


def test_muscle_windows_in_one_block_are_reported_as_muscle() -> None:
    blocks = abab(1.0, 0.7, 1.0, 0.7)
    blocks[3] = block(0.7)[:7] + block(0.7, emg=1.0)[:5]
    result = evaluate_blocks(blocks, "attention", CFG)
    assert result.failure == "muscle"
    assert result.clean == (12, 12, 12, 7)


def test_nothing_to_measure() -> None:
    result = evaluate_blocks([block(1.0, broken=12)] * 4, "count", CFG)
    assert result.failure == "noise"
    assert result.limit is None and not result.fallback_possible
    assert evaluate_blocks([()] * 4, "count", CFG).failure == "noise"


def test_wrong_arguments() -> None:
    with pytest.raises(ValueError):
        evaluate_blocks([block(1.0)] * 3, "count", CFG)
    with pytest.raises(ValueError):
        evaluate_blocks([block(1.0)] * 4, "gaze", CFG)  # type: ignore[arg-type]


def test_every_failure_has_its_own_russian_reason() -> None:
    assert len(set(FAILURE_REASONS.values())) == 3
    assert all(len(text) <= 200 for text in FAILURE_REASONS.values())


# --- настройки и фильтр ---


@pytest.mark.parametrize(
    "bad",
    [
        {"emg_low_hz": 55.0},
        {"emg_low_hz": 40.0, "emg_high_hz": 46.0},
        {"emg_high_hz": 95.0},
        {"emg_low_hz": 101.0, "emg_high_hz": 120.0},
        {"emg_low_hz": 30.0, "emg_high_hz": 120.0},
        {"emg_low_hz": 90.0, "emg_high_hz": 60.0},
        {"alpha_low_hz": 13.0, "alpha_high_hz": 8.0},
        {"band_low_hz": 9.0},
        {"band_high_hz": 12.0},
        {"notch_q": 0.0},
        {"welch_segment_s": 2.0},
        {"skip_s": 15.0},
        {"artifact_ptp_uv": 0.0},
        {"emg_sigma_k": 0.0},
        {"emg_max_delta": -0.1},
        {"min_clean_windows": 13},
        {"min_clean_windows": 0},
        {"auc_min": 0.4},
        {"auc_min": float("nan")},
    ],
)
def test_bad_config_is_rejected(bad: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        EegBlocksConfig(**bad)  # type: ignore[arg-type]


@pytest.mark.parametrize(("low", "high"), [(56.0, 94.0), (65.0, 85.0), (30.0, 44.0)])
def test_emg_band_away_from_mains_is_allowed(low: float, high: float) -> None:
    assert EegBlocksConfig(emg_low_hz=low, emg_high_hz=high).emg_low_hz == low


def test_sampling_rate_must_cover_the_bands() -> None:
    check_sampling_rate(250, CFG)
    with pytest.raises(ValueError):
        check_sampling_rate(180, CFG)
    with pytest.raises(ValueError):
        BandFilter(100, CFG)


def test_filter_result_does_not_depend_on_chunking() -> None:
    raw = np.random.default_rng(0).standard_normal((1000, 4)) * 10 + 2e5
    whole = BandFilter(FS, CFG).push(raw)
    stream = BandFilter(FS, CFG)
    parts = [stream.push(raw[i : i + 33]) for i in range(0, 1000, 33)]
    assert stream.push(raw[:0]).shape == (0, 2)
    np.testing.assert_allclose(np.vstack(parts), whole, atol=1e-9)
    assert abs(float(np.mean(whole))) < 1  # постоянная составляющая снята без звона
