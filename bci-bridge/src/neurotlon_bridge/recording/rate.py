"""Измеренная частота датчика: сколько отсчётов (с пропавшими) пришлось на секунду часов.

Callibri на стенде давал около 1008 Гц при настроенных 1000. Точность задают паузы прихода на
краях отрезка, поэтому оценка называется только по долгому отрезку.
"""

from __future__ import annotations

from dataclasses import dataclass

WARMUP_S = 2.0  # первые пачки после начала приходят неровно
MIN_SPAN_S = 30.0  # короче: паузы прихода искажают оценку заметнее самого отклонения
REPORT_S = 60.0  # как часто называть оценку по ходу записи: мост могут остановить внезапно
RESTART_GAP_S = 10.0  # пауза дольше: связь рвалась, отрезок начинается заново


@dataclass
class RateEstimate:
    """Один сигнал. `add` - на каждую пачку; `t` - приход её последнего отсчёта."""

    _begun: float | None = None  # первый приход отрезка
    _since: float | None = None  # опорный приход: отсчёты считаются после него
    _last: float = 0.0
    _count: int = 0
    _reported: float = 0.0

    def add(self, t: float, samples: int, *, restart: bool) -> float | None:
        """Очередная оценка в герцах, если пора её называть."""
        if self._begun is None or restart or t - self._last > RESTART_GAP_S:
            self._begun, self._since, self._count = t, None, 0
            self._last = t
            return None
        self._last = t
        if self._since is None:
            if t - self._begun >= WARMUP_S:
                self._since = self._reported = t
            return None
        self._count += samples
        if t - self._reported < REPORT_S:
            return None
        self._reported = t
        return self._rate()

    def finish(self) -> float | None:
        """Оценка в конце записи, если отрезок достаточно долгий и ещё не назван."""
        return None if self._last == self._reported else self._rate()

    def _rate(self) -> float | None:
        if self._since is None or self._last - self._since < MIN_SPAN_S:
            return None
        return self._count / (self._last - self._since)
