"""Круги калибровки ЭЭГ: накопление пар, проверочный круг, запасная шкала по покою всех кругов.
Сигнал синтетический: альфа 10 Гц и белый шум."""

import numpy as np
import pytest
from numpy.typing import NDArray

from neurotlon_bridge.processing.eeg_blocks import FAILURE_REASONS, BlockSchedule, EegBlocksConfig
from neurotlon_bridge.processing.eeg_rounds import (
    CANDIDATE_REASON,
    UNCONFIRMED_REASON,
    RoundOutcome,
    RoundSeries,
    settle_round,
)
from neurotlon_bridge.processing.eeg_scale import EegScaleConfig
from neurotlon_contracts.eeg_blocks import BLOCKS, EegTask

FS = 250.0
SCHEDULE = BlockSchedule(FS)
Signal = NDArray[np.float64]


def round_uv(
    rest: float = 14.0, task: float = 6.0, seed: int = 3, second_task: float | None = None
) -> Signal:
    """Запись круга (n, 4) в мкВ; `second_task` - амплитуда альфы во втором блоке задачи."""
    n = SCHEDULE.total_n
    level = np.full(n, rest)
    for index, phase in enumerate(BLOCKS):
        if phase == "task":
            value = second_task if index == 3 and second_task is not None else task
            level[index * SCHEDULE.slot_n : (index + 1) * SCHEDULE.slot_n] = value
    rng = np.random.default_rng(seed)
    t = np.arange(n) / FS
    # амплитуда гуляет от окна к окну: окна покоя и задачи перекрываются, как у настоящей альфы
    swing = np.repeat(rng.lognormal(0.0, 0.25, int(t[-1]) + 1), int(FS))[:n]
    wave = level * swing * np.sin(2 * np.pi * 10 * t)
    return np.asarray(wave[:, None] + rng.normal(0, 3.0, (n, 4)))


def noisy() -> Signal:
    data = round_uv()
    data[::100] += 900.0
    return data


def task_noise() -> Signal:
    """Всплески только на задаче: покой годен."""
    data = round_uv()
    for index, phase in enumerate(BLOCKS):
        if phase == "task":
            data[index * SCHEDULE.slot_n : (index + 1) * SCHEDULE.slot_n : 100] += 900.0
    return data


def lost(data: Signal) -> Signal:
    out = data.copy()
    out[::4] = np.nan  # четверть записи не дошла
    return out


def settle(
    data: Signal, series: RoundSeries, verify: bool = False, task: EegTask = "attention"
) -> RoundOutcome:
    return settle_round(data, FS, task, verify, series, EegBlocksConfig(), EegScaleConfig())


def test_good_round_is_only_a_candidate_with_a_spare_scale() -> None:
    series = RoundSeries()
    outcome = settle(round_uv(), series)
    assert (outcome.verdict, outcome.verify, outcome.reason) == (
        "candidate",
        False,
        CANDIDATE_REASON,
    )
    assert outcome.auc is not None and outcome.auc >= 0.7
    assert outcome.pooled_auc is None
    assert outcome.scale is not None and not outcome.scale.focused and outcome.fallback
    assert series.candidate is not None


def test_verification_builds_the_scale_from_all_four_pairs() -> None:
    series = RoundSeries()
    settle(round_uv(seed=3), series)
    outcome = settle(round_uv(seed=4), series, verify=True)
    assert (outcome.verdict, outcome.verify) == ("confirmed", True)
    assert outcome.pooled_auc is not None and outcome.pooled_auc >= 0.7
    assert outcome.scale is not None and outcome.scale.focused and not outcome.fallback
    assert outcome.reason is None and series.candidate is None


def test_scale_of_a_confirmed_series_uses_rest_of_both_rounds() -> None:
    series = RoundSeries()
    first = settle(round_uv(rest=14.0, seed=3), series)
    second = settle(round_uv(rest=20.0, task=8.0, seed=4), series, verify=True)
    alone = settle(round_uv(rest=20.0, task=8.0, seed=4), RoundSeries())
    assert first.scale is not None and second.scale is not None and alone.scale is not None
    assert first.scale.rest_median < second.scale.rest_median < alone.scale.rest_median


def test_reversed_direction_fails_the_verification_and_drops_the_candidate() -> None:
    series = RoundSeries()
    settle(round_uv(), series)
    outcome = settle(round_uv(rest=6.0, task=14.0, seed=5), series, verify=True)
    assert (outcome.verdict, outcome.reason) == ("weak", UNCONFIRMED_REASON)
    assert outcome.auc is not None and outcome.auc < 0.3  # в сторону проверяемого круга
    assert series.candidate is None and outcome.fallback


def test_one_pair_against_fails_the_verification() -> None:
    series = RoundSeries()
    settle(round_uv(), series)
    outcome = settle(round_uv(seed=6, second_task=22.0), series, verify=True)
    assert outcome.verdict == "weak" and outcome.pooled_auc is not None


def test_count_verification_keeps_the_direction_of_the_candidate() -> None:
    series = RoundSeries()
    first = settle(round_uv(rest=6.0, task=14.0), series, task="count")  # альфа растёт
    assert first.verdict == "candidate"
    outcome = settle(round_uv(rest=14.0, task=6.0, seed=4), series, verify=True, task="count")
    assert outcome.verdict == "weak"


def test_no_difference_is_weak_and_reports_its_auc() -> None:
    outcome = settle(round_uv(task=14.0, seed=11), RoundSeries())
    assert (outcome.verdict, outcome.reason) == ("weak", FAILURE_REASONS["no_difference"])
    assert outcome.auc is not None and 0.2 < outcome.auc < 0.7


def test_pairs_apart_still_report_the_auc_of_the_round() -> None:
    outcome = settle(round_uv(task=4.0, second_task=16.0), RoundSeries())
    assert outcome.verdict == "weak" and outcome.auc is not None


def test_noisy_round_is_disturbed_without_auc() -> None:
    outcome = settle(noisy(), RoundSeries())
    assert (outcome.verdict, outcome.auc, outcome.scale) == ("disturbed", None, None)
    assert outcome.reason == FAILURE_REASONS["noise"]


def test_disturbed_verification_forgets_the_candidate() -> None:
    series = RoundSeries()
    settle(round_uv(), series)
    outcome = settle(noisy(), series, verify=True)
    assert outcome.verdict == "disturbed" and series.candidate is None
    assert outcome.fallback  # покой первого круга годен


def test_spare_scale_collects_rest_of_every_usable_round() -> None:
    series = RoundSeries()
    settle(round_uv(task=14.0, rest=14.0, seed=11), series)
    outcome = settle(task_noise(), series)
    assert outcome.verdict == "disturbed" and len(series.rest) == 2 and outcome.fallback


def test_lost_data_is_a_link_failure_and_keeps_the_candidate() -> None:
    series = RoundSeries()
    settle(round_uv(), series)
    candidate = series.candidate
    outcome = settle(lost(round_uv(seed=4)), series, verify=True)
    assert outcome.verdict == "link" and outcome.reason is not None and "связь" in outcome.reason
    assert series.candidate is candidate


def test_verification_without_a_candidate_is_an_ordinary_round() -> None:
    outcome = settle(round_uv(), RoundSeries(), verify=True)
    assert (outcome.verdict, outcome.verify) == ("candidate", False)


def test_candidate_of_another_task_is_not_verified() -> None:
    series = RoundSeries()
    settle(round_uv(), series)
    assert settle(round_uv(seed=4), series, verify=True, task="count").verify is False


@pytest.mark.parametrize("attribute", ["candidate", "rest"])
def test_clear_forgets_the_series(attribute: str) -> None:
    series = RoundSeries()
    settle(round_uv(), series)
    series.clear()
    assert not getattr(series, attribute)
