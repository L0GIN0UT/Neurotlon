"""Что зависит от дисциплины и настроек правил: сигналы, `launch.rules`, время игры.

Чистые функции; форматы наборов сигналов и настроек — `shared/game-launch.md`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

SINGLE_SENSOR_RULE = "single_sensor"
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


def single_sensor(rules: Mapping[str, Any] | None, local: bool) -> bool:
    """Режим одного датчика футбола: включён на сервере или в настройках стенда.

    Сервер отдаёт `single_sensor` всегда, и `false` по умолчанию не отличить от «не задано»,
    поэтому включённая настройка сервера имеет приоритет, а выключенная оставляет локальную.
    """
    return bool(rules and rules.get(SINGLE_SENSOR_RULE) is True) or local


def launch_rules(
    discipline: str, rules: Mapping[str, Any] | None, single: bool
) -> dict[str, Any] | None:
    """`rules` для `launch.json`; `None` — настроек нет, игра берёт значения по умолчанию."""
    if not rules:
        return None
    result = dict(rules)
    if discipline == "football":
        result[SINGLE_SENSOR_RULE] = single  # то же, что говорят `signals`
    return result


def session_duration(discipline: str, duration_s: int, rules: Mapping[str, Any] | None) -> int:
    """Время игры: у футбола его хватает на оба элемента по `element_limit_s`."""
    if discipline != "football":
        return duration_s
    limit = (rules or {}).get("element_limit_s", DEFAULT_ELEMENT_LIMIT_S)
    if not isinstance(limit, int) or isinstance(limit, bool):
        return duration_s
    return max(duration_s, FOOTBALL_ELEMENTS * limit)
