"""Круги калибровки ЭЭГ: что делать после круга и с какой скоростью точки. Чистые функции.

Решение по самому кругу (`verdict`) принимает мост (`shared/bridge-protocol.md`, «Круги
калибровки»); здесь по засчитанным кругам выбирается следующий шаг. Круги, прерванные связью или
кнопкой, не засчитываются. Скорость точки - предел в высотах окна в секунду.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from neurotlon_contracts.eeg_blocks import DOT_SPEED_MAX, ROUNDS_MAX, DotSpeed, RoundVerdict

# пределы настроек скорости; те же числа в `web/src/station/eegDot.ts` (сверяется тестом)
START_SPEEDS: Final[Mapping[DotSpeed, float]] = {"calm": 0.16, "fast": 0.32, "very_fast": 0.48}

AUC_PASS: Final = 0.70  # порог приёма моста: выше, а круг не принят - различие неустойчиво
AUC_CLOSE: Final = 0.65  # чуть не хватило
AUC_FAR: Final = 0.55  # ниже - различия почти нет
FACTOR_CLOSE: Final = 1.10
FACTOR_FAR: Final = 1.35
FACTOR_NONE: Final = 1.70

# `launch.rules.aim_speed` дартса: 1,0 на «очень быстрой», 1,5 на потолке
AIM_MIN: Final = 1.0
AIM_MAX: Final = 1.5

COUNTED: Final[frozenset[str]] = frozenset({"confirmed", "candidate", "weak", "disturbed"})

Action = Literal["search", "verify", "confirmed", "exhausted"]


@dataclass(frozen=True)
class RoundResult:
    """Один круг: решение моста и то, с чем он шёл."""

    verdict: RoundVerdict
    auc: float | None
    speed: float
    verify: bool = False
    reason: str | None = None  # причина моста, у `disturbed` она нужна экрану паузы


@dataclass(frozen=True)
class NextRound:
    """Что дальше. Для `confirmed` и `exhausted`: `number` - сколько кругов засчитано,
    `speed` - скорость последнего."""

    action: Action
    number: int
    speed: float


def speed_factor(result: RoundResult) -> float:
    """Во сколько раз ускорить точку после круга."""
    if result.verdict != "weak":
        return 1.0
    auc = result.auc
    if auc is None or auc >= AUC_PASS:
        return FACTOR_FAR
    if auc >= AUC_CLOSE:
        return FACTOR_CLOSE
    return FACTOR_FAR if auc >= AUC_FAR else FACTOR_NONE


def plan_round(
    start_speed: float, results: Sequence[RoundResult], limit: int = ROUNDS_MAX
) -> NextRound:
    """План по кругам серии в порядке прохождения."""
    counted = [r for r in results if r.verdict in COUNTED]
    if not counted:
        return NextRound("search", 1, start_speed)
    last, done = counted[-1], len(counted)
    if last.verdict == "confirmed":
        return NextRound("confirmed", done, last.speed)
    if done >= limit:
        return NextRound("exhausted", done, last.speed)
    if last.verdict == "candidate":
        return NextRound("verify", done + 1, last.speed)
    return NextRound("search", done + 1, min(DOT_SPEED_MAX, last.speed * speed_factor(last)))


def aim_speed(dot_speed: float) -> float:
    """Множитель скорости точки прицела дартса по скорости принятой калибровки."""
    base = START_SPEEDS["very_fast"]
    value = AIM_MIN + (AIM_MAX - AIM_MIN) * (dot_speed - base) / (DOT_SPEED_MAX - base)
    return round(min(AIM_MAX, max(AIM_MIN, value)), 3)
