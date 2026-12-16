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

from ..devices.base import PACKET_MODULUS
from ..processing.link import STAMP_GAP_S, PacketMarks, PacketTracker
from ..processing.trace import HEADER as METRICS_HEADER
from ..processing.trace import TraceRow, format_row
from ..source import Clock
from .edf import EdfWriter
from .folders import prune
from .rate import RateEstimate

log = logging.getLogger(__name__)

DEFAULT_LIMIT_BYTES = 500 * 1024 * 1024
PARTS_IN_LIMIT = 4  # одна папка не больше этой доли предела
QUEUE_SIZE = 4000  # около 40 с при двух Callibri и ЭЭГ
GAP_S = 2.0  # пауза в данных дольше этой начинает новый файл EDF/BDF
DROP_LOG_S = 10.0
LOSS_EVENT_S = 1.0  # `packet_loss` не чаще
CLOSE_TIMEOUT_S = 5.0
VOLTS_TO_MICROVOLTS = 1e6
EEG_RANGE_UV = 500_000  # BDF, 24 бита: шаг 0,06 мкВ
EMG_RANGE_UV = 20_000  # EDF, 16 бит: шаг 0,61 мкВ
# отметки лаунчера: начало и конец игры
MARKS = frozenset({"game_start", "game_end"})
EVENT_NUMBERS = (
    *("rest", "peak", "spread", "force", "rise"),  # ЭМГ
    *("low", "high", "accepted", "auc"),  # шкала ЭЭГ
    *("reaction", "ceiling", "beta_rise", "held_s"),  # сила реакции и потолок (не для показа)
    *("s_med", "clean"),  # блоки калибровки
    *("delivery", "lost", "received", "pack_from", "pack_to", "rail", "std_uv"),  # связь ЭМГ
    *("mains_uv", "band_uv"),  # посадка электродов
    "attempt",  # самовосстановление связи
    *("measured_hz", "nominal_hz"),  # измеренная частота датчика
)
EVENTS_HEADER = (
    *("wall_time", "t_s", "event", "signal", "step", "status", "label"),
    *EVENT_NUMBERS,
    "reason",
)
Floats = NDArray[np.float64]


class SignalRecorder(Protocol):
    """Куда мост отдаёт то, что нужно записать. Вызовы не блокируют и не бросают."""

    def raw(
        self,
        signal: str,
        fs: float,
        t: float,
        volts: Floats,
        packets: PacketMarks | None = None,
        labels: Sequence[str] = (),
        stamps: Floats | None = None,
    ) -> None:
        """Пачка (n, каналы) в вольтах; `t` - момент прихода (последнего отсчёта).

        `packets` - номера пакетов с числом отсчётов: по ним метки времени учитывают потери.
        `labels` - имена каналов; пишутся все каналы. `stamps` - метки времени LSL: по ним
        заполняются потери."""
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
    labels: tuple[str, ...] = ()
    count: int = 0  # отсчётов в файле вместе с заполненными потерями
    last: Floats | None = None  # последний отсчёт: от него заполняется потеря


@dataclass
class _Part:
    """Непрерывный кусок пачки: пакеты и сколько отсчётов пропало перед каждым."""

    chunks: list[tuple[int, Floats, int | None]]  # (пропало перед, отсчёты, номер пакета)
    restart: bool = False  # счётчик сброшен или пропало дольше `GAP_S`: прежний файл не продолжать
    behind: int = 0  # отсчётов (с пропавшими) в пачке после куска

    @property
    def span(self) -> int:
        inner = sum(hole for hole, _, _ in self.chunks[1:])
        return inner + sum(len(data) for _, data, _ in self.chunks)


@dataclass
class _Losses:
    """Пакеты одного сигнала с прошлого события `packet_loss`."""

    tracker: PacketTracker
    since: float
    received: int = 0
    lost: int = 0
    first: int | None = None  # номер перед первой потерей
    latest: int = 0


def _parts(
    losses: _Losses, fs: float, t: float, volts: Floats, marks: PacketMarks | None
) -> list[_Part]:
    """Разрезать пачку по номерам пакетов; без номеров - один кусок как есть."""
    if marks is None or sum(count for _, count in marks) != len(volts):
        return [_Part([(0, volts, None)])]
    parts: list[_Part] = []
    start = 0
    for number, count in marks:
        chunk = volts[start : start + count]
        start += count
        if count <= 0:
            continue
        previous = losses.tracker.last
        step = losses.tracker.push(number, t, count / fs)
        if step.kind == "duplicate":
            continue
        losses.received += 1
        losses.lost += step.lost
        losses.latest = number
        if step.lost and losses.first is None:
            losses.first = previous
        hole = step.lost * count
        restart = step.kind == "reset" or hole > GAP_S * fs
        if restart or not parts:
            parts.append(_Part([(hole, chunk, number)], restart))
        else:
            parts[-1].chunks.append((hole, chunk, number))
    behind = 0
    for part in reversed(parts):
        part.behind = behind
        behind += part.span + part.chunks[0][0]
    return parts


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

    def new_stream(
        self, signal: str, fs: float, t0: float, wall: float, labels: tuple[str, ...]
    ) -> _Stream:
        self.close_stream(signal)
        number = self._parts.get(signal, 0) + 1
        self._parts[signal] = number
        eeg = signal == "eeg"
        stream = _Stream(
            EdfWriter(
                self.path / f"{signal}_{number:03d}.{'bdf' if eeg else 'edf'}",
                labels if eeg else (signal.upper(),),
                max(1, round(fs)),
                bdf=eeg,
                range_uv=EEG_RANGE_UV if eeg else EMG_RANGE_UV,
                started=datetime.fromtimestamp(wall),
            ),
            fs,
            t0,
            labels,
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
        self._losses: dict[str, _Losses] = {}
        self._stamps: dict[str, float] = {}  # метка последнего отсчёта потока LSL
        self._rates: dict[str, tuple[RateEstimate, float]] = {}  # оценка и частота настроек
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
    def raw(
        self,
        signal: str,
        fs: float,
        t: float,
        volts: Floats,
        packets: PacketMarks | None = None,
        labels: Sequence[str] = (),
        stamps: Floats | None = None,
    ) -> None:
        copy = np.array(volts, dtype=np.float64)
        marks = None if packets is None else tuple(packets)
        times = None if stamps is None else np.array(stamps, dtype=np.float64)
        self._put(partial(self._write_raw, signal, fs, t, copy, marks, tuple(labels), times))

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
                for signal in self._losses:
                    self._report_losses(signal, self._clock())
                for signal, (estimate, fs) in self._rates.items():
                    found = estimate.finish()
                    if found is not None:
                        self._write_rate(signal, fs, self._clock(), found)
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

    def _write_raw(
        self,
        signal: str,
        fs: float,
        t: float,
        volts: Floats,
        marks: PacketMarks | None,
        labels: tuple[str, ...],
        stamps: Floats | None,
    ) -> None:
        if volts.ndim != 2 or len(volts) == 0 or fs <= 0:
            return
        if signal == "eeg":  # все каналы потока; имена не из ASCII в EDF не пишутся
            names = tuple(
                name.encode("ascii", "replace").decode() or f"Ch{i + 1}"
                for i, name in enumerate(labels)
            )
            if len(names) != volts.shape[1]:
                names = tuple(f"Ch{i + 1}" for i in range(volts.shape[1]))
        elif volts.shape[1] == 1:
            names = (signal,)
        else:
            return
        losses = self._losses.get(signal)
        if losses is None:
            modulus = PACKET_MODULUS["callibri"]  # у ЭЭГ номеров пакетов нет
            losses = self._losses[signal] = _Losses(PacketTracker(modulus), t)
        parts = (
            _parts(losses, fs, t, volts, marks)
            if stamps is None or len(stamps) != len(volts)
            else self._stamped_parts(signal, fs, volts, stamps)
        )
        for part in parts:
            self._write_part(signal, fs, t - part.behind / fs, part, names)
        if parts and parts[0].chunks[0][2] is not None:  # без номеров потери занизили бы частоту
            self._measure_rate(signal, fs, t, parts)
        if t - losses.since >= LOSS_EVENT_S:
            self._report_losses(signal, t)

    def _stamped_parts(self, signal: str, fs: float, volts: Floats, stamps: Floats) -> list[_Part]:
        """Разрезать пачку по разрывам меток времени (поток LSL): пропавшее будет заполнено."""
        previous = self._stamps.get(signal, float(stamps[0]))
        self._stamps[signal] = float(stamps[-1])
        steps = np.diff(stamps, prepend=previous)
        chunks: list[tuple[int, Floats, int | None]] = []
        start = hole = 0
        for index in np.flatnonzero(steps > max(STAMP_GAP_S, 1.5 / fs)):
            if index > start:
                chunks.append((hole, volts[start:index], None))
            hole = round(float(steps[index]) * fs) - 1
            start = int(index)
        chunks.append((hole, volts[start:], None))
        longest = max(missing for missing, _, _ in chunks)
        return [_Part(chunks, restart=longest > GAP_S * fs)]

    def _write_part(
        self, signal: str, fs: float, t: float, part: _Part, names: tuple[str, ...]
    ) -> None:
        """`t` - момент последнего отсчёта куска. Новый файл только после настоящей паузы."""
        folder = self._folder
        stream = folder.streams.get(signal)
        lead = part.chunks[0][0]  # пропало между прежней пачкой и этой
        if (
            stream is None
            or stream.fs != fs
            or stream.labels != names
            or part.restart
            or abs(t - stream.t0 - (stream.count + lead + part.span) / fs) > GAP_S
        ):
            start = t - part.span / fs
            wall = self._wall() - (self._clock() - start)
            stream = folder.new_stream(signal, fs, start, wall, names)
        lines: list[str] = []
        filled: list[Floats] = []
        numbered = part.chunks[0][2] is not None
        for hole, chunk, number in part.chunks:
            if hole and stream.last is not None:  # EDF непрерывен: потерю заполняем прямой
                line = np.linspace(stream.last, chunk[0], hole + 2)[1:-1]
                filled.append(line)
                stream.count += hole
            first = stream.t0 - self._born + stream.count / fs
            tail = "" if number is None else f",{number}"
            lines.extend(
                f"{first + i / fs:.4f},{','.join(f'{v:.9g}' for v in row)}{tail}\n"
                for i, row in enumerate(chunk.tolist())
            )
            filled.append(chunk)
            stream.count += len(chunk)
            stream.last = chunk[-1]
        header = ["t_s", *(f"{c}_V" for c in names), *(["pack"] if numbered else [])]
        folder.rows(f"{signal}.csv", ",".join(header), "".join(lines))
        folder.written += stream.edf.write(np.concatenate(filled) * VOLTS_TO_MICROVOLTS)

    def _measure_rate(self, signal: str, fs: float, t: float, parts: Sequence[_Part]) -> None:
        estimate = self._rates[signal][0] if signal in self._rates else RateEstimate()
        self._rates[signal] = (estimate, fs)
        restart = any(part.restart for part in parts)
        samples = sum(part.chunks[0][0] + part.span for part in parts)
        found = estimate.add(t, samples, restart=restart)
        if found is not None:
            self._write_rate(signal, fs, t, found)

    def _write_rate(self, signal: str, fs: float, t: float, measured: float) -> None:
        """Только событие: в заголовке EDF/BDF остаётся частота настройки датчика."""
        numbers = {"measured_hz": measured, "nominal_hz": fs}
        self._write_event(t, self._wall(), ("sample_rate", signal, "", "", ""), numbers, "")

    def _report_losses(self, signal: str, t: float) -> None:
        losses = self._losses[signal]
        if losses.lost:
            numbers = {
                "delivery": losses.received / (losses.received + losses.lost),
                "lost": float(losses.lost),
                "received": float(losses.received),
                "pack_to": float(losses.latest),
            }
            if losses.first is not None:
                numbers["pack_from"] = float(losses.first)
            what = ("packet_loss", signal, "", "", "")
            self._write_event(t, self._wall(), what, numbers, "")
        losses.since, losses.received, losses.lost, losses.first = t, 0, 0, None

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
