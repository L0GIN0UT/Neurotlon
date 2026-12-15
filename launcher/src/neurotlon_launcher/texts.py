"""Тексты, которые ядро само отдаёт окну: ошибки и строки результата.

Подписи экранов лежат в web/src/station/texts.ts.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

BAD_CODE = "Это не похоже на ID. Пример: NT07 или просто 7"
UNKNOWN_PARTICIPANT = "Участник с таким ID не найден"
ALREADY_PICKED = "Этот участник уже выбран, нужен другой игрок"
NOT_OPPONENTS = "Это не ваш соперник. Нужен игрок из вашей пары"
BUSY = "Участник сейчас играет на другом стенде"
UNAUTHORIZED = "Станция не авторизована: проверьте токен станции"
SETUP_FAILED = "Не удалось проверить подключение: смотрите launcher.log"
SETUP_CHECK_FIRST = "Сначала нажмите «Проверить подключение»: сохранять можно только проверенное"
DISCIPLINE_UNKNOWN = (
    "Нет связи с сервером, а дисциплина станции ещё неизвестна: "
    "подключитесь к сети зала и запустите заново"
)
ENTER_TOKEN = "Введите токен станции: станет понятно, какие датчики нужны"
SENSORS_BRIDGE_BUSY = "Мост датчиков уже запущен: остановите его, затем нажмите «Искать снова»"
SENSORS_DISCOVERY_LOST = "Поиск датчиков остановился: нажмите «Искать снова»"
LAUNCH_FAILED = "Игра не запустилась. Нажмите «Повторить». Не помогло: позовите организатора"
# технические причины сбоя игры остаются в журнале, участнику их не показываем
GAME_CRASHED = "Игра остановилась с ошибкой. Нажмите «Повторить»"
RESTARTED = "Лаунчер был перезапущен во время игры, результата нет"


_WARNINGS = {
    "sets_off_rules": "счёт по сетам не по настройкам понга",
    "not_opponents": "игроки не из одной пары сетки",
}

FOOTBALL_OLD_ROLES = (
    "Футбол больше не использует ЭЭГ: назначьте датчик 1 (влево) и датчик 2 (вправо) "
    "из списка найденных"
)


def warning_lines(warnings: Sequence[tuple[str, str]]) -> tuple[str, ...]:
    """Замечания квитанции для волонтёра: одна строка на вид, с кодами участников."""
    grouped: dict[str, list[str]] = {}
    for code, kind in warnings:
        codes = grouped.setdefault(kind, [])
        if code not in codes:
            codes.append(code)
    return tuple(
        f"{', '.join(codes)}: {_WARNINGS.get(kind, kind)}. "
        "Результат принят, сообщите администратору"
        for kind, codes in grouped.items()
    )


def result_details(
    components: Mapping[str, int] | None,
    sets: Sequence[tuple[int, int]] | None,
    wins: int | None,
) -> str | None:
    """Подробности под строкой результата: змейка и ворота, исход и счёт по сетам."""
    if components is not None:
        return f"Змейка: {components['snake']} · Ворота: {components['goal']}"
    parts = [] if wins is None else ["Победа" if wins else "Поражение"]
    if sets:
        parts.append("по сетам " + ", ".join(f"{mine}:{theirs}" for mine, theirs in sets))
    return " · ".join(parts) or None


def sensors_unassigned(roles: str) -> str:
    return f"Назначьте датчики: {roles}"


def sensors_restarted(name: str) -> str:
    return f"{name} завис: поиск перезапущен, остальные датчики подключаются заново"


def sensors_discovery_failed(reason: str) -> str:
    return f"Не удалось запустить поиск датчиков: {reason}"


def server_error(detail: str) -> str:
    return f"Ошибка сервера: {detail}"


def points_line(code: str, points: int | None, outcome: str) -> str:
    if outcome != "completed" or points is None:
        return f"{code}: не пройдено"
    return f"{code}: {points} очк."


def discipline_mismatch(configured: str, on_server: str) -> str:
    return (
        f"Дисциплина в launcher.toml ({configured}) не совпадает "
        f"с дисциплиной станции на сервере ({on_server})"
    )
