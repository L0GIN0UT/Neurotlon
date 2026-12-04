"""Сообщения протокола «мост → игра» (shared/bridge-protocol.md), NDJSON."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, replace
from typing import Any, cast, get_args

from neurotlon_contracts.eeg_blocks import (
    DOT_SPEED_MAX,
    BlockPhase,
    DotSpeed,
    EegTask,
    RoundVerdict,
)
from neurotlon_contracts.electrodes import Electrode, parse_items, to_items

from .source import (
    BASELINE_MAX_S,
    BASELINE_MIN_S,
    SEGMENT_MAX_S,
    SEGMENT_MIN_S,
    SEGMENTS_MAX_COUNT,
    SEGMENTS_MAX_TOTAL_S,
    SEGMENTS_MIN_COUNT,
    CalibrationStatus,
    CalibrationStep,
    EegMethod,
    Feature,
    InvalidReason,
    LinkQuality,
    Phase,
    Reading,
    Segment,
    SensorState,
    TrialEvent,
)

PROTOCOL_VERSION = 1

_SIGNALS = frozenset({"eeg", "emg", "emg_left", "emg_right"})
_EMG_SIGNALS = frozenset({"emg", "emg_left", "emg_right"})
_STATES = frozenset(get_args(SensorState))
_STEPS = frozenset(get_args(CalibrationStep))
_STATUSES = frozenset(get_args(CalibrationStatus))
_REASONS = frozenset(get_args(InvalidReason))
_PHASES = frozenset(get_args(Phase))  # сегменты `cycle`
_BLOCK_PHASES = frozenset(get_args(BlockPhase))
_EEG_TASKS = frozenset(get_args(EegTask))
_DOT_SPEEDS = frozenset(get_args(DotSpeed))
_VERDICTS = frozenset(get_args(RoundVerdict))
ROUND_MAX = 99
_TRIAL_EVENTS = frozenset(get_args(TrialEvent))
_EEG_METHODS = frozenset(get_args(EegMethod))
_FEATURES = frozenset(get_args(Feature))
_QUALITIES = frozenset(get_args(LinkQuality))


@dataclass(frozen=True)
class Hello:
    signals: tuple[tuple[str, SensorState], ...]
    protocol: int = PROTOCOL_VERSION
    features: tuple[Feature, ...] | None = None
    eeg_method: EegMethod | None = None
    calibrated: tuple[str, ...] | None = None
    focused: tuple[str, ...] | None = None
    eeg_task: EegTask | None = None


@dataclass(frozen=True)
class Sample:
    t_ms: int
    signals: dict[str, Reading]


@dataclass(frozen=True)
class Sensor:
    signal: str
    state: SensorState
    battery: int | None = None
    quality: LinkQuality | None = None  # поток ЭМГ; нет поля - замечаний нет
    delivery: float | None = None  # доля дошедших пакетов 0…1
    gave_up: bool = False  # попытки восстановления кончились: выключить и включить датчик


@dataclass(frozen=True)
class Calibration:
    signal: str
    step: CalibrationStep
    status: CalibrationStatus
    progress: float | None = None
    reason: str | None = None
    segment: int | None = None
    phase: Phase | BlockPhase | None = None
    phase_left_s: float | None = None
    prep_left_s: float | None = None
    fallback: bool | None = None
    verdict: RoundVerdict | None = None  # итог круга калибровки
    verify: bool | None = None
    auc: float | None = None
    pooled_auc: float | None = None


@dataclass(frozen=True)
class Burst:
    """Резкое сокращение мышцы; `seq` растёт отдельно для каждого сигнала."""

    signal: str
    t_ms: int
    seq: int
    rise: float | None = None


@dataclass(frozen=True)
class Strike:
    """Сила резкого сокращения; `seq` тот же, что у его `Burst`."""

    signal: str
    t_ms: int
    seq: int
    force: float


@dataclass(frozen=True)
class Calibrate:
    signal: str
    step: CalibrationStep
    segments: tuple[Segment, ...] | None = None
    duration_s: float | None = None
    task: EegTask | None = None
    dot_speed: DotSpeed | float | None = None  # скорость точки на экране, только для записи
    round: int | None = None  # круг серии калибровки, только `blocks`
    verify: bool | None = None  # только вместе с `round`


@dataclass(frozen=True)
class Reset:
    pass


@dataclass(frozen=True)
class Trial:
    """Проба: `start` и `end` шлёт игра, `applied` и `kept` (с причиной) отвечает мост."""

    signal: str
    event: TrialEvent
    reason: str | None = None


@dataclass(frozen=True)
class Electrodes:
    """Посадка электродов BrainBit (сигнал всегда `eeg`)."""

    items: tuple[Electrode, ...]


Message = (
    Hello | Sample | Sensor | Calibration | Burst | Strike | Calibrate | Reset | Trial | Electrodes
)


def _clamp(value: float) -> float:
    return min(1.0, max(0.0, value))


def _reading_to_dict(reading: Reading) -> dict[str, Any]:
    out: dict[str, Any] = {"value": _clamp(reading.value), "valid": reading.valid}
    if not reading.valid:
        out["reason"] = reading.reason or "disconnected"
    return out


def to_dict(msg: Message) -> dict[str, Any]:
    match msg:
        case Hello():
            hello: dict[str, Any] = {
                "type": "hello",
                "protocol": msg.protocol,
                "signals": [{"name": n, "state": s} for n, s in msg.signals],
            }
            if msg.features is not None:
                hello["features"] = list(msg.features)
            if msg.eeg_method is not None:
                hello["eeg_method"] = msg.eeg_method
            if msg.calibrated is not None:
                hello["calibrated"] = list(msg.calibrated)
            if msg.focused is not None:
                hello["focused"] = list(msg.focused)
            if msg.eeg_task is not None:
                hello["eeg_task"] = msg.eeg_task
            return hello
        case Sample():
            return {
                "type": "sample",
                "t_ms": msg.t_ms,
                "signals": {n: _reading_to_dict(r) for n, r in msg.signals.items()},
            }
        case Sensor():
            out: dict[str, Any] = {"type": "sensor", "signal": msg.signal, "state": msg.state}
            if msg.battery is not None:
                out["battery"] = msg.battery
            if msg.quality is not None:
                out["quality"] = msg.quality
            if msg.delivery is not None:
                out["delivery"] = _clamp(msg.delivery)
            if msg.gave_up:
                out["gave_up"] = True
            return out
        case Calibration():
            out = {
                "type": "calibration",
                "signal": msg.signal,
                "step": msg.step,
                "status": msg.status,
            }
            if msg.progress is not None:
                out["progress"] = _clamp(msg.progress)
            if msg.reason is not None:
                out["reason"] = msg.reason
            if msg.segment is not None:
                out["segment"] = msg.segment
            if msg.phase is not None:
                out["phase"] = msg.phase
            if msg.phase_left_s is not None:
                out["phase_left_s"] = max(0.0, msg.phase_left_s)
            if msg.prep_left_s is not None:
                out["prep_left_s"] = max(0.0, msg.prep_left_s)
            if msg.fallback is not None:
                out["fallback"] = msg.fallback
            if msg.verdict is not None:
                out["verdict"] = msg.verdict
                if msg.verify is not None:
                    out["verify"] = msg.verify
                for key, value in (("auc", msg.auc), ("pooled_auc", msg.pooled_auc)):
                    if value is not None:
                        out[key] = _clamp(value)
            return out
        case Burst():
            burst: dict[str, Any] = {
                "type": "burst",
                "signal": msg.signal,
                "t_ms": msg.t_ms,
                "seq": msg.seq,
            }
            if msg.rise is not None:
                burst["rise"] = _clamp(msg.rise)
            return burst
        case Strike():
            return {
                "type": "strike",
                "signal": msg.signal,
                "t_ms": msg.t_ms,
                "seq": msg.seq,
                "force": _clamp(msg.force),
            }
        case Calibrate():
            request: dict[str, Any] = {
                "type": "calibrate",
                "signal": msg.signal,
                "step": msg.step,
            }
            if msg.segments is not None:
                request["segments"] = [{"phase": s.phase, "s": s.s} for s in msg.segments]
            if msg.duration_s is not None:
                request["duration_s"] = msg.duration_s
            if msg.task is not None:
                request["task"] = msg.task
            if msg.dot_speed is not None:
                request["dot_speed"] = msg.dot_speed
            if msg.round is not None:
                request["round"] = msg.round
                if msg.verify is not None:
                    request["verify"] = msg.verify
            return request
        case Reset():
            return {"type": "reset"}
        case Trial():
            trial: dict[str, Any] = {"type": "trial", "signal": msg.signal, "event": msg.event}
            if msg.reason is not None:
                trial["reason"] = msg.reason
            return trial
        case Electrodes():
            return {"type": "electrodes", "signal": "eeg", "items": to_items(msg.items)}


def encode(msg: Message) -> bytes:
    """Одна NDJSON-строка в UTF-8."""
    text = json.dumps(to_dict(msg), separators=(",", ":"), ensure_ascii=False) + "\n"
    return text.encode("utf-8")


def calibrate_problem(msg: Calibrate) -> str | None:
    """Почему запрос не годится (текст для `calibration failed`); None — запрос допустим.

    Границы заданы в схеме, но сумму длин сегментов она проверить не может. Поле, не
    относящееся к шагу (`segments` вне `cycle`, `duration_s` вне `baseline` и `focus`),
    игнорируется.
    """
    if msg.step == "cycle" and msg.segments is not None:
        segments = msg.segments
        if not SEGMENTS_MIN_COUNT <= len(segments) <= SEGMENTS_MAX_COUNT:
            return f"сегментов должно быть от {SEGMENTS_MIN_COUNT} до {SEGMENTS_MAX_COUNT}"
        if any(not SEGMENT_MIN_S <= s.s <= SEGMENT_MAX_S for s in segments):
            return f"длина сегмента должна быть от {SEGMENT_MIN_S:g} до {SEGMENT_MAX_S:g} с"
        if sum(s.s for s in segments) > SEGMENTS_MAX_TOTAL_S:
            return f"сумма сегментов больше {SEGMENTS_MAX_TOTAL_S:g} с"
        if {s.phase for s in segments} != _PHASES:
            return "нужен хотя бы один сегмент напряжения и один расслабления"
    if (
        msg.step in ("baseline", "focus")
        and msg.duration_s is not None
        and not BASELINE_MIN_S <= msg.duration_s <= BASELINE_MAX_S
    ):
        return f"duration_s должно быть от {BASELINE_MIN_S:g} до {BASELINE_MAX_S:g} с"
    return None


def _enum(value: object, allowed: frozenset[str], field: str) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise ValueError(f"bad {field}: {value!r}")
    return value


def _number(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise ValueError(f"bad {field}: {value!r}")
    return float(value)


def _optional_number(data: dict[str, Any], field: str) -> float | None:
    value = data.get(field)
    return None if value is None else _number(value, field)


def _optional_int(data: dict[str, Any], field: str) -> int | None:
    value = _optional_number(data, field)
    return None if value is None else int(value)


def _optional_phase(value: object) -> Phase | BlockPhase | None:
    """Неизвестная фаза из будущей версии не ломает сообщение."""
    if isinstance(value, str) and value in _PHASES | _BLOCK_PHASES:
        return cast("Phase | BlockPhase", value)
    return None


def _optional_task(value: object) -> EegTask | None:
    return cast(EegTask, value) if isinstance(value, str) and value in _EEG_TASKS else None


def _optional_dot_speed(value: object) -> DotSpeed | float | None:
    """Название настройки или предел скорости числом. Только для записи: незнакомое значение не
    повод отклонять калибровку."""
    if isinstance(value, str):
        return cast(DotSpeed, value) if value in _DOT_SPEEDS else None
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if 0 < value <= DOT_SPEED_MAX else None


def _optional_quality(value: object) -> LinkQuality | None:
    return cast(LinkQuality, value) if isinstance(value, str) and value in _QUALITIES else None


def _parse_reading(raw: object) -> Reading:
    if not isinstance(raw, dict):
        raise ValueError("bad reading")
    valid = raw.get("valid")
    if not isinstance(valid, bool):
        raise ValueError("bad valid")
    value = _clamp(_number(raw.get("value"), "value"))
    reason = None
    if not valid:
        reason = cast(InvalidReason, _enum(raw.get("reason"), _REASONS, "reason"))
    return Reading(value, valid, reason)


def _parse_segments(raw: object) -> tuple[Segment, ...] | None:
    # Unity JsonUtility не умеет опускать поля: пустой массив значит «не задано»
    if raw is None or raw == []:
        return None
    if not isinstance(raw, list):
        raise ValueError("bad segments")
    segments: list[Segment] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("bad segment")
        phase = cast(Phase, _enum(item.get("phase"), _PHASES, "phase"))
        segments.append(Segment(phase, _number(item.get("s"), "s")))
    return tuple(segments)


def _step(data: dict[str, Any]) -> CalibrationStep:
    return cast(CalibrationStep, _enum(data.get("step"), _STEPS, "step"))


def _state(value: object) -> SensorState:
    return cast(SensorState, _enum(value, _STATES, "state"))


def _reject_constant(name: str) -> None:
    raise ValueError(f"недопустимая константа JSON: {name}")


def decode(line: bytes | str) -> Message | None:
    """Разбирает строку. Неизвестный `type` -> None; битое сообщение -> ValueError.

    Неизвестные поля игнорируются; неизвестное имя сигнала внутри `hello` и `sample`
    пропускается, остальное сообщение сохраняется.
    """
    try:
        return _decode(line)
    except (OverflowError, RecursionError) as exc:
        raise ValueError(f"invalid message: {exc!r}") from exc


def _signal_names(raw: object) -> tuple[str, ...] | None:
    """Список имён сигналов из `hello`; неизвестные пропускаются, не список — None."""
    if not isinstance(raw, list):
        return None
    return tuple(s for s in raw if isinstance(s, str) and s in _SIGNALS)


def _decode_hello(data: dict[str, Any]) -> Hello:
    raw = data.get("signals")
    if not isinstance(raw, list):
        raise ValueError("bad signals")
    items: list[tuple[str, SensorState]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("bad signal item")
        name = item.get("name")
        if isinstance(name, str) and name not in _SIGNALS:
            continue
        items.append((_enum(name, _SIGNALS, "name"), _state(item.get("state"))))
    raw_features = data.get("features")
    features = (
        tuple(cast(Feature, f) for f in raw_features if isinstance(f, str) and f in _FEATURES)
        if isinstance(raw_features, list)
        else None
    )
    method = data.get("eeg_method")
    eeg_method = (
        cast(EegMethod, method) if isinstance(method, str) and method in _EEG_METHODS else None
    )
    return Hello(
        tuple(items),
        int(_number(data.get("protocol"), "protocol")),
        features,
        eeg_method,
        _signal_names(data.get("calibrated")),
        _signal_names(data.get("focused")),
        _optional_task(data.get("eeg_task")),
    )


def _decode_burst(data: dict[str, Any]) -> Burst | None:
    signal = data.get("signal")
    if isinstance(signal, str) and signal not in _EMG_SIGNALS:
        return None  # сигнал из будущей версии
    rise = _optional_number(data, "rise")
    return Burst(
        _enum(signal, _EMG_SIGNALS, "signal"),
        int(_number(data.get("t_ms"), "t_ms")),
        int(_number(data.get("seq"), "seq")),
        None if rise is None else _clamp(rise),
    )


def _decode_strike(data: dict[str, Any]) -> Strike | None:
    signal = data.get("signal")
    if isinstance(signal, str) and signal not in _EMG_SIGNALS:
        return None  # сигнал из будущей версии
    return Strike(
        _enum(signal, _EMG_SIGNALS, "signal"),
        int(_number(data.get("t_ms"), "t_ms")),
        int(_number(data.get("seq"), "seq")),
        _clamp(_number(data.get("force"), "force")),
    )


def _decode_sensor(data: dict[str, Any]) -> Sensor:
    battery = data.get("battery")
    delivery = _optional_number(data, "delivery")
    return Sensor(
        _enum(data.get("signal"), _SIGNALS, "signal"),
        _state(data.get("state")),
        None if battery is None else int(_number(battery, "battery")),
        _optional_quality(data.get("quality")),
        None if delivery is None else _clamp(delivery),
        data.get("gave_up") is True,
    )


def _round_fields(data: dict[str, Any]) -> tuple[int | None, bool | None]:
    """`round` и `verify`; 0 и отсутствие - не задано (так Unity `JsonUtility` пишет поля)."""
    number = _optional_number(data, "round")
    if not number:
        return None, None
    if not (number.is_integer() and 1 <= number <= ROUND_MAX):
        raise ValueError(f"bad round: {number!r}")
    verify = data.get("verify")
    if verify is not None and not isinstance(verify, bool):
        raise ValueError(f"bad verify: {verify!r}")
    return int(number), verify


def _decode_result(data: dict[str, Any], message: Calibration) -> Calibration:
    """Поля итога круга; незнакомое решение из будущей версии сообщение не ломает."""
    verdict = data.get("verdict")
    if not isinstance(verdict, str) or verdict not in _VERDICTS:
        return message
    verify = data.get("verify")
    return replace(
        message,
        verdict=cast(RoundVerdict, verdict),
        verify=verify if isinstance(verify, bool) else None,
        auc=_optional_number(data, "auc"),
        pooled_auc=_optional_number(data, "pooled_auc"),
    )


def _decode_calibrate(data: dict[str, Any]) -> Calibrate:
    step = _step(data)
    duration = _optional_number(data, "duration_s")
    task = None
    number, verify = None, None
    if step == "blocks":  # `task`, `round` и `verify` есть только у этого шага
        number, verify = _round_fields(data)
        if data.get("task") not in (None, ""):  # пустая строка - незаданное поле Unity
            task = cast(EegTask, _enum(data.get("task"), _EEG_TASKS, "task"))
    return Calibrate(
        _enum(data.get("signal"), _SIGNALS, "signal"),
        step,
        _parse_segments(data.get("segments")),
        duration or None,  # 0 — незаданное поле Unity
        task,
        _optional_dot_speed(data.get("dot_speed")) if step == "blocks" else None,
        number,
        verify,
    )


def _decode(line: bytes | str) -> Message | None:
    try:
        data = json.loads(line, parse_constant=_reject_constant)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError(f"invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("message is not an object")
    match data.get("type"):
        case "hello":
            return _decode_hello(data)
        case "sample":
            raw_signals = data.get("signals")
            if not isinstance(raw_signals, dict):
                raise ValueError("bad signals")
            readings = {n: _parse_reading(r) for n, r in raw_signals.items() if n in _SIGNALS}
            return Sample(int(_number(data.get("t_ms"), "t_ms")), readings)
        case "sensor":
            return _decode_sensor(data)
        case "calibration":
            reason = data.get("reason")
            message = Calibration(
                _enum(data.get("signal"), _SIGNALS, "signal"),
                _step(data),
                cast(CalibrationStatus, _enum(data.get("status"), _STATUSES, "status")),
                _optional_number(data, "progress"),
                reason if isinstance(reason, str) else None,
                _optional_int(data, "segment"),
                _optional_phase(data.get("phase")),
                _optional_number(data, "phase_left_s"),
                _optional_number(data, "prep_left_s"),
                data["fallback"] if isinstance(data.get("fallback"), bool) else None,
            )
            return _decode_result(data, message)
        case "burst":
            return _decode_burst(data)
        case "strike":
            return _decode_strike(data)
        case "calibrate":
            return _decode_calibrate(data)
        case "reset":
            return Reset()
        case "trial":
            reason = data.get("reason")
            return Trial(
                _enum(data.get("signal"), frozenset({"eeg"}), "signal"),
                cast(TrialEvent, _enum(data.get("event"), _TRIAL_EVENTS, "event")),
                reason if isinstance(reason, str) and reason else None,
            )
        case "electrodes":
            items = parse_items(data.get("items"))
            return None if items is None else Electrodes(items)
        case _:
            return None
