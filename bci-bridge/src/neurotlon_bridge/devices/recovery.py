"""Самовосстановление связи с датчиком: без участия волонтёра, пока это возможно.

Датчики по Bluetooth сами по себе нестабильны: доставка падает, поток встаёт, датчик пропадает.
Если на связи датчик долго отдаёт плохой поток (доставка ниже порога) или молчит, мост сначала
перезапускает поток (StopSignal + StartSignal), потом переподключает только этот датчик. Пропавший
после подключения датчик (выключен, унесён) только переподключается. Между попытками паузы растут;
после `max_attempts` неудачных попыток мост объявляет отказ (волонтёр выключает и включает датчик)
и дальше переподключает редко, раз в `slow_pause_s`. После устойчиво хорошей связи счёт с нуля.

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
    slow_pause_s: float = 60.0  # после отказа: переподключение раз во столько секунд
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
    why: Literal["delivery", "silence", "lost"]


class LinkRecovery:
    """Решения по одному датчику. Не потокобезопасен: зовёт рабочий поток канала."""

    def __init__(self, cfg: RecoveryConfig, clock: Clock) -> None:
        self._cfg = cfg
        self._clock = clock
        self.attempts = 0
        self.exhausted = False  # попытки кончились, связь ещё не стала устойчиво хорошей
        self.flowing = False  # на связи, доставка годится, отсчёты свежие
        self.lost = False  # был на связи и пропал
        self._seen = False  # хотя бы раз был на связи
        self._trouble_since: float | None = None
        self._healthy_since: float | None = None
        self._last_action: float | None = None
        self._next_allowed = float("-inf")

    @property
    def gave_up(self) -> bool:
        """Отказ объявлен и данных по-прежнему нет: нужен человек."""
        return self.exhausted and not self.flowing

    def active(self) -> bool:
        """Идёт восстановление: действие было недавно и связь ещё не стала хорошей."""
        last = self._last_action
        return last is not None and self._clock() - last < self._cfg.settle_s

    def update(self, connected: bool, healthy: bool, silent_s: float) -> Decision | None:
        """`healthy` - доставка не ниже порога, `silent_s` - сколько секунд нет отсчётов.

        Датчик, который ещё ни разу не подключился, ищет сам `SdkSensor`: здесь ждём."""
        if not self._cfg.enabled:
            return None
        now = self._clock()
        self._seen = self._seen or connected
        if not self._seen:
            return None
        if not connected and not self.lost:
            self._trouble_since = None  # пропал только что: даём SDK вернуть его самому
        self.lost = not connected
        silent = connected and silent_s >= self._cfg.silence_s
        self.flowing = connected and healthy and silent_s < FRESH_S
        last = self._last_action
        if self.flowing and last is not None and now - last >= MIN_SHOWN_S:
            self._last_action = None  # данные снова идут: восстановление закончено
        if connected and healthy and not silent:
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
        hold = self._cfg.silence_s if silent or not connected else self._cfg.bad_hold_s
        if now - self._trouble_since < hold or now < self._next_allowed:
            return None
        if self.attempts >= self._cfg.max_attempts and not self.exhausted:
            self.exhausted = True
            self._next_allowed = now + self._cfg.slow_pause_s
            return None
        self.attempts += 1
        if self.exhausted:
            wait = self._cfg.slow_pause_s
        else:  # пауза перед следующей попыткой: 10, 20, 40 с ... не больше `max_pause_s`
            pause = min(self._cfg.max_pause_s, self._cfg.pause_s * 2 ** (self.attempts - 1))
            wait = self._cfg.settle_s + pause
        self._last_action = now
        self._next_allowed = now + wait
        self._trouble_since = now
        why: Literal["delivery", "silence", "lost"] = (
            "lost" if not connected else "silence" if silent else "delivery"
        )
        again = not connected or self.exhausted or self.attempts % 2 == 0
        return Decision("reconnect" if again else "restart", self.attempts, why)
