"""Сборка и остановка всего, что нужно станции: API, буфер, досылка, игра, машина, heartbeat.

Всё, что нужно рабочему режиму станции; окно (Electron) получает состояние через `web_bridge`.
"""

from __future__ import annotations

import logging
from pathlib import Path
from types import TracebackType

from . import texts
from .api import HttpStationApi, StationApiError, Unauthorized
from .bridge_link import BridgeLinkFactory, SocketBridgeLink
from .config import RECORDINGS_DIR, ConfigError, LauncherConfig
from .disciplines import signals_for
from .game import GameRunner, SubprocessGameRunner, bridge_answers
from .game_marks import MarkedRunner
from .heartbeat import HeartbeatLoop
from .machine import StationMachine
from .neuroplay import NeuroPlayControl, NeuroPlayFactory
from .outbox import Outbox
from .recovery import recover_active
from .sender import Sender
from .sensors import (
    RECORD_DIR,
    STOP_ON_STDIN_EOF,
    BridgeProcess,
    BridgeStatus,
    SensorService,
    missing_roles,
)
from .setup import role_titles
from .startup import check_discipline
from .status import StationStatus

log = logging.getLogger(__name__)


class StationRuntime:
    def __init__(
        self,
        config: LauncherConfig,
        token: str,
        *,
        fullscreen: bool,
        bridge_exe: str = "",
        neuroplay: NeuroPlayFactory | None = None,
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
        runner: GameRunner = SubprocessGameRunner(
            config.game_command,
            config.game_workdir,
            data_dir,
            config.bridge_host,
            config.bridge_port,
            fullscreen=fullscreen,
            bridge_ready=lambda: bridge_answers(config.bridge_host, config.bridge_port),
            endless_pong=True,
        )
        try:
            discipline = config.discipline or self._discover_discipline()
            self.bridge = self._station_bridge(config, discipline, bridge_exe)
        except ConfigError:
            self.api.close()
            self.outbox.close()
            raise
        if config.record_signals and config.bridge_mode == "hardware" and self.bridge:
            runner = MarkedRunner(runner, self.bridge.mark)  # начало и конец игры в записи
        self.machine = StationMachine(
            discipline,
            self.api,
            self.outbox,
            runner,
            on_enqueue=self.sender.kick,
            fallback_duration_s=config.fallback_duration_s,
            bridge_link=self._link_factory(config),
            single_sensor=config.single_sensor,
            circle_hold_s=config.circle_hold_s,
            circle_expand_s=config.circle_expand_s,
            reach_force=config.reach_force,
            sound=config.sound,
        )
        # дартс берёт ЭЭГ у NeuroPlayPro; на эмуляторе программа не нужна
        self.neuroplay: NeuroPlayControl | None = None
        if neuroplay and discipline == "darts" and config.bridge_mode != "emulate":
            self.neuroplay = neuroplay(Path(config.neuroplay_path))
            saved = SensorService(config.token_file.parent, bridge_exe).saved_devices()
            if eeg := saved.get("eeg"):
                self.neuroplay.contact.expect_stream(f"{eeg.name} {eeg.serial} {eeg.address}")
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
    def _make_bridge(config: LauncherConfig, discipline: str, exe: str) -> BridgeProcess | None:
        """Мост датчиков: запускается самим лаунчером, если в настройках не «external»."""
        if config.bridge_mode == "external" or not exe:
            log.info("bridge: not launched (mode=%s, exe=%r)", config.bridge_mode, exe)
            return None
        names = signals_for(discipline, config.single_sensor)
        args = [exe, "--profile", discipline, "--port", str(config.bridge_port)]
        if discipline == "football":  # набор профиля моста по умолчанию остался прежним
            args += ["--signals", ",".join(names)]
        if config.bridge_mode == "emulate":
            args += ["--emulate", "--auto", "--headless"]  # сигналы идут по сценарию, без окна
        else:
            args += ["--headless", "--config", str(config.token_file.parent / "bridge.toml")]
            args += ["--state-dir", str(config.data_dir)]  # калибровка переживает перезапуск моста
            if config.record_signals:
                args += [RECORD_DIR, str(config.data_dir / RECORDINGS_DIR)]
                log.warning("bridge: запись сигналов для отладки включена")
        args.append(STOP_ON_STDIN_EOF)  # закрыв свой канал, лаунчер просит отпустить датчики
        log.info("bridge: mode=%s, command=%s", config.bridge_mode, args)
        return BridgeProcess(args, config.bridge_mode)

    @classmethod
    def _station_bridge(
        cls, config: LauncherConfig, discipline: str, exe: str
    ) -> BridgeProcess | None:
        """Мост станции. Футбол без назначенных датчиков (прежняя настройка с ЭЭГ) не
        запускается: `ConfigError` открывает экран настройки с этим текстом."""
        if discipline == "football" and config.bridge_mode == "hardware" and exe:
            devices = SensorService(config.token_file.parent, exe).saved_devices()
            missing = missing_roles(discipline, devices, config.single_sensor)
            if missing:
                raise ConfigError(texts.sensors_unassigned(role_titles(discipline, missing)))
        return cls._make_bridge(config, discipline, exe)

    def bridge_status(self) -> BridgeStatus | None:
        return self.bridge.status() if self.bridge else None

    def _discover_discipline(self) -> str:
        """Дисциплина станции с сервера (без связи — из кэша прошлого запуска)."""
        try:
            return self.api.get_config().discipline
        except Unauthorized as exc:
            raise ConfigError(texts.UNAUTHORIZED) from exc
        except StationApiError as exc:
            raise ConfigError(texts.DISCIPLINE_UNKNOWN) from exc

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
        if self.neuroplay:
            self.neuroplay.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self.bridge:
            self.bridge.request_stop()  # датчики отпускаются, пока закрывается остальное
        self.machine.close()
        if self.bridge:
            self.bridge.stop()
        if self.neuroplay:
            self.neuroplay.stop()  # сама программа остаётся работать
        self.heartbeat.stop()
        sender_stopped = self.sender.stop()
        self.api.close()
        if sender_stopped:
            self.outbox.close()  # пока поток досылки жив, базу не закрываем
        else:
            log.warning("sender thread did not stop, outbox left open")
