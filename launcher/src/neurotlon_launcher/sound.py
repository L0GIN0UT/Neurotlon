"""Звук калибровки ЭЭГ: настройки стенда. Сами сигналы синтезирует окно (Web Audio)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

DEFAULT_SOUND_ENABLED = True
DEFAULT_SOUND_VOLUME = 60  # процентов
MIN_SOUND_VOLUME, MAX_SOUND_VOLUME = 0, 100
DEFAULT_SOUND_TICKS = False  # тики 3-2-1 перед блоком


def is_sound_volume(value: object) -> bool:
    """Целое число процентов 0…100."""
    if not isinstance(value, int) or isinstance(value, bool):
        return False
    return MIN_SOUND_VOLUME <= value <= MAX_SOUND_VOLUME


@dataclass(frozen=True)
class SoundSettings:
    enabled: bool = DEFAULT_SOUND_ENABLED
    volume: int = DEFAULT_SOUND_VOLUME
    ticks: bool = DEFAULT_SOUND_TICKS

    def view(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "volume": self.volume, "ticks": self.ticks}
