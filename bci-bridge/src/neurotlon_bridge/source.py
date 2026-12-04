"""Интерфейс источника сигналов моста: датчики или эмулятор."""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Literal, Protocol, get_args

from neurotlon_contracts.eeg_blocks import BlockPhase, DotSpeed, EegTask, RoundVerdict
from neurotlon_contracts.electrodes import Electrode

SensorState = Literal["connecting", "connected", "disconnected", "emulated"]
InvalidReason = Literal["artifact", "no_contact", "disconnected", "stale", "not_calibrated"]
CalibrationStep = Literal["rest", "contract", "cycle", "baseline", "focus", "blocks"]
CalibrationStatus = Literal["running", "done", "failed"]
Phase = Literal["tense", "relax"]  # сегменты `cycle`; у `blocks` фазы `BlockPhase`
TrialEvent = Literal["start", "end", "applied", "kept"]
# качество потока датчика: доставка (`poor`, `bad`), сигнал ЭМГ (`flat` - сигнала нет, `rail` -
# упирается в предел входа), мост сам восстанавливает связь (`recovering`)
LinkQuality = Literal["ok", "poor", "bad", "flat", "rail", "recovering"]
EegMethod = Literal["emotions", "alpha"]
EEG_METHODS: tuple[EegMethod, ...] = get_args(EegMethod)  # сверяется со схемой в тестах
Feature = Literal[
    "burst",
    "emg_cycle",
    "baseline_duration",
    "calibration_state",
    "strike",
    "eeg_focus",  # устарел: объявляют только старые мосты
    "eeg_blocks",
    "eeg_trial",
    "eeg_rounds",
]

# Границы `calibrate.segments` и `calibrate.duration_s` (shared/bridge-protocol.schema.json;
# сумму длин схема выразить не может, её проверяет `protocol.calibrate_problem`).
EEG_STEPS: frozenset[CalibrationStep] = frozenset({"baseline", "blocks"})
EMG_STEPS: frozenset[CalibrationStep] = frozenset({"rest", "contract", "cycle"})


def steps_for(signal: str) -> frozenset[CalibrationStep]:
    """Шаги калибровки, допустимые для сигнала."""
    return EEG_STEPS if signal == "eeg" else EMG_STEPS


MAX_PENDING_BURSTS = 256  # очередь событий резкого сокращения у источника и у клиента
MAX_PENDING_STRIKES = MAX_PENDING_BURSTS  # `strike` приходит не чаще, чем `burst`
SEGMENTS_MIN_COUNT = 2
SEGMENTS_MAX_COUNT = 8
SEGMENT_MIN_S = 2.0
SEGMENT_MAX_S = 15.0
SEGMENTS_MAX_TOTAL_S = 60.0
BASELINE_MIN_S = 5.0
BASELINE_MAX_S = 30.0

Clock = Callable[[], float]
"""Монотонные секунды."""

PROFILES: dict[str, tuple[str, ...]] = {
    "darts": ("eeg", "emg"),
    "football": ("eeg", "emg"),
    "pong": ("emg_left", "emg_right"),
}
"""Сигналы профиля по умолчанию."""

SIGNAL_SETS: dict[str, tuple[tuple[str, ...], ...]] = {
    "darts": (PROFILES["darts"],),
    "football": (PROFILES["football"], ("emg_left", "emg_right"), ("emg",)),
    "pong": (PROFILES["pong"],),
}
"""Допустимые наборы сигналов (`signals` в shared/game-launch.schema.json, сверяется в тестах)."""


def resolve_signals(profile: str, requested: Collection[str] | None = None) -> tuple[str, ...]:
    """Набор сигналов запуска; None - набор профиля по умолчанию. Порядок запроса не важен."""
    if profile not in PROFILES:
        raise ValueError(f"unknown profile: {profile}")
    if requested is None:
        return PROFILES[profile]
    for allowed in SIGNAL_SETS[profile]:
        if sorted(requested) == sorted(allowed):
            return allowed
    options = "; ".join(",".join(s) for s in SIGNAL_SETS[profile])
    raise ValueError(
        f"для профиля {profile} нельзя взять сигналы {','.join(requested)}; допустимо: {options}"
    )


class CalibrationRefused(Exception):
    """Шаг сейчас выполнить нельзя; сообщение по-русски. Прежняя калибровка не меняется."""


FOCUS_REPLACED_REASON = "шаг заменён шагом blocks"
BLOCKS_UNSUPPORTED_REASON = "метод emotions не умеет шаг blocks: выберите в настройках метод alpha"
NO_TRIAL_START_REASON = "не было начала пробы"
NO_BLOCK_SCALE_REASON = "нет шкалы по блокам"


@dataclass(frozen=True)
class Reading:
    """Значение сигнала от нуля до единицы; если valid ложно, использовать нельзя."""

    value: float
    valid: bool = True
    reason: InvalidReason | None = None


@dataclass(frozen=True)
class BurstEvent:
    """Резкое сокращение: `t_s` на шкале `Clock` источника, `rise` 0…1 только для показа.

    `key` связывает событие с его `StrikeEvent`; уникален в пределах сигнала.
    """

    t_s: float
    rise: float
    key: int = 0


@dataclass(frozen=True)
class StrikeEvent:
    """Сила резкого сокращения: пик уровня 0…1 за окно после `BurstEvent` с тем же `key`."""

    t_s: float
    force: float
    key: int


@dataclass(frozen=True)
class Segment:
    """Отрезок шага `cycle`: напряжение или расслабление заданной длины."""

    phase: Phase
    s: float


@dataclass(frozen=True)
class CalibrationProgress:
    step: CalibrationStep
    status: CalibrationStatus
    progress: float = 0.0
    reason: str | None = None
    segment: int | None = None
    phase: Phase | BlockPhase | None = None
    phase_left_s: float | None = None
    prep_left_s: float | None = None  # `blocks`: только во время отсчёта
    fallback: bool = False  # `blocks` не прошёл, но есть запасная шкала по покою
    verdict: RoundVerdict | None = None  # итог круга (`blocks` с `round`)
    verify: bool | None = None  # круг посчитан как проверочный
    auc: float | None = None  # разделимость круга
    pooled_auc: float | None = None  # проверочный: по обоим кругам


@dataclass(frozen=True)
class BlockRound:
    """Круг серии калибровки (`calibrate` с `round`)."""

    number: int  # с 1; 1 начинает серию заново
    verify: bool = False  # проверить прошлый круг-кандидат


@dataclass(frozen=True)
class TrialResult:
    """Итог пробы: применена или шкала осталась прежней (тогда `reason`)."""

    applied: bool
    reason: str | None = None


@dataclass(frozen=True)
class LinkStatus:
    """Качество потока датчика: уровень и доля дошедших пакетов (None - пока неизвестна)."""

    quality: LinkQuality
    delivery: float | None = None
    gave_up: bool = False  # попытки восстановления кончились: нужен человек, мост пробует редко


class SignalSource(Protocol):
    def signals(self) -> tuple[str, ...]: ...

    def read(self, now_ms: int) -> dict[str, Reading]: ...

    def state(self, signal: str) -> SensorState: ...

    def battery(self, signal: str) -> int | None:
        """Заряд датчика в процентах; None, если неизвестен."""
        ...

    def link(self, signal: str) -> LinkStatus | None:
        """Качество потока датчика; None - не измеряется (нет связи, эмулятор без помех)."""
        ...

    def start_calibration(
        self,
        signal: str,
        step: CalibrationStep,
        segments: tuple[Segment, ...] | None = None,
        duration_s: float | None = None,
    ) -> None:
        """`segments` — ритм `cycle`, `duration_s` — длина `baseline`; None — по умолчанию.
        `CalibrationRefused`, если шаг сейчас выполнить нельзя."""
        ...

    def start_blocks(
        self,
        task: EegTask,
        dot_speed: DotSpeed | float | None = None,
        round_: BlockRound | None = None,
    ) -> None:
        """Шаг `blocks` сигнала `eeg` с задачей; `start_calibration("eeg", "blocks")` без неё
        берёт «Внимание к цели». `dot_speed` - скорость точки на экране клиента, только для записи.
        `round_` - круг серии, без него накопленное забывается.
        `CalibrationRefused`, как у `start_calibration`."""
        ...

    def start_trial(self) -> None:
        """Начало пробы с ЭЭГ."""
        ...

    def end_trial(self) -> TrialResult:
        """Конец пробы: по ней уточняется верх шкалы."""
        ...

    def cancel_trial(self) -> None:
        """Забыть идущую пробу (игра отключилась); без пробы ничего не делает."""
        ...

    def eeg_task(self) -> EegTask | None:
        """Задача действующей шкалы по блокам (в том числе запасной)."""
        ...

    def electrodes(self) -> tuple[Electrode, ...] | None:
        """Посадка электродов BrainBit; None - в наборе нет `eeg`."""
        ...

    def calibration_status(self, signal: str) -> CalibrationProgress | None: ...

    def drain_bursts(self, signal: str) -> list[BurstEvent]:
        """События резкого сокращения с прошлого вызова; у сигналов без ЭМГ пусто."""
        ...

    def drain_strikes(self, signal: str) -> list[StrikeEvent]:
        """Силы сокращений с прошлого вызова. `BurstEvent` с тем же `key` появляется в очереди
        не позже, поэтому сначала забирают силы, затем сами сокращения."""
        ...

    def is_calibrated(self, signal: str) -> bool:
        """Шкала сигнала готова: ЭМГ имеет `rest` и `peak`, движок ЭЭГ откалиброван.

        Эмулятору калибровка не нужна (его значения действительны всегда): он отвечает False,
        а игра различает такой сигнал по `state: emulated`.
        """
        ...

    def is_focused(self, signal: str) -> bool:
        """Действует шкала с пройденной задачей `blocks`; у эмулятора False."""
        ...

    def reset(self) -> None: ...
