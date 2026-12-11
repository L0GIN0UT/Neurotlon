"""`launch.json`: разбор и проверка (схема `Launch` из `shared/game-launch.schema.json`)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from neurotlon_bridge.source import PROFILES
from neurotlon_contracts.contract import schema_problem

Side = Literal["left", "right"]

# поля `launch.rules` своей дисциплины; остальные игра игнорирует
RULE_FIELDS: dict[str, tuple[str, ...]] = {
    "pong": ("points_to_win", "sets"),
    "darts": ("throws", "reach_force", "circle_hold_s", "circle_expand_s"),
    "football": ("goal_balls", "element_limit_s", "single_sensor", "reach_force"),
}

# `reach_force` (дартс, футбол): сила рывка, с которой дротик долетает, а удар докатывается
REACH_FORCE_MIN = 0.35
REACH_FORCE_MAX = 0.9
REACH_FORCE_DEFAULT = 0.6
# `circle_hold_s` (дартс): сколько секунд после открытия глаз окружность прицела держит размер
CIRCLE_HOLD_MIN = 0.0
CIRCLE_HOLD_MAX = 5.0
CIRCLE_HOLD_DEFAULT = 1.0
# `circle_expand_s` (дартс): за сколько секунд затем окружность расширяется до исходной
CIRCLE_EXPAND_MIN = 1.0
CIRCLE_EXPAND_MAX = 10.0
CIRCLE_EXPAND_DEFAULT = 3.0

# дробные настройки; остальные числовые поля `launch.rules` целые
_FRACTIONAL_RULES = ("reach_force", "circle_hold_s", "circle_expand_s")


def _clamped(value: object, low: float, high: float, default: float) -> float:
    """Не число или NaN: значение по умолчанию; вне границ: ближайшая граница."""
    if isinstance(value, bool) or not isinstance(value, int | float) or value != value:
        return default
    return float(min(max(value, low), high))


def normalize_reach_force(value: object) -> float:
    return _clamped(value, REACH_FORCE_MIN, REACH_FORCE_MAX, REACH_FORCE_DEFAULT)


def normalize_circle_hold(value: object) -> float:
    return _clamped(value, CIRCLE_HOLD_MIN, CIRCLE_HOLD_MAX, CIRCLE_HOLD_DEFAULT)


def normalize_circle_expand(value: object) -> float:
    return _clamped(value, CIRCLE_EXPAND_MIN, CIRCLE_EXPAND_MAX, CIRCLE_EXPAND_DEFAULT)


class LaunchError(ValueError):
    """`launch.json` не читается или нарушает контракт."""


@dataclass(frozen=True)
class Participant:
    code: str
    display_name: str | None
    side: Side | None = None  # только понг


@dataclass(frozen=True)
class LaunchRules:
    """Настройки правил из `launch.rules`; не переданное поле — значение по умолчанию схемы."""

    points_to_win: int = 5  # понг
    sets: int = 1  # понг
    throws: int = 3  # дартс
    goal_balls: int = 3  # футбол
    element_limit_s: int = 90  # футбол
    single_sensor: bool = False  # футбол
    reach_force: float = REACH_FORCE_DEFAULT  # дартс и футбол, всегда в границах
    circle_hold_s: float = CIRCLE_HOLD_DEFAULT  # дартс, всегда в границах
    circle_expand_s: float = CIRCLE_EXPAND_DEFAULT  # дартс, всегда в границах

    def __post_init__(self) -> None:
        object.__setattr__(self, "reach_force", normalize_reach_force(self.reach_force))
        object.__setattr__(self, "circle_hold_s", normalize_circle_hold(self.circle_hold_s))
        object.__setattr__(self, "circle_expand_s", normalize_circle_expand(self.circle_expand_s))


DARTS_POINTS_PER_THROW = 2  # лучший бросок дартса: 2 очка
FOOTBALL_SNAKE_POINTS = 5  # конусов в змейке


def default_section_limit(discipline: str, rules: LaunchRules) -> int | None:
    """Лимит очков за секцию по правилам: дартс `2 * throws`, футбол `5 + goal_balls`.

    Понг не ограничен. Сама игра берёт лимит только из `launch.max_points`."""
    if discipline == "darts":
        return DARTS_POINTS_PER_THROW * rules.throws
    if discipline == "football":
        return FOOTBALL_SNAKE_POINTS + rules.goal_balls
    return None


@dataclass(frozen=True)
class LaunchInfo:
    session_id: str
    discipline: str
    duration_s: int
    participants: tuple[Participant, ...]
    bridge_host: str
    bridge_port: int
    result_path: Path
    fullscreen: bool = True
    max_points: int | None = None  # лимит очков за секцию (дартс, футбол); нет у понга
    declared_signals: tuple[str, ...] | None = None  # `launch.signals`; None: поля нет
    rules: LaunchRules = LaunchRules()

    @property
    def signals(self) -> tuple[str, ...]:
        """Сигналы моста для игры: `launch.signals`, без поля — набор дисциплины по умолчанию."""
        return self.declared_signals or PROFILES[self.discipline]

    @property
    def is_pong(self) -> bool:
        return self.discipline == "pong"

    def by_side(self, side: Side) -> Participant:
        for participant in self.participants:
            if participant.side == side:
                return participant
        raise LookupError(side)

    def signal_of(self, participant: Participant) -> str:
        """Сигнал игрока в понге (`emg_left` / `emg_right`)."""
        if participant.side is None:
            raise LookupError(f"у {participant.code} нет стороны")
        return f"emg_{participant.side}"

    @classmethod
    def from_dict(cls, data: object) -> LaunchInfo:
        problem = schema_problem("Launch", data)
        if problem:
            raise LaunchError(f"launch.json не проходит схему: {problem}")
        assert isinstance(data, dict)
        participants = tuple(_participant(p) for p in data["participants"])
        discipline: str = data["discipline"]
        _check_participants(discipline, participants)
        bridge: dict[str, Any] = data["bridge"]
        return cls(
            session_id=data["session_id"],
            discipline=discipline,
            duration_s=data["duration_s"],
            participants=participants,
            bridge_host=bridge["host"],
            bridge_port=bridge["port"],
            result_path=Path(data["result_path"]),
            fullscreen=bool(data.get("fullscreen", True)),
            max_points=data.get("max_points"),
            declared_signals=_signals(data.get("signals")),
            rules=_rules(discipline, data.get("rules", {})),
        )

    @classmethod
    def from_file(cls, path: Path) -> LaunchInfo:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise LaunchError(f"launch.json не читается: {exc}") from exc
        return cls.from_dict(data)

    @classmethod
    def from_args(cls, argv: Sequence[str]) -> LaunchInfo:
        """Найти `--launch <путь>` (или `--launch=<путь>`) в аргументах и прочитать файл."""
        for i, arg in enumerate(argv):
            if arg == "--launch" and i + 1 < len(argv):
                return cls.from_file(Path(argv[i + 1]))
            if arg.startswith("--launch="):
                return cls.from_file(Path(arg.removeprefix("--launch=")))
        raise LaunchError("не передан аргумент --launch <путь к launch.json>")


def _participant(raw: dict[str, Any]) -> Participant:
    return Participant(raw["code"], raw["display_name"], raw.get("side"))


def _signals(raw: list[str] | None) -> tuple[str, ...] | None:
    return None if raw is None else tuple(sorted(raw))  # порядок в файле не важен


def _rules(discipline: str, raw: dict[str, Any]) -> LaunchRules:
    values: dict[str, Any] = {k: raw[k] for k in RULE_FIELDS[discipline] if k in raw}
    for name, value in values.items():
        if name not in _FRACTIONAL_RULES and not isinstance(value, bool):
            values[name] = int(value)  # схема считает 5.0 целым числом
    return LaunchRules(**values)


def _check_participants(discipline: str, participants: tuple[Participant, ...]) -> None:
    if discipline != "pong":
        if len(participants) != 1:
            raise LaunchError(f"{discipline}: нужен один участник, получено {len(participants)}")
        return
    sides = sorted(p.side or "" for p in participants)
    if sides != ["left", "right"]:
        raise LaunchError("pong: нужны два участника со сторонами left и right")
