"""Датчики стенда: поиск через мост, назначение датчиков в `bridge.toml`, запуск и надзор за мостом.

Мост (`neurotlon-bridge`) отдельная программа: игры берут сигналы у неё. Лаунчер запускает её
сам, подставляет профиль по дисциплине станции и перезапускает, если она упала.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from neurotlon_contracts.sensor_devices import (
    BY_NAME_ROLES,
    DEVICE_ROLES,
    DeviceRef,
    DevicesFormatError,
    parse_devices,
    render_devices,
)

from .disciplines import signals_for
from .discovery import DiscoveryClient, DiscoveryListener, spawn_process
from .proc import close_job, create_kill_on_close_job

log = logging.getLogger(__name__)

BRIDGE_TOML = "bridge.toml"
SCAN_TIMEOUT_S = 45.0
SCAN_SECONDS = 15  # столько ищет мост; окно показывает отсчёт
SCAN_JSON_MARK = "NEUROTLON_SCAN_JSON="  # строка со списком среди сообщений SDK
RESTART_DELAYS_S = (3.0, 6.0, 12.0, 30.0)  # пауза перед перезапуском моста растёт до 30 с
STOP_ON_STDIN_EOF = "--stop-on-stdin-eof"  # аргумент моста: выйти, когда лаунчер закроет канал
RECORD_DIR = "--record-dir"  # аргумент моста: отладочная запись сигналов в каталог
STOP_WAIT_S = 10.0  # столько мост отпускает датчики, потом завершаем принудительно

MODES = ("external", "hardware", "emulate")

NO_BRIDGE = "Мост датчиков не входит в эту установку"
SCAN_FAILED = "Не удалось найти датчики"
SCAN_TIMEOUT = "Поиск датчиков не завершился вовремя"


@dataclass(frozen=True)
class SensorDevice:
    kind: str  # lsl | callibri
    name: str
    serial: str
    address: str

    def view(self) -> dict[str, str]:
        return {
            "kind": self.kind,
            "name": self.name,
            "serial": self.serial,
            "address": self.address,
        }


def roles_for(discipline: str | None, single_sensor: bool = False) -> tuple[str, ...]:
    """Роли датчиков дисциплины: по одной на сигнал моста."""
    return signals_for(discipline, single_sensor)


def _is_assigned(ref: DeviceRef | None, role: str) -> bool:
    if ref is None:
        return False
    # поток LSL можно назначить одним именем
    return bool(ref.address or ref.serial or (role in BY_NAME_ROLES and ref.name))


def missing_roles(
    discipline: str, devices: Mapping[str, DeviceRef], single_sensor: bool = False
) -> list[str]:
    """Сигналы дисциплины, которым не назначен датчик (адрес или серийный номер)."""
    roles = roles_for(discipline, single_sensor)
    return [role for role in roles if not _is_assigned(devices.get(role), role)]


def duplicate_devices(
    discipline: str, devices: Mapping[str, DeviceRef], single_sensor: bool = False
) -> bool:
    """Один датчик назначен двум сигналам: совпал адрес или серийный номер."""
    roles = roles_for(discipline, single_sensor)
    refs = [ref for r in roles if (ref := devices.get(r)) is not None]
    return any(a.same_device(b) for i, a in enumerate(refs) for b in refs[i + 1 :])


class Runner(Protocol):
    def __call__(
        self, args: Sequence[str], *, timeout: float
    ) -> subprocess.CompletedProcess[str]: ...


def _run(args: Sequence[str], *, timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(args),
        stdin=subprocess.DEVNULL,  # не наследовать канал Electron, см. _popen
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},  # русский текст без кракозябр
    )


class SensorService:
    """Поиск датчиков и файл `bridge.toml` рядом с настройками лаунчера."""

    def __init__(
        self,
        config_dir: Path,
        bridge_exe: str = "",
        runner: Runner = _run,
        discover_args: Sequence[str] = (),
    ) -> None:
        self._dir = config_dir
        self._exe = bridge_exe
        self._runner = runner
        self._discover_args = tuple(discover_args)  # для разработки: ("--fake",)

    @property
    def available(self) -> bool:
        return bool(self._exe)

    @property
    def toml_path(self) -> Path:
        return self._dir / BRIDGE_TOML

    def discovery_factory(self) -> Callable[[DiscoveryListener], DiscoveryClient] | None:
        """Запуск фонового поиска `bridge --discover` для экрана настройки; `None` — моста нет."""
        if not self._exe:
            return None
        args = [self._exe, "--discover", *self._discover_args]
        return lambda listener: DiscoveryClient(spawn_process(args), listener)

    def saved_devices(self) -> dict[str, DeviceRef]:
        """Назначение из `bridge.toml`: читаются оба вида записи; нечитаемое — пусто."""
        try:
            data = tomllib.loads(self.toml_path.read_text(encoding="utf-8"))
            raw = data.get("devices", {})
            return parse_devices(raw) if isinstance(raw, dict) else {}
        except (OSError, tomllib.TOMLDecodeError, DevicesFormatError):
            return {}

    def save_devices(self, devices: Mapping[str, DeviceRef]) -> None:
        """Записать назначение новым видом (`[devices.<роль>]`); чужие роли отбрасываются."""
        known = {role: ref for role, ref in devices.items() if role in DEVICE_ROLES}
        text = "# Записано экраном настройки стенда. Датчики по ролям: адрес и серийный номер.\n"
        text += "\n" + render_devices(known)
        temp = self.toml_path.with_suffix(".toml.tmp")
        self._dir.mkdir(parents=True, exist_ok=True)
        temp.write_text(text, encoding="utf-8")
        temp.replace(self.toml_path)

    def scan(self) -> tuple[list[SensorDevice], str | None]:
        """Найденные датчики и ошибка (по-русски) или `None`."""
        if not self._exe:
            return [], NO_BRIDGE
        try:
            done = self._runner([self._exe, "--scan", "--json"], timeout=SCAN_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return [], SCAN_TIMEOUT
        except OSError as exc:
            return [], f"{SCAN_FAILED}: {exc}"
        if done.returncode != 0:
            reason = (done.stderr or "").strip().splitlines()
            return [], reason[-1] if reason else SCAN_FAILED
        for line in done.stdout.splitlines():
            log.info("bridge scan: %s", line.strip())
        marked = [line for line in done.stdout.splitlines() if line.startswith(SCAN_JSON_MARK)]
        if not marked:
            return [], SCAN_FAILED
        try:
            items: list[dict[str, Any]] = json.loads(marked[-1][len(SCAN_JSON_MARK) :])
            return [
                SensorDevice(
                    str(i["kind"]), str(i["name"]), str(i.get("serial") or ""), str(i["address"])
                )
                for i in items
            ], None
        except (ValueError, KeyError, TypeError):
            return [], SCAN_FAILED


class Popener(Protocol):
    def __call__(self, args: Sequence[str]) -> subprocess.Popen[str]: ...


def _popen(args: Sequence[str]) -> subprocess.Popen[str]:
    # stdin обязательно свой канал: Electron даёт ядру канал, на котором ядро ждёт закрытия окна
    # (чтение в потоке). Унаследовавший его мост на Windows зависал бы при старте Python.
    # Закрытие своего канала — просьба мосту отпустить датчики и выйти.
    return subprocess.Popen(
        list(args),
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


@dataclass(frozen=True)
class BridgeStatus:
    mode: str
    ok: bool
    error: str | None = None


class BridgeProcess:
    """Запускает мост и держит его живым: упавший перезапускается с растущей паузой."""

    def __init__(
        self,
        args: Sequence[str],
        mode: str,
        popen: Popener = _popen,
        sleep: Callable[[float], bool] | None = None,
    ) -> None:
        self._args = list(args)
        self._mode = mode
        self._popen = popen
        self._stop = threading.Event()
        self._wait = sleep or self._stop.wait
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._stopping: subprocess.Popen[str] | None = None  # кого попросили выйти
        self._asked_at = 0.0
        self._error: str | None = None
        self._thread: threading.Thread | None = None

    def status(self) -> BridgeStatus:
        with self._lock:
            proc, error = self._proc, self._error
        running = proc is not None and proc.poll() is None
        return BridgeStatus(self._mode, running, None if running else error)

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._supervise, name="bridge-supervisor", daemon=True
        )
        self._thread.start()

    def mark(self, line: str) -> None:
        """Отметка для записи сигналов в канал моста; моста нет или канал закрыт — пропуск."""
        with self._lock:
            proc = self._proc
        if proc is None or proc.stdin is None or proc.poll() is not None:
            return
        try:
            proc.stdin.write(f"{line}\n")
            proc.stdin.flush()
        except (OSError, ValueError):
            log.debug("bridge mark %s not delivered", line)

    def request_stop(self) -> None:
        """Попросить мост отпустить датчики, не дожидаясь: ждёт `stop()`."""
        self._stop.set()
        with self._lock:
            proc = self._proc
            if self._stopping is not None or proc is None or proc.poll() is not None:
                return
            self._stopping, self._asked_at = proc, time.monotonic()
        self._close_input(proc)

    def stop(self) -> None:
        self.request_stop()
        if self._stopping is not None:
            self._await_exit(self._stopping)
            self._stopping = None
        if self._thread is not None:
            self._thread.join(timeout=5)

    @staticmethod
    def _close_input(proc: subprocess.Popen[str]) -> None:
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except (OSError, ValueError):
                log.debug("bridge stdin already closed")

    def _await_exit(self, proc: subprocess.Popen[str]) -> None:
        """Дождаться выхода по просьбе; не вышел за срок от просьбы — завершить принудительно."""
        try:
            proc.wait(timeout=max(0.0, STOP_WAIT_S - (time.monotonic() - self._asked_at)))
        except subprocess.TimeoutExpired:
            waited = time.monotonic() - self._asked_at
            log.warning("мост не остановился за %.1f с, завершаем принудительно", waited)
            proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                log.error("мост не завершается")
        else:
            log.info("мост остановился сам за %.1f с", time.monotonic() - self._asked_at)

    def _supervise(self) -> None:
        failures = 0
        while not self._stop.is_set():
            try:
                proc = self._popen(self._args)
            except OSError as exc:
                self._set(None, f"Мост не запустился: {exc}")
                proc = None
            if proc is not None:
                self._set(proc, None)
                # Job Object «убить при закрытии»: ядро упало или убито — мост умирает вместе
                # с ним, а не остаётся сиротой на порту. Ручку закрываем, когда мост вышел.
                job = create_kill_on_close_job(proc)
                if job is None and sys.platform == "win32":
                    log.warning("job object unavailable, the bridge may outlive the launcher")
                log.info("bridge started, pid %s", getattr(proc, "pid", "?"))
                if self._stop.is_set():  # остановку попросили, пока мост запускался
                    self._close_input(proc)
                lines: list[str] = []
                if proc.stderr:
                    for raw in proc.stderr:  # вывод моста сразу в журнал: видно, что он делает
                        line = raw.strip()
                        if line:
                            lines.append(line)
                            log.info("bridge: %s", line)
                code = proc.wait()
                self._close_input(proc)  # ручки не копятся от перезапуска к перезапуску
                if job is not None:
                    close_job(job)
                if self._stop.is_set():
                    return
                self._set(proc, lines[-1] if lines else f"Мост завершился (код {code})")
                log.warning("bridge exited with code %s: %s", code, self._error)
            delay = RESTART_DELAYS_S[min(failures, len(RESTART_DELAYS_S) - 1)]
            failures += 1
            if self._wait(delay):
                return

    def _set(self, proc: subprocess.Popen[str] | None, error: str | None) -> None:
        with self._lock:
            self._proc, self._error = proc, error
