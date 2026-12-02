"""Team score by docs/rules.md: one point per discipline, both parts added up."""

import pytest

from neurotlon_server.scoring import (
    DisciplineIn,
    PlaceholderScoring,
    ResultIn,
    awaiting_technical,
    discipline_tallies,
    football_k,
    is_final,
    score_participants,
    score_teams,
)

from .test_scoring import DISCIPLINES, _teams, person, pong, res

PEOPLE = [person(1, 1), person(2, 2), person(3, 1), person(4, 2)]


def football(id: int, participant: int, snake: int, goal: int, section: str = "bci") -> ResultIn:
    return res(id, participant, "football", section, points=snake + goal, components=(snake, goal))


def values(results: list[ResultIn], discipline: str) -> dict[int, int]:
    return {t: s.value for t, s in discipline_tallies(results, PEOPLE, [1, 2])[discipline].items()}


def points(results: list[ResultIn], discipline: str) -> dict[int, int]:
    return {t: s.points for t, s in discipline_tallies(results, PEOPLE, [1, 2])[discipline].items()}


@pytest.mark.parametrize(
    ("snake", "goal", "k"),
    [
        (63, 32, 23),  # the example of docs/rules.md: floor(12.6 + 10.67)
        (0, 0, 0),
        (4, 2, 1),
        (5, 0, 1),
        (0, 3, 1),
        (5, 3, 2),
        (10, 3, 3),  # exactly 3.0: no float rounding below
        (20, 12, 8),
        (3, 4, 1),
        (2, 2, 1),
        (1, 2, 0),
    ],
)
def test_football_k(snake: int, goal: int, k: int) -> None:
    assert football_k(snake, goal) == k


def test_football_k_is_exact_for_every_sum() -> None:
    for balls in range(1, 11):
        for snake in range(101):
            for goal in range(101):
                k = football_k(snake, goal, balls)
                assert 5 * balls * k <= balls * snake + 5 * goal < 5 * balls * (k + 1)


@pytest.mark.parametrize(
    ("snake", "goal", "balls", "k"),
    [(63, 32, 5, 19), (5, 5, 5, 2), (10, 7, 7, 3), (0, 1, 1, 1), (4, 9, 10, 1)],
)
def test_football_k_divides_goals_by_the_number_of_shots(
    snake: int, goal: int, balls: int, k: int
) -> None:
    assert football_k(snake, goal, balls) == k


def test_football_sums_components_over_both_parts_and_players() -> None:
    results = [
        football(1, 1, 5, 3),
        football(2, 1, 4, 2, "physical"),
        football(3, 3, 5, 3),
        football(4, 2, 5, 1),
    ]
    tally = discipline_tallies(results, PEOPLE, [1, 2])["football"]
    assert (tally[1].snake, tally[1].goal, tally[1].value) == (14, 8, 5)
    assert (tally[2].snake, tally[2].goal, tally[2].value) == (5, 1, 1)
    assert points(results, "football") == {1: 1, 2: 0}


def test_football_floor_is_applied_to_the_team_sum_not_per_player() -> None:
    # two players with 4 + 0 each: separately floor(0.8) = 0, together floor(1.6) = 1
    assert values([football(1, 1, 4, 0), football(2, 3, 4, 0)], "football") == {1: 1, 2: 0}


def test_football_without_components_is_not_in_k_and_is_counted_as_legacy() -> None:
    results = [res(1, 1, "football", points=10), football(2, 2, 5, 0)]
    tally = discipline_tallies(results, PEOPLE, [1, 2])["football"]
    assert (tally[1].value, tally[1].legacy, tally[2].value, tally[2].legacy) == (0, 1, 1, 0)
    assert points(results, "football") == {1: 0, 2: 1}


def test_only_legacy_football_results_give_no_point() -> None:
    results = [res(1, 1, "football", points=10), res(2, 2, "football", points=1)]
    assert points(results, "football") == {1: 0, 2: 0}


def test_darts_sum_of_both_parts() -> None:
    results = [
        res(1, 1, points=60),
        res(2, 1, section="physical", points=45),
        res(3, 3, points=5),
        res(4, 2, points=100),
    ]
    assert values(results, "darts") == {1: 110, 2: 100}
    assert points(results, "darts") == {1: 1, 2: 0}


@pytest.mark.parametrize("value", [0, 7])
def test_draw_gives_both_teams_a_point(value: int) -> None:
    results = [res(1, 1, points=value), res(2, 2, points=value)]
    assert points(results, "darts") == {1: 1, 2: 1}


def test_football_draw_by_k_with_different_sums() -> None:
    results = [football(1, 1, 5, 0), football(2, 2, 0, 3)]  # both K = 1
    assert points(results, "football") == {1: 1, 2: 1}


def test_discipline_without_results_gives_nothing() -> None:
    tallies = discipline_tallies([], PEOPLE, [1, 2])
    assert list(tallies) == ["darts", "football", "pong"]
    assert all(t.points == 0 and t.value == 0 for d in tallies.values() for t in d.values())


@pytest.mark.parametrize(
    "result",
    [
        res(1, 1, points=9, voided=True),
        res(1, 1, points=9, status="entered"),
        res(1, 1, outcome="not_completed", points=None),
    ],
)
def test_discipline_without_a_counted_completed_result_gives_nothing(result: ResultIn) -> None:
    assert points([result], "darts") == {1: 0, 2: 0}


def test_a_team_without_results_counts_as_zero() -> None:
    assert points([res(1, 1, points=3)], "darts") == {1: 1, 2: 0}
    assert points([res(1, 1, points=0)], "darts") == {1: 1, 2: 1}


def test_conflicted_section_is_not_in_the_team_value() -> None:
    results = [res(1, 1, points=50), res(2, 1, points=60), res(3, 2, points=1)]
    assert values(results, "darts") == {1: 0, 2: 1}


def test_pong_value_is_matches_won_in_both_parts() -> None:
    results = [
        pong(1, 1, 1, "a"),
        pong(2, 2, 0, "a"),
        pong(3, 1, 1, "b", section="physical"),
        pong(4, 2, 0, "b", section="physical"),
        pong(5, 4, 1, "c"),
        pong(6, 3, 0, "c"),
    ]
    assert values(results, "pong") == {1: 2, 2: 1}
    assert points(results, "pong") == {1: 1, 2: 0}


def test_total_score_is_at_most_three_and_draws_count_for_both() -> None:
    results = [
        res(1, 1, points=5),
        res(2, 2, points=5),
        football(3, 1, 5, 3),
        football(4, 2, 5, 3),
        pong(5, 1, 1, "a"),
        pong(6, 2, 0, "a"),
        pong(7, 1, 0, "b", section="physical"),
        pong(8, 2, 1, "b", section="physical"),
    ]
    scored = score_teams(results, PEOPLE, _teams(1, 2), DISCIPLINES)
    assert [(s.score, s.rank) for _, s in scored] == [(3, 1), (3, 1)]


def test_goal_balls_of_the_football_rules_reach_the_team_value() -> None:
    disciplines = [DisciplineIn("darts", 10), DisciplineIn("football", 10, 5)]
    scored = score_teams([football(1, 1, 5, 5)], PEOPLE, _teams(1), disciplines)
    assert scored[0][1].by_discipline["football"] == 2


def test_technical_win_is_a_match_without_a_finished_opponent() -> None:
    results = [
        pong(1, 1, 1, "t", technical=True),
        res(2, 2, "pong", outcome="not_completed", points=None, session="t"),
        pong(3, 3, 1, "auto"),  # a walkover the admin has not confirmed
        res(4, 4, "pong", outcome="not_completed", points=None, session="auto"),
    ]
    assert values(results, "pong") == {1: 1, 2: 0}
    assert points(results, "pong") == {1: 1, 2: 0}


@pytest.mark.parametrize(
    ("statuses", "final"),
    [([], False), (["locked"], True), (["locked", "confirmed"], False), (["confirmed"], False)],
)
def test_results_are_final_when_everything_live_is_locked(statuses: list[str], final: bool) -> None:
    results = [res(i, i, status=status) for i, status in enumerate(statuses, start=1)]
    assert is_final([*results, res(99, 9, status="confirmed", voided=True)]) is final


def walkover(session: str = "w") -> list[ResultIn]:
    return [
        pong(1, 1, 1, session),
        res(2, 2, "pong", outcome="not_completed", points=None, session=session),
    ]


def personal(results: list[ResultIn]) -> int:
    return score_participants(results, PEOPLE, DISCIPLINES, PlaceholderScoring())[1].total


def test_an_automatic_walkover_win_scores_nothing_until_the_admin_confirms() -> None:
    results = walkover()
    assert awaiting_technical(results) == {1}
    assert (personal(results), values(results, "pong")) == (0, {1: 0, 2: 0})
    confirmed = [pong(1, 1, 1, "w", technical=True), results[1]]
    assert awaiting_technical(confirmed) == set()
    assert (personal(confirmed), values(confirmed, "pong")) == (10, {1: 1, 2: 0})


def test_an_opponent_without_a_live_row_does_not_finish_the_match() -> None:
    alone = [pong(1, 1, 1, "w")]
    voided = [pong(1, 1, 1, "w"), pong(2, 2, 0, "w", voided=True)]
    assert awaiting_technical(alone) == awaiting_technical(voided) == {1}


def test_a_finished_match_and_a_loser_wait_for_nothing() -> None:
    finished = [pong(1, 1, 1, "m"), pong(2, 2, 0, "m")]
    lost = [
        pong(1, 1, 0, "w"),
        res(2, 2, "pong", outcome="not_completed", points=None, session="w"),
    ]
    assert awaiting_technical(finished) == awaiting_technical(lost) == set()
    assert personal(finished) == 10


def test_the_walkover_section_still_counts_as_passed() -> None:
    score = score_participants(walkover(), PEOPLE, DISCIPLINES, PlaceholderScoring())[1]
    assert (score.sections_passed, score.awaiting_technical) == (1, 1)
