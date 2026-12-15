"""Качество посадки электродов ЭЭГ: имена и значения из `shared/bridge-protocol.md`.

Один вид пункта в обоих обменах: `electrodes` (мост → игра и лаунчер) и `link.electrodes`
(`shared/sensor-discovery.md`).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, cast, get_args

ElectrodeName = Literal["Fp1", "Fp2", "T3", "T4", "O1", "O2"]
ElectrodeQuality = Literal["good", "unstable", "bad", "none"]
ElectrodeReason = Literal["flat", "mains", "noise"]

ELECTRODES: tuple[ElectrodeName, ...] = get_args(ElectrodeName)
"""Порядок показа; каналы LSL сопоставляются по имени, не по номеру."""
QUALITIES: tuple[ElectrodeQuality, ...] = get_args(ElectrodeQuality)
REASONS: tuple[ElectrodeReason, ...] = get_args(ElectrodeReason)


@dataclass(frozen=True)
class Electrode:
    """Оценка одного электрода; `reason` только у `unstable` и `bad`."""

    name: ElectrodeName
    quality: ElectrodeQuality
    reason: ElectrodeReason | None = None


NO_DATA: tuple[Electrode, ...] = tuple(Electrode(name, "none") for name in ELECTRODES)


def to_items(electrodes: Sequence[Electrode]) -> list[dict[str, str]]:
    """Пункты для JSON."""
    items: list[dict[str, str]] = []
    for electrode in electrodes:
        item: dict[str, str] = {"name": electrode.name, "quality": electrode.quality}
        if electrode.reason is not None:
            item["reason"] = electrode.reason
        items.append(item)
    return items


def parse_items(raw: object) -> tuple[Electrode, ...] | None:
    """Пункты из JSON; не список или ни одного понятного пункта - `None`.

    Пункт с неизвестным именем или значением (будущая версия) пропускается, неизвестная причина
    отбрасывается.
    """
    if not isinstance(raw, list):
        return None
    found: dict[str, Electrode] = {}
    for item in raw:
        electrode = _parse_item(item)
        if electrode is not None:
            found.setdefault(electrode.name, electrode)
    return tuple(found.values()) or None


def _parse_item(item: object) -> Electrode | None:
    if not isinstance(item, dict):
        return None
    data: dict[str, Any] = item
    name, quality, reason = data.get("name"), data.get("quality"), data.get("reason")
    if name not in ELECTRODES or quality not in QUALITIES:
        return None
    return Electrode(
        cast(ElectrodeName, name),
        cast(ElectrodeQuality, quality),
        cast(ElectrodeReason, reason) if reason in REASONS else None,
    )
