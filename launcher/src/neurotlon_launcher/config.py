"""Настройки стенда из `launcher.toml`. Сам токен в файл настроек не пишется."""

from __future__ import annotations

import logging
import os
import stat
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from neurotlon_contracts.eeg_blocks import DOT_SPEEDS, DotSpeed, EegTask

from .disciplines import DEFAULT_REACH_FORCE, MAX_REACH_FORCE, MIN_REACH_FORCE

DISCIPLINES = ("darts", "football", "pong")
DEFAULT_BRIDGE_HOST = "127.0.0.1"
DEFAULT_BRIDGE_PORT = 8765
RETIRED_EEG_METHOD = "emotions"  # был в настройках до 0.6.1
EEG_TASKS: tuple[EegTask, ...] = ("attention", "count")  # задача шага ЭЭГ `blocks`
DEFAULT_EEG_TASK: EegTask = "attention"
DEFAULT_DOT_SPEED: DotSpeed = "very_fast"  # с неё начинается первый круг калибровки
RETIRED_GAZE_TASK = "gaze"  # был в настройках до 0.7.0
# версия `launcher.toml`: без неё файл записан до 0.7.0, и `count` там был значением по умолчанию
SETTINGS_VERSION = 3
TASK_CHOSEN_VERSION = 2  # с неё `count` в файле - выбор волонтёра
START_SPEED_VERSION = 3  # с неё скорость точки - стартовая; прежняя один раз заменяется
EEG_METHOD = "alpha"  # единственный метод ЭЭГ стенда: мосту уходит `--eeg-method alpha`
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
    eeg_task: EegTask = DEFAULT_EEG_TASK  # дартс: задача участника на калибровке ЭЭГ
    replaced_eeg_task: str | None = None  # прежняя задача из файла, заменённая на `eeg_task`
    replaced_dot_speed: str | None = None  # прежняя скорость точки, заменённая стартовой
    dot_speed: DotSpeed = DEFAULT_DOT_SPEED  # дартс: стартовая скорость точки задачи на внимание
    single_sensor: bool = False  # футбол: запасной режим с одним датчиком
    record_signals: bool = False  # отладка: мост пишет сигналы датчиков на диск
    reach_force: float = DEFAULT_REACH_FORCE  # дартс и футбол: с этой силы рывка долетает
    retired_eeg_method: bool = False  # в файле прежний метод `emotions`: сказать в журнале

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


def _check_eeg_method(value: object) -> bool:
    """Метод ЭЭГ на стенде один. Прежний выбор `emotions` в файле не ошибка: вернёт `True`."""
    if value not in (EEG_METHOD, RETIRED_EEG_METHOD):
        raise ConfigError(f'в [bridge] eeg_method — только "{EEG_METHOD}"')
    return value == RETIRED_EEG_METHOD


def log_replaced_settings(config: LauncherConfig) -> None:
    """Сказать, что из файла настроек заменено. Звать, когда журнал уже настроен."""
    if config.retired_eeg_method:
        log.info('[bridge] eeg_method = "emotions" не используется: мост запускается с alpha')
    if config.replaced_eeg_task:
        log.info(
            '[station] eeg_task = "%s" заменена на "%s" (настройки прежней версии)',
            config.replaced_eeg_task,
            config.eeg_task,
        )
    if config.replaced_dot_speed:
        log.info(
            '[station] dot_speed = "%s" заменена на "%s" (настройки прежней версии)',
            config.replaced_dot_speed,
            config.dot_speed,
        )


def _eeg_task(station: dict[str, Any], version: int) -> tuple[EegTask, str | None]:
    """(задача, прежнее значение, если оно заменено). `gaze` больше нет; `count` из файла без
    версии настроек был значением по умолчанию, а не выбором."""
    saved = station.get("eeg_task", DEFAULT_EEG_TASK)
    if saved == RETIRED_GAZE_TASK or (saved == "count" and version < TASK_CHOSEN_VERSION):
        return DEFAULT_EEG_TASK, str(saved)
    for task in EEG_TASKS:
        if saved == task:
            return task, None
    raise ConfigError(f"в [station] eeg_task — одно из: {', '.join(EEG_TASKS)}")


def _dot_speed(station: dict[str, Any], version: int) -> tuple[DotSpeed, str | None]:
    """(стартовая скорость, прежнее значение, если оно заменено). До 0.8.0 это была постоянная
    скорость точки; теперь с неё начинаются круги, и сохранённое один раз заменяется."""
    saved = station.get("dot_speed", DEFAULT_DOT_SPEED)
    for speed in DOT_SPEEDS:
        if saved == speed:
            if version < START_SPEED_VERSION and speed != DEFAULT_DOT_SPEED:
                return DEFAULT_DOT_SPEED, speed
            return speed, None
    raise ConfigError(f"в [station] dot_speed — одно из: {', '.join(DOT_SPEEDS)}")


def is_reach_force(value: object) -> bool:
    """Число в допустимых границах порога долёта."""
    if not isinstance(value, int | float) or isinstance(value, bool):
        return False
    return MIN_REACH_FORCE <= value <= MAX_REACH_FORCE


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
    retired = _check_eeg_method(bridge.get("eeg_method", EEG_METHOD))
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
    version = data.get("settings_version", 1)
    if not isinstance(version, int) or isinstance(version, bool):
        raise ConfigError("settings_version должен быть целым числом")
    eeg_task, replaced_task = _eeg_task(station, version)
    dot_speed, replaced_speed = _dot_speed(station, version)
    single = station.get("single_sensor", False)
    if not isinstance(single, bool):
        raise ConfigError("в [station] single_sensor — true или false")
    record = station.get("record_signals", False)
    if not isinstance(record, bool):
        raise ConfigError("в [station] record_signals — true или false")
    reach = station.get("reach_force", DEFAULT_REACH_FORCE)
    if not is_reach_force(reach):
        raise ConfigError(f"в [station] reach_force — число {MIN_REACH_FORCE}…{MAX_REACH_FORCE}")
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
        eeg_task=eeg_task,
        replaced_eeg_task=replaced_task,
        dot_speed=dot_speed,
        replaced_dot_speed=replaced_speed,
        single_sensor=single,
        record_signals=record,
        reach_force=float(reach),
        retired_eeg_method=retired,
    )
