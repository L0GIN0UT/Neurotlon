"""Калибровка датчиков на экране лаунчера: план шагов и оркестратор без ввода-вывода.

Оркестратор не знает сокета: он получает снимок связи с мостом (`LinkView`) и время, а в ответ
отдаёт команды (`Calibrate`, `Reset`), которые машина передаёт связи. Состояние шагов выводится
из того, что говорит мост: сигнал в `hello.calibrated` (или шаг завершился `done`) значит
«готов». Так перезапуск процесса моста не сбрасывает готовые шаги: после нового `hello` картина
перечитывается.

Сценарий экрана: «Подключаем датчики…» (калибровка стартует, только когда все нужные датчики на
связи). Перед шагом ЭМГ идёт отсчёт «Приготовьтесь» 5…1 и только потом команда `calibrate`
в мост. Шаг ЭЭГ `blocks` стоит на экране объяснения, пока волонтёр не нажмёт «Начать» (`begin`):
команда уходит сразу, а отсчёты перед блоками и сами блоки ведёт мост.

Шаг ЭЭГ идёт кругами (`eeg_rounds`): после засчитанного круга без подтверждения он снова ждёт
волонтёра на экране паузы; после `ROUNDS_MAX` кругов можно разрешить запасную шкалу.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Literal, cast

from neurotlon_contracts.eeg_blocks import (
    BLOCK_S,
    BLOCKS,
    FEATURE_EEG_ROUNDS,
    PREP_S,
    ROUNDS_MAX,
    EegTask,
    RoundVerdict,
)

from .bridge_link import STEP_BLOCKS, LinkView, SignalQuality, StepProgress
from .config import DEFAULT_DOT_SPEED, DEFAULT_EEG_TASK
from .eeg_rounds import COUNTED, START_SPEEDS, NextRound, RoundResult, plan_round

log = logging.getLogger(__name__)

StepKind = Literal["cycle", "blocks"]
StepStatus = Literal["pending", "running", "done", "failed", "skipped"]
# шаг не держит калибровку: пройден или пропущен с разрешения волонтёра
PASSED: frozenset[str] = frozenset({"done", "skipped"})

# Ритм шагов по умолчанию (мост берёт его из настроек, лаунчер `segments` и `duration_s` не шлёт).
CYCLE_DURATION_S = 20.0
CYCLE_SEGMENTS = 4
BLOCKS_TOTAL_S = float(len(BLOCKS) * (BLOCK_S + PREP_S))  # весь шаг ЭЭГ с отсчётами
# запас на итог моста: блоки идут по часам (потери - пустые отсчёты), шаг кончается вовремя
BLOCKS_GRACE_S = 30.0
# счёт в уме: стартовые числа двух блоков задачи; повторная попытка берёт следующую пару.
# В паре нет общих членов при вычитании по 3
COUNT_STARTS: tuple[tuple[int, int], ...] = ((100, 92), (90, 82), (110, 103))
# значение `eeg_scale` результата (openapi): запасная шкала только по покою
EEG_SCALE_SIMPLIFIED = "alpha"
TIMEOUT_FACTOR = 2.0
TIMEOUT_EXTRA_S = 5.0
TIMEOUT_MIN_S = 20.0
LINK_WAIT_S = 20.0  # мост не ответил ни разу за это время: шаг считается проваленным
SENSOR_WAIT_S = 30.0  # датчик не подключился за это время: шаг считается проваленным
READY_STATES = frozenset({"connected", "emulated"})  # в других состояниях шаг не запускаем
COUNTDOWN_S = 5  # «Приготовьтесь»: шаг уходит в мост только после отсчёта 5…1
CONNECT_WAIT_S = 30.0  # датчики не подключились за это время: понятная ошибка и «Повторить»
MISSING_AFTER_S = 8.0  # отключённый датчик столько «подключается», потом «не найден»
EEG_NO_DATA_S = 5.0  # мост не прислал ни одного `calibration` по ЭЭГ за это время после старта

STEP_EMG = "emg"
STEP_EEG = "eeg"
TITLE_EMG = "Калибровка ЭМГ"
TITLE_EEG = "Калибровка ЭЭГ"
# прежние имена шагов: команда `calibration_retry` их ещё понимает
STEP_ALIASES = {"muscle": STEP_EMG, "brain": STEP_EEG}
SENSOR_TITLES = {
    "eeg": "ЭЭГ",
    "emg": "ЭМГ",
    "emg_left": "ЭМГ игрока 1 (слева)",
    "emg_right": "ЭМГ игрока 2 (справа)",
}
# футбол: датчики не игроков, а направлений (окно дописывает перед названием «Датчик»)
FOOTBALL_TITLES = {"emg_left": "1 (влево)", "emg_right": "2 (вправо)"}
FOOTBALL_STEP_TITLES = {"emg_left": "Датчик 1 (влево)", "emg_right": "Датчик 2 (вправо)"}

BRIDGE_SILENT = "Мост датчиков не отвечает"
LINK_DROPPED = "Связь с мостом прервалась"
STEP_FAILED = "Шаг не удался"
SENSOR_MISSING = "Датчик не подключён"
CONNECT_TIMEOUT = (
    "Датчики не подключились за 30 секунд: включите их, поднесите к компьютеру "
    "и нажмите «Повторить»"
)
NO_EEG_DATA = "Нет данных от датчика ЭЭГ: повторите"
EEG_FAILED = "ЭЭГ не откалибровалась: сядьте спокойно, расслабьте лицо и повторите"
EEG_LATE = "Калибровка ЭЭГ не закончилась за {limit} с: мост датчиков не прислал итог, повторите"
EEG_LATE_LINK = "Калибровка ЭЭГ прервана: плохая связь с датчиком ЭЭГ{percent}. Повторите"
EEG_LATE_RECOVERING = (
    "Калибровка ЭЭГ прервана: мост восстанавливает связь с датчиком ЭЭГ, повторите"
)
LINK_GAVE_UP = "Связь с датчиком не восстановилась: выключите и включите датчик"
BRIDGE_OUTDATED = "Мост датчиков устарел: обновите программу стенда"
ROUNDS_EXHAUSTED = f"Все круги пройдены ({ROUNDS_MAX}), а подтвердить результат не вышло"

TEXT_WEAK = "Мышца с датчиком напряглась слабо: напрягите сильнее"
TEXT_NO_SIGNAL = "Нет сигнала с датчика: проверьте, что он плотно прилегает"
# причины сбоя шага от моста, которые волонтёру понятнее в других словах
_REASON_TEXTS = {
    "сокращение слабое, нет отличия от покоя": TEXT_WEAK,
    "нет данных в покое": TEXT_NO_SIGNAL,
    "нет данных при напряжении": TEXT_NO_SIGNAL,
}


def late_reason(step: PlanStep, quality: SignalQuality | None) -> str:
    """Почему шаг ЭЭГ не закончился вовремя: по замечанию моста к связи, если оно есть."""
    limit = round(step.duration_s + BLOCKS_GRACE_S)
    if quality is not None and quality.gave_up:
        return LINK_GAVE_UP
    if quality is not None and quality.quality in ("bad", "poor", "recovering"):
        if quality.quality == "recovering":
            return EEG_LATE_RECOVERING
        percent = "" if quality.delivery is None else f": доходит {round(quality.delivery * 100)} %"
        return EEG_LATE_LINK.format(percent=percent)
    return EEG_LATE.format(limit=limit)


def reason_text(reason: str | None) -> str | None:
    """Причина сбоя шага для экрана: известные по-человечески, остальные как есть."""
    return None if reason is None else _REASON_TEXTS.get(reason, reason)


@dataclass(frozen=True)
class PlanStep:
    id: str
    kind: StepKind
    signals: tuple[str, ...]
    duration_s: float
    segments_total: int | None = None
    title: str = ""
    requires: str | None = None  # функция моста из `hello.features`, без неё шага нет

    @property
    def timeout_s(self) -> float:
        """Сколько ждать вестей о шаге, прежде чем счесть мост молчащим."""
        if self.kind == STEP_BLOCKS:  # ход приходит всё время; весь шаг ограничен отдельно
            return TIMEOUT_MIN_S
        return max(TIMEOUT_MIN_S, self.duration_s * TIMEOUT_FACTOR + TIMEOUT_EXTRA_S)


def _cycle(step_id: str, signals: tuple[str, ...], title: str) -> PlanStep:
    return PlanStep(step_id, "cycle", signals, CYCLE_DURATION_S, CYCLE_SEGMENTS, title)


def station_plan(discipline: str, signals: tuple[str, ...]) -> tuple[PlanStep, ...]:
    """Шаги стенда по `docs/rules.md` для набора сигналов дисциплины.

    Дартс: ЭМГ и ЭЭГ блоками (мост без `eeg_blocks` этот шаг проваливает). Футбол: датчики
    по очереди или один `emg`. Понг: ЭМГ обоих игроков одним шагом, одновременно.
    """
    if discipline == "pong":
        return (_cycle(STEP_EMG, signals, TITLE_EMG),)
    if discipline == "football":
        if len(signals) == 1:
            return (_cycle(STEP_EMG, signals, TITLE_EMG),)
        return tuple(_cycle(s, (s,), FOOTBALL_STEP_TITLES[s]) for s in signals)
    eeg = PlanStep(
        STEP_EEG, "blocks", ("eeg",), BLOCKS_TOTAL_S, len(BLOCKS), TITLE_EEG, FEATURE_EEG_ROUNDS
    )
    return (_cycle(STEP_EMG, ("emg",), TITLE_EMG), eeg)


def sensor_titles(discipline: str) -> Mapping[str, str]:
    return {**SENSOR_TITLES, **FOOTBALL_TITLES} if discipline == "football" else SENSOR_TITLES


@dataclass(frozen=True)
class Calibrate:
    signal: str
    step: StepKind
    task: EegTask | None = None  # только `blocks`
    dot_speed: float | None = None  # задача на внимание: предел скорости точки
    round: int | None = None  # номер круга серии
    verify: bool = False  # проверочный круг


@dataclass(frozen=True)
class Reset:
    pass


Command = Calibrate | Reset


@dataclass(frozen=True)
class PartView:
    """Один сигнал шага (в понге у шага две части: датчики левого и правого игрока)."""

    signal: str
    status: StepStatus
    progress: float
    reason_text: str | None = None


@dataclass(frozen=True)
class StepView:
    id: str
    step: StepKind
    signals: tuple[str, ...]
    status: StepStatus
    progress: float
    segment: int | None
    segments_total: int | None
    # фаза моста (tense | relax, у `blocks` rest | task); без неё countdown | waiting | intro
    phase: str | None
    phase_left_s: float | None
    reason_text: str | None
    parts: tuple[PartView, ...]
    title: str = ""
    stage: str = "waiting"  # waiting | intro | countdown | running | done | failed | skipped
    countdown_s: int | None = None  # целых секунд до старта шага (5…1), пока идёт отсчёт
    prep_left_s: float | None = None  # `blocks`: отсчёт моста перед блоком
    count_start: int | None = None  # счёт в уме: стартовое число задачи этой половины шага
    round: int | None = None  # `blocks`: номер идущего или следующего круга
    rounds_total: int | None = None
    pause: str | None = None  # `blocks` между кругами: verify | faster | again | disturbed
    pause_reason: str | None = None  # `disturbed`: причина моста
    dot_speed: float | None = None  # `blocks`: предел скорости точки этого круга
    exhausted: bool = False  # `blocks`: круги кончились без подтверждения


@dataclass(frozen=True)
class SensorStatus:
    """Подключение одного нужного датчика на стадии «Подключаем датчики…»."""

    signal: str
    title: str
    status: str  # connected | connecting | missing
    state: str  # состояние моста; пока моста нет — `connecting`
    battery: int | None
    quality: str | None = None  # замечание моста к потоку ЭМГ: poor | bad | flat
    delivery: float | None = None  # доля дошедших пакетов 0…1
    gave_up: bool = False  # мост не восстановил связь: выключить и включить датчик


@dataclass(frozen=True)
class CalibrationView:
    steps: tuple[StepView, ...]
    current: str | None
    ready: bool
    stage: str = "connecting"  # connecting | intro | pause | countdown | running | review
    sensors: tuple[SensorStatus, ...] = ()
    connect_error: str | None = None
    can_simplify: bool = False  # круги кончились: можно разрешить запасную шкалу


@dataclass
class EegRecord:
    """Шаг ЭЭГ в пределах одной сессии: переживает повторный заход на экран калибровки и
    перезапуск моста."""

    rounds: tuple[RoundResult, ...] = ()  # засчитанные круги текущей серии
    simplified: bool = False  # волонтёр разрешил играть по запасной шкале
    attempts: int = 0  # сколько раз шаг уходил в мост: по нему выбираются числа для счёта
    accepted_speed: float | None = None  # скорость точки, на которой калибровка принята

    @property
    def confirmed(self) -> bool:
        return bool(self.rounds) and self.rounds[-1].verdict == "confirmed"

    @property
    def between_rounds(self) -> bool:
        return bool(self.rounds) and not self.confirmed

    def new_series(self) -> None:
        self.rounds = ()
        self.accepted_speed = None


@dataclass
class _Sent:
    step: StepKind
    at: float  # последняя активность моста по шагу: тайм-аут считается от неё
    last: StepProgress | None = None
    started: float = 0.0  # когда шаг ушёл в мост: окно ЭЭГ отмеряется от этого момента
    sensor_lost: bool = False  # датчик пропадал во время шага
    speed: float = 0.0  # `blocks`: предел скорости точки круга
    number: int = 1  # `blocks`: номер круга
    verify: bool = False


Key = tuple[str, str]  # (id шага, сигнал)


@dataclass(frozen=True)
class _Scales:
    """Что у моста готово: обычная (или запасная) шкала и шкала с пройденной задачей ЭЭГ."""

    calibrated: frozenset[str] = frozenset()
    focused: frozenset[str] = frozenset()

    def ready(self, step: PlanStep, signal: str) -> bool:
        return signal in (self.focused if step.kind == STEP_BLOCKS else self.calibrated)

    def spare_only(self, step: PlanStep) -> bool:
        """Шкала по шагу ЭЭГ у моста только запасная."""
        return step.kind == STEP_BLOCKS and all(
            s in self.calibrated and s not in self.focused for s in step.signals
        )


def _progress_of(link: LinkView, signal: str, kind: StepKind) -> StepProgress | None:
    """Последнее сообщение моста по этому шагу сигнала (чужой шаг не в счёт)."""
    progress = link.progress.get(signal)
    return progress if progress is not None and progress.step == kind else None


def _default_reason(kind: StepKind) -> str:
    """Причина сбоя шага, если мост своей не назвал."""
    return EEG_FAILED if kind == STEP_BLOCKS else STEP_FAILED


def _outdated(step: PlanStep, link: LinkView) -> bool:
    """Мост представился и не умеет этот шаг."""
    return (
        step.requires is not None
        and link.hello is not None
        and step.requires not in link.hello.features
    )


class CalibrationRun:
    """Ход калибровки одной сессии. Не потокобезопасен: вызывающий сериализует доступ."""

    def __init__(
        self,
        plan: tuple[PlanStep, ...],
        *,
        fresh: bool = True,
        titles: Mapping[str, str] = SENSOR_TITLES,
        eeg_task: EegTask = DEFAULT_EEG_TASK,
        record: EegRecord | None = None,
        start_speed: float = START_SPEEDS[DEFAULT_DOT_SPEED],
    ) -> None:
        self.plan = plan
        self.start_speed = start_speed  # настройка стенда: скорость точки первого круга
        self.eeg_task: EegTask = eeg_task
        self.record = record or EegRecord()
        self.fresh = fresh  # новая сессия участника: прежняя калибровка стирается командой `reset`
        self._titles = titles
        self._sent: dict[Key, _Sent] = {}
        self._failed: dict[Key, str] = {}
        self._reset_tried = False
        self._reset_gen: int | None = None  # поколение `hello`, для которого сброс отправлен
        self._done_here: set[str] = set()  # сигналы, откалиброванные в этом заходе
        self._seen_segments: dict[str, int] = {}
        self._sensor_wait: dict[str, float] = {}
        self._down_since: float | None = None
        self._silent = False
        self._connected = False  # все нужные датчики на связи: сценарий может начинаться
        self._connect_since: float | None = None
        self._connect_failed = False
        self._countdown: dict[str, float] = {}  # шаг -> начало отсчёта «Приготовьтесь»
        self._redo: set[Key] = set()  # части на повтор: прежняя калибровка шага не в счёт
        self._armed: set[str] = set()  # шаги `blocks`, которые волонтёр велел начать
        self._now = 0.0  # время последнего `update`: по нему вид считает отсчёт

    @property
    def signals(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(s for step in self.plan for s in step.signals))

    @property
    def next_round(self) -> NextRound:
        return plan_round(self.start_speed, self.record.rounds)

    @property
    def _exhausted(self) -> bool:
        return self.next_round.action == "exhausted"

    def _skipped(self, step: PlanStep, scales: _Scales) -> bool:
        """Волонтёр разрешил запасную шкалу, и она у моста. Потеряна: шаг идёт заново."""
        return self.record.simplified and scales.spare_only(step)

    # --- шаг по времени ---

    def update(self, link: LinkView, now: float) -> list[Command]:
        """Принять состояние моста; вернуть команды, которые нужно отправить."""
        self._now = now
        self._watch_link(link, now)
        if link.link != "live":
            self._countdown.clear()  # мост пропал: отсчёт после возвращения идёт заново
            return []
        commands: list[Command] = []
        scales = _Scales(link.calibrated, link.focused)
        if self.fresh and self._reset_gen != link.generation:
            if self._needs_reset(link):
                self._reset_tried = True
                self._reset_gen = link.generation  # откатывается, если команда не ушла
                self._done_here.clear()
                commands.append(Reset())
                scales = _Scales()  # стёртое мостом ещё не видно в `link`
            else:
                self._reset_gen = link.generation  # новый `hello` показал чистое состояние
        self._collect(link, scales, now)
        if scales.focused:
            self.record.simplified = False  # задача пройдена: запасная шкала не нужна
        if not self._check_connected(link, scales, now):
            return commands  # «Подключаем датчики…»: ни отсчёта, ни калибровки
        for step in self.plan:
            parts = [self._part(step, s, link, scales) for s in step.signals]
            if all(p.status in PASSED for p in parts):
                continue
            if any(p.status in ("running", "failed") for p in parts):
                break  # шаг идёт или ждёт повтора от волонтёра
            pending = tuple(p.signal for p in parts if p.status == "pending")
            commands += self._advance(step, pending, link, now)
            break
        return commands

    def _check_connected(self, link: LinkView, scales: _Scales, now: float) -> bool:
        """Стадия подключения: сценарий начинается, когда все нужные датчики на связи."""
        if self._connected:
            return True
        if self._connect_since is None:
            self._connect_since = now
        needed = {
            signal
            for step in self.plan
            if not self._skipped(step, scales)
            for signal in step.signals
            if (step.id, signal) in self._redo or not scales.ready(step, signal)
        }
        if all(link.states.get(s) in READY_STATES for s in needed):
            self._connected = True
            self._connect_failed = False
            return True
        if now - self._connect_since >= CONNECT_WAIT_S:
            self._connect_failed = True
        return False

    def _needs_reset(self, link: LinkView) -> bool:
        """Первый заход всегда сбрасывает; позже `reset` повторяется, если мост помнит чужое."""
        if not self._reset_tried:
            return True
        return bool((link.calibrated & set(self.signals)) - self._done_here)

    def _advance(
        self, step: PlanStep, pending: tuple[str, ...], link: LinkView, now: float
    ) -> list[Command]:
        """Отсчёт идёт, только пока все датчики шага на связи; шаг уходит в мост после отсчёта.
        Шаг `blocks` вместо своего отсчёта ждёт кнопки «Начать».

        Пропал датчик: отсчёт сбрасывается и после возвращения идёт заново с 5; ждущий датчика
        слишком долго проваливает шаг.
        """
        if step.kind == STEP_BLOCKS and step.id not in self._armed:
            return []
        waiting = [s for s in pending if link.states.get(s) not in READY_STATES]
        for signal in pending:
            if signal not in waiting:
                self._sensor_wait.pop(signal, None)
        if waiting:
            self._countdown.pop(step.id, None)
            for signal in waiting:
                if now - self._sensor_wait.setdefault(signal, now) >= SENSOR_WAIT_S:
                    self._failed[(step.id, signal)] = SENSOR_MISSING
            return []
        if step.kind != STEP_BLOCKS:
            began = self._countdown.setdefault(step.id, now)
            if now - began < COUNTDOWN_S:
                return []
        return self._start(step, pending, now)

    def command_failed(self, command: Command) -> None:
        """Команда не ушла (нет связи): считать её неотправленной."""
        if isinstance(command, Reset):
            self._reset_gen = None
            return
        for key, sent in list(self._sent.items()):
            if key[1] == command.signal and sent.step == command.step:
                del self._sent[key]
                if command.step == STEP_BLOCKS:  # не ушла: числа не потрачены, кнопка нажата
                    self.record.attempts -= 1
                    self._armed.add(key[0])

    def _watch_link(self, link: LinkView, now: float) -> None:
        if link.link == "live":
            self._down_since = None
            self._silent = False
            return
        if self._down_since is None:
            self._down_since = now
        if link.link == "lost":
            for key in list(self._sent):  # шаг оборван вместе с мостом
                self._failed[key] = LINK_DROPPED
                del self._sent[key]
        elif now - self._down_since >= LINK_WAIT_S:
            self._silent = True

    def _collect(self, link: LinkView, scales: _Scales, now: float) -> None:
        """Завершение шага, провал от моста и тайм-аут молчащего моста."""
        for step in self.plan:
            for signal in step.signals:
                key = (step.id, signal)
                sent = self._sent.get(key)
                if sent is None:
                    continue
                progress = _progress_of(link, signal, step.kind)
                if progress is not None and progress != sent.last:
                    sent.last, sent.at = progress, now  # мост жив: тайм-аут отсчитывается заново
                    if progress.segment is not None:
                        seen = self._seen_segments.get(signal, 0)
                        self._seen_segments[signal] = max(seen, progress.segment)
                if link.states.get(signal) not in READY_STATES:
                    sent.sensor_lost = True
                problem = self._eeg_problem(step, sent, progress, now, link.quality.get(signal))
                if scales.ready(step, signal):  # `calibrate` стёр сигнал из списка: он вернулся
                    if step.kind == STEP_BLOCKS:
                        self._accept(sent, progress)
                    self._done_here.add(signal)
                    del self._sent[key]
                    continue
                if progress is not None and progress.status == "failed":
                    problem = progress.reason or _default_reason(step.kind)
                    if signal in scales.calibrated:  # запасная шкала этой сессии: не чужая
                        self._done_here.add(signal)
                    if step.kind == STEP_BLOCKS and self._counted(sent, progress):
                        self._count(sent, progress)
                        del self._sent[key]  # круг засчитан: дальше пауза или конец кругов
                        continue
                if problem is None and now - sent.at > step.timeout_s:
                    problem = BRIDGE_SILENT
                if problem is not None:
                    self._failed[key] = problem
                    del self._sent[key]

    @staticmethod
    def _counted(sent: _Sent, progress: StepProgress) -> bool:
        """Засчитывается только дошедший до конца круг: не молчание, не мгновенный отказ моста
        (без `running`), не прерванный связью. Круг-кандидат мост принял, значит данных хватило."""
        if progress.verdict not in COUNTED or not progress.ran:
            return False
        return progress.verdict == "candidate" or not sent.sensor_lost

    def _count(self, sent: _Sent, progress: StepProgress) -> None:
        verify = sent.verify if progress.verify is None else progress.verify
        verdict = cast(RoundVerdict, progress.verdict)  # проверено `_counted`
        reason = reason_text(progress.reason)
        self._remember(sent, RoundResult(verdict, progress.auc, sent.speed, verify, reason))

    def _accept(self, sent: _Sent, progress: StepProgress | None) -> None:
        """Шкала с задачей у моста: серия подтверждена."""
        auc = None if progress is None else progress.auc
        self.record.accepted_speed = sent.speed
        self._remember(sent, RoundResult("confirmed", auc, sent.speed, sent.verify))

    def _remember(self, sent: _Sent, result: RoundResult) -> None:
        """Учесть круг и записать в журнал решение: только числа, без участника."""
        self.record.rounds = (*self.record.rounds, result)
        after = self.next_round
        log.info(
            "круг ЭЭГ %d (%s), задача %s: скорость %.3f, AUC %s, решение %s; дальше %s, "
            "скорость %.3f",
            sent.number,
            "проверочный" if result.verify else "обычный",
            self.eeg_task,
            result.speed,
            "-" if result.auc is None else f"{result.auc:.2f}",
            result.verdict,
            after.action,
            after.speed,
        )

    @staticmethod
    def _eeg_problem(
        step: PlanStep,
        sent: _Sent,
        progress: StepProgress | None,
        now: float,
        quality: SignalQuality | None = None,
    ) -> str | None:
        """ЭЭГ: нет данных от моста или шаг не уложился в расписание: причина по-русски.

        Мост ведёт блоки по часам, так что шаг кончается вовремя; если нет - это сбой связи,
        и волонтёр видит, что случилось, а не общий отказ."""
        if step.kind != STEP_BLOCKS:
            return None
        elapsed = now - sent.started
        if progress is None and elapsed > EEG_NO_DATA_S:
            return NO_EEG_DATA
        if elapsed > step.duration_s + BLOCKS_GRACE_S:
            reason = late_reason(step, quality)
            log.warning("шаг %s не закончился за %.0f с: %s", step.id, elapsed, reason)
            return reason
        return None

    def _part(self, step: PlanStep, signal: str, link: LinkView, scales: _Scales) -> PartView:
        key = (step.id, signal)
        if _outdated(step, link):
            return PartView(signal, "failed", 0.0, BRIDGE_OUTDATED)
        if key not in self._sent and self._skipped(step, scales):
            return PartView(signal, "skipped", 0.0)
        if key in self._redo and key not in self._sent:
            if key in self._failed:  # повтор не дошёл до старта: сбой датчика на ожидании
                return self._failed_part(key)
            return PartView(signal, "pending", 0.0)  # прежняя калибровка не в счёт
        if scales.ready(step, signal):  # и шаг, который мост только что завершил
            return PartView(signal, "done", 1.0)
        if step.kind == STEP_BLOCKS and key not in self._sent and self._exhausted:
            return PartView(signal, "failed", 0.0, ROUNDS_EXHAUSTED)
        if key in self._sent:
            progress = _progress_of(link, signal, step.kind)
            return PartView(signal, "running", progress.progress if progress else 0.0)
        if key in self._failed:
            return self._failed_part(key)
        if self._silent:
            return PartView(signal, "failed", 0.0, BRIDGE_SILENT)
        return PartView(signal, "pending", 0.0)

    def _failed_part(self, key: Key) -> PartView:
        return PartView(key[1], "failed", 0.0, reason_text(self._failed[key]))

    def _start(self, step: PlanStep, signals: tuple[str, ...], now: float) -> list[Command]:
        commands: list[Command] = []
        circle = self._begin_round(step) if step.kind == STEP_BLOCKS else None
        if signals:
            self._countdown.pop(step.id, None)
        for signal in signals:
            key = (step.id, signal)
            self._failed.pop(key, None)
            self._redo.discard(key)
            sent = _Sent(step.kind, now, started=now)
            self._sent[key] = sent
            if circle is None:
                commands.append(Calibrate(signal, step.kind))
                continue
            sent.speed, sent.number = circle.speed, circle.number
            sent.verify = circle.action == "verify"
            moving = round(circle.speed, 4) if self.eeg_task == "attention" else None
            commands.append(
                Calibrate(signal, step.kind, self.eeg_task, moving, circle.number, sent.verify)
            )
        return commands

    def _begin_round(self, step: PlanStep) -> NextRound:
        """Шаг ЭЭГ уходит в мост: каким будет этот круг."""
        self.record.attempts += 1
        self._armed.discard(step.id)
        if self.record.confirmed:  # калибруют заново: прежняя серия закончена
            self.record.new_series()
        if not self.record.rounds:
            self.record.accepted_speed = None
        return self.next_round

    # --- действия волонтёра ---

    def begin(self, link: LinkView, now: float) -> bool:
        """«Начать» на экране объяснения и «Продолжить» на паузе между кругами: шаг ЭЭГ уйдёт в
        мост на ближайшем `update`."""
        self._now = now
        view = self.view(link)
        if view.stage not in ("intro", "pause") or view.current is None:
            return False
        self._armed.add(view.current)
        return True

    def can_simplify(self, link: LinkView) -> bool:
        """Все круги пройдены без подтверждения, шаг стоит с ошибкой, а у моста есть запасная
        шкала (`fallback` в его ответе) и нет шкалы с пройденной задачей."""
        if self.record.simplified or not self._exhausted or link.link != "live":
            return False
        scales = _Scales(link.calibrated, link.focused)
        return any(
            scales.spare_only(step)
            and not _outdated(step, link)
            and any(self._part(step, s, link, scales).status == "failed" for s in step.signals)
            for step in self.plan
        )

    def simplify(self, link: LinkView) -> bool:
        """Играть по запасной шкале до конца сессии. ЭМГ проходит как обычно."""
        if not self.can_simplify(link):
            return False
        self.record.simplified = True
        for step in self.plan:
            if step.kind != STEP_BLOCKS:
                continue
            self._armed.discard(step.id)
            for signal in step.signals:
                key = (step.id, signal)
                self._sent.pop(key, None)
                self._failed.pop(key, None)
                self._redo.discard(key)
        return True

    def restart(self, link: LinkView, now: float) -> list[Command]:
        """«Всё заново»: калибровка стирается, подключение и шаги идут с начала. Засчитанные
        круги остаются; если они кончились, начинается новая серия."""
        self._now = now
        if self._exhausted:
            self.record.new_series()
        self._sent.clear()
        self._failed.clear()
        self._sensor_wait.clear()
        self._done_here.clear()
        self._redo.clear()
        self._countdown.clear()
        self._armed.clear()
        self._connected = False
        self._connect_since = None
        self._connect_failed = False
        self._reset_gen = link.generation
        if link.link != "live":
            return self._wait_again(now)
        return [Reset()]

    def retry(self, key: str, link: LinkView, now: float) -> list[Command]:
        """Повтор шага (по `id`, в том числе прежним `muscle`/`brain`) или одного сигнала.

        На стадии подключения любой ключ даёт датчикам ещё одно окно ожидания.
        Повторённый шаг ЭМГ идёт заново и с отсчётом: `calibrate` уходит в мост после него.
        Повтор ЭЭГ запускает все блоки заново сразу.
        """
        self._now = now
        if not self._connected:
            self._connect_since, self._connect_failed = now, False
            return self._wait_again(now)
        key = STEP_ALIASES.get(key, key)
        for step in self.plan:
            signals = step.signals if key == step.id else (key,) if key in step.signals else None
            scales = _Scales(link.calibrated, link.focused)
            if signals is None or self._skipped(step, scales):
                continue
            if link.link != "live":
                return self._wait_again(now)
            if step.kind == STEP_BLOCKS and self._exhausted:
                if self.can_simplify(link):
                    continue  # круги кончились: дальше только запасная шкала или «Назад»
                self.record.new_series()  # запасной шкалы нет: иначе участнику не играть
            self._sensor_wait.clear()
            for signal in signals:
                if (step.id, signal) in self._sent:
                    continue  # шаг уже идёт: повтор не нужен
                self._mark_redo(step, signal)
                if step.kind == STEP_BLOCKS:
                    self._armed.add(step.id)
            self._countdown.pop(step.id, None)  # отсчёт, если он шёл, начнётся заново
            return []
        return []

    def _mark_redo(self, step: PlanStep, signal: str) -> None:
        key = (step.id, signal)
        self._sent.pop(key, None)
        self._failed.pop(key, None)
        self._countdown.pop(step.id, None)
        self._redo.add(key)

    def _wait_again(self, now: float) -> list[Command]:
        """Моста нет: «Повторить» даёт ему ещё одно окно ожидания."""
        self._silent = False
        self._sensor_wait.clear()
        if self._down_since is not None:
            self._down_since = now
        return []

    # --- вид для экрана ---

    def view(self, link: LinkView) -> CalibrationView:
        # при обрыве связи остаётся то, что мост сообщал в последний раз
        scales = _Scales(link.calibrated, link.focused)
        if self.fresh and self._reset_gen != link.generation:
            scales = _Scales()  # сброс не подтверждён: прежняя калибровка не показывается
        steps = tuple(self._step_view(step, link, scales) for step in self.plan)
        current = next((s for s in steps if s.status not in PASSED), None)
        if current is not None and self._awaits_begin(current, link):
            waits = "pause" if self.record.between_rounds else "intro"
            current = replace(current, stage=waits, phase=waits)
            steps = tuple(current if s.id == current.id else s for s in steps)
        stage = "review"
        if current is not None:
            if not self._connected:
                stage = "connecting"
            else:
                waiting = ("countdown", "intro", "pause")
                stage = current.stage if current.stage in waiting else "running"
        return CalibrationView(
            steps,
            current.id if current else None,
            ready=link.link == "live" and current is None,
            stage=stage,
            sensors=self._sensors(link),
            connect_error=CONNECT_TIMEOUT if self._connect_failed and not self._connected else None,
            can_simplify=self.can_simplify(link),
        )

    def _awaits_begin(self, step: StepView, link: LinkView) -> bool:
        return (
            step.step == STEP_BLOCKS
            and step.status == "pending"
            and step.id not in self._armed
            and self._connected
            and link.link == "live"
        )

    def _count_start(self, lead: StepProgress | None) -> int | None:
        """Число для счёта в уме: первый блок задачи берёт первое из пары, второй второе."""
        if self.eeg_task != "count" or lead is None or lead.segment is None:
            return None
        pair = COUNT_STARTS[(max(1, self.record.attempts) - 1) % len(COUNT_STARTS)]
        return pair[min(len(pair) - 1, max(0, lead.segment - 1) // 2)]

    def _sensors(self, link: LinkView) -> tuple[SensorStatus, ...]:
        """Нужные датчики: подключён / подключается / не найден (после недолгого ожидания)."""
        waited = self._now - self._connect_since if self._connect_since is not None else 0.0
        items: list[SensorStatus] = []
        for signal in self.signals:
            state = link.states.get(signal, "connecting")
            if state in READY_STATES:
                status = "connected"
            elif self._connect_failed or (state == "disconnected" and waited >= MISSING_AFTER_S):
                status = "missing"
            else:
                status = "connecting"
            title = self._titles.get(signal, signal)
            noted = link.quality.get(signal)
            items.append(
                SensorStatus(
                    signal,
                    title,
                    status,
                    state,
                    link.batteries.get(signal),
                    noted.quality if noted else None,
                    noted.delivery if noted else None,
                    noted.gave_up if noted else False,
                )
            )
        return tuple(items)

    def _segments_total(self, step: PlanStep) -> int | None:
        """Число сегментов: запасное значение, но не меньше номера, который уже присылал мост."""
        if step.segments_total is None:
            return None
        seen = max((self._seen_segments.get(s, 0) for s in step.signals), default=0)
        return max(step.segments_total, seen)

    def _countdown_s(self, step: PlanStep) -> int | None:
        began = self._countdown.get(step.id)
        if began is None or not self._connected:
            return None
        left = COUNTDOWN_S - (self._now - began)
        return None if left <= 0 else min(COUNTDOWN_S, max(1, math.ceil(left)))

    def _step_view(self, step: PlanStep, link: LinkView, scales: _Scales) -> StepView:
        parts = tuple(self._part(step, s, link, scales) for s in step.signals)
        statuses = {p.status for p in parts}
        status: StepStatus
        if "running" in statuses:
            status = "running"
        elif "failed" in statuses:
            status = "failed"
        elif statuses == {"done"}:
            status = "done"
        elif statuses == {"skipped"}:
            status = "skipped"
        else:
            status = "pending"
        running = [
            found
            for p in parts
            if p.status == "running"
            and (found := _progress_of(link, p.signal, step.kind)) is not None
        ]
        lead: StepProgress | None = running[0] if running else None
        progress = sum(p.progress for p in parts) / len(parts)
        phase_left = lead.phase_left_s if lead else None
        countdown_s = self._countdown_s(step) if status == "pending" else None
        stage: str = status if status != "pending" else "waiting"
        if countdown_s is not None:
            stage = "countdown"
        phase = lead.phase if lead else (stage if stage in ("countdown", "waiting") else None)
        blocks = step.kind == STEP_BLOCKS
        view = StepView(
            step.id,
            step.kind,
            step.signals,
            status,
            progress,
            lead.segment if lead else None,
            self._segments_total(step),
            phase,
            phase_left,
            next((p.reason_text for p in parts if p.status == "failed"), None),
            parts,
            step.title,
            stage,
            countdown_s,
            lead.prep_left_s if lead and blocks else None,
            self._count_start(lead) if blocks else None,
        )
        return self._with_round(step, view) if blocks else view

    def _with_round(self, step: PlanStep, view: StepView) -> StepView:
        """Номер круга, скорость точки и пауза между кругами."""
        plan = self.next_round
        keys = ((step.id, signal) for signal in step.signals)
        sent = next((self._sent[key] for key in keys if key in self._sent), None)
        number, speed = (plan.number, plan.speed) if sent is None else (sent.number, sent.speed)
        pause, reason = None, None
        if view.status == "pending" and self.record.between_rounds:
            pause, reason = self._pause(plan)
        return replace(
            view,
            round=number,
            rounds_total=ROUNDS_MAX,
            pause=pause,
            pause_reason=reason,
            dot_speed=round(speed, 4),
            exhausted=view.status == "failed" and sent is None and self._exhausted,
        )

    def _pause(self, plan: NextRound) -> tuple[str, str | None]:
        """Что сказать на паузе перед следующим кругом и причина, если мешали помехи."""
        last = self.record.rounds[-1]
        if plan.action == "verify":
            return "verify", None
        if last.verdict == "disturbed":
            return "disturbed", last.reason
        if self.eeg_task == "attention" and plan.speed > last.speed:
            return "faster", None
        return "again", None
