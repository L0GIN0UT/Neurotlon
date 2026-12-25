"""Первая настройка стенда: проверка подключения и запись `launcher.toml` с токеном.

Админ вводит адрес сервера, токен станции и путь к игре один раз. Дисциплина в настройки
не пишется: её сообщает сервер по токену, поэтому токен станции «Понг» сам включает двух игроков.
"""

from __future__ import annotations

import json
import os
import ssl
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from neurotlon_contracts.sensor_devices import DeviceRef

from . import texts
from .api import (
    DisciplineConfig,
    HttpStationApi,
    Offline,
    StationApiError,
    Unauthorized,
)
from .config import (
    DEFAULT_BRIDGE_HOST,
    DEFAULT_BRIDGE_PORT,
    RECORDINGS_DIR,
    SETTINGS_VERSION,
    ConfigError,
    is_circle_expand,
    is_circle_hold,
    is_reach_force,
    load_config,
)
from .disciplines import DEFAULT_CIRCLE_EXPAND_S, DEFAULT_CIRCLE_HOLD_S, DEFAULT_REACH_FORCE
from .neuroplay import DEFAULT_EXE
from .sensors import SensorService, duplicate_devices, missing_roles, roles_for
from .sound import (
    DEFAULT_SOUND_ENABLED,
    DEFAULT_SOUND_TICKS,
    DEFAULT_SOUND_VOLUME,
    is_sound_volume,
)

TOKEN_FILE = "station.token"
MIN_TOKEN_LENGTH = 16
GAME_DIRS = {"darts": "Darts", "football": "Football", "pong": "Pong"}  # папка и имя .exe игры
GAME_NOT_BUNDLED = "В установщике нет игры для этой станции: укажите файл игры (.exe)"
ROLE_TITLES = {
    "eeg": "ЭЭГ (повязка, поток LSL)",
    "emg": "ЭМГ (Callibri)",
    "emg_left": "датчик игрока 1 (слева)",
    "emg_right": "датчик игрока 2 (справа)",
}
FOOTBALL_ROLE_TITLES = {"emg_left": "датчик 1 (влево)", "emg_right": "датчик 2 (вправо)"}
SENSORS_MODE = "Режим датчиков: настоящие датчики или эмулятор"
NO_BRIDGE_IN_BUILD = "Мост датчиков не входит в эту установку: выберите «запускаю мост отдельно»"
SENSORS_DUPLICATE = "Один и тот же датчик назначен двум сигналам"
REACH_BAD = "Порог долёта: выберите значение из списка"
HOLD_BAD = "Круг держится после открытия глаз: выберите значение из списка"
EXPAND_BAD = "Круг расходится: выберите значение из списка"
VOLUME_BAD = "Громкость: число от 0 до 100"

URL_REQUIRED = "Введите адрес сервера, например https://192.168.1.10"
URL_SCHEME = "Адрес должен начинаться с https://: токен станции не отправляется открыто"
TOKEN_REQUIRED = "Вставьте токен станции из админки"
TOKEN_SHORT = "Токен слишком короткий: скопируйте его целиком"
GAME_REQUIRED = "Укажите игру: путь к .exe"
GAME_MISSING = "Файл игры не найден"
CERT_MISSING = "Файл сертификата не найден"
CERT_BAD = "Сертификат зала не принят: проверьте, что выбран корневой сертификат (.crt или .pem)"
OFFLINE = "Нет связи с сервером"
UNAUTHORIZED = "Токен не подходит: возможно, он скопирован не полностью или станцию пересоздали"
CERT_REJECTED = "Сертификат сервера не принят: укажите файл сертификата зала"


def role_titles(discipline: str, roles: list[str]) -> str:
    """Названия ролей датчиков дисциплины через запятую (пустой список — пустая строка)."""
    titles = {**ROLE_TITLES, **FOOTBALL_ROLE_TITLES} if discipline == "football" else ROLE_TITLES
    return ", ".join(titles[r] for r in roles)


class ConfigSource(Protocol):
    """То, что нужно проверке от API: узнать дисциплину станции."""

    def get_config(self) -> DisciplineConfig: ...

    def close(self) -> None: ...


# Подключение проверяется без повторов: админ ждёт ответа.
ClientFactory = Callable[[str, str, Path | None], ConfigSource]


@dataclass(frozen=True)
class SetupForm:
    server_url: str = ""
    token: str = ""  # пусто — оставить уже сохранённый
    game_path: str = ""
    ca_file: str = ""  # необязательно
    camera: str = ""  # имя камеры для QR; пусто — камера по умолчанию
    sensors: str = ""  # hardware | emulate; пусто — мост запускают отдельно (external)
    # сигнал -> датчик; из окна не приходит: назначение ведёт ядро (`SensorSession`)
    devices: dict[str, DeviceRef] = field(default_factory=dict)
    circle_hold_s: float = DEFAULT_CIRCLE_HOLD_S  # дартс: круг держится после открытия глаз
    circle_expand_s: float = DEFAULT_CIRCLE_EXPAND_S  # дартс: за сколько круг расходится
    neuroplay_path: str = ""  # дартс: NeuroPlayPro.exe; пусто — путь по умолчанию
    single_sensor: bool = False  # футбол: запасной режим с одним датчиком
    record_signals: bool = False  # отладка: мост пишет сигналы датчиков на диск
    reach_force: float = DEFAULT_REACH_FORCE  # дартс и футбол: с этой силы рывка долетает
    calibration_sound: bool = DEFAULT_SOUND_ENABLED  # сигналы смены блока в калибровке ЭЭГ
    sound_volume: int = DEFAULT_SOUND_VOLUME  # процентов
    sound_ticks: bool = DEFAULT_SOUND_TICKS  # тики 3-2-1 перед блоком


@dataclass(frozen=True)
class CheckResult:
    discipline: str | None
    error: str | None
    game: str = ""  # файл игры, который будет запускаться

    @property
    def ok(self) -> bool:
        return self.error is None


def _clean_path(raw: str) -> str:
    return raw.strip().strip('"').strip()


def _http_client(url: str, token: str, ca_file: Path | None) -> ConfigSource:
    return HttpStationApi(url, token, ca_file=ca_file, timeout_s=8.0)


class SetupService:
    def __init__(
        self,
        config_path: Path,
        client_factory: ClientFactory = _http_client,
        games_dir: str = "",
        sensors: SensorService | None = None,
    ) -> None:
        self.sensors = sensors or SensorService(config_path.parent)
        self._path = config_path
        self._client_factory = client_factory
        self._games_dir = games_dir  # папка с играми, вложенными в установщик

    # --- что уже сохранено ----------------------------------------------------------------

    def bridge_endpoint(self) -> tuple[str, int]:
        """Где слушает рабочий мост: из `launcher.toml`, иначе по умолчанию."""
        try:
            config = load_config(self._path)
        except ConfigError:
            return DEFAULT_BRIDGE_HOST, DEFAULT_BRIDGE_PORT
        return config.bridge_host, config.bridge_port

    @property
    def token_path(self) -> Path:
        return self._path.parent / TOKEN_FILE

    def saved_token(self) -> str:
        try:
            return self.token_path.read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def defaults(self) -> dict[str, Any]:
        """Прежние значения для формы. Токен не отдаётся: только признак, что он сохранён."""
        form: dict[str, Any] = {
            "server_url": "",
            "game_path": "",  # пусто: игра подбирается по дисциплине станции
            "games_bundled": bool(self._games_dir),
            "ca_file": "",
            "camera": "",
            "sensors": "hardware" if self.sensors.available else "",
            # для прежнего окна: сигнал -> серийный номер; назначение ведёт `state.sensors`
            "devices": {r: d.serial for r, d in self.sensors.saved_devices().items() if d.serial},
            "circle_hold_s": DEFAULT_CIRCLE_HOLD_S,
            "circle_expand_s": DEFAULT_CIRCLE_EXPAND_S,
            "neuroplay_path": DEFAULT_EXE,
            "single_sensor": False,
            "record_signals": False,
            "reach_force": DEFAULT_REACH_FORCE,
            "calibration_sound": DEFAULT_SOUND_ENABLED,
            "sound_volume": DEFAULT_SOUND_VOLUME,
            "sound_ticks": DEFAULT_SOUND_TICKS,
            "has_token": bool(self.saved_token()),
        }
        try:
            config = load_config(self._path)
        except ConfigError:
            return form
        form["server_url"] = config.server_url
        saved_game = config.game_command[0]
        # Игра из установщика не запоминается как выбор админа: её подбирают заново по станции.
        form["game_path"] = "" if self._is_bundled(saved_game) else saved_game
        form["ca_file"] = str(config.ca_file) if config.ca_file else ""
        form["camera"] = config.camera_name or ""
        form["circle_hold_s"] = config.circle_hold_s
        form["circle_expand_s"] = config.circle_expand_s
        form["neuroplay_path"] = config.neuroplay_path
        form["single_sensor"] = config.single_sensor
        form["record_signals"] = config.record_signals
        form["reach_force"] = config.reach_force
        form["calibration_sound"] = config.calibration_sound
        form["sound_volume"] = config.sound_volume
        form["sound_ticks"] = config.sound_ticks
        if config.bridge_mode in ("hardware", "emulate"):
            form["sensors"] = config.bridge_mode
        elif self.sensors.available:
            form["sensors"] = ""  # админ сознательно оставил внешний мост
        return form

    def recordings_dir(self) -> str:
        """Куда мост пишет сигналы: в `data_dir` настроек, до первого сохранения — рядом."""
        try:
            data_dir = load_config(self._path).data_dir
        except ConfigError:
            data_dir = self._path.parent / "data"
        return str(data_dir / RECORDINGS_DIR)

    def _is_bundled(self, path: str) -> bool:
        if not self._games_dir:
            return False
        try:
            Path(path).resolve().relative_to(Path(self._games_dir).resolve())
        except ValueError:
            return False
        return True

    def bundled_game(self, discipline: str) -> str:
        """Игра дисциплины из установщика; пустая строка, если её там нет."""
        folder = GAME_DIRS.get(discipline)
        if not self._games_dir or not folder:
            return ""
        exe = Path(self._games_dir) / folder / f"{folder}.exe"
        return str(exe) if exe.is_file() else ""

    def resolve_game(self, chosen: str, discipline: str) -> str:
        """Выбранный админом файл игры или игра из установщика для этой дисциплины."""
        path = _clean_path(chosen)
        return path or self.bundled_game(discipline)

    # --- проверка -------------------------------------------------------------------------

    def _validate(self, form: SetupForm) -> tuple[str, str, Path | None, str | None]:
        """(адрес, токен, сертификат, ошибка)."""
        url = form.server_url.strip().rstrip("/")
        if not is_reach_force(form.reach_force):
            return url, "", None, REACH_BAD
        if not is_sound_volume(form.sound_volume):
            return url, "", None, VOLUME_BAD
        if not is_circle_hold(form.circle_hold_s):
            return url, "", None, HOLD_BAD
        if not is_circle_expand(form.circle_expand_s):
            return url, "", None, EXPAND_BAD
        if not url:
            return url, "", None, URL_REQUIRED
        if not url.startswith("https://"):
            return url, "", None, URL_SCHEME
        token = form.token.strip() or self.saved_token()
        if not token:
            return url, token, None, TOKEN_REQUIRED
        if len(token) < MIN_TOKEN_LENGTH:
            return url, token, None, TOKEN_SHORT
        game = _clean_path(form.game_path)
        if not game and not self._games_dir:
            return url, token, None, GAME_REQUIRED
        if game and not Path(game).is_file():
            return url, token, None, GAME_MISSING
        ca_text = _clean_path(form.ca_file)
        ca_file = Path(ca_text) if ca_text else None
        if ca_file is not None and not ca_file.is_file():
            return url, token, ca_file, CERT_MISSING
        return url, token, ca_file, None

    def probe_ready(self, form: SetupForm) -> bool:
        """Достаточно ли формы, чтобы узнать дисциплину: адрес, токен и сертификат на месте."""
        return self._probe_args(form)[3] is None

    def _probe_args(self, form: SetupForm) -> tuple[str, str, Path | None, str | None]:
        """(адрес, токен, сертификат, ошибка): только то, что нужно для запроса дисциплины."""
        url = form.server_url.strip().rstrip("/")
        if not url:
            return url, "", None, URL_REQUIRED
        if not url.startswith("https://"):
            return url, "", None, URL_SCHEME
        token = form.token.strip() or self.saved_token()
        if not token:
            return url, token, None, TOKEN_REQUIRED
        if len(token) < MIN_TOKEN_LENGTH:
            return url, token, None, TOKEN_SHORT
        ca_text = _clean_path(form.ca_file)
        ca_file = Path(ca_text) if ca_text else None
        if ca_file is not None and not ca_file.is_file():
            return url, token, ca_file, CERT_MISSING
        return url, token, ca_file, None

    def probe(self, form: SetupForm) -> CheckResult:
        """Дисциплина станции по токену, без остальных проверок (игра, датчики)."""
        url, token, ca_file, error = self._probe_args(form)
        if error:
            return CheckResult(None, error)
        return self._fetch_discipline(url, token, ca_file)

    def _fetch_discipline(self, url: str, token: str, ca_file: Path | None) -> CheckResult:
        try:
            client = self._client_factory(url, token, ca_file)
        except (ssl.SSLError, OSError):
            return CheckResult(None, CERT_BAD)
        try:
            config = client.get_config()
        except Unauthorized:
            return CheckResult(None, UNAUTHORIZED)
        except Offline as exc:
            hint = CERT_REJECTED if "CERTIFICATE_VERIFY_FAILED" in str(exc) else OFFLINE
            return CheckResult(None, hint)
        except StationApiError as exc:
            return CheckResult(None, f"Сервер ответил ошибкой: {exc}")
        finally:
            client.close()
        return CheckResult(config.discipline, None)

    def check(self, form: SetupForm) -> CheckResult:
        url, token, ca_file, error = self._validate(form)
        if error:
            return CheckResult(None, error)
        found = self._fetch_discipline(url, token, ca_file)
        if found.discipline is None:
            return found
        discipline = found.discipline
        game = self.resolve_game(form.game_path, discipline)
        if not game:
            return CheckResult(discipline, GAME_NOT_BUNDLED)
        return CheckResult(discipline, self._sensor_problem(form, discipline), game)

    def _sensor_problem(self, form: SetupForm, discipline: str) -> str | None:
        if form.sensors not in ("", "hardware", "emulate"):
            return SENSORS_MODE
        if form.sensors and not self.sensors.available:
            return NO_BRIDGE_IN_BUILD
        if form.sensors == "hardware":
            missing = missing_roles(discipline, form.devices, form.single_sensor)
            if missing:
                return texts.sensors_unassigned(role_titles(discipline, missing))
            if duplicate_devices(discipline, form.devices, form.single_sensor):
                return SENSORS_DUPLICATE
        return None

    # --- запись ---------------------------------------------------------------------------

    def save(self, form: SetupForm, discipline: str | None = None) -> None:
        """Записать токен и `launcher.toml` рядом друг с другом. Бросает `ConfigError`."""
        url, token, ca_file, error = self._validate(form)
        if error:
            raise ConfigError(error)
        resolved = self.resolve_game(form.game_path, discipline or "")
        if not resolved or not Path(resolved).is_file():
            raise ConfigError(GAME_NOT_BUNDLED)
        game = Path(resolved)
        folder = self._path.parent
        folder.mkdir(parents=True, exist_ok=True)
        lines = [
            "# Записано экраном настройки стенда. Дисциплину сообщает сервер по токену.",
            f"server_url = {_toml(url)}",
            f"token_file = {_toml(TOKEN_FILE)}",
            'data_dir = "data"',
            f"settings_version = {SETTINGS_VERSION}",
        ]
        if ca_file is not None:
            lines.append(f"ca_file = {_toml(str(ca_file))}")
        camera = form.camera.strip()
        if camera:
            lines.append(f"camera_name = {_toml(camera)}")
        lines += [
            "",
            "[station]",
            f"circle_hold_s = {float(form.circle_hold_s)}",
            f"circle_expand_s = {float(form.circle_expand_s)}",
            f"neuroplay_path = {_toml(_clean_path(form.neuroplay_path) or DEFAULT_EXE)}",
            f"single_sensor = {'true' if form.single_sensor else 'false'}",
            f"record_signals = {'true' if form.record_signals else 'false'}",
            f"reach_force = {float(form.reach_force)}",
            f"calibration_sound = {'true' if form.calibration_sound else 'false'}",
            f"sound_volume = {int(form.sound_volume)}",
            f"sound_ticks = {'true' if form.sound_ticks else 'false'}",
            "",
            "[game]",
            f"command = [{_toml(str(game))}]",
            f"workdir = {_toml(str(game.parent))}",
            "",
        ]
        if form.sensors in ("hardware", "emulate"):
            lines += [
                "[bridge]",
                f'mode = "{form.sensors}"',
                "",
            ]
            if form.sensors == "hardware":
                roles = roles_for(discipline, form.single_sensor)
                devices = {r: d for r, d in form.devices.items() if not discipline or r in roles}
                self.sensors.save_devices(devices)
        _atomic_write(self.token_path, token + "\n", private=True)
        _atomic_write(self._path, "\n".join(lines), private=False)
        tomllib.loads(self._path.read_text(encoding="utf-8"))  # записали читаемый файл


def _toml(value: str) -> str:
    """Строка TOML: JSON-экранирование подходит для базовых строк (кавычки, `\\`)."""
    return json.dumps(value, ensure_ascii=False)


def _atomic_write(path: Path, text: str, *, private: bool) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(text, encoding="utf-8")
    if private and os.name != "nt":
        temp.chmod(0o600)
    temp.replace(path)
