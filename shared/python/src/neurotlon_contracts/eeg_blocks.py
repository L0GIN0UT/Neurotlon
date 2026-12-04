"""Протокол калибровки ЭЭГ блоками (`shared/bridge-protocol.md`, «Калибровка ЭЭГ блоками»).

Общие числа моста, лаунчера и игр: не копировать, а импортировать отсюда.
"""

from __future__ import annotations

from typing import Final, Literal, get_args

BlockPhase = Literal["rest", "task"]
EegTask = Literal["attention", "count"]
DotSpeed = Literal["calm", "fast", "very_fast"]
"""Скорость движущейся точки задачи на внимание; те же значения в `web/src/station/eegDot.ts`."""
DOT_SPEEDS: Final[tuple[DotSpeed, ...]] = get_args(DotSpeed)

BLOCK_S: Final = 15
"""Длительность одного блока, с."""

PREP_S: Final = 3
"""Отсчёт перед каждым блоком, с."""

BLOCKS: Final[tuple[BlockPhase, ...]] = ("rest", "task", "rest", "task")
"""Фазы блоков по порядку."""

TRIAL_MIN_S: Final = 30
"""Раньше этого времени пробу с ЭЭГ не заканчивают: по ней уточняется шкала, с."""
