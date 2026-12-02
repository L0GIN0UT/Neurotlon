"""Pure scoring: totals and ranking are always computed from section results (decision 13).

Team score by `docs/rules.md`: in every discipline the physical and the BCI part are added up,
the winner takes 1 point, a draw gives 1 point to both. Personal totals are a separate sum of
section points.
"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import Protocol

COUNTED_STATUSES = frozenset({"confirmed", "locked"})
SECTIONS = ("bci", "physical")
DISCIPLINES = ("darts", "football", "pong")


@dataclass(frozen=True)
class ResultIn:
    id: int
    participant_id: int
    discipline: str
    section: str
    outcome: str
    points: int | None
    wins: int | None
    status: str
    voided: bool = False
    session_id: str = ""
    components: tuple[int, int] | None = None  # football: (snake, goal)
    technical: bool = False  # pong: technical win set by the admin


@dataclass(frozen=True)
class ParticipantIn:
    id: int
    code: str
    display_name: str | None
    team_id: int | None
    number_in_team: int | None = None


@dataclass(frozen=True)
class TeamIn:
    id: int
    number: int
    name: str
    color: str


@dataclass(frozen=True)
class DisciplineIn:
    code: str
    win_points: int
    goal_balls: int = 3  # football: shots at the goal


@dataclass(frozen=True)
class ParticipantScore:
    participant_id: int
    total: int = 0
    bci_points: int = 0
    physical_points: int = 0
    sections_passed: int = 0
    conflicts: int = 0
    by_discipline: dict[str, int] = field(default_factory=dict)
    by_section: dict[tuple[str, str], int] = field(default_factory=dict)
    passed_by_discipline: dict[str, int] = field(default_factory=dict)
    conflicts_by_discipline: dict[str, int] = field(default_factory=dict)
    awaiting_technical: int = 0  # pong wins that count only after a technical win


@dataclass(frozen=True)
class TopEntry:
    """One line of a discipline's top list on the scoreboard."""

    rank: int | None  # None: undecided (conflict), not placed
    participant_id: int
    number: int
    points: int
    sections_passed: int
    pending: bool


@dataclass(frozen=True)
class TeamScore:
    team_id: int
    rank: int
    score: int  # discipline points, 0..3
    sections_passed: int
    by_discipline: dict[str, int]  # the team's value: darts sum, football K, pong matches
    discipline_points: dict[str, int]
    snake: int
    goal: int
    football_legacy: int  # counted football results without components: not in K
    finished: bool
    members: list[ParticipantScore]


def group_live(results: Iterable[ResultIn]) -> dict[tuple[int, str, str], list[ResultIn]]:
    """Non-voided confirmed/locked results per (participant, discipline, section)."""
    groups: dict[tuple[int, str, str], list[ResultIn]] = defaultdict(list)
    for result in results:
        if not result.voided and result.status in COUNTED_STATUSES:
            groups[(result.participant_id, result.discipline, result.section)].append(result)
    return groups


def awaiting_technical(results: Iterable[ResultIn]) -> set[int]:
    """Ids of pong results whose `wins=1` was sent without a finished opponent.

    They are kept as sent but score nothing, for the team or the player, until the admin sets
    a technical win."""
    live = [r for r in results if not r.voided and r.discipline == "pong"]
    finished: dict[str, set[int]] = defaultdict(set)
    for r in live:
        if r.outcome == "completed":
            finished[r.session_id].add(r.participant_id)
    return {
        r.id
        for r in live
        if r.outcome == "completed"
        and r.wins == 1
        and not r.technical
        and not finished[r.session_id] - {r.participant_id}
    }


def pong_matches(
    results: Iterable[ResultIn], participants: Iterable[ParticipantIn]
) -> dict[int, int]:
    """Pong matches won per team id, both parts together.

    A match is one pong session: two counted results, both completed, exactly one with wins=1,
    or a technical win the admin set for the one player (the opponent did not finish).
    A session where either player's section is in a conflict, or whose rows are voided or not
    yet confirmed, is not a match yet. Only teams that have a match are listed.
    """
    team_of = {p.id: p.team_id for p in participants}
    sessions: dict[str, list[ResultIn]] = defaultdict(list)
    for rows in group_live(results).values():
        if len(rows) == 1 and rows[0].discipline == "pong":
            sessions[rows[0].session_id].append(rows[0])
    won: dict[int, int] = {}
    for rows in sessions.values():
        technical = [r for r in rows if r.technical and r.wins == 1]
        if technical:
            team = team_of.get(technical[0].participant_id)
            if team is not None:
                won[team] = won.get(team, 0) + 1
            continue
        if len(rows) != 2 or any(r.outcome != "completed" for r in rows):
            continue
        winners = [r for r in rows if r.wins == 1]
        if len(winners) != 1 or sum(r.wins or 0 for r in rows) != 1:
            continue
        teams = [team_of.get(r.participant_id) for r in rows]
        if len(set(teams)) != 2 or None in teams:  # same team or a player without one
            continue
        for row, team_id in zip(rows, teams, strict=True):
            assert team_id is not None
            won[team_id] = won.get(team_id, 0) + (row.wins or 0)
    return won


def football_k(snake: int, goal: int, goal_balls: int = 3) -> int:
    """floor(snake / 5 + goal / goal_balls) in whole numbers."""
    return (goal_balls * snake + 5 * goal) // (5 * goal_balls)


def is_final(results: Iterable[ResultIn]) -> bool:
    """The results are locked: there is at least one and no live one is left unlocked."""
    live = [r.status for r in results if not r.voided]
    return bool(live) and all(status == "locked" for status in live)


@dataclass(frozen=True)
class Tally:
    """One team in one discipline."""

    value: int = 0  # darts: sum of points; football: K; pong: matches won
    points: int = 0  # discipline point: 0 or 1
    snake: int = 0
    goal: int = 0
    legacy: int = 0


def discipline_tallies(
    results: Iterable[ResultIn],
    participants: Iterable[ParticipantIn],
    team_ids: Iterable[int],
    goal_balls: int = 3,
) -> dict[str, dict[int, Tally]]:
    """Value and point of every team in every discipline.

    A discipline without a single counted result that enters a team value gives no point.
    """
    rows = list(results)
    people = list(participants)
    teams = list(team_ids)
    team_of = {p.id: p.team_id for p in people}
    darts: dict[int, int] = {}
    snake: dict[int, int] = defaultdict(int)
    goal: dict[int, int] = defaultdict(int)
    legacy: dict[int, int] = defaultdict(int)
    football: set[int] = set()  # teams with at least one result that enters K
    for group in group_live(rows).values():
        if len(group) != 1 or group[0].outcome != "completed":
            continue
        row = group[0]
        team_id = team_of.get(row.participant_id)
        if team_id not in teams:
            continue
        assert team_id is not None
        if row.discipline == "darts":
            darts[team_id] = darts.get(team_id, 0) + (row.points or 0)
        elif row.discipline == "football":
            if row.components is None:
                legacy[team_id] += 1
                continue
            football.add(team_id)
            snake[team_id] += row.components[0]
            goal[team_id] += row.components[1]
    values: dict[str, dict[int, int]] = {
        "darts": darts,
        "football": {t: football_k(snake[t], goal[t], goal_balls) for t in football},
        "pong": pong_matches(rows, people),
    }
    tallies: dict[str, dict[int, Tally]] = {}
    for code in DISCIPLINES:
        found = values[code]
        best = max((found.get(t, 0) for t in teams), default=0) if found else None
        tallies[code] = {}
        for team_id in teams:
            value = found.get(team_id, 0)
            tally = Tally(value=value, points=int(value == best))
            if code == "football":
                tally = replace(
                    tally, snake=snake[team_id], goal=goal[team_id], legacy=legacy[team_id]
                )
            tallies[code][team_id] = tally
    return tallies


TOP_LIMIT = 5


def top_players(
    members: Iterable[ParticipantScore],
    numbers: dict[int, int],
    discipline: str,
    limit: int = TOP_LIMIT,
) -> list[TopEntry]:
    """Best players of one team in one discipline (physical + BCI points).

    The first `limit` entries are ranked 1..limit: points desc, sections passed in the discipline
    desc, number in team asc; players with no counted result are left out. Players whose section
    in this discipline is in a conflict take no place: they follow as extra entries with
    `rank=None` and `pending=True`, so the admin's open question is never cut off.
    """
    counted = []
    pending = []
    for m in members:
        row = (m, m.by_discipline.get(discipline, 0), m.passed_by_discipline.get(discipline, 0))
        if m.conflicts_by_discipline.get(discipline):
            pending.append(row)
        elif discipline in m.by_discipline:
            counted.append(row)

    def order(r: tuple[ParticipantScore, int, int]) -> tuple[int, int, int]:
        return (-r[1], -r[2], numbers.get(r[0].participant_id, 0))

    def entry(rank: int | None, r: tuple[ParticipantScore, int, int]) -> TopEntry:
        m, points, passed = r
        return TopEntry(
            rank=rank,
            participant_id=m.participant_id,
            number=numbers.get(m.participant_id, 0),
            points=points,
            sections_passed=passed,
            pending=rank is None,
        )

    counted.sort(key=order)
    pending.sort(key=order)
    return [entry(i, r) for i, r in enumerate(counted[:limit], start=1)] + [
        entry(None, r) for r in pending
    ]


class SectionScoring(Protocol):
    """Points for one counted section result."""

    def score(self, result: ResultIn, discipline: DisciplineIn) -> int: ...


class PlaceholderScoring:
    """Заглушка до утверждения методики подсчёта очков (решение 14).

    Заменяется реализацией SectionScoring без изменения остального расчёта.
    """

    def score(self, result: ResultIn, discipline: DisciplineIn) -> int:
        if result.outcome != "completed":
            return 0
        if discipline.code == "pong":
            return (result.wins or 0) * discipline.win_points
        return result.points or 0


def score_participants(
    results: Iterable[ResultIn],
    participants: Iterable[ParticipantIn],
    disciplines: Iterable[DisciplineIn],
    scoring: SectionScoring,
) -> dict[int, ParticipantScore]:
    rows_in = list(results)
    waiting = awaiting_technical(rows_in)
    by_code = {d.code: d for d in disciplines}
    per_person: dict[int, list[list[ResultIn]]] = defaultdict(list)
    for (participant_id, _, _), rows in group_live(rows_in).items():
        per_person[participant_id].append(rows)

    scores: dict[int, ParticipantScore] = {}
    for person in participants:
        total = bci = physical = 0
        passed = conflicts = unconfirmed = 0
        by_discipline: dict[str, int] = {}
        by_section: dict[tuple[str, str], int] = {}
        passed_by: dict[str, int] = {}
        conflicts_by: dict[str, int] = {}
        for rows in per_person.get(person.id, []):
            if len(rows) > 1:  # conflict: counts as nothing until resolved
                conflicts += 1
                conflicts_by[rows[0].discipline] = conflicts_by.get(rows[0].discipline, 0) + 1
                continue
            row = rows[0]
            if row.id in waiting:
                unconfirmed += 1
                row = replace(row, wins=0)
            points = scoring.score(row, by_code[row.discipline])
            total += points
            passed += row.outcome == "completed"
            passed_by[row.discipline] = passed_by.get(row.discipline, 0) + (
                row.outcome == "completed"
            )
            if row.section == "bci":
                bci += points
            else:
                physical += points
            by_discipline[row.discipline] = by_discipline.get(row.discipline, 0) + points
            by_section[(row.discipline, row.section)] = points
        scores[person.id] = ParticipantScore(
            person.id,
            total,
            bci,
            physical,
            passed,
            conflicts,
            by_discipline,
            by_section,
            passed_by,
            conflicts_by,
            unconfirmed,
        )
    return scores


def score_teams(
    results: Iterable[ResultIn],
    participants: Iterable[ParticipantIn],
    teams: Iterable[TeamIn],
    disciplines: Iterable[DisciplineIn],
    scoring: SectionScoring | None = None,
) -> list[tuple[TeamIn, TeamScore]]:
    """Teams by discipline points (equal points share a rank, then by team number).

    `scoring` is only used for the personal totals of the members.
    """
    rows = list(results)
    people = list(participants)
    discipline_list = list(disciplines)
    team_list = list(teams)
    scores = score_participants(rows, people, discipline_list, scoring or PlaceholderScoring())
    sections_needed = len(discipline_list) * len(SECTIONS)
    members: dict[int, list[ParticipantScore]] = defaultdict(list)
    for person in sorted(people, key=lambda p: p.code):
        if person.team_id is not None:
            members[person.team_id].append(scores[person.id])
    balls = next((d.goal_balls for d in discipline_list if d.code == "football"), 3)
    tallies = discipline_tallies(rows, people, [t.id for t in team_list], balls)

    unranked: list[tuple[TeamIn, TeamScore]] = []
    for team in team_list:
        group = members.get(team.id, [])
        own = {code: tallies[code][team.id] for code in DISCIPLINES}
        score = TeamScore(
            team_id=team.id,
            rank=0,
            score=sum(t.points for t in own.values()),
            sections_passed=sum(m.sections_passed for m in group),
            by_discipline={code: t.value for code, t in own.items()},
            discipline_points={code: t.points for code, t in own.items()},
            snake=own["football"].snake,
            goal=own["football"].goal,
            football_legacy=own["football"].legacy,
            finished=bool(group) and all(m.sections_passed == sections_needed for m in group),
            members=group,
        )
        unranked.append((team, score))

    ranked = [
        (team, replace(score, rank=1 + sum(1 for _, o in unranked if o.score > score.score)))
        for team, score in unranked
    ]
    ranked.sort(key=lambda item: (item[1].rank, item[0].number))
    return ranked
