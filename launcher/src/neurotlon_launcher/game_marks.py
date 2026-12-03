"""Отметки для отладочной записи сигналов в мосте: начало и конец игры, вариант точки.

Только само событие: ни сессии, ни участников мосту не передаётся.
"""

from __future__ import annotations

from collections.abc import Callable

from .game import GameOutcome, GameRequest, GameRunner

GAME_START = "game_start"  # строки, которые мост понимает в своём stdin
GAME_END = "game_end"


def dot_mark(variant: str) -> str:
    """Начало калибровки ЭЭГ на внимание: какая точка на экране (`moving` | `still`)."""
    return f"dot_{variant}"


class MarkedRunner:
    """`GameRunner`, который сообщает мосту, когда игра началась и закончилась."""

    def __init__(self, inner: GameRunner, mark: Callable[[str], None]) -> None:
        self._inner = inner
        self._mark = mark
        self._running = False

    def start(self, request: GameRequest) -> None:
        self._inner.start(request)
        self._running = True
        self._mark(GAME_START)

    def poll(self) -> GameOutcome | None:
        outcome = self._inner.poll()
        if outcome is not None:
            self._ended()
        return outcome

    def stop(self) -> None:
        self._inner.stop()
        self._ended()

    def _ended(self) -> None:
        if self._running:
            self._running = False
            self._mark(GAME_END)
