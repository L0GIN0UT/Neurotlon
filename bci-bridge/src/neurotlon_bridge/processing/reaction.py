"""Потолок значения ЭЭГ по силе реакции «закрыты/открыты» и его снятие временем.

Протокол: `shared/bridge-protocol.md` («Потолок по силе реакции»). Сила реакции Δ - это
`high - low` шкалы калибровки, log10 (во сколько раз альфа выше при закрытых глазах). Личная шкала
у сильной и слабой реакции одинаковая (0..1), но у слабой значение не доходит до единицы: её круг
в дартсе не сужается до конца, пока она не продержит глаза закрытыми `release_s` секунд. Только
чистые функции и маленький объект без часов; состояние значения живёт в `eeg`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class ScaleConfig:
    """Раздел `[eeg_scale]` файла `bridge.toml`."""

    delta_ref: float = 0.8  # Δ (log10), с которой потолок равен 1 (в 6 раз); 0 - потолка нет
    delta_lo: float = 0.2  # Δ (log10), с которой и ниже потолок самый низкий (в 1,6 раза)
    ceiling_min: float = 0.77  # самый низкий потолок: круг до 0,153 м при зелёной зоне 0,080 м
    release_s: float = (
        12.0  # столько секунд устойчиво закрытых глаз снимают потолок; 0 - потолка нет
    )
    release_level: float = 0.8  # «устойчиво»: личное значение не ниже этого
    mean_s: float = 1.0  # значение - среднее за столько секунд (вместо медианы последних трёх)
    beta_rise_max: float = 0.4  # бета «закрыты» выросла сильнее на столько log10: напряжение шеи
    dip_hold_s: float = (
        3.0  # просадка альфы без лобного всплеска: держать не дольше; 0 - как раньше
    )
    dip_start: float = 0.7  # просадка: значение упало ниже этого при закрытых глазах
    dip_debounce_s: float = (
        0.0  # без лобных каналов: просадка короче этого игнорируется (дороже 0,6 с)
    )
    burst_uv: float = 55.0  # лобный всплеск: размах Fp1 и Fp2 (0,5-8 Гц, 0,5 с) не меньше
    burst_corr: float = 0.9  # лобный всплеск: Fp1 и Fp2 синфазны (корреляция не ниже)
    burst_lookback_s: float = 1.5  # всплеск не старше этого подтверждает открытие глаз

    def __post_init__(self) -> None:
        if not all(math.isfinite(float(v)) for v in vars(self).values()):
            raise ValueError("параметры должны быть конечными числами")
        if self.delta_ref < 0 or self.delta_lo < 0:
            raise ValueError("delta_ref и delta_lo: не меньше 0")
        if self.delta_ref > 0 and self.delta_lo >= self.delta_ref:
            raise ValueError("нужно delta_lo < delta_ref")
        if not 0 < self.ceiling_min <= 1:
            raise ValueError("ceiling_min: больше 0 и не больше 1")
        if self.release_s < 0:
            raise ValueError("release_s: не меньше 0")
        if not 0 < self.release_level <= 1:
            raise ValueError("release_level: больше 0 и не больше 1")
        if self.mean_s < 0 or self.beta_rise_max < 0:
            raise ValueError("mean_s и beta_rise_max: не меньше 0")
        if self.dip_hold_s < 0 or self.dip_debounce_s < 0 or self.burst_lookback_s < 0:
            raise ValueError("dip_hold_s, dip_debounce_s и burst_lookback_s: не меньше 0")
        if not 0 < self.dip_start <= 1:
            raise ValueError("dip_start: больше 0 и не больше 1")
        if self.burst_uv <= 0 or not -1 <= self.burst_corr <= 1:
            raise ValueError("burst_uv: больше 0, burst_corr: от -1 до 1")

    @property
    def enabled(self) -> bool:
        """Потолок действует; `delta_ref = 0` или `release_s = 0` возвращают прежнее поведение."""
        return self.delta_ref > 0 and self.release_s > 0

    @property
    def beta_check(self) -> float:
        """Порог проверки беты при калибровке; 0 - проверки нет (потолок выключен)."""
        return self.beta_rise_max if self.enabled else 0.0


def base_ceiling(delta: float, cfg: ScaleConfig) -> float:
    """Потолок значения при реакции `delta` (log10): от `ceiling_min` при `delta_lo` и ниже до 1
    при `delta_ref` и выше, между ними линейно. Радиус круга в игре линеен по значению, поэтому
    так же линеен и потолок радиуса."""
    if not cfg.enabled or not math.isfinite(delta):
        return 1.0
    share = (delta - cfg.delta_lo) / (cfg.delta_ref - cfg.delta_lo)
    share = min(1.0, max(0.0, share))
    return cfg.ceiling_min + (1.0 - cfg.ceiling_min) * share


class CeilingRelease:
    """Потолок участника и его снятие устойчиво закрытыми глазами.

    Пока глаза закрыты и личное значение не ниже `release_level`, копится время; потолок растёт от
    своего значения к 1 за `release_s`. После открытия глаз достигнутый потолок держится, со
    следующим закрытием глаз отсчёт начинается заново.
    """

    def __init__(self, cfg: ScaleConfig, delta: float | None) -> None:
        self._cfg = cfg
        self.base = 1.0 if delta is None else base_ceiling(delta, cfg)
        self._held_s = 0.0
        self._closed = False
        self._released = False

    @property
    def held_s(self) -> float:
        return self._held_s

    @property
    def ceiling(self) -> float:
        if self.base >= 1.0 or not self._cfg.enabled:
            return 1.0
        return self.base + (1.0 - self.base) * min(1.0, self._held_s / self._cfg.release_s)

    def update(self, value: float, closed: bool, dt_s: float) -> bool:
        """Один шаг по личному (не ограниченному) значению. True - потолок только что снят до 1."""
        if closed and not self._closed:
            self._held_s = 0.0
            self._released = False
        self._closed = closed
        if closed and value >= self._cfg.release_level:
            self._held_s += dt_s
        if not self._released and self.base < 1.0 and self.ceiling >= 1.0:
            self._released = True
            return True
        return False

    def cap(self, value: float) -> float:
        return min(value, self.ceiling)
