"""Просадка альфы при закрытых глазах: отличить её от настоящего открытия глаз.

Протокол: `shared/bridge-protocol.md` («Просадка альфы при закрытых глазах»). Глаза закрыты, личное
значение упало до порога открытия. Открытие глаз всегда несёт лобный всплеск (`frontal`), просадка
от сонливости или отвлечения - нет. Пока всплеска нет, глаза считаются закрытыми, а значение для
круга держится на прежнем уровне не дольше `dip_hold_s`; потом значение честно падает. Без лобных
каналов признака нет: просадка короче `dip_debounce_s` игнорируется. Чистый объект без часов и
датчиков; шаги ведёт `eeg`.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from typing import Literal

from .reaction import ScaleConfig

MIN_EVENT_S = 0.7  # короче просадки в запись сигналов не пишем: это обычное колебание
RECENT_S = 1.0  # из этого отрезка до просадки берётся уровень удержания
FALL_PER_S = 0.5  # после удержания значение падает не быстрее, чем на столько в секунду

Verdict = Literal["normal", "hold", "open"]


@dataclass(frozen=True)
class DipEnd:
    """Конец просадки, которую не приняли за открытие глаз."""

    duration_s: float
    expired: bool  # True - просадка не прошла и значение пошло вниз; False - альфа вернулась
    frontal: bool = True  # решение шло по лобному признаку; иначе только по выдержке


class DipGuard:
    def __init__(self, cfg: ScaleConfig, step_s: float, low_at: float) -> None:
        self._cfg = cfg
        self._low_at = low_at  # без лобных каналов просадка считается от порога открытия
        self._spent = False
        self._tail_s = 0.0
        self._step_s = step_s
        self._recent: deque[float] = deque(maxlen=max(1, round(RECENT_S / step_s)))
        self._burst_age = math.inf
        self._frontal = False
        self._dip_s = 0.0
        self.held = math.nan  # уровень удержания; nan - просадки нет
        self.last_end: DipEnd | None = None

    @property
    def enabled(self) -> bool:
        return self._cfg.dip_hold_s > 0

    def reset(self) -> None:
        self._recent.clear()
        self._burst_age = math.inf
        self._dip_s = 0.0
        self._spent = False
        self._tail_s = 0.0
        self.held = math.nan
        self.last_end = None

    def watch(self, personal: float, burst: bool | None) -> None:
        """Каждый шаг: личное значение и признак всплеска (None - лобных данных нет)."""
        self._burst_age = 0.0 if burst else self._burst_age + self._step_s
        self._frontal = burst is not None
        if self._dip_s == 0:
            self._recent.append(personal)

    def judge(self, closed: bool, quick: float) -> Verdict:
        """`closed` - глаза считались закрытыми, `quick` - быстрое значение. "hold" - просадка
        без всплеска: гейт закрыт, значение держится; "open" - всплеск подтвердил открытие или
        просадка не прошла: гейт и значение работают как раньше."""
        self.last_end = None
        frontal = self._frontal
        start = self._cfg.dip_start if frontal else self._low_at
        if not frontal and self._cfg.dip_debounce_s <= 0:
            self._dip_s = 0.0  # лобных данных нет и выдержки нет: как раньше
            self._spent = False
            self.held = math.nan
            self._tail_s = 0.0
            return "normal"
        if not self.enabled or not closed or quick >= start:
            recovered = self._dip_s > 0 and closed  # альфа вернулась, всплеска не было
            if recovered:
                self.last_end = DipEnd(self._dip_s, False, frontal)
                self._tail_s = self._cfg.mean_s  # среднее за `mean_s` ещё помнит просадку
            elif self._tail_s > 0:
                self._tail_s -= self._step_s
            if self._tail_s <= 0 or not closed:
                self.held = math.nan
                self._tail_s = 0.0
            self._dip_s = 0.0
            self._spent = False
            return "normal"
        if self._spent:
            return "open"  # удержание этой просадки уже кончилось
        if self._dip_s == 0:
            self._tail_s = 0.0
            self.held = max(self._recent) if self._recent else math.nan
        self._dip_s += self._step_s
        if frontal and self._burst_age <= self._cfg.burst_lookback_s:
            self._end()
            self._spent = True
            return "open"  # всплеск рядом с падением: глаза открылись
        limit = self._cfg.dip_hold_s if frontal else self._cfg.dip_debounce_s
        if self._dip_s >= limit - 1e-9:
            self.last_end = DipEnd(self._dip_s, True, frontal)
            self._end()
            self._spent = True
            return "open"
        return "hold"

    def _end(self) -> None:
        self._dip_s = 0.0
        self.held = math.nan
