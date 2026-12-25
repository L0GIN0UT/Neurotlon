"""Настройки стенда из `launcher.toml`. Сам токен в файл настроек не пишется."""

from __future__ import annotations

import logging
import os
import stat
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .disciplines import (
    DEFAULT_CIRCLE_EXPAND_S,
    DEFAULT_CIRCLE_HOLD_S,
    DEFAULT_REACH_FORCE,
    MAX_CIRCLE_EXPAND_S,
    MAX_CIRCLE_HOLD_S,
    MAX_REACH_FORCE,
    MIN_CIRCLE_EXPAND_S,
    MIN_CIRCLE_HOLD_S,
    MIN_REACH_FORCE,
)
from .neuroplay import DEFAULT_EXE
from .sound import (
    DEFAULT_SOUND_ENABLED,
    DEFAULT_SOUND_TICKS,
    DEFAULT_SOUND_VOLUME,
    MAX_SOUND_VOLUME,
    MIN_SOUND_VOLUME,
    SoundSettings,
    is_sound_volume,
)

DISCIPLINES = ("darts", "football", "pong")
DEFAULT_BRIDGE_HOST = "127.0.0.1"
# версия `launcher.toml`: без неё (или меньше 4) файл записан до 0.9.4
SETTINGS_VERSION = 4
HOLD_DEFAULT_VERSION = 4  # с неё `circle_hold_s = 1` в файле - выбор админа
RETIRED_CIRCLE_HOLD_S = 1.0  # прежнее значение по умолчанию
DEFAULT_BRIDGE_PORT = 8765
RECORDINGS_DIR = "recordings"  # внутри data_dir: отладочные записи сигналов моста

log = logging.getLogger(__name__)
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class ConfigError(Exception):
    """Ошибка настроек; сообщение по-русски, для оператора."""


def warn_if_token_is_shared(path: Path) -> None:
    """Предупреждение в журнал: токен читают другие пользователи ПК (на Windows пропуск)."""
    if os.name == "nt":
        return
    try:
        mode = path.stat().st_mode
    except OSError:
        return
    if mode & (stat.S_IRGRP | stat.S_IROTH):
        log.warning("token file %s is readable by other users, run chmod 600", path)


@dataclass(frozen=True)
class LauncherConfig:
    server_url: str
    token_file: Path
    discipline: str | None  # None: станция узнаёт её у сервера по токену
    game_command: tuple[str, ...]
    game_workdir: Path | None
    bridge_host: str
    bridge_port: int
    data_dir: Path
    camera_index: int
    bridge_mode: str = "external"  # external: мост запускают отдельно; hardware | emulate: лаунчер
    camera_name: str | None = None  # имя камеры для QR в веб-интерфейсе; None — по умолчанию
    ca_file: Path | None = None
    allow_insecure_http: bool = False
    fallback_duration_s: int | None = None  # None: время по умолчанию своей дисциплины
    single_sensor: bool = False  # футбол: запасной режим с одним датчиком
    record_signals: bool = False  # отладка: мост пишет сигналы датчиков на диск
    reach_force: float = DEFAULT_REACH_FORCE  # дартс и футбол: с этой силы рывка долетает
    circle_hold_s: float = DEFAULT_CIRCLE_HOLD_S  # дартс: круг прицела держит размер
    circle_expand_s: float = DEFAULT_CIRCLE_EXPAND_S  # дартс: и потом расширяется
    neuroplay_path: str = DEFAULT_EXE  # дартс: программа повязки, лаунчер запускает её сам
    calibration_sound: bool = DEFAULT_SOUND_ENABLED  # сигналы смены блока в калибровке ЭЭГ
    sound_volume: int = DEFAULT_SOUND_VOLUME  # процентов
    sound_ticks: bool = DEFAULT_SOUND_TICKS  # тики 3-2-1 перед блоком

    replaced_circle_hold_s: float | None = None  # прежнее умолчание из файла, заменённое

    @property
    def sound(self) -> SoundSettings:
        return SoundSettings(self.calibration_sound, self.sound_volume, self.sound_ticks)

    def read_token(self) -> str:
        try:
            token = self.token_file.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ConfigError(f"не удалось прочитать файл токена {self.token_file}: {exc}") from exc
        if not token:
            raise ConfigError(f"файл токена пуст: {self.token_file}")
        warn_if_token_is_shared(self.token_file)
        return token


def load_config(path: Path) -> LauncherConfig:
    if not path.is_file():
        raise ConfigError(f"файл настроек не найден: {path}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{path}: не удалось разобрать файл: {exc}") from exc
    return parse_config(data, base_dir=path.resolve().parent)


def log_replaced_settings(config: LauncherConfig) -> None:
    """Сказать, что из файла настроек заменено. Звать, когда журнал уже настроен."""
    if config.replaced_circle_hold_s is not None:
        log.info(
            "[station] circle_hold_s = %g заменено на %g (прежнее значение по умолчанию)",
            config.replaced_circle_hold_s,
            config.circle_hold_s,
        )


def _circle_hold(station: dict[str, Any], version: object) -> tuple[float, float | None]:
    """(значение, прежнее, если заменено). Прежнее умолчание из файла без новой версии
    настроек не было выбором админа; другие значения не меняются."""
    if not isinstance(version, int) or isinstance(version, bool):
        raise ConfigError("settings_version должен быть целым числом")
    hold = station.get("circle_hold_s", DEFAULT_CIRCLE_HOLD_S)
    if not is_circle_hold(hold):
        raise ConfigError(
            f"в [station] circle_hold_s — число {MIN_CIRCLE_HOLD_S:g}…{MAX_CIRCLE_HOLD_S:g}"
        )
    if version < HOLD_DEFAULT_VERSION and hold == RETIRED_CIRCLE_HOLD_S:
        return DEFAULT_CIRCLE_HOLD_S, float(hold)
    return float(hold), None


def _string(data: dict[str, Any], key: str, default: str | None = None) -> str:
    value = data.get(key, default)
    if not isinstance(value, str) or not value:
        raise ConfigError(f"в настройках нет поля «{key}» или оно не строка")
    return value


def _table(data: dict[str, Any], key: str) -> dict[str, Any]:
    value = data.get(key, {})
    if not isinstance(value, dict):
        raise ConfigError(f"раздел [{key}] должен быть таблицей")
    return value


def is_reach_force(value: object) -> bool:
    """Число в допустимых границах порога долёта."""
    return _in_range(value, MIN_REACH_FORCE, MAX_REACH_FORCE)


def is_circle_hold(value: object) -> bool:
    return _in_range(value, MIN_CIRCLE_HOLD_S, MAX_CIRCLE_HOLD_S)


def is_circle_expand(value: object) -> bool:
    return _in_range(value, MIN_CIRCLE_EXPAND_S, MAX_CIRCLE_EXPAND_S)


def _in_range(value: object, low: float, high: float) -> bool:
    if not isinstance(value, int | float) or isinstance(value, bool):
        return False
    return low <= value <= high


def parse_config(data: dict[str, Any], base_dir: Path) -> LauncherConfig:
    """Относительные пути считаются от папки с `launcher.toml`."""

    def path_of(value: str) -> Path:
        path = Path(value)
        return path if path.is_absolute() else base_dir / path

    discipline = data.get("discipline")
    if discipline is not None and discipline not in DISCIPLINES:
        raise ConfigError(f"discipline должна быть одной из: {', '.join(DISCIPLINES)}")
    game = _table(data, "game")
    command = game.get("command")
    if (
        not isinstance(command, list)
        or not command
        or not all(isinstance(part, str) for part in command)
    ):
        raise ConfigError("в [game] нужен command — непустой список строк")
    workdir = game.get("workdir")
    if workdir is not None and not isinstance(workdir, str):
        raise ConfigError("game.workdir должен быть строкой")
    bridge = _table(data, "bridge")
    host = bridge.get("host", DEFAULT_BRIDGE_HOST)
    port = bridge.get("port", DEFAULT_BRIDGE_PORT)
    if (
        not isinstance(host, str)
        or not isinstance(port, int)
        or isinstance(port, bool)
        or not 1 <= port <= 65535
    ):
        raise ConfigError("в [bridge] host — строка, port — число 1…65535")
    if isinstance(host, str) and host not in LOOPBACK_HOSTS:
        log.warning("[bridge] host %s не локальный: сигналы датчиков уйдут в сеть", host)
    mode = bridge.get("mode", "external")
    if mode not in ("external", "hardware", "emulate"):
        raise ConfigError("в [bridge] mode — external, hardware или emulate")
    camera = data.get("camera_index", 0)
    if not isinstance(camera, int) or isinstance(camera, bool) or camera < 0:
        raise ConfigError("camera_index должен быть целым числом, не меньше 0")
    camera_name = data.get("camera_name")
    if camera_name is not None and (not isinstance(camera_name, str) or not camera_name.strip()):
        raise ConfigError("camera_name должен быть непустой строкой — именем камеры")
    server_url = _string(data, "server_url").rstrip("/")
    insecure = data.get("allow_insecure_http", False)
    if not isinstance(insecure, bool):
        raise ConfigError("allow_insecure_http должен быть true или false")
    if server_url.startswith("http://"):
        if not insecure:
            raise ConfigError(
                "server_url начинается с http://: токен станции пойдёт по сети открыто. "
                "Используйте https:// (и ca_file для локального сертификата); "
                "для разработки можно allow_insecure_http = true"
            )
        log.warning("server_url uses plain http: the station token is sent unencrypted")
    elif not server_url.startswith("https://"):
        raise ConfigError("server_url должен начинаться с https://")
    ca_file = data.get("ca_file")
    if ca_file is not None and not isinstance(ca_file, str):
        raise ConfigError("ca_file должен быть строкой — путём к сертификату")
    fallback = data.get("fallback_duration_s")
    if fallback is not None and (
        not isinstance(fallback, int) or isinstance(fallback, bool) or not 10 <= fallback <= 3600
    ):
        raise ConfigError("fallback_duration_s должен быть целым числом 10…3600")
    station = _table(data, "station")
    single = station.get("single_sensor", False)
    if not isinstance(single, bool):
        raise ConfigError("в [station] single_sensor — true или false")
    record = station.get("record_signals", False)
    if not isinstance(record, bool):
        raise ConfigError("в [station] record_signals — true или false")
    reach = station.get("reach_force", DEFAULT_REACH_FORCE)
    if not is_reach_force(reach):
        raise ConfigError(f"в [station] reach_force — число {MIN_REACH_FORCE}…{MAX_REACH_FORCE}")
    hold, replaced_hold = _circle_hold(station, data.get("settings_version", 1))
    expand = station.get("circle_expand_s", DEFAULT_CIRCLE_EXPAND_S)
    if not is_circle_expand(expand):
        raise ConfigError(
            f"в [station] circle_expand_s — число {MIN_CIRCLE_EXPAND_S:g}…{MAX_CIRCLE_EXPAND_S:g}"
        )
    sound_on = station.get("calibration_sound", DEFAULT_SOUND_ENABLED)
    sound_ticks = station.get("sound_ticks", DEFAULT_SOUND_TICKS)
    if not isinstance(sound_on, bool) or not isinstance(sound_ticks, bool):
        raise ConfigError("в [station] calibration_sound и sound_ticks — true или false")
    volume = station.get("sound_volume", DEFAULT_SOUND_VOLUME)
    if not is_sound_volume(volume):
        raise ConfigError(
            f"в [station] sound_volume — целое число {MIN_SOUND_VOLUME}…{MAX_SOUND_VOLUME}"
        )
    program = station.get("neuroplay_path", DEFAULT_EXE)
    if not isinstance(program, str) or not program.strip():
        raise ConfigError("в [station] neuroplay_path — путь к NeuroPlayPro.exe")
    return LauncherConfig(
        server_url=server_url,
        token_file=path_of(_string(data, "token_file")),
        discipline=discipline,
        game_command=tuple(command),
        game_workdir=path_of(workdir) if workdir else None,
        bridge_host=host,
        bridge_port=port,
        bridge_mode=mode,
        data_dir=path_of(_string(data, "data_dir", "data")),
        camera_index=camera,
        camera_name=camera_name.strip() if camera_name else None,
        ca_file=path_of(ca_file) if ca_file else None,
        allow_insecure_http=insecure,
        fallback_duration_s=fallback,
        single_sensor=single,
        record_signals=record,
        reach_force=float(reach),
        circle_hold_s=hold,
        replaced_circle_hold_s=replaced_hold,
        circle_expand_s=float(expand),
        neuroplay_path=program.strip(),
        calibration_sound=sound_on,
        sound_volume=volume,
        sound_ticks=sound_ticks,
    )
