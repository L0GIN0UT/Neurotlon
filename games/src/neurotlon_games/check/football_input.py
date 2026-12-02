"""Сценарий эмулятора для футбола с двумя датчиками.

Мост проверки отдаёт два датчика ЭМГ только в профиле понга, а его сценарий (мышцы по очереди по
0,8 с) держит мяч футбола около середины: конус на змейке сбивается раз за разом, и проверка не
выходит из обучения. Здесь каждая мышца держится долго и после этого отдыхает: мяч ходит от края
до края, а после отдыха каждое напряжение даёт `burst` для удара.
"""

from __future__ import annotations

import threading
import time

from neurotlon_bridge.emulator import EmulatedSource
from neurotlon_bridge.scripted import TICK_S

HOLD_S = 2.4  # напряжение одной мышцы: мяч успевает пройти поле поперёк
REST_S = 1.0  # обе мышцы расслаблены: мяч стоит у края
CYCLE_S = 2 * (HOLD_S + REST_S)


def keys_at(t: float) -> set[str]:
    """Логические клавиши эмулятора в момент `t` секунд."""
    u = t % CYCLE_S
    if u < HOLD_S:
        return {"emg_left"}
    if HOLD_S + REST_S <= u < 2 * HOLD_S + REST_S:
        return {"emg_right"}
    return set()


class FootballPairInput:
    """Поток, который по сценарию нажимает «клавиши» эмулятора и двигает его время."""

    def __init__(self, source: EmulatedSource) -> None:
        self._source = source
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="football-input", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2)

    def _run(self) -> None:
        t0 = last = time.monotonic()
        while not self._stop.wait(TICK_S):
            now = time.monotonic()
            self._source.set_keys(keys_at(now - t0))
            self._source.tick(now - last)
            last = now
