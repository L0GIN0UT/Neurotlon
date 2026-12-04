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

from neurotlon_contracts.eeg_blocks import BLOCK_S
from neurotlon_contracts.sensor_devices import DeviceRef, DevicesFormatError, parse_devices

from .calibration_store import DEFAULT_TTL_H
from .devices.recovery import RecoveryConfig
from .processing.alpha import AlphaConfig
from .processing.burst import BurstConfig
from .processing.contact import ContactConfig
from .processing.eeg import EegConfig
from .processing.eeg_blocks import EegBlocksConfig, check_sampling_rate
from .processing.eeg_scale import EegScaleConfig
from .processing.emg import EmgConfig
from .processing.link import LinkConfig
from .source import resolve_signals

CONFIG_NAME = "bridge.toml"
DEFAULT_SCAN_S = 12.0
MAX_TTL_H = 24.0 * 7
# ключи прежних версий `[alpha]`: в старых bridge.toml они есть, мост их не читает
OBSOLETE_ALPHA_KEYS = frozenset(
    {
        *("band_low_hz", "band_high_hz", "notch_hz", "notch_q", "window_s", "step_s"),
        *("alpha_low_hz", "alpha_high_hz", "total_low_hz", "total_high_hz"),
        *("artifact_ptp_uv", "artifact_jump_uv"),
        *("calib_low_pct", "calib_high_pct", "calib_min_values"),
        *("beta_low_hz", "beta_high_hz", "theta_low_hz", "theta_high_hz"),
        *("focus_rest_pct", "focus_task_pct", "focus_min_gain", "focus_min_separation"),
    }
)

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
    eeg: EegConfig = field(default_factory=EegConfig)
    burst: BurstConfig = field(default_factory=BurstConfig)
    link: LinkConfig = field(default_factory=LinkConfig)
    alpha: AlphaConfig = field(default_factory=AlphaConfig)
    eeg_blocks: EegBlocksConfig = field(default_factory=EegBlocksConfig)
    eeg_scale: EegScaleConfig = field(default_factory=EegScaleConfig)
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
    sections = {"devices", "emg", "eeg", "burst", "link", "alpha", "eeg_blocks", "eeg_scale"}
    unknown = set(data) - sections - {"calibration", "contact", "debug", "recovery"}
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
    config = BridgeConfig(
        devices=devices,
        scan_s=float(scan_s),
        emg=_section(EmgConfig, data.get("emg", {}), "emg"),
        eeg=_section(EegConfig, data.get("eeg", {}), "eeg"),
        burst=_section(BurstConfig, data.get("burst", {}), "burst"),
        link=_section(LinkConfig, data.get("link", {}), "link"),
        alpha=_section(AlphaConfig, _current_alpha(data.get("alpha", {})), "alpha"),
        eeg_blocks=_section(EegBlocksConfig, data.get("eeg_blocks", {}), "eeg_blocks"),
        eeg_scale=_section(EegScaleConfig, data.get("eeg_scale", {}), "eeg_scale"),
        calibration=_section(CalibrationConfig, data.get("calibration", {}), "calibration"),
        debug=_debug_section(data.get("debug", {})),
        contact=_section(ContactConfig, data.get("contact", {}), "contact"),
        recovery=_section(RecoveryConfig, data.get("recovery", {}), "recovery"),
    )
    _check_eeg(config)
    return config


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


def _current_alpha(raw: dict[str, Any]) -> dict[str, Any]:
    """`[alpha]` без устаревших ключей; о них - строка в журнал."""
    ignored = sorted(set(raw) & OBSOLETE_ALPHA_KEYS)
    if ignored:
        log.warning(
            "[alpha]: устаревшие ключи не используются: %s. Фильтры и приём настраиваются в "
            "[eeg_blocks], окно и шкала в [eeg_scale]",
            ", ".join(ignored),
        )
    return {key: value for key, value in raw.items() if key not in OBSOLETE_ALPHA_KEYS}


def _check_eeg(config: BridgeConfig) -> None:
    """То, что связывает разделы ЭЭГ между собой."""
    try:
        check_sampling_rate(config.eeg.sampling_rate, config.eeg_blocks)
    except ValueError as exc:
        raise ConfigError(f"[eeg] sampling_rate и [eeg_blocks]: {exc}") from exc
    longest = BLOCK_S - config.eeg_blocks.skip_s
    if config.eeg_scale.window_s > longest:
        raise ConfigError(
            f"[eeg_scale] window_s не может быть длиннее учитываемой части блока ({longest:g} с)"
        )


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
