"""Решения по кругам калибровки ЭЭГ: что дальше и с какой скоростью точки (таблица владельца)."""

import pytest

from neurotlon_contracts.eeg_blocks import DotSpeed
from neurotlon_launcher.eeg_rounds import (
    START_SPEEDS,
    NextRound,
    RoundResult,
    aim_speed,
    plan_round,
    speed_factor,
)

START = START_SPEEDS["very_fast"]


def play(*rounds: tuple[str, float | None]) -> list[NextRound]:
    """Пройти круги по плану; вернуть план перед каждым кругом и после последнего."""
    results: list[RoundResult] = []
    plans = [plan_round(START, results)]
    for verdict, auc in rounds:
        plan = plans[-1]
        assert plan.action in ("search", "verify")
        results.append(
            RoundResult(verdict, auc, plan.speed, plan.action == "verify")  # type: ignore[arg-type]
        )
        plans.append(plan_round(START, results))
    return plans


def test_the_first_round_searches_at_the_start_speed() -> None:
    assert plan_round(START, []) == NextRound("search", 1, 0.48)


def test_two_rounds_when_the_first_is_good() -> None:
    plans = play(("candidate", 0.76), ("confirmed", 0.73))
    assert plans[1] == NextRound("verify", 2, 0.48)
    assert plans[2] == NextRound("confirmed", 2, 0.48)


def test_four_rounds_speed_up_then_verify() -> None:
    plans = play(("weak", 0.52), ("weak", 0.66), ("candidate", 0.74), ("confirmed", 0.71))
    assert [p.action for p in plans] == ["search", "search", "search", "verify", "confirmed"]
    assert [p.speed for p in plans] == pytest.approx([0.48, 0.816, 0.8976, 0.8976, 0.8976])
    assert aim_speed(plans[-1].speed) == pytest.approx(1.435, abs=1e-3)


def test_four_failures_reach_the_limit() -> None:
    plans = play(("weak", 0.6), ("weak", 0.6), ("disturbed", None), ("weak", 0.4))
    assert plans[-1].action == "exhausted" and plans[-1].number == 4


def test_a_candidate_in_the_last_round_does_not_get_a_fifth() -> None:
    plans = play(("weak", 0.6), ("weak", 0.6), ("weak", 0.6), ("candidate", 0.8))
    assert plans[-1].action == "exhausted"


def test_a_failed_verification_goes_back_to_search_by_its_own_result() -> None:
    plans = play(("candidate", 0.75), ("weak", 0.5))
    assert plans[-1] == NextRound("search", 3, pytest.approx(0.48 * 1.7))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("auc", "factor"),
    [
        (None, 1.35),  # в «Счёте» пара без различия: AUC не посчитан
        (0.95, 1.35),  # высокий, но круг не принят: пары в разные стороны
        (0.70, 1.35),
        (0.699, 1.10),
        (0.65, 1.10),
        (0.649, 1.35),
        (0.55, 1.35),
        (0.549, 1.70),
        (0.1, 1.70),
    ],
)
def test_speed_bands_of_a_weak_round(auc: float | None, factor: float) -> None:
    assert speed_factor(RoundResult("weak", auc, START)) == factor


@pytest.mark.parametrize("verdict", ["disturbed", "candidate", "confirmed"])
def test_speed_is_kept_otherwise(verdict: str) -> None:
    assert speed_factor(RoundResult(verdict, 0.5, START)) == 1.0  # type: ignore[arg-type]


def test_speed_never_passes_the_ceiling() -> None:
    plans = play(("weak", 0.1), ("weak", 0.1), ("weak", 0.1))
    assert [p.speed for p in plans] == pytest.approx([0.48, 0.816, 0.96, 0.96])


@pytest.mark.parametrize("name", ["calm", "fast"])
def test_a_slower_start_is_respected(name: DotSpeed) -> None:
    assert plan_round(START_SPEEDS[name], []).speed == START_SPEEDS[name]


def test_a_link_round_is_not_counted() -> None:
    results = [RoundResult("link", None, START)]
    assert plan_round(START, results) == NextRound("search", 1, START)


@pytest.mark.parametrize(
    ("speed", "expected"),
    [(0.16, 1.0), (0.48, 1.0), (0.72, 1.25), (0.96, 1.5), (2.0, 1.5)],
)
def test_aim_speed_follows_the_accepted_dot_speed(speed: float, expected: float) -> None:
    assert aim_speed(speed) == expected
