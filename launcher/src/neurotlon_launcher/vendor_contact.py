"""Посадка электродов по оценке производителя (`quality` из `currentdeviceinfo` NeuroPlayPro).

Мост оценивает посадку по самому сигналу и строже программы повязки, поэтому волонтёру
показывается её оценка: проценты по каналам, порядок как в `currentChannelsNames`. Наш признак
`flat` остаётся поверх, «нет данных» тоже. Любая неожиданность (нет ответа, нет массива, другое
устройство) - остаётся оценка моста.

На живой программе формат не проверен: взят из её встроенной справки.
"""

from __future__ import annotations

import json
import logging
import math
import re
import socket
import threading
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from neurotlon_contracts.electrodes import (
    ELECTRODES,
    Electrode,
    ElectrodeName,
    ElectrodeQuality,
    parse_items,
    to_items,
)

log = logging.getLogger(__name__)

GOOD_PERCENT = 90.0
BAD_PERCENT = 20.0  # меньше: плохо
_BRAND = "neuroplay"
_REQUIRED: tuple[ElectrodeName, ...] = ("O1", "O2")  # по ним идёт калибровка
_SERIAL = re.compile(r"\((\d+)\)")  # «NeuroPlay-6C (0212)»
_DUMP_MAX = 1000


@dataclass(frozen=True)
class VendorReading:
    percents: Mapping[ElectrodeName, float]
    device_name: str


def parse_reading(info: Mapping[str, Any] | None) -> tuple[VendorReading | None, str]:
    """Ответ `currentdeviceinfo`: оценка или причина, по которой её нет."""
    if info is None:
        return None, "NeuroPlayPro не отвечает"
    if info.get("result") is not True:
        return None, "в NeuroPlayPro нет повязки"
    values, names = info.get("quality"), info.get("currentChannelsNames")
    if not isinstance(values, list):
        return None, "в ответе нет массива quality"
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        return None, "в ответе нет имён каналов"
    if len(names) != len(values):
        return None, "длина quality не совпала с числом каналов"
    if not all(_is_percent(v) for v in values):
        return None, "непонятные значения quality"
    device = info.get("device")
    device = device if isinstance(device, dict) else {}
    model = device.get("model")
    if isinstance(model, str) and model and _BRAND not in model.casefold():
        return None, "в NeuroPlayPro другое устройство"
    known = {name.casefold(): name for name in ELECTRODES}
    percents: dict[ElectrodeName, float] = {}
    for channel, value in zip(names, values, strict=True):
        electrode = known.get(channel.strip().casefold())
        if electrode is None:
            continue
        if electrode in percents:
            return None, "имена каналов повторяются"
        percents[electrode] = float(value)
    if not all(name in percents for name in _REQUIRED):
        return None, "нет каналов O1 и O2"
    return VendorReading(percents, str(device.get("name") or "")), ""


def _is_percent(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    return math.isfinite(value) and 0 <= value <= 100


def grade_percent(percent: float) -> ElectrodeQuality:
    if percent >= GOOD_PERCENT:
        return "good"
    return "bad" if percent < BAD_PERCENT else "unstable"


def _overlay(electrode: Electrode, reading: VendorReading) -> Electrode:
    percent = reading.percents.get(electrode.name)
    if percent is None or electrode.quality == "none" or electrode.reason == "flat":
        return electrode
    return replace(electrode, quality=grade_percent(percent), reason=None)


def _mismatch(reading: VendorReading, stream: str, host: str, hostname: str) -> str:
    """Почему оценка программы не про этот поток LSL; пусто: про него."""
    if host and host.casefold() != hostname.casefold():
        return "поток ЭЭГ с другого компьютера"
    if _BRAND not in stream.casefold():
        return "поток ЭЭГ не от NeuroPlay"
    ours, theirs = _SERIAL.search(stream), _SERIAL.search(reading.device_name)
    if ours and theirs and ours[1] != theirs[1]:
        return "в NeuroPlayPro другая повязка"
    return ""


class VendorContact:
    """Последняя оценка программы и выбор, чью оценку показать. Вызывается из разных потоков."""

    def __init__(self, hostname: str = "") -> None:
        self._hostname = hostname or socket.gethostname()
        self._lock = threading.Lock()
        self._reading: VendorReading | None = None
        self._why = "NeuroPlayPro не отвечает"
        self._stream = ""
        self._logged: str | None = None
        self._dumped = False

    def expect_stream(self, stream: str) -> None:
        """Поток ЭЭГ из настроек стенда: имя, серийный номер, адрес."""
        with self._lock:
            self._stream = stream

    def update(self, info: Mapping[str, Any] | None) -> None:
        reading, why = parse_reading(info)
        with self._lock:
            self._reading, self._why = reading, why
            dump = not self._dumped and info is not None and info.get("result") is True
            self._dumped = self._dumped or dump
        if dump and info is not None:
            _dump(info)

    def rate(
        self,
        items: list[dict[str, str]] | None,
        *,
        stream: str | None = None,
        host: str = "",
    ) -> list[dict[str, str]] | None:
        """Пункты `electrodes` с оценкой программы; не годится - те же, что пришли от моста."""
        electrodes = parse_items(items)
        if electrodes is None:
            return items
        with self._lock:
            reading, why = self._reading, self._why
            label = self._stream if stream is None else stream
            if reading is not None:
                why = _mismatch(reading, label, host, self._hostname)
                if why:
                    reading = None
            source = "контакт по NeuroPlayPro" if reading else f"контакт по сигналу ({why})"
            changed, self._logged = source != self._logged, source
        if changed:
            log.info("%s", source)
        if reading is None:
            return items
        return to_items([_overlay(e, reading) for e in electrodes])


def _dump(info: Mapping[str, Any]) -> None:
    """Сырой ответ один раз: сверить формат на стенде. Персональных данных в нём нет."""
    shown = {key: info.get(key) for key in ("quality", "currentChannelsNames", "device")}
    text = json.dumps({"keys": sorted(info), **shown}, ensure_ascii=False, default=str)
    log.info("NeuroPlayPro currentdeviceinfo: %s", text[:_DUMP_MAX])
