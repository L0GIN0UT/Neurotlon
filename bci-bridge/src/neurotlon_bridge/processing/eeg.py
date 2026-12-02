"""Обработка ЭЭГ (BrainBit): сосредоточение 0…1 одним из двух методов.

Метод спрятан за `EegEngine`: `processing/emotions.py` (библиотека Emotions) и
`processing/alpha.py` (относительная альфа). Логика тестируется с подделкой.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

import numpy as np
from numpy.typing import NDArray

from ..source import (
    BASELINE_FIRST_REASON,
    EEG_STEPS,
    FOCUS_UNSUPPORTED_REASON,
    CalibrationProgress,
    CalibrationRefused,
    CalibrationStep,
    Reading,
)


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
class RatioScale:
    """Шкала отношения бета/альфа: уровень покоя (0) и, после `focus`, уровень задачи (1)."""

    rest: float
    spread: float  # разброс значений в покое, нужен для проверки различимости фаз
    task: float | None = None


@dataclass(frozen=True)
class EegBounds:
    """Сохраняемая калибровка: относительная альфа (`baseline`) и отношение бета/альфа."""

    low: float
    high: float
    ratio: RatioScale | None = None


@runtime_checkable
class FocusEngine(Protocol):
    """Движок, умеющий вторую фазу калибровки: задачу на сосредоточение (`alpha`)."""

    def start_focus(self, duration_s: float) -> None:
        """Только после успешного `baseline`, иначе `CalibrationRefused`."""
        ...

    def cancel_focus(self) -> None: ...

    @property
    def focus_running(self) -> bool: ...

    @property
    def focus_progress(self) -> float: ...

    @property
    def focus_failure(self) -> str | None:
        """Причина провала `focus` (по-русски) или None."""
        ...


@runtime_checkable
class PersistentEngine(Protocol):
    """Движок, чью калибровку можно сохранить и вернуть (`alpha`; `emotions` внутри библиотеки)."""

    def export_bounds(self) -> EegBounds | None:
        """Готовая калибровка; нет - None."""
        ...

    def restore_bounds(self, bounds: EegBounds) -> None:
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

    def start_calibration(self, step: CalibrationStep, duration_s: float | None = None) -> None:
        """`duration_s=None` — длительность из настроек (`EegConfig.calibration_s`)."""
        if step not in EEG_STEPS:
            raise ValueError(f"шаг {step} не подходит для ЭЭГ")
        duration = self._calibration_s if duration_s is None else duration_s
        if step == "focus":
            self._start_focus(duration)
            return
        self._close_engine()  # новый объект на каждую калибровку
        engine = self._factory()
        engine.start_calibration(duration)
        self._engine = engine
        self._result = None
        self._status = CalibrationProgress("baseline", "running", 0.0)

    def _start_focus(self, duration_s: float) -> None:
        """Вторая фаза на том же движке: результат `baseline` остаётся при любом исходе."""
        engine = self._engine
        if engine is None or not engine.calibrated:
            raise CalibrationRefused(BASELINE_FIRST_REASON)
        if not isinstance(engine, FocusEngine):
            raise CalibrationRefused(FOCUS_UNSUPPORTED_REASON)
        engine.start_focus(duration_s)
        self._status = CalibrationProgress("focus", "running", 0.0)

    def _focus_status(self, engine: FocusEngine) -> CalibrationProgress:
        if engine.focus_failure is not None:
            return CalibrationProgress("focus", "failed", 0.0, engine.focus_failure)
        if not engine.focus_running:
            return CalibrationProgress("focus", "done", 1.0)
        return CalibrationProgress("focus", "running", min(1.0, max(0.0, engine.focus_progress)))

    def push(self, volts: NDArray[np.float64]) -> None:
        engine = self._engine
        if engine is None or len(volts) == 0:
            return
        engine.push(volts)
        status = self._status
        if status is not None and status.step == "focus":
            self._result = engine.result()
            if status.status == "running" and isinstance(engine, FocusEngine):
                self._status = self._focus_status(engine)
            return
        failure = engine.failure
        if failure is not None:
            self._status = CalibrationProgress("baseline", "failed", 0.0, failure)
            self._close_engine()
            return
        self._result = engine.result()
        if engine.calibrated:
            self._status = CalibrationProgress("baseline", "done", 1.0)
        else:
            progress = min(1.0, max(0.0, engine.progress))
            self._status = CalibrationProgress("baseline", "running", progress)

    @property
    def calibrated(self) -> bool:
        engine = self._engine
        return engine is not None and engine.calibrated

    def export_calibration(self) -> EegBounds | None:
        """Границы шкалы для сохранения; движок не умеет или не откалиброван - None."""
        engine = self._engine
        if engine is None or not engine.calibrated or not isinstance(engine, PersistentEngine):
            return None
        return engine.export_bounds()

    def restore_calibration(self, bounds: EegBounds) -> bool:
        """Новый движок с готовой шкалой; False, если метод не умеет восстанавливаться."""
        engine = self._factory()
        if not isinstance(engine, PersistentEngine):
            engine.close()
            return False
        try:
            engine.restore_bounds(bounds)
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
        self._status = CalibrationProgress(status.step, "failed", 0.0, reason)
        if status.step == "focus" and isinstance(self._engine, FocusEngine):
            self._engine.cancel_focus()  # покой уже измерен и остаётся
        else:
            self._close_engine()

    def calibration_status(self) -> CalibrationProgress | None:
        return self._status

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
        self._close_engine()
        self._status = None
        self._result = None

    def close(self) -> None:
        self.reset()

    def _close_engine(self) -> None:
        engine, self._engine = self._engine, None
        if engine is not None:
            engine.close()
