"""Сборка и остановка всего, что нужно станции: API, буфер, досылка, игра, машина, heartbeat.

Всё, что нужно рабочему режиму станции; окно (Electron) получает состояние через `web_bridge`.
"""

from __future__ import annotations

import logging
from types import TracebackType

from . import texts
from .api import DisciplineConfig, HttpStationApi, StationApiError, Unauthorized
from .bridge_link import BridgeLinkFactory, SocketBridgeLink
from .config import ConfigError, LauncherConfig
from .disciplines import signals_for, single_sensor
from .game import PONG_LIMIT_S, SubprocessGameRunner, bridge_answers
from .heartbeat import HeartbeatLoop
from .machine import StationMachine
from .outbox import Outbox
from .recovery import recover_active
from .sender import Sender
from .sensors import BridgeProcess, BridgeStatus, SensorService, StationBridge, missing_roles
from .setup import role_titles
from .startup import check_discipline
from .status import StationStatus

log = logging.getLogger(__name__)


class StationRuntime:
    def __init__(
        self, config: LauncherConfig, token: str, *, fullscreen: bool, bridge_exe: str = ""
    ) -> None:
        data_dir = config.data_dir
        self.api = HttpStationApi(
            config.server_url,
            token,
            cache_path=data_dir / "config-cache.json",
            ca_file=config.ca_file,
        )
        self.outbox = Outbox(data_dir / "outbox.db")
        self.sender = Sender(self.outbox, self.api)
        runner = SubprocessGameRunner(
            config.game_command,
            config.game_workdir,
            data_dir,
            config.bridge_host,
            config.bridge_port,
            fullscreen=fullscreen,
            bridge_ready=lambda: bridge_answers(config.bridge_host, config.bridge_port),
            pong_limit_s=PONG_LIMIT_S,
        )
        try:
            discipline, signals = self._station_signals(config)
            self.bridge = self._station_bridge(config, discipline, signals, bridge_exe)
        except ConfigError:
            self.api.close()
            self.outbox.close()
            raise
        self.machine = StationMachine(
            discipline,
            self.api,
            self.outbox,
            runner,
            on_enqueue=self.sender.kick,
            fallback_duration_s=config.fallback_duration_s,
            bridge_link=self._link_factory(config),
            single_sensor=config.single_sensor,
            eeg_task=config.eeg_task,
            prepare_signals=self.bridge.use if self.bridge else None,
        )
        self.heartbeat = HeartbeatLoop(
            self.api, self.machine.heartbeat_view, self.outbox.pending_count
        )
        recover_active(self.machine, self.outbox, data_dir)
        problem = check_discipline(self.api, config.discipline) if config.discipline else None
        if problem:
            self.machine.block(problem)

    @staticmethod
    def _link_factory(config: LauncherConfig) -> BridgeLinkFactory | None:
        """Связь с мостом для экрана калибровки; на эмуляторе калибровки нет."""
        if config.bridge_mode == "emulate":
            return None
        host, port = config.bridge_host, config.bridge_port
        return lambda: SocketBridgeLink(host, port)

    @staticmethod
    def _make_bridge(
        config: LauncherConfig, discipline: str, exe: str, signals: tuple[str, ...] | None = None
    ) -> BridgeProcess | None:
        """Мост датчиков: запускается самим лаунчером, если в настройках не «external»."""
        if config.bridge_mode == "external" or not exe:
            log.info("bridge: not launched (mode=%s, exe=%r)", config.bridge_mode, exe)
            return None
        names = signals or signals_for(discipline, config.single_sensor)
        args = [exe, "--profile", discipline, "--port", str(config.bridge_port)]
        if discipline == "football":  # набор профиля моста по умолчанию остался прежним
            args += ["--signals", ",".join(names)]
        if "eeg" in names:
            args += ["--eeg-method", config.eeg_method]
        if config.bridge_mode == "emulate":
            args += ["--emulate", "--auto", "--headless"]  # сигналы идут по сценарию, без окна
        else:
            args += ["--headless", "--config", str(config.token_file.parent / "bridge.toml")]
            args += ["--state-dir", str(config.data_dir)]  # калибровка переживает перезапуск моста
        log.info("bridge: mode=%s, command=%s", config.bridge_mode, args)
        return BridgeProcess(args, config.bridge_mode)

    @classmethod
    def _station_bridge(
        cls, config: LauncherConfig, discipline: str, signals: tuple[str, ...], exe: str
    ) -> StationBridge | None:
        """Мост под сигналы станции. Футбол без назначенных датчиков (прежняя настройка с ЭЭГ)
        не запускается: `ConfigError` открывает экран настройки с этим текстом."""
        if config.bridge_mode == "external" or not exe:
            log.info("bridge: not launched (mode=%s, exe=%r)", config.bridge_mode, exe)
            return None
        sensors = SensorService(config.token_file.parent, exe)

        def unassigned(names: tuple[str, ...]) -> str:
            if discipline != "football" or config.bridge_mode != "hardware":
                return ""
            single = len(names) == 1
            return role_titles(
                discipline, missing_roles(discipline, sensors.saved_devices(), single)
            )

        def make(names: tuple[str, ...]) -> BridgeProcess:
            process = cls._make_bridge(config, discipline, exe, names)
            assert process is not None  # режим и путь к мосту уже проверены
            return process

        def changed(names: tuple[str, ...]) -> str | None:
            missing = unassigned(names)
            return texts.sensors_changed(missing) if missing else None

        missing = unassigned(signals)
        if missing:
            raise ConfigError(texts.sensors_unassigned(missing))
        return StationBridge(make, signals, changed)

    def bridge_status(self) -> BridgeStatus | None:
        return self.bridge.status() if self.bridge else None

    def _server_config(self) -> DisciplineConfig | StationApiError:
        """Настройки станции с сервера (без связи — из кэша прошлого запуска) или ошибка."""
        try:
            return self.api.get_config()
        except StationApiError as exc:
            return exc

    def _station_signals(self, config: LauncherConfig) -> tuple[str, tuple[str, ...]]:
        """Дисциплина станции и сигналы, с которыми запускается мост."""
        found = self._server_config()
        discipline = config.discipline
        if discipline is None:
            if isinstance(found, Unauthorized):
                raise ConfigError(texts.UNAUTHORIZED) from found
            if isinstance(found, StationApiError):
                raise ConfigError(texts.DISCIPLINE_UNKNOWN) from found
            discipline = found.discipline
        rules = None
        if isinstance(found, DisciplineConfig) and found.discipline == discipline:
            rules = found.rules
        single = discipline == "football" and single_sensor(rules, config.single_sensor)
        return discipline, signals_for(discipline, single)

    def status(self) -> StationStatus:
        return StationStatus(
            self.outbox.pending_count(),
            self.outbox.rejected_count(),
            self.heartbeat.online,
            texts.warning_lines(self.outbox.warnings()),
        )

    def __enter__(self) -> StationRuntime:
        self.sender.start()
        self.heartbeat.start()
        if self.bridge:
            self.bridge.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.machine.close()
        if self.bridge:
            self.bridge.stop()
        self.heartbeat.stop()
        sender_stopped = self.sender.stop()
        self.api.close()
        if sender_stopped:
            self.outbox.close()  # пока поток досылки жив, базу не закрываем
        else:
            log.warning("sender thread did not stop, outbox left open")
