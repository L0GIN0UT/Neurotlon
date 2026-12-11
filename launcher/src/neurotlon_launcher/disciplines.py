"""Что зависит от дисциплины и настроек правил: сигналы, `launch.rules`, время игры.

Чистые функции; форматы наборов сигналов и настроек — `shared/game-launch.md`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

SINGLE_SENSOR_RULE = "single_sensor"
REACH_FORCE_RULE = "reach_force"
# дартс: сколько круг держит размер после открытия глаз и за сколько расширяется (shared/game-launch)
CIRCLE_HOLD_RULE = "circle_hold_s"
CIRCLE_EXPAND_RULE = "circle_expand_s"
DEFAULT_CIRCLE_HOLD_S, MIN_CIRCLE_HOLD_S, MAX_CIRCLE_HOLD_S = 1.0, 0.0, 5.0
DEFAULT_CIRCLE_EXPAND_S, MIN_CIRCLE_EXPAND_S, MAX_CIRCLE_EXPAND_S = 3.0, 1.0, 10.0
REACH_DISCIPLINES = ("darts", "football")  # где сила рывка решает, долетит ли
# `ReachForce` в shared/game-launch.schema.json (сверяется тестом)
DEFAULT_REACH_FORCE = 0.6
MIN_REACH_FORCE = 0.35
MAX_REACH_FORCE = 0.9
FOOTBALL_ELEMENTS = 2  # змейка и ворота: у каждого свой `element_limit_s`
DEFAULT_ELEMENT_LIMIT_S = 90
# время игры, если настройки с сервера ещё ни разу не получены (у понга лимита нет:
# число нужно только схеме `launch.json`)
DEFAULT_DURATION_S: dict[str, int] = {"darts": 120, "football": 180, "pong": 240}

SIGNALS: dict[str, tuple[str, ...]] = {
    "darts": ("eeg", "emg"),
    "football": ("emg_left", "emg_right"),
    "pong": ("emg_left", "emg_right"),
}
SINGLE_SENSOR_SIGNALS: tuple[str, ...] = ("emg",)  # запасной режим футбола


def signals_for(discipline: str | None, single_sensor: bool = False) -> tuple[str, ...]:
    """Сигналы моста дисциплины (они же роли датчиков на стенде)."""
    if discipline == "football" and single_sensor:
        return SINGLE_SENSOR_SIGNALS
    return SIGNALS.get(discipline or "", ())


def launch_rules(
    discipline: str,
    rules: Mapping[str, Any] | None,
    single: bool,
    reach_force: float = DEFAULT_REACH_FORCE,
) -> dict[str, Any] | None:
    """`rules` для `launch.json`; `None` — настроек нет, игра берёт значения по умолчанию.

    Режим одного датчика футбола и порог долёта (дартс, футбол) назначаются только настройкой
    стенда: значения сервера заменяются ею.
    """
    result = dict(rules or {})
    if discipline == "football":
        result[SINGLE_SENSOR_RULE] = single  # то же, что говорят `signals`
    if discipline in REACH_DISCIPLINES:
        result[REACH_FORCE_RULE] = reach_force
    return result or None


def with_circle(rules: Mapping[str, Any] | None, hold_s: float, expand_s: float) -> dict[str, Any]:
    """`rules` дартса с настройками круга прицела из настроек стенда."""
    return {**(rules or {}), CIRCLE_HOLD_RULE: hold_s, CIRCLE_EXPAND_RULE: expand_s}


def session_duration(discipline: str, duration_s: int, rules: Mapping[str, Any] | None) -> int:
    """Время игры: у футбола его хватает на оба элемента по `element_limit_s`."""
    if discipline != "football":
        return duration_s
    limit = (rules or {}).get("element_limit_s", DEFAULT_ELEMENT_LIMIT_S)
    if not isinstance(limit, int) or isinstance(limit, bool):
        return duration_s
    return max(duration_s, FOOTBALL_ELEMENTS * limit)
