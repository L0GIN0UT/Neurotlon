"""Программа NeuroPlayPro: запуск, подключение повязки и включение передачи LSL.

Повязку читает NeuroPlayPro и отдаёт сигнал потоком LSL, который берёт мост. Лаунчер запускает
программу, если она не запущена, и через её локальный API (HTTP 127.0.0.1:2336) включает LSL,
поиск и единственную найденную повязку. Что не удалось, волонтёр делает в самой программе.

Программу лаунчер не закрывает. Закрытую руками сам не открывает: для этого есть кнопка.
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Protocol

from .vendor_contact import VendorContact

log = logging.getLogger(__name__)

NEUROPLAY_OPEN = "neuroplay_open"  # команда окна
DEFAULT_EXE = r"C:\Program Files\Neurobotics\NeuroPlayPro\NeuroPlayPro.exe"
API_URL = "http://127.0.0.1:2336"
IMAGE_NAME = "NeuroPlayPro.exe"
API_TIMEOUT_S = 2.0
STEP_S = 2.0
START_WAIT_S = 45.0  # столько программа может не отвечать после запуска
COMMAND_REPEAT_S = 8.0  # поиск и подключение повторяются не чаще
_ANSWER_MAX = 1_000_000


class NeuroPlayApi(Protocol):
    def get(self, command: str, params: Mapping[str, str] | None = None) -> dict[str, Any] | None:
        """Ответ команды; `None`, если программа не отвечает."""
        ...


class Program(Protocol):
    """Процесс программы на этом ПК."""

    def running(self) -> bool: ...

    def launch(self, exe: Path) -> None: ...

    def raise_window(self) -> None: ...


class HttpNeuroPlayApi:
    def __init__(self, url: str = API_URL) -> None:
        self._url = url
        # прокси из окружения до своего же компьютера не нужен
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def get(self, command: str, params: Mapping[str, str] | None = None) -> dict[str, Any] | None:
        query = f"?{urllib.parse.urlencode(params)}" if params else ""
        try:
            with self._opener.open(f"{self._url}/{command}{query}", timeout=API_TIMEOUT_S) as reply:
                data = json.loads(reply.read(_ANSWER_MAX))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None


class WindowsProgram:
    def running(self) -> bool:
        if sys.platform != "win32":
            return False
        tasklist = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "tasklist.exe"
        try:
            done = subprocess.run(
                [str(tasklist), "/FI", f"IMAGENAME eq {IMAGE_NAME}", "/NH", "/FO", "CSV"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=10,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return IMAGE_NAME.lower().encode() in done.stdout.lower()

    def launch(self, exe: Path) -> None:
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
        # свои каналы: канал окна Electron наследовать нельзя
        subprocess.Popen(
            [str(exe)],
            cwd=exe.parent,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
        )

    def raise_window(self) -> None:
        """Развернуть окно программы поверх остальных (по заголовку)."""
        if sys.platform != "win32":
            return
        user32 = ctypes.windll.user32
        found: list[int] = []

        callback = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def visit(handle: int, _: int) -> bool:
            title = ctypes.create_unicode_buffer(128)
            user32.GetWindowTextW(ctypes.c_void_p(handle), title, len(title))
            if user32.IsWindowVisible(ctypes.c_void_p(handle)) and is_program_window(title.value):
                found.append(handle)
                return False
            return True

        user32.EnumWindows(callback(visit), None)
        if found:
            user32.ShowWindow(ctypes.c_void_p(found[0]), 9)  # SW_RESTORE
            user32.SetForegroundWindow(ctypes.c_void_p(found[0]))


def is_program_window(title: str) -> bool:
    """Заголовок главного окна: имя программы, дальше обычно версия через пробел."""
    return title == "NeuroPlayPro" or title.startswith("NeuroPlayPro ")


class NeuroPlayControl:
    """Один шаг `step()` делает не больше одной попытки каждого действия."""

    def __init__(
        self,
        exe: Path,
        api: NeuroPlayApi,
        program: Program,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._exe = exe
        self._api = api
        self._program = program
        self._clock = clock
        self.contact = VendorContact()  # оценка посадки от самой программы
        self._lock = threading.Lock()
        self._phase = "starting"
        self._launched = False  # сами запускаем один раз
        self._filtered = False  # фильтрацию в LSL выключить не удалось
        self._silent_since: float | None = None
        self._last: dict[str, float] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def view(self) -> dict[str, Any]:
        with self._lock:
            return {
                "phase": self._phase,
                "can_open": self._phase != "not_installed",
                "filtered": self._filtered,
            }

    def open(self) -> None:
        """Кнопка «Открыть NeuroPlayPro»."""
        if self._program.running():
            self._program.raise_window()
        elif self._exe.is_file():
            self._launch()

    def step(self) -> None:
        phase = self._advance()
        with self._lock:
            if phase != self._phase:
                log.info("NeuroPlayPro: %s", phase)
            self._phase = phase

    def _launch(self) -> bool:
        self._launched = True
        self._silent_since = None
        try:
            self._program.launch(self._exe)
        except OSError as exc:
            log.warning("NeuroPlayPro не запустился: %s", exc)
            return False
        return True

    def _advance(self) -> str:
        version = self._api.get("version")
        if version is None:
            self.contact.update(None)
            return self._without_api()
        self._silent_since = None
        self._set_up_lsl()
        info = self._api.get("currentdeviceinfo")
        self.contact.update(info)
        if info is None:
            return "manual"
        if info.get("result") is True:
            return "connected"
        found = self._api.get("listdevices") or {}
        items = found.get("devices")
        serials = [
            str(item["serialNumber"])
            for item in (items if isinstance(items, list) else [])
            if isinstance(item, dict) and item.get("serialNumber")
        ]
        if len(serials) > 1:
            return "choose"
        if serials:
            if self._due("startdevice"):
                self._api.get("startdevice", {"sn": serials[0]})
            return "connecting"
        if info.get("searching") is not True and self._due("startsearch"):
            self._api.get("startsearch")
        return "searching"

    def _without_api(self) -> str:
        if not self._program.running():
            if not self._exe.is_file():
                return "not_installed"
            if self._launched:
                return "stopped"
            return "starting" if self._launch() else "stopped"
        now = self._clock()
        if self._silent_since is None:
            self._silent_since = now
        return "starting" if now - self._silent_since < START_WAIT_S else "manual"

    def _set_up_lsl(self) -> None:
        """Передача LSL включена и идёт сырой сигнал: мост фильтрует сам, а сетевая помеха
        нужна ему для оценки посадки электродов."""
        settings = self._settings()
        if settings.get("UseLSL") is False:
            self._change("UseLSL", "true")
        if settings.get("FilteredDataInLSL") is not True:
            self._report_filtered(False)
        elif self._change("FilteredDataInLSL", "false"):
            self._report_filtered(self._settings().get("FilteredDataInLSL") is True)

    def _settings(self) -> dict[str, Any]:
        answer = self._api.get("getallsettings") or {}
        items = answer.get("settings")
        return {
            str(item.get("name")): item.get("value")
            for item in (items if isinstance(items, list) else [])
            if isinstance(item, dict)
        }

    def _change(self, key: str, value: str) -> bool:
        """`False`: команду недавно уже посылали."""
        if not self._due(f"setsettings {key}"):
            return False
        self._api.get("setsettings", {"key": key, "value": value})
        return True

    def _report_filtered(self, filtered: bool) -> None:
        with self._lock:
            changed, self._filtered = filtered != self._filtered, filtered
        if changed and filtered:
            log.warning("NeuroPlayPro: не удалось выключить фильтрацию данных в LSL")

    def _due(self, command: str) -> bool:
        now = self._clock()
        if now - self._last.get(command, -COMMAND_REPEAT_S) < COMMAND_REPEAT_S:
            return False
        self._last[command] = now
        return True

    @property
    def exe(self) -> Path:
        return self._exe

    # --- свой поток -----------------------------------------------------------------------

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="neuroplay", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Остановить наблюдение. Программа остаётся работать."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.step()
            except Exception:
                log.exception("NeuroPlayPro step failed")
            self._stop.wait(STEP_S)


NeuroPlayFactory = Callable[[Path], NeuroPlayControl]


def system_control(exe: Path) -> NeuroPlayControl:
    """Управление настоящей программой на этом ПК."""
    return NeuroPlayControl(exe, HttpNeuroPlayApi(), WindowsProgram())
