"""Настройки моста из `bridge.toml`: серийные номера датчиков и параметры обработки."""

from __future__ import annotations

import dataclasses
import logging
import sys
import tomllib
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from neurotlon_contracts.sensor_devices import DeviceRef, DevicesFormatError, parse_devices

from .calibration_store import DEFAULT_TTL_H
from .devices.recovery import RecoveryConfig
from .processing.burst import BurstConfig
from .processing.contact import ContactConfig
from .processing.emg import EmgConfig
from .processing.eyes import EyesConfig
from .processing.link import LinkConfig
from .processing.reaction import ScaleConfig
from .source import resolve_signals

CONFIG_NAME = "bridge.toml"
DEFAULT_SCAN_S = 12.0
MAX_TTL_H = 24.0 * 7
# прежние разделы и ключи (BrainBit): в старых bridge.toml они есть, мост их не читает
OBSOLETE_SECTIONS = ("alpha", "eeg_blocks")
OBSOLETE_KEYS: dict[str, frozenset[str]] = {
    "eeg": frozenset(
        {
            *("sampling_rate", "process_win_freq", "fft_window", "n_first_sec_skipped"),
            *("num_wins_for_quality_avg", "ampl_art_extremum_border", "calibration_s"),
            "skip_wins_after_artifact",
        }
    ),
    "contact": frozenset({"rail_v", "rail_share", "offset_warn_v", "offset_bad_v"}),
}

log = logging.getLogger(__name__)


class ConfigError(Exception):
    """Ошибка настроек; сообщение по-русски, для оператора."""


@dataclass(frozen=True)
class CalibrationConfig:
    """Раздел `[calibration]`: сколько часов сохранённой калибровке можно верить."""

    ttl_h: float = DEFAULT_TTL_H

    def __post_init__(self) -> None:
        if not 0 < self.ttl_h < MAX_TTL_H:
            raise ValueError(f"ttl_h: нужно число больше 0 и меньше {MAX_TTL_H:g}")

    @property
    def ttl_s(self) -> float:
        return self.ttl_h * 3600.0


@dataclass(frozen=True)
class DebugConfig:
    """Раздел `[debug]`: отладка на стенде, по умолчанию всё выключено."""

    eeg_trace: bool = False  # писать eeg-trace.csv (сигнал окна, помехи, значение, причина)
    eeg_trace_max_kb: int = 2048  # предел файла; старый уходит в eeg-trace.old.csv

    def __post_init__(self) -> None:
        if self.eeg_trace_max_kb < 1:
            raise ValueError("eeg_trace_max_kb: нужно целое число не меньше 1")


@dataclass(frozen=True)
class BridgeConfig:
    devices: dict[str, DeviceRef] = field(default_factory=dict)
    scan_s: float = DEFAULT_SCAN_S
    emg: EmgConfig = field(default_factory=EmgConfig)
    eeg: EyesConfig = field(default_factory=EyesConfig)
    eeg_scale: ScaleConfig = field(default_factory=ScaleConfig)
    burst: BurstConfig = field(default_factory=BurstConfig)
    link: LinkConfig = field(default_factory=LinkConfig)
    calibration: CalibrationConfig = field(default_factory=CalibrationConfig)
    debug: DebugConfig = field(default_factory=DebugConfig)
    contact: ContactConfig = field(default_factory=ContactConfig)
    recovery: RecoveryConfig = field(default_factory=RecoveryConfig)


def default_config_path() -> Path | None:
    """`bridge.toml` в текущей папке, затем рядом с исполняемым файлом."""
    for folder in (Path.cwd(), Path(sys.executable).resolve().parent):
        candidate = folder / CONFIG_NAME
        if candidate.is_file():
            return candidate
    return None


def load_config(path: Path | None) -> BridgeConfig:
    """`path=None` — искать по умолчанию; файла нет — `ConfigError`."""
    if path is None:
        path = default_config_path()
        if path is None:
            raise ConfigError(
                f"не найден {CONFIG_NAME}: скопируйте bridge.example.toml в {CONFIG_NAME} "
                "и назначьте датчики на экране настройки стенда "
                "(или впишите их вручную, список: neurotlon-bridge --scan)"
            )
    elif not path.is_file():
        raise ConfigError(f"файл настроек не найден: {path}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{path}: не удалось разобрать файл: {exc}") from exc
    return parse_config(data)


def parse_config(data: dict[str, Any]) -> BridgeConfig:
    sections = {"devices", "emg", "eeg", "eeg_scale", "burst", "link", "calibration", "contact"}
    unknown = set(data) - sections - {"debug", "recovery", *OBSOLETE_SECTIONS}
    if unknown:
        raise ConfigError(f"неизвестные разделы: {', '.join(sorted(unknown))}")
    devices_raw = dict(data.get("devices", {}))
    scan_s = devices_raw.pop("scan_s", DEFAULT_SCAN_S)
    if isinstance(scan_s, bool) or not isinstance(scan_s, int | float) or scan_s <= 0:
        raise ConfigError("[devices] scan_s: нужно положительное число")
    try:
        devices = parse_devices(devices_raw)
    except DevicesFormatError as exc:
        raise ConfigError(str(exc)) from exc
    ignored = [f"[{name}]" for name in OBSOLETE_SECTIONS if name in data]
    if ignored:
        log.warning("разделы прежней версии не используются: %s", ", ".join(ignored))
    return BridgeConfig(
        devices=devices,
        scan_s=float(scan_s),
        emg=_section(EmgConfig, data.get("emg", {}), "emg"),
        eeg=_section(EyesConfig, _current(data, "eeg"), "eeg"),
        eeg_scale=_section(ScaleConfig, _scale_keys(data), "eeg_scale"),
        burst=_section(BurstConfig, data.get("burst", {}), "burst"),
        link=_section(LinkConfig, data.get("link", {}), "link"),
        calibration=_section(CalibrationConfig, data.get("calibration", {}), "calibration"),
        debug=_debug_section(data.get("debug", {})),
        contact=_section(ContactConfig, _current(data, "contact"), "contact"),
        recovery=_section(RecoveryConfig, data.get("recovery", {}), "recovery"),
    )


def contact_config(path: Path | None) -> ContactConfig:
    """Пороги `[contact]` для поиска датчиков: ему не нужны назначенные датчики, а без файла
    или с неверным файлом действуют значения по умолчанию."""
    if path is None and default_config_path() is None:
        return ContactConfig()
    try:
        return load_config(path).contact
    except ConfigError as exc:
        log.warning("пороги посадки электродов по умолчанию: %s", exc)
        return ContactConfig()


def _scale_keys(data: dict[str, Any]) -> dict[str, Any]:
    """`[eeg_scale]`: так назывался раздел прежней версии (BrainBit), в старых `bridge.toml` он
    есть с другими ключами. Незнакомые ключи пропускаются с предупреждением, а не ломают запуск."""
    raw: dict[str, Any] = data.get("eeg_scale", {})
    known = {f.name for f in dataclasses.fields(ScaleConfig)}
    ignored = sorted(set(raw) - known)
    if ignored:
        log.warning("[eeg_scale]: ключи не используются: %s", ", ".join(ignored))
    return {key: value for key, value in raw.items() if key in known}


def _current(data: dict[str, Any], section: str) -> dict[str, Any]:
    """Раздел без ключей прежней версии; о них - строка в журнал."""
    raw: dict[str, Any] = data.get(section, {})
    obsolete = OBSOLETE_KEYS[section]
    ignored = sorted(set(raw) & obsolete)
    if ignored:
        log.warning("[%s]: ключи прежней версии не используются: %s", section, ", ".join(ignored))
    return {key: value for key, value in raw.items() if key not in obsolete}


def _debug_section(raw: dict[str, Any]) -> DebugConfig:
    """`[debug]`: `eeg_trace` — true/false, `eeg_trace_max_kb` — целое число килобайт."""
    unknown = set(raw) - {"eeg_trace", "eeg_trace_max_kb"}
    if unknown:
        raise ConfigError(f"[debug] неизвестный ключ: {', '.join(sorted(unknown))}")
    flag = raw.get("eeg_trace", False)
    if not isinstance(flag, bool):
        raise ConfigError("[debug] eeg_trace: нужно true или false")
    limit = raw.get("eeg_trace_max_kb", DebugConfig.eeg_trace_max_kb)
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ConfigError("[debug] eeg_trace_max_kb: нужно целое число")
    try:
        return DebugConfig(eeg_trace=flag, eeg_trace_max_kb=limit)
    except ValueError as exc:
        raise ConfigError(f"[debug] {exc}") from exc


def _section[T](cls: type[T], raw: dict[str, Any], name: str) -> T:
    """Собрать dataclass из таблицы, отвергая неизвестные ключи и неверные типы."""
    defaults = {f.name: f.default for f in dataclasses.fields(cls)}  # type: ignore[arg-type]
    values: dict[str, Any] = {}
    for key, value in raw.items():
        if key not in defaults:
            raise ConfigError(f"[{name}] неизвестный ключ: {key}")
        default = defaults[key]
        if isinstance(default, bool):
            if not isinstance(value, bool):
                raise ConfigError(f"[{name}] {key}: нужно true или false")
            values[key] = value
        elif isinstance(value, bool):
            raise ConfigError(f"[{name}] {key}: нужно число")
        if isinstance(default, int):
            if not isinstance(value, int):
                raise ConfigError(f"[{name}] {key}: нужно целое число")
            values[key] = value
        else:
            if not isinstance(value, int | float):
                raise ConfigError(f"[{name}] {key}: нужно число")
            values[key] = float(value)
    try:
        return cls(**values)
    except ValueError as exc:
        raise ConfigError(f"[{name}] {exc}") from exc


def required_devices(
    profile: str, config: BridgeConfig, signals: Collection[str] | None = None
) -> dict[str, DeviceRef]:
    """Сигнал -> датчик для профиля; не задан или повторяется — `ConfigError`.

    `signals` — набор вместо набора профиля по умолчанию (футбол на двух датчиках или одном).
    """
    try:
        names = resolve_signals(profile, signals)
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc
    result: dict[str, DeviceRef] = {}
    for signal in names:
        ref = config.devices.get(signal)
        if ref is None:
            raise ConfigError(
                f"для профиля {profile} в {CONFIG_NAME} не назначен датчик: [devices] {signal}"
            )
        result[signal] = ref
    refs = list(result.values())
    if any(a.same_device(b) for i, a in enumerate(refs) for b in refs[i + 1 :]):
        raise ConfigError("один и тот же датчик указан для двух сигналов")
    return result
