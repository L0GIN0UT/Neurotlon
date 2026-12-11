"""Калибровка ЭЭГ по глазам (`shared/bridge-protocol.md`, «Калибровка ЭЭГ блоками»).

Общие числа моста, лаунчера и игр: не копировать, а импортировать отсюда.
"""

from __future__ import annotations

from typing import Final, Literal

BlockPhase = Literal["open", "closed"]
"""Фаза блока: глаза открыты или закрыты."""

BLOCK_S: Final = 15
"""Длительность одного блока, с."""

PREP_S: Final = 3
"""Отсчёт перед каждым блоком, с."""

SKIP_S: Final = 2
"""Начало блока, которое не идёт в расчёт (человек закрывает или открывает глаза), с."""

BLOCKS: Final[tuple[BlockPhase, ...]] = ("open", "closed", "open", "closed")
"""Фазы блоков по порядку."""

FEATURE_EEG_BLOCKS: Final = "eeg_blocks"
FEATURE_EYES_CLOSED: Final = "eyes_closed"
"""Мост присылает `sample.signals.eeg.eyes_closed`."""

EYES_CLOSED_AT: Final = 0.6
"""По умолчанию глаза считаются закрытыми при значении `eeg` не меньше этого."""
EYES_OPEN_AT: Final = 0.4
"""По умолчанию глаза снова открыты при значении не больше этого."""
