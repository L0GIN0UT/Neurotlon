"""Точка входа: `neurotlon-bridge --emulate | --scan | --discover | --profile X`."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
import queue
import sys
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TextIO

from neurotlon_contracts.discovery import encode_message

from .calibration_store import FileCalibrationStore
from .config import (
    ConfigError,
    contact_config,
    default_config_path,
    load_config,
    required_devices,
)
from .devices.base import DeviceBackend, DeviceError, ScannerPort
from .devices.discovery import DiscoveryService
from .devices.scan import format_devices, scan_devices
from .discover_session import DiscoverySession, Inbox, start_reader
from .emulator import CONTACT_PRESETS, EmulatedSource
from .emulator_rounds import parse_script
from .processing.trace import TRACE_NAME, CsvTraceWriter, TeeTrace, TraceSink
from .recording import FileRecorder, SignalRecorder
from .server import BridgeServer, BridgeThread
from .source import EEG_METHODS, PROFILES, EegMethod, resolve_signals

EXIT_OK = 0
EXIT_CONFIG = 2
EXIT_DEVICES = 3
EXIT_SERVER = 4  # сервер моста упал: лаунчер запустит мост заново
SERVER_CHECK_S = 0.2
SCAN_SECONDS = 15.0  # BLE находит датчики не сразу: 10 секунд бывало мало
SCAN_JSON_MARK = "NEUROTLON_SCAN_JSON="
DEFAULT_RECORD_LIMIT_MB = 500
MIN_RECORD_LIMIT_MB = 10

DEFAULT_EEG_METHOD: EegMethod = "alpha"

BackendFactory = Callable[[float], DeviceBackend]
ScannerFactory = Callable[[], ScannerPort]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="neurotlon-bridge", description="BCI-мост Нейротлона")
    parser.add_argument("--emulate", action="store_true", help="эмулятор датчиков (клавиши)")
    parser.add_argument("--scan", action="store_true", help="найти датчики, вывести и выйти")
    parser.add_argument(
        "--discover",
        action="store_true",
        help="фоновый поиск датчиков для лаунчера: команды в stdin, сообщения в stdout (JSONL)",
    )
    parser.add_argument(
        "--fake", action="store_true", help="с --discover: устройства по сценарию, без Bluetooth"
    )
    parser.add_argument("--profile", choices=sorted(PROFILES), default="darts")
    parser.add_argument(
        "--signals",
        help="набор сигналов через запятую вместо набора профиля; футбол: "
        "emg_left,emg_right или emg (по умолчанию eeg,emg)",
    )
    parser.add_argument(
        "--eeg-method",
        choices=EEG_METHODS,
        default=DEFAULT_EEG_METHOD,
        help="метод ЭЭГ: alpha (относительная альфа) или emotions (NeuroSDK Emotions)",
    )
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--config", type=Path, help="путь к bridge.toml (по умолчанию рядом)")
    parser.add_argument(
        "--state-dir",
        type=Path,
        help="каталог для calibration.json (по умолчанию рядом с bridge.toml)",
    )
    parser.add_argument(
        "--record-dir",
        type=Path,
        help="отладка: писать сигналы датчиков (BDF/EDF, CSV) в этот каталог; без аргумента "
        "ничего не пишется",
    )
    parser.add_argument(
        "--record-limit-mb",
        type=int,
        default=DEFAULT_RECORD_LIMIT_MB,
        help="с --record-dir: предел общего размера, МБ (не меньше 10); старые записи удаляются",
    )
    parser.add_argument("--headless", action="store_true", help="без окна")
    parser.add_argument(
        "--stop-on-stdin-eof",
        action="store_true",
        help="с --headless: отпустить датчики и выйти, когда закроют stdin (так делает лаунчер)",
    )
    parser.add_argument(
        "--json", action="store_true", help="с --scan: список датчиков в JSON (для лаунчера)"
    )
    parser.add_argument(
        "--auto",
        action="store_true",
        help="с --emulate: сигналы подаются сами по сценарию, клавиши не нужны",
    )
    parser.add_argument(
        "--eeg-rounds",
        help="с --emulate: результаты кругов калибровки ЭЭГ через запятую (AUC 0…1, noise, "
        "muscle, link); эмулятор выглядит датчиками на связи, и калибровка проходится целиком",
    )
    parser.add_argument(
        "--emulate-delivery",
        type=float,
        default=1.0,
        help="с --emulate: доля дошедших пакетов ЭМГ 0…1 (проверка плохой связи)",
    )
    parser.add_argument(
        "--emulate-flat", action="store_true", help="с --emulate: плоский сигнал ЭМГ"
    )
    parser.add_argument(
        "--contact",
        choices=sorted(CONTACT_PRESETS),
        default="good",
        help="с --emulate: посадка электродов BrainBit; в окне эмулятора меняется клавишей C",
    )
    return parser


def default_backend_factory(scan_s: float) -> DeviceBackend:
    from .devices.neurosdk_backend import NeuroSdkBackend

    return NeuroSdkBackend(scan_s)


def default_scanner_factory() -> ScannerPort:
    from .devices.neurosdk_backend import NeuroSdkBackend

    return NeuroSdkBackend()


def fake_scanner_factory() -> ScannerPort:
    from .devices.fakes import FakeScanner, demo_devices

    started = time.monotonic()
    return FakeScanner(
        demo_devices(), lambda: time.monotonic() - started, stream_samples=True, rssi_wobble_db=6
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    backend_factory: BackendFactory | None = None,
    scanner_factory: ScannerFactory | None = None,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger(__name__).info("bridge started: %s", " ".join(sys.argv[1:]))
    factory = backend_factory or default_backend_factory
    if args.discover:
        make = scanner_factory or (fake_scanner_factory if args.fake else default_scanner_factory)
        return _discover(args, make, stdin or sys.stdin, stdout or sys.stdout)
    if args.scan:
        return _scan(args, factory)
    try:
        signals = _signals(args)
    except ValueError as exc:
        print(f"Ошибка настроек: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    if args.record_limit_mb < MIN_RECORD_LIMIT_MB:
        print(
            f"Ошибка настроек: --record-limit-mb не меньше {MIN_RECORD_LIMIT_MB}", file=sys.stderr
        )
        return EXIT_CONFIG
    if not 0.0 <= args.emulate_delivery <= 1.0:
        print("Ошибка настроек: --emulate-delivery от 0 до 1", file=sys.stderr)
        return EXIT_CONFIG
    if args.eeg_rounds is not None:
        try:
            parse_script(args.eeg_rounds)
        except ValueError as exc:
            print(f"Ошибка настроек: --eeg-rounds: {exc}", file=sys.stderr)
            return EXIT_CONFIG
    if args.emulate:
        if args.record_dir is not None:
            logging.getLogger(__name__).info("эмулятор: сигналы датчиков не записываются")
        return _emulate(args, signals)
    return _hardware(args, factory, signals, stdin)


def _signals(args: argparse.Namespace) -> tuple[str, ...]:
    """Набор сигналов из `--signals` или набор профиля; недопустимый — `ValueError`."""
    if args.signals is None:
        return resolve_signals(args.profile)
    requested = [name.strip() for name in args.signals.split(",") if name.strip()]
    return resolve_signals(args.profile, requested)


def _scan(args: argparse.Namespace, factory: BackendFactory) -> int:
    try:
        backend = factory(SCAN_SECONDS)
        try:
            backend.check()
            if args.json:
                found = scan_devices(backend, SCAN_SECONDS)
                # SDK пишет свои сообщения в тот же stdout: список — на строке с меткой
                # (список для лаунчера без rssi: формат `--scan --json` не меняется)
                payload = json.dumps(
                    [
                        {"kind": d.kind, "name": d.name, "serial": d.serial, "address": d.address}
                        for d in found
                    ],
                    ensure_ascii=False,
                )
                print(f"{SCAN_JSON_MARK}{payload}", flush=True)
            else:
                print(f"Поиск датчиков, {SCAN_SECONDS:g} с...", flush=True)
                print(format_devices(scan_devices(backend, SCAN_SECONDS)))
        finally:
            backend.close()
    except DeviceError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return EXIT_DEVICES
    return EXIT_OK


def _discover(
    args: argparse.Namespace, make_scanner: ScannerFactory, stdin: TextIO, stdout: TextIO
) -> int:
    """Долгоживущий поиск для экрана настройки (`shared/sensor-discovery.md`)."""
    if hasattr(stdout, "reconfigure"):
        stdout.reconfigure(encoding="utf-8")  # русские сообщения не должны ломаться
    lock = threading.Lock()

    def write(line: str) -> None:
        with lock:  # одним куском: SDK пишет в тот же stdout
            stdout.write(f"{line}\n")
            stdout.flush()

    try:
        service = DiscoveryService(make_scanner(), contact=contact_config(args.config))
    except DeviceError as exc:
        write(encode_message({"type": "error", "message": str(exc)}))
        print(f"Ошибка: {exc}", file=sys.stderr)
        return EXIT_DEVICES
    inbox: Inbox = queue.Queue()
    start_reader(stdin, inbox)
    DiscoverySession(service, write).run(inbox)
    return EXIT_OK


def _own_stdin() -> TextIO | None:
    """Канал лаунчера под своим дескриптором, а на месте стандартного ввода пустое устройство.

    Канал читается всё время работы; на Windows библиотека, заглянувшая в это время в
    стандартный ввод, зависла бы до конца чтения.
    """
    if sys.stdin is None:
        return None
    standard = sys.stdin.fileno()
    pipe = os.dup(standard)
    empty = os.open(os.devnull, os.O_RDONLY)
    os.dup2(empty, standard)
    os.close(empty)
    return os.fdopen(pipe, encoding="utf-8", errors="replace")


def _serve_headless(
    server: BridgeServer,
    args: argparse.Namespace,
    stdin: TextIO | None,
    on_line: Callable[[str], None] | None = None,
) -> int:
    """Без окна: до Ctrl+C, а с `--stop-on-stdin-eof` ещё и до закрытия stdin. Код выхода."""
    channel = (stdin or _own_stdin()) if args.stop_on_stdin_eof else None
    with contextlib.suppress(KeyboardInterrupt):
        if channel is None:
            asyncio.run(server.serve_forever())
            return EXIT_OK
        thread = BridgeThread(server)
        thread.start()
        try:
            return _wait_for_eof(channel, thread, on_line)
        finally:
            thread.stop()
    return EXIT_OK


def _wait_for_eof(
    channel: TextIO, server: BridgeThread, on_line: Callable[[str], None] | None = None
) -> int:
    """Ждать конца канала, присматривая за потоком сервера: без него мост бесполезен."""
    ended = threading.Event()

    def read() -> None:
        try:
            with contextlib.suppress(OSError, ValueError):
                while line := channel.readline():
                    if on_line is not None:  # отметки для записи; команд мосту тут нет
                        on_line(line)
        finally:
            ended.set()

    threading.Thread(target=read, name="stdin-eof", daemon=True).start()
    log = logging.getLogger(__name__)
    while not ended.wait(SERVER_CHECK_S):
        if not server.alive:
            log.error("сервер моста остановился сам: %s", server.error)
            return EXIT_SERVER
    log.info("stdin закрыт: останавливаемся")
    return EXIT_OK


def _emulate(args: argparse.Namespace, signals: tuple[str, ...]) -> int:
    rounds = None if args.eeg_rounds is None else parse_script(args.eeg_rounds)
    source = EmulatedSource(
        args.profile, time.monotonic, signals=signals, contact=args.contact, rounds=rounds
    )
    source.set_link(args.emulate_delivery, args.emulate_flat)
    server = BridgeServer(source, port=args.port, eeg_method=args.eeg_method)
    if args.auto:
        from .scripted import ScriptedInput

        ScriptedInput(source, args.profile).start()
    if args.headless:
        return _serve_headless(server, args, None)
    from .window import run_window

    thread = BridgeThread(server)
    thread.start()
    try:
        run_window(source, args.profile)
    finally:
        thread.stop()
    return EXIT_OK


def _state_dir(args: argparse.Namespace) -> Path:
    """Каталог данных моста: `--state-dir`, иначе папка с `bridge.toml`."""
    if args.state_dir is not None:
        return Path(args.state_dir)
    config_file = args.config or default_config_path()
    return config_file.parent if config_file is not None else Path.cwd()


def _hardware(
    args: argparse.Namespace,
    factory: BackendFactory,
    signals: tuple[str, ...],
    stdin: TextIO | None,
) -> int:
    from .hardware_source import HardwareSource

    try:
        config = load_config(args.config)
        required_devices(args.profile, config, signals)
    except ConfigError as exc:
        print(f"Ошибка настроек: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    recorder: SignalRecorder | None = None
    try:
        backend = factory(config.scan_s)
        try:
            backend.check()
        except DeviceError:
            backend.close()
            raise
        state_dir = _state_dir(args)
        store = FileCalibrationStore(state_dir)
        recorder = _open_recorder(args)
        sinks: list[TraceSink] = []
        if config.debug.eeg_trace:
            sinks.append(
                CsvTraceWriter(state_dir / TRACE_NAME, config.debug.eeg_trace_max_kb * 1024)
            )
        if recorder is not None:
            sinks.append(recorder)
        trace = TeeTrace(*sinks) if sinks else None
        source = HardwareSource(
            args.profile,
            config,
            backend,
            eeg_method=args.eeg_method,
            store=store,
            eeg_trace=trace,
            signals=signals,
            recorder=recorder,
        )
    except DeviceError as exc:
        if recorder is not None:
            recorder.close()
        print(f"Ошибка: {exc}", file=sys.stderr)
        return EXIT_DEVICES
    server = BridgeServer(source, port=args.port, eeg_method=args.eeg_method)
    source.start()
    code = EXIT_OK
    try:
        if args.headless:
            on_line = None if recorder is None else recorder.mark
            code = _serve_headless(server, args, stdin, on_line)
        else:
            from .window import run_window

            thread = BridgeThread(server)
            thread.start()
            try:
                run_window(source, args.profile, keyboard=False)
            finally:
                thread.stop()
    finally:
        started = time.monotonic()
        try:
            source.close()
            logging.getLogger(__name__).info(
                "датчики отпущены за %.1f с", time.monotonic() - started
            )
        finally:
            if recorder is not None:
                recorder.close()
    return code


def _open_recorder(args: argparse.Namespace) -> SignalRecorder | None:
    """Запись по `--record-dir`; каталог недоступен - мост работает без неё."""
    if args.record_dir is None:
        return None
    try:
        return FileRecorder(args.record_dir, limit_bytes=args.record_limit_mb * 1024 * 1024)
    except OSError:
        logging.getLogger(__name__).warning("запись сигналов не включилась", exc_info=True)
        return None


if __name__ == "__main__":
    sys.exit(main())
