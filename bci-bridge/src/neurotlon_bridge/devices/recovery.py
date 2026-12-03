"""Самовосстановление связи с датчиком: без участия волонтёра.

Датчики по Bluetooth сами по себе нестабильны: доставка падает, поток встаёт. Если на связи
датчик долго отдаёт плохой поток (доставка ниже порога) или молчит, мост сначала перезапускает
поток (StopSignal + StartSignal), потом переподключает только этот датчик. Между попытками
паузы растут, попыток не больше `max_attempts`; после устойчиво хорошей связи счёт обнуляется.

Чистая логика: решает, что делать, а делает канал (`SdkSensor`). Часы передаёт вызывающий.
"""

from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass
from typing import Literal

from ..source import Clock

Action = Literal["restart", "reconnect"]
FRESH_S = 0.5  # отсчёты не старше: данные идут
MIN_SHOWN_S = 2.0  # «восстанавливаем» видно не меньше: строка на экране не мелькает


@dataclass(frozen=True)
class RecoveryConfig:
    """Раздел `[recovery]` в `bridge.toml`."""

    enabled: bool = True
    bad_hold_s: float = 8.0  # плохая доставка столько подряд - пора действовать
    silence_s: float = 4.0  # датчик на связи, но отсчётов нет столько - пора действовать
    settle_s: float = 8.0  # после действия столько ждём, прежде чем судить снова
    pause_s: float = 10.0  # пауза перед второй попыткой; дальше растёт вдвое
    max_pause_s: float = 60.0
    max_attempts: int = 4  # нечётные - перезапуск потока, чётные - переподключение
    healthy_reset_s: float = 30.0  # столько хорошей связи - счёт попыток с нуля

    def __post_init__(self) -> None:
        for item in dataclasses.fields(self):
            value = getattr(self, item.name)
            if item.name == "enabled":
                continue
            if not (math.isfinite(value) and value > 0):
                raise ValueError(f"{item.name}: нужно положительное число")


@dataclass(frozen=True)
class Decision:
    """Что сделать сейчас и почему (для журнала и записи)."""

    action: Action
    attempt: int
    why: Literal["delivery", "silence"]


class LinkRecovery:
    """Решения по одному датчику. Не потокобезопасен: зовёт рабочий поток канала."""

    def __init__(self, cfg: RecoveryConfig, clock: Clock) -> None:
        self._cfg = cfg
        self._clock = clock
        self.attempts = 0
        self.exhausted = False  # попытки кончились, связь всё ещё плохая
        self._trouble_since: float | None = None
        self._healthy_since: float | None = None
        self._last_action: float | None = None
        self._next_allowed = float("-inf")

    def active(self) -> bool:
        """Идёт восстановление: действие было недавно и связь ещё не стала хорошей."""
        last = self._last_action
        return last is not None and self._clock() - last < self._cfg.settle_s

    def update(self, connected: bool, healthy: bool, silent_s: float) -> Decision | None:
        """`healthy` - доставка не ниже порога, `silent_s` - сколько секунд нет отсчётов.

        Датчик не на связи - переподключением занимается сам `SdkSensor`, здесь ждём."""
        now = self._clock()
        silent = silent_s >= self._cfg.silence_s
        if not self._cfg.enabled or not connected:
            self._trouble_since = None
            return None
        last = self._last_action
        if healthy and silent_s < FRESH_S and last is not None and now - last >= MIN_SHOWN_S:
            self._last_action = None  # данные снова идут: восстановление закончено
        if healthy and not silent:
            self._trouble_since = None
            if self._healthy_since is None:
                self._healthy_since = now
            if now - self._healthy_since >= self._cfg.healthy_reset_s:
                self.attempts = 0
                self.exhausted = False
            return None
        self._healthy_since = None
        if self._trouble_since is None:
            self._trouble_since = now
        hold = self._cfg.silence_s if silent else self._cfg.bad_hold_s
        if now - self._trouble_since < hold or now < self._next_allowed:
            return None
        if self.attempts >= self._cfg.max_attempts:
            self.exhausted = True
            return None
        self.attempts += 1
        # пауза перед следующей попыткой: 10, 20, 40 с ... не больше `max_pause_s`
        pause = min(self._cfg.max_pause_s, self._cfg.pause_s * 2 ** (self.attempts - 1))
        self._last_action = now
        self._next_allowed = now + self._cfg.settle_s + pause
        self._trouble_since = now
        action: Action = "restart" if self.attempts % 2 == 1 else "reconnect"
        return Decision(action, self.attempts, "silence" if silent else "delivery")
