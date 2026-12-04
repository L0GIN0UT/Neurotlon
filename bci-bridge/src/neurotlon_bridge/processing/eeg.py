"""Обработка ЭЭГ (BrainBit): сосредоточение 0…1 одним из двух методов.

Метод спрятан за `EegEngine`: `processing/emotions.py` (библиотека Emotions) и
`processing/alpha.py` (альфа-ритм, калибровка блоками). Блоки и проба - необязательные умения
движка (`BlocksEngine`, `TrialEngine`). Логика тестируется с подделкой.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal, Protocol, get_args, runtime_checkable

import numpy as np
from numpy.typing import NDArray

from neurotlon_contracts.eeg_blocks import EegTask

from ..source import (
    BLOCKS_UNSUPPORTED_REASON,
    EEG_STEPS,
    FOCUS_REPLACED_REASON,
    NO_BLOCK_SCALE_REASON,
    BlockRound,
    CalibrationProgress,
    CalibrationRefused,
    CalibrationStep,
    Reading,
    TrialResult,
)
from .eeg_rounds import RoundPlan, RoundSeries

log = logging.getLogger(__name__)

ZHiSource = Literal["task", "default", "trial"]
"""Откуда верх шкалы: блоки задачи, значение по умолчанию (шкала по покою), проба."""
Z_HI_SOURCES: tuple[ZHiSource, ...] = get_args(ZHiSource)
MAX_PENDING_MARKS = 64


@dataclass(frozen=True)
class EegConfig:
    sampling_rate: int = 250
    process_win_freq: int = 25
    fft_window: int = 1000
    n_first_sec_skipped: int = 4
    num_wins_for_quality_avg: int = 125
    ampl_art_extremum_border: int = 25
    calibration_s: int = 20
    skip_wins_after_artifact: int = 10


@dataclass(frozen=True)
class EegResult:
    concentration: float  # 0..1, высокое значение - сосредоточен
    has_data: bool  # есть актуальное значение после калибровки (нет: окно не набрано, обрыв)
    artifact: bool  # артефакты: значение использовать нельзя


class EegEngine(Protocol):
    """Метод расчёта сосредоточения. Калибровка делается один раз на объект."""

    @property
    def calibrated(self) -> bool: ...

    @property
    def progress(self) -> float:
        """Ход калибровки 0…1."""
        ...

    @property
    def failure(self) -> str | None:
        """Причина провала калибровки (по-русски) или None."""
        ...

    def start_calibration(self, duration_s: float) -> None: ...

    def push(self, volts: NDArray[np.float64]) -> None:
        """Форма (n, 4), столбцы O1, O2, T3, T4, вольты."""

    def result(self) -> EegResult: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class EegCalibration:
    """Сохраняемая шкала `alpha`: поля контракта `calibration.json`.

    `task=None` - прежний `baseline` без блоков. `z_b_p90=None` - шкала только по покою.
    """

    task: EegTask | None
    k: int  # -1: к задаче альфа падает, +1: растёт
    m_rest: float  # медиана `s` в покое
    sd_rest: float
    emg_med: float  # мышечный индекс в покое
    emg_sd: float
    z_b_p90: float | None
    z_hi: float
    z_hi_source: ZHiSource
    auc: float | None = None

    @property
    def focused(self) -> bool:
        """Шкала с пройденной задачей."""
        return self.z_b_p90 is not None


def calibration_problem(values: EegCalibration) -> str | None:
    """Почему числам шкалы нельзя верить; None - можно."""
    numbers = [values.m_rest, values.sd_rest, values.emg_med, values.emg_sd, values.z_hi]
    numbers += [x for x in (values.z_b_p90, values.auc) if x is not None]
    if not all(math.isfinite(x) for x in numbers):
        return "числа не конечны"
    if values.k not in (-1, 1):
        return "k: -1 или 1"
    if values.sd_rest <= 0 or values.emg_sd < 0 or values.z_hi <= 0:
        return "нужно sd_rest > 0, emg_sd >= 0, z_hi > 0"
    if values.auc is not None and not 0 <= values.auc <= 1:
        return "auc: от 0 до 1"
    if values.focused and values.task is None:
        return "шкала с задачей без task"
    if not values.focused and values.z_hi_source == "task":
        return "z_hi_source task без z_b_p90"
    return None


@dataclass(frozen=True)
class EegMark:
    """Отметка движка для записи сигналов: границы блоков, проба, числа калибровки."""

    name: str
    t: float  # на шкале часов движка
    label: str = ""
    status: str = ""
    reason: str = ""
    numbers: dict[str, float] = field(default_factory=dict)


@runtime_checkable
class BlocksEngine(Protocol):
    """Движок, умеющий калибровку блоками (`alpha`)."""

    def start_blocks(self, task: EegTask, plan: RoundPlan | None = None) -> None: ...

    def blocks_status(self) -> CalibrationProgress:
        """Ход или итог шага `blocks`."""
        ...

    def drain_marks(self) -> list[EegMark]: ...


@runtime_checkable
class GapEngine(Protocol):
    """Движок, который учитывает потерянные отсчёты (`alpha`): расписание идёт по часам."""

    def gap(self, samples: int) -> None: ...


@runtime_checkable
class TrialEngine(Protocol):
    """Движок, уточняющий шкалу по пробе."""

    def start_trial(self) -> None: ...

    def end_trial(self) -> TrialResult: ...

    def cancel_trial(self) -> None: ...


@runtime_checkable
class PersistentEngine(Protocol):
    """Движок, чью калибровку можно сохранить и вернуть (`alpha`; `emotions` внутри библиотеки)."""

    def export_bounds(self) -> EegCalibration | None:
        """Готовая калибровка; нет - None."""
        ...

    def restore_bounds(self, bounds: EegCalibration) -> None:
        """`ValueError`, если числа не годятся."""
        ...


class EegProcessor:
    """Один канал ЭЭГ. Не потокобезопасен: вызывающий сериализует доступ."""

    def __init__(self, factory: Callable[[], EegEngine], calibration_s: float = 20.0) -> None:
        self._factory = factory
        self._calibration_s = calibration_s
        self._engine: EegEngine | None = None
        self._status: CalibrationProgress | None = None
        self._result: EegResult | None = None
        self._marks: list[EegMark] = []
        self._series = RoundSeries()  # круги калибровки переживают новый движок каждого шага

    def start_calibration(
        self,
        step: CalibrationStep,
        duration_s: float | None = None,
        task: EegTask | None = None,
        round_: BlockRound | None = None,
    ) -> None:
        """`duration_s=None` — длительность из настроек (`EegConfig.calibration_s`), только у
        `baseline`; `task=None` — «Внимание к цели», только у `blocks`; `round_` — круг серии,
        тоже только у `blocks`."""
        if step == "focus":
            raise CalibrationRefused(FOCUS_REPLACED_REASON)
        if step not in EEG_STEPS:
            raise ValueError(f"шаг {step} не подходит для ЭЭГ")
        if step == "blocks":
            engine = self._factory()
            if not isinstance(engine, BlocksEngine):
                engine.close()
                raise CalibrationRefused(BLOCKS_UNSUPPORTED_REASON)  # прежняя шкала остаётся
            if round_ is None or round_.number == 1:
                self._series.clear()
            plan = None if round_ is None else RoundPlan(round_.number, round_.verify, self._series)
            engine.start_blocks(task or "attention", plan)
            status = engine.blocks_status()
            self._close_engine()
        else:
            self._series.clear()
            self._close_engine()  # библиотеке Emotions два движка сразу не нужны
            engine = self._factory()
            engine.start_calibration(self._calibration_s if duration_s is None else duration_s)
            status = CalibrationProgress("baseline", "running", 0.0)
        self._engine = engine  # новый объект на каждую калибровку
        self._result = None
        self._status = status

    def push(self, volts: NDArray[np.float64]) -> None:
        engine = self._engine
        if engine is None or len(volts) == 0:
            return
        engine.push(volts)
        self._after_data(engine)

    def gap(self, samples: int) -> None:
        """Потерянные отсчёты: движок, который умеет (`GapEngine`), учитывает их как пустые,
        и шаги по расписанию идут по часам. Окна с разрывом не считаются чистыми."""
        engine = self._engine
        if engine is None or samples <= 0 or not isinstance(engine, GapEngine):
            return
        engine.gap(samples)
        self._after_data(engine)

    def _after_data(self, engine: EegEngine) -> None:
        self._collect_marks()
        self._result = engine.result()
        status = self._status
        if status is None or status.status != "running":
            return  # итог шага не меняется от новых данных
        if status.step == "blocks" and isinstance(engine, BlocksEngine):
            self._status = engine.blocks_status()
            if self._status.status == "failed" and not self._status.fallback:
                self._close_engine()
            return
        failure = engine.failure
        if failure is not None:
            self._status = CalibrationProgress("baseline", "failed", 0.0, failure)
            self._close_engine()
        elif engine.calibrated:
            self._status = CalibrationProgress("baseline", "done", 1.0)
        else:
            progress = min(1.0, max(0.0, engine.progress))
            self._status = CalibrationProgress("baseline", "running", progress)

    @property
    def calibrated(self) -> bool:
        engine = self._engine
        return engine is not None and engine.calibrated

    @property
    def focused(self) -> bool:
        values = self.export_calibration()
        return values is not None and values.focused

    @property
    def eeg_task(self) -> EegTask | None:
        values = self.export_calibration()
        return None if values is None else values.task

    def export_calibration(self) -> EegCalibration | None:
        """Шкала для сохранения; движок не умеет или не откалиброван - None."""
        engine = self._engine
        if engine is None or not engine.calibrated or not isinstance(engine, PersistentEngine):
            return None
        return engine.export_bounds()

    def restore_calibration(self, values: EegCalibration) -> bool:
        """Новый движок с готовой шкалой; False, если метод не умеет восстанавливаться."""
        engine = self._factory()
        if not isinstance(engine, PersistentEngine):
            engine.close()
            return False
        try:
            engine.restore_bounds(values)
        except ValueError:
            engine.close()
            return False
        self._close_engine()
        self._engine = engine
        self._result = None
        self._status = None
        return True

    def abort_calibration(self, reason: str) -> None:
        status = self._status
        if status is None or status.status != "running":
            return
        log.info("калибровка ЭЭГ (%s) прервана: %s", status.step, reason)
        self._status = CalibrationProgress(status.step, "failed", 0.0, reason)
        self._close_engine()

    def calibration_status(self) -> CalibrationProgress | None:
        return self._status

    def start_trial(self) -> None:
        if isinstance(self._engine, TrialEngine):
            self._engine.start_trial()
            self._collect_marks()

    def end_trial(self) -> TrialResult:
        engine = self._engine
        if not isinstance(engine, TrialEngine):
            return TrialResult(False, NO_BLOCK_SCALE_REASON)
        result = engine.end_trial()
        self._collect_marks()
        return result

    def cancel_trial(self) -> None:
        if isinstance(self._engine, TrialEngine):
            self._engine.cancel_trial()
            self._collect_marks()

    def drain_marks(self) -> list[EegMark]:
        out, self._marks = self._marks, []
        return out

    def reading(self) -> Reading:
        engine = self._engine
        if engine is None or not engine.calibrated:
            return Reading(0.0, False, "not_calibrated")
        res = self._result
        if res is None or not res.has_data:
            return Reading(0.0, False, "stale")
        if res.artifact:
            return Reading(res.concentration, False, "artifact")
        return Reading(res.concentration)

    def reset(self) -> None:
        self._series.clear()
        self._close_engine()
        self._status = None
        self._result = None

    def close(self) -> None:
        self.reset()

    def _collect_marks(self) -> None:
        """Отметки забираются сразу: движок могут закрыть тем же шагом."""
        if isinstance(self._engine, BlocksEngine):
            self._marks.extend(self._engine.drain_marks())
            del self._marks[:-MAX_PENDING_MARKS]

    def _close_engine(self) -> None:
        engine, self._engine = self._engine, None
        if engine is not None:
            engine.close()
