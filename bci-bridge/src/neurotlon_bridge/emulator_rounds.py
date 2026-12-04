"""Круги калибровки ЭЭГ у эмулятора: результаты задаются списком, расчёта нет.

Список через запятую: AUC круга (число 0…1) или `noise`, `muscle`, `link`. Круги берут его по
порядку, последний пункт повторяется, `reset` начинает список заново.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from neurotlon_contracts.eeg_blocks import RoundVerdict

from .processing.eeg_blocks import FAILURE_REASONS, LOST_DATA_REASON, EegBlocksConfig
from .processing.eeg_rounds import CANDIDATE_REASON, UNCONFIRMED_REASON
from .source import BlockRound

DEFAULT_SCRIPT: tuple[float | str, ...] = (0.8,)
_WORDS = ("noise", "muscle", "link")
_AUC_MIN = EegBlocksConfig.auc_min


def parse_script(text: str) -> tuple[float | str, ...]:
    """Разобрать список результатов; `ValueError` с причиной по-русски."""
    out: list[float | str] = []
    for item in (part.strip() for part in text.split(",")):
        if item in _WORDS:
            out.append(item)
            continue
        try:
            value = float(item)
        except ValueError:
            value = math.nan
        if not 0.0 <= value <= 1.0:
            raise ValueError(f"результат круга: число 0…1 или {', '.join(_WORDS)}, а не {item!r}")
        out.append(value)
    return tuple(out)


@dataclass(frozen=True)
class EmulatedRound:
    verdict: RoundVerdict
    verify: bool
    auc: float | None
    pooled_auc: float | None
    reason: str | None  # None - подтверждено


class ScriptedRounds:
    """Решения по кругам из списка. Не потокобезопасен: вызывающий сериализует доступ."""

    def __init__(self, script: tuple[float | str, ...] = DEFAULT_SCRIPT) -> None:
        self._script = script
        self._next = 0
        self._candidate: float | None = None

    def clear(self) -> None:
        self._next = 0
        self._candidate = None

    def forget_candidate(self) -> None:
        self._candidate = None

    def plan(self, round_: BlockRound) -> EmulatedRound:
        """Что получится из начатого круга; в серию идёт только после `settle`."""
        if round_.number == 1:
            self._candidate = None
        item = self._script[min(self._next, len(self._script) - 1)]
        self._next += 1
        candidate = self._candidate if round_.verify else None
        verify = candidate is not None
        if isinstance(item, str):
            if item == "link":
                return EmulatedRound(
                    "link", verify, None, None, LOST_DATA_REASON.format(percent=60)
                )
            reason = FAILURE_REASONS["muscle" if item == "muscle" else "noise"]
            return EmulatedRound("disturbed", verify, None, None, reason)
        if candidate is not None:
            pooled = (candidate + item) / 2
            if pooled >= _AUC_MIN:
                return EmulatedRound("confirmed", True, item, pooled, None)
            return EmulatedRound("weak", True, item, pooled, UNCONFIRMED_REASON)
        if item >= _AUC_MIN:
            return EmulatedRound("candidate", False, item, None, CANDIDATE_REASON)
        return EmulatedRound("weak", False, item, None, FAILURE_REASONS["no_difference"])

    def settle(self, done: EmulatedRound) -> None:
        """Круг дошёл до конца."""
        if done.verdict == "candidate":
            self._candidate = done.auc
        elif done.verdict != "link":
            self._candidate = None
