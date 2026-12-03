"""Запись сигналов для отладки: сырые сигналы (BDF/EDF и CSV), огибающая, метрики, события.

Потоки обработки только кладут задания в очередь; на диск пишет свой поток. Очередь
переполнена - блок пропускается (с записью в журнал), обработка не ждёт. Общий размер
ограничен: запись режется на папки по четверти предела, самые старые удаляются.
В именах и содержимом только время, названия сигналов и числа: ни участников, ни токенов.
"""

from __future__ import annotations

import csv
import io
import logging
import queue
import secrets
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import IO, Protocol

import numpy as np
from numpy.typing import NDArray

from ..processing.trace import HEADER as METRICS_HEADER
from ..processing.trace import TraceRow, format_row
from ..source import Clock
from .edf import EdfWriter
from .folders import prune

log = logging.getLogger(__name__)

DEFAULT_LIMIT_BYTES = 500 * 1024 * 1024
PARTS_IN_LIMIT = 4  # одна папка не больше этой доли предела
QUEUE_SIZE = 4000  # около 40 с при двух Callibri и BrainBit
GAP_S = 2.0  # пауза в данных дольше этой начинает новый файл EDF/BDF
DROP_LOG_S = 10.0
CLOSE_TIMEOUT_S = 5.0
VOLTS_TO_MICROVOLTS = 1e6
EEG_CHANNELS = ("O1", "O2", "T3", "T4")
EEG_RANGE_UV = 500_000  # BDF, 24 бита: шаг 0,06 мкВ
EMG_RANGE_UV = 20_000  # EDF, 16 бит: шаг 0,61 мкВ
# отметки лаунчера: начало и конец игры
MARKS = frozenset({"game_start", "game_end"})
EVENT_NUMBERS = (
    *("rest", "peak", "spread", "force", "rise"),  # ЭМГ
    *("k", "m_rest", "sd_rest", "emg_med", "emg_sd", "z_b_p90", "z_hi", "focused", "auc"),  # ЭЭГ
    *("s_med", "emg_delta", "clean", "duration_s", "clean_s"),  # блоки и проба
    *("offset_v", "mains_uv", "band_uv"),  # посадка электродов
)
EVENTS_HEADER = (
    *("wall_time", "t_s", "event", "signal", "step", "status", "label"),
    *EVENT_NUMBERS,
    "reason",
)
Floats = NDArray[np.float64]


class SignalRecorder(Protocol):
    """Куда мост отдаёт то, что нужно записать. Вызовы не блокируют и не бросают."""

    def raw(self, signal: str, fs: float, t: float, volts: Floats) -> None:
        """Пачка (n, каналы) в вольтах; `t` - момент прихода (последнего отсчёта)."""
        ...

    def envelope(
        self, signal: str, t: float, rms_uv: Floats, levels: Floats | None, step_s: float
    ) -> None: ...

    def event(
        self,
        name: str,
        signal: str = "",
        *,
        step: str = "",
        status: str = "",
        reason: str = "",
        label: str = "",
        t: float | None = None,
        numbers: dict[str, float] | None = None,
    ) -> None: ...

    def write(self, row: TraceRow) -> None:
        """Метрики ЭЭГ (`TraceSink`)."""
        ...

    def mark(self, line: str) -> None:
        """Отметка лаунчера из stdin (`MARKS`); прочее игнорируется."""
        ...

    def close(self) -> None: ...


@dataclass
class _Stream:
    """Непрерывный файл EDF/BDF одного сигнала."""

    edf: EdfWriter
    fs: float
    t0: float
    count: int = 0


class _Folder:
    """Одна папка записи. Работает только в потоке записи."""

    def __init__(self, path: Path, wall: float) -> None:
        path.mkdir(parents=True)
        self.path = path
        self.written = 0
        self.streams: dict[str, _Stream] = {}
        self._tables: dict[str, IO[str]] = {}
        self._parts: dict[str, int] = {}

    def rows(self, name: str, header: str, text: str) -> None:
        handle = self._tables.get(name)
        if handle is None:
            handle = (self.path / name).open("w", encoding="utf-8", newline="")
            self._tables[name] = handle
            text = f"{header}\n{text}"
        handle.write(text)
        handle.flush()
        self.written += len(text.encode("utf-8"))

    def new_stream(self, signal: str, fs: float, t0: float, wall: float) -> _Stream:
        self.close_stream(signal)
        number = self._parts.get(signal, 0) + 1
        self._parts[signal] = number
        eeg = signal == "eeg"
        stream = _Stream(
            EdfWriter(
                self.path / f"{signal}_{number:03d}.{'bdf' if eeg else 'edf'}",
                EEG_CHANNELS if eeg else (signal.upper(),),
                max(1, round(fs)),
                bdf=eeg,
                range_uv=EEG_RANGE_UV if eeg else EMG_RANGE_UV,
                started=datetime.fromtimestamp(wall),
            ),
            fs,
            t0,
        )
        self.streams[signal] = stream
        return stream

    def close_stream(self, signal: str) -> None:
        stream = self.streams.pop(signal, None)
        if stream is None:
            return
        stream.edf.close()
        if stream.edf.clipped:
            log.warning(
                "запись %s: %d отсчётов вне диапазона файла, в CSV они целы",
                signal,
                stream.edf.clipped,
            )

    def close(self) -> None:
        for signal in list(self.streams):
            self.close_stream(signal)
        for handle in self._tables.values():
            handle.close()
        self._tables.clear()


class FileRecorder:
    """`SignalRecorder` в папку `root`. `threaded=False` (тесты): задания выполняет `drain()`."""

    def __init__(
        self,
        root: Path,
        clock: Clock = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        *,
        limit_bytes: int = DEFAULT_LIMIT_BYTES,
        queue_size: int = QUEUE_SIZE,
        threaded: bool = True,
        run_id: str | None = None,
    ) -> None:
        self._root = root
        self._clock = clock
        self._wall = wall_clock
        self._limit = limit_bytes
        self._part_limit = max(1, limit_bytes // PARTS_IN_LIMIT)
        self._run_id = run_id or secrets.token_hex(3)
        self._born = clock()
        self._queue: queue.Queue[Callable[[], None]] = queue.Queue(queue_size)
        self._stop = threading.Event()
        self._closed = False
        self._failed = False
        self._lock = threading.Lock()  # счётчик пропусков
        self.dropped = 0
        self._unreported = 0
        self._drop_logged = float("-inf")
        self._part = 1
        root.mkdir(parents=True, exist_ok=True)  # нет доступа - OSError сразу, при запуске
        prune(root, limit_bytes - self._part_limit)
        self._folder = self._open_folder()
        log.info("запись сигналов включена: %s", self._folder.path)
        self._thread: threading.Thread | None = None
        if threaded:
            self._thread = threading.Thread(target=self._run, name="recorder", daemon=True)
            self._thread.start()

    @property
    def folder(self) -> Path:
        return self._folder.path

    # --- приём (из потоков обработки) ---
    def raw(self, signal: str, fs: float, t: float, volts: Floats) -> None:
        self._put(partial(self._write_raw, signal, fs, t, np.array(volts, dtype=np.float64)))

    def envelope(
        self, signal: str, t: float, rms_uv: Floats, levels: Floats | None, step_s: float
    ) -> None:
        copy = None if levels is None else np.array(levels, dtype=np.float64)
        self._put(
            partial(self._write_envelope, signal, t, np.array(rms_uv, np.float64), copy, step_s)
        )

    def event(
        self,
        name: str,
        signal: str = "",
        *,
        step: str = "",
        status: str = "",
        reason: str = "",
        label: str = "",
        t: float | None = None,
        numbers: dict[str, float] | None = None,
    ) -> None:
        at = self._clock() if t is None else t
        self._put(
            partial(
                self._write_event,
                at,
                self._wall(),
                (name, signal, step, status, label),
                dict(numbers or {}),
                reason,
            )
        )

    def write(self, row: TraceRow) -> None:
        self._put(partial(self._write_metrics, row, self._wall()))

    def mark(self, line: str) -> None:
        name = line.strip()
        if name in MARKS:
            self.event(name)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=CLOSE_TIMEOUT_S)
            if self._thread.is_alive():
                log.warning("запись сигналов не закрылась за %.0f с", CLOSE_TIMEOUT_S)
            return
        self.drain()
        self._finish()

    def _put(self, job: Callable[[], None]) -> None:
        if self._closed or self._failed:
            return
        try:
            self._queue.put_nowait(job)
        except queue.Full:
            with self._lock:
                self.dropped += 1
                self._unreported += 1
                now = self._clock()
                if now - self._drop_logged >= DROP_LOG_S:
                    self._drop_logged = now
                    log.warning(
                        "запись сигналов не успевает за диском: пропущено блоков %d", self.dropped
                    )

    # --- поток записи ---
    def drain(self) -> None:
        while True:
            try:
                job = self._queue.get_nowait()
            except queue.Empty:
                return
            self._execute(job)

    def _run(self) -> None:
        while not (self._stop.is_set() and self._queue.empty()):
            try:
                job = self._queue.get(timeout=0.1)
            except queue.Empty:
                continue
            self._execute(job)
        self._finish()

    def _execute(self, job: Callable[[], None]) -> None:
        if self._failed:
            return
        try:
            self._report_drops()
            job()
            if self._folder.written >= self._part_limit:
                self._rotate()
        except Exception:  # диск полон или недоступен: мост работает дальше без записи
            self._failed = True
            log.warning("запись сигналов отключена: ошибка записи", exc_info=True)

    def _finish(self) -> None:
        try:
            if not self._failed:
                self._report_drops()
                self._write_event(
                    self._clock(), self._wall(), ("recording_end", "", "", "", ""), {}, ""
                )
        except Exception:
            log.warning("запись сигналов: конец не записан", exc_info=True)
        try:
            self._folder.close()
        except Exception:
            log.warning("запись сигналов: файлы не закрылись", exc_info=True)
        if self.dropped:
            log.warning("запись сигналов: всего пропущено блоков %d", self.dropped)

    def _report_drops(self) -> None:
        with self._lock:
            missed, self._unreported = self._unreported, 0
        if missed:
            self._write_event(
                self._clock(), self._wall(), ("dropped", "", "", "", ""), {}, f"blocks={missed}"
            )

    def _open_folder(self) -> _Folder:
        wall = self._wall()
        stamp = datetime.fromtimestamp(wall).strftime("%Y%m%d-%H%M%S")
        suffix = "" if self._part == 1 else f"_{self._part:03d}"
        folder = _Folder(self._root / f"{stamp}_{self._run_id}{suffix}", wall)
        self._folder = folder
        self._write_event(self._clock(), wall, ("recording_start", "", "", "", ""), {}, "")
        return folder

    def _rotate(self) -> None:
        self._folder.close()
        self._part += 1
        self._folder = self._open_folder()
        prune(self._root, self._limit - self._part_limit, keep=self._folder.path)

    def _write_raw(self, signal: str, fs: float, t: float, volts: Floats) -> None:
        columns = len(EEG_CHANNELS) if signal == "eeg" else 1
        if volts.ndim != 2 or volts.shape[1] != columns or len(volts) == 0 or fs <= 0:
            return
        n = len(volts)
        folder = self._folder
        stream = folder.streams.get(signal)
        if (
            stream is None
            or stream.fs != fs
            or abs(t - stream.t0 - (stream.count + n) / fs) > GAP_S
        ):
            start = t - n / fs
            wall = self._wall() - (self._clock() - start)
            stream = folder.new_stream(signal, fs, start, wall)
        first = stream.t0 - self._born + stream.count / fs
        text = "".join(
            f"{first + i / fs:.4f},{','.join(f'{v:.9g}' for v in row)}\n"
            for i, row in enumerate(volts.tolist())
        )
        names = EEG_CHANNELS if signal == "eeg" else (signal,)
        folder.rows(f"{signal}.csv", ",".join(["t_s", *(f"{c}_V" for c in names)]), text)
        folder.written += stream.edf.write(volts * VOLTS_TO_MICROVOLTS)
        stream.count += n

    def _write_envelope(
        self, signal: str, t: float, rms_uv: Floats, levels: Floats | None, step_s: float
    ) -> None:
        n = len(rms_uv)
        text = "".join(
            f"{t - (n - 1 - i) * step_s - self._born:.4f},{rms_uv[i]:.6g},"
            f"{'' if levels is None else f'{levels[i]:.4f}'}\n"
            for i in range(n)
        )
        self._folder.rows(f"{signal}_envelope.csv", "t_s,rms_uv,level", text)

    def _write_event(
        self,
        t: float,
        wall: float,
        what: Sequence[str],
        numbers: dict[str, float],
        reason: str,
    ) -> None:
        line = io.StringIO()
        values = [f"{numbers[k]:.6g}" if k in numbers else "" for k in EVENT_NUMBERS]
        csv.writer(line, lineterminator="\n").writerow(
            [_stamp(wall), f"{t - self._born:.4f}", *what, *values, reason]
        )
        self._folder.rows("events.csv", ",".join(EVENTS_HEADER), line.getvalue())

    def _write_metrics(self, row: TraceRow, wall: float) -> None:
        text = format_row(row, _stamp(wall), row.t_s - self._born)
        self._folder.rows("eeg_metrics.csv", METRICS_HEADER, text)


def _stamp(wall: float) -> str:
    return datetime.fromtimestamp(wall).isoformat(sep=" ", timespec="milliseconds")
