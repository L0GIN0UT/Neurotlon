"""Раскладка эмулятора: имя клавиши pygame -> логическая клавиша источника. Без pygame."""

from __future__ import annotations

from collections.abc import Collection

_DARTS_FOOTBALL = {
    "w": "eeg_up",
    "s": "eeg_down",
    "a": "eeg_artifact",
    "c": "eeg_contact",
    "space": "emg",
    "e": "emg_weak",
    "r": "emg_mid",
    "f": "calib_fail",
}
_PONG = {
    "left shift": "emg_left",
    "q": "emg_left",
    "right shift": "emg_right",
    "p": "emg_right",
    "a": "emg_left_weak",
    "s": "emg_left_mid",
    "l": "emg_right_weak",
    "k": "emg_right_mid",
    "f": "calib_fail",
}

KEY_MAPS: dict[str, dict[str, str]] = {
    "darts": _DARTS_FOOTBALL,
    "football": _DARTS_FOOTBALL,
    "pong": _PONG,
}

HINTS: dict[str, str] = {
    "eeg_up": "W: сосредоточение больше",
    "eeg_down": "S: сосредоточение меньше",
    "eeg_artifact": "A: артефакт ЭЭГ",
    "eeg_contact": "C: посадка электродов",
    "emg": "Пробел: сокращение мышцы",
    "emg_left": "Левый Shift / Q: левая мышца",
    "emg_right": "Правый Shift / P: правая мышца",
    "emg_weak": "E: слабое сокращение",
    "emg_mid": "R: среднее сокращение",
    "emg_left_weak": "A: слабое левой",
    "emg_left_mid": "S: среднее левой",
    "emg_right_weak": "L: слабое правой",
    "emg_right_mid": "K: среднее правой",
    "calib_fail": "F (держать): калибровка завершится сбоем",
}


def key_map(profile: str, signals: Collection[str] | None = None) -> dict[str, str]:
    """Раскладка профиля; с `signals` — только клавиши этих сигналов."""
    if signals is None:
        return KEY_MAPS[profile]
    full = _PONG if "emg_left" in signals else _DARTS_FOOTBALL
    return {name: key for name, key in full.items() if _belongs(key, signals)}


def _belongs(logical: str, signals: Collection[str]) -> bool:
    if logical == "calib_fail":
        return True
    if logical.startswith("eeg"):
        return "eeg" in signals
    return logical.removesuffix("_weak").removesuffix("_mid") in signals


def logical_keys(
    profile: str, pressed_names: set[str], signals: Collection[str] | None = None
) -> set[str]:
    mapping = key_map(profile, signals)
    return {mapping[n] for n in pressed_names if n in mapping}
