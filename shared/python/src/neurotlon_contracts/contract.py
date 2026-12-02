"""Правила обмена «лаунчер <-> игра» из `shared/game-launch.md`.

Единственное место, где проверяется `launch.json` и `result.json`: лаунчер, SDK игр и
`neurotlon-game-check` импортируют эти функции, а не копируют правила.
Нарушение возвращается текстом (по-русски), `None` — всё в порядке.
"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from functools import cache
from pathlib import Path
from typing import Any, Protocol

from jsonschema import Draft202012Validator, ValidationError

PROTOCOL = 1
SHARED_ENV = "NEUROTLON_SHARED"
RESULT_REASON_MAX = 200


class EntryLike(Protocol):
    """Запись результата участника (launcher.GameEntry, sdk.ResultEntry)."""

    @property
    def participant_code(self) -> str: ...

    @property
    def outcome(self) -> str: ...

    @property
    def wins(self) -> int | None: ...


def shared_dir() -> Path:
    """Папка `shared/`: переменная `NEUROTLON_SHARED` или корень монорепозитория."""
    env = os.environ.get(SHARED_ENV)
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[3]


@cache
def _launch_defs() -> dict[str, Any]:
    text = (shared_dir() / "game-launch.schema.json").read_text(encoding="utf-8")
    defs: dict[str, Any] = json.loads(text)["$defs"]
    return defs


class SchemaUnavailableError(Exception):
    """Схема из `shared/` не найдена или повреждена; сообщение по-русски."""


BRIDGE_SCHEMA_MISSING = "не найдена схема протокола моста (shared/bridge-protocol.schema.json)"


@cache
def eeg_methods() -> tuple[str, ...]:
    """Методы обработки ЭЭГ из `bridge-protocol.schema.json` (`EegMethod`)."""
    try:
        text = (shared_dir() / "bridge-protocol.schema.json").read_text(encoding="utf-8")
        methods = json.loads(text)["$defs"]["EegMethod"]["enum"]
        if not methods or not all(isinstance(m, str) for m in methods):
            raise ValueError("empty enum")
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise SchemaUnavailableError(BRIDGE_SCHEMA_MISSING) from exc
    return tuple(methods)


def launch_validator(name: str) -> Draft202012Validator:
    """Валидатор определения (`Launch`, `Result`, ...) из game-launch.schema.json."""
    return Draft202012Validator({"$ref": f"#/$defs/{name}", "$defs": _launch_defs()})


def schema_problem(name: str, data: object) -> str | None:
    try:
        launch_validator(name).validate(data)
    except ValidationError as exc:
        return exc.message
    return None


def points_limit_problem(
    discipline: str, points: Sequence[tuple[str, int]], max_points: int | None
) -> str | None:
    """Дартс и футбол: `points` не больше лимита секции; у понга `points` — счёт игры."""
    if max_points is None or discipline == "pong":
        return None
    for code, value in points:
        if value > max_points:
            return f"у {code} points {value:g} больше лимита секции {max_points}"
    return None


def entries_problem(discipline: str, entries: Sequence[EntryLike]) -> str | None:
    """Правила сервера (`_validate_entries`); нарушение там даёт 422."""
    expected = 2 if discipline == "pong" else 1
    if len(entries) != expected or len({e.participant_code for e in entries}) != expected:
        return f"{discipline}: нужно ровно {expected} участник(ов) в результате"
    if discipline != "pong":
        if any(e.wins is not None for e in entries):
            return f"wins допустимы только в понге, а не в {discipline}"
        return None
    return pong_winner_problem(entries)


def pong_winner_problem(entries: Sequence[EntryLike]) -> str | None:
    """Понг: если завершили оба, `wins` есть у обоих и ровно у одного равно 1."""
    wins = [e.wins for e in entries]
    if all(e.outcome == "completed" for e in entries) and (
        None in wins or sum(w or 0 for w in wins) != 1
    ):
        return "понг: при двух завершивших wins есть у обоих, ровно у одного 1"
    return None


def raw_entries_problem(raw_entries: Sequence[dict[str, Any]], codes: Sequence[str]) -> str | None:
    """Записи из JSON: те же участники, что в сессии; points и wins только где положено."""
    by_code = {e["participant_code"]: e for e in raw_entries}
    if len(by_code) != len(raw_entries) or set(by_code) != set(codes):
        return "записи result.json не соответствуют участникам сессии"
    for code in codes:
        raw = by_code[code]
        if raw["outcome"] == "completed":
            if "points" not in raw:
                return f"у {code} нет points при completed"
        elif "points" in raw or "wins" in raw:
            return f"у {code} есть points или wins при not_completed"
    return None


def entry_details_problem(discipline: str, raw_entries: Sequence[dict[str, Any]]) -> str | None:
    """Необязательные `components` (футбол) и `sets` (понг) после проверки схемой (границы)."""
    for raw in raw_entries:
        code = raw["participant_code"]
        for field, owner in (("components", "football"), ("sets", "pong")):
            if field not in raw:
                continue
            if discipline != owner:
                return f"у {code} {field} допустимы только в {owner}, а не в {discipline}"
            if raw["outcome"] != "completed":
                return f"у {code} есть {field} при not_completed"
        components = raw.get("components")
        if components is not None and "points" in raw:
            total = components["snake"] + components["goal"]
            if total != raw["points"]:
                return f"у {code} сумма components {total:g} не равна points {raw['points']:g}"
        if "sets" in raw and "points" in raw:
            own = sum(mine for mine, _ in raw["sets"])
            if own != raw["points"]:
                return (
                    f"у {code} сумма своих очков по sets {own:g} не равна points {raw['points']:g}"
                )
    return _pong_sets_problem(raw_entries) if discipline == "pong" else None


def _pong_sets_problem(raw_entries: Sequence[dict[str, Any]]) -> str | None:
    """Сеты двух доигравших: есть у обоих, зеркальны, победитель матча взял больше сетов.

    Число сыгранных сетов может быть любым. Если кто-то не завершил, сравнивать не с чем.
    """
    if len(raw_entries) != 2 or any(e["outcome"] != "completed" for e in raw_entries):
        return None
    first, second = (e.get("sets") for e in raw_entries)
    if first is None and second is None:
        return None
    if first is None or second is None:
        return "понг: sets есть только у одного из двух завершивших"
    if [list(row) for row in second] != [[theirs, mine] for mine, theirs in first]:
        return "понг: sets двух участников не зеркальны"
    for raw in raw_entries:
        if "wins" not in raw:
            continue  # об отсутствии wins сообщает `pong_winner_problem`
        won = sum(mine > theirs for mine, theirs in raw["sets"])
        lost = sum(theirs > mine for mine, theirs in raw["sets"])
        if (raw["wins"] == 1) != (won > lost):
            return "понг: wins 1 должен быть у выигравшего больше сетов"
    return None


class RawEntry:
    """Запись из разобранного JSON в виде `EntryLike`."""

    def __init__(self, raw: dict[str, Any]) -> None:
        self.participant_code: str = raw["participant_code"]
        self.outcome: str = raw["outcome"]
        self.wins: int | None = raw.get("wins")


def result_problem(
    data: object,
    *,
    session_id: str,
    discipline: str,
    codes: Sequence[str],
    max_points: int | None = None,
) -> str | None:
    """Полная проверка разобранного result.json против запущенной сессии."""
    problem = schema_problem("Result", data)
    if problem:
        return f"result.json не проходит схему: {problem}"
    assert isinstance(data, dict)
    if data["session_id"] != session_id:
        return "session_id в result.json не совпадает с запущенной сессией"
    if data["status"] == "aborted":
        return None
    raw: list[dict[str, Any]] = data["entries"]
    problem = raw_entries_problem(raw, codes)
    if problem:
        return problem
    problem = entries_problem(discipline, [RawEntry(e) for e in raw]) or entry_details_problem(
        discipline, raw
    )
    if problem:
        return problem
    return points_limit_problem(
        discipline,
        [(e["participant_code"], e["points"]) for e in raw if e["outcome"] == "completed"],
        max_points,
    )
