"""Небольшой писатель EDF+C (16 бит) и BDF+C (24 бита) без внешних библиотек.

Запись идёт целыми блоками по 1 с; после каждого блока число блоков в заголовке обновляется
и файл сбрасывается на диск, поэтому после принудительного завершения моста он читается
(теряется только неполная последняя секунда). Поля пациента пустые (`X X X X`).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

RECORD_COUNT_OFFSET = 236
ANNOTATION_BYTES = 60
MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


def _field(value: object, width: int) -> bytes:
    return str(value).encode("ascii")[:width].ljust(width)


class EdfWriter:
    """Один файл: несколько каналов с общей частотой, значения в микровольтах."""

    def __init__(
        self,
        path: Path,
        labels: Sequence[str],
        fs: int,
        *,
        bdf: bool,
        range_uv: int,
        started: datetime,
    ) -> None:
        if fs < 1 or not labels:
            raise ValueError("нужны каналы и целая частота не меньше 1 Гц")
        self._channels = len(labels)
        self._fs = fs
        self._bytes = 3 if bdf else 2
        self._dig_max = (1 << (8 * self._bytes - 1)) - 1
        self._dig_min = -self._dig_max - 1
        self._range = range_uv
        self._gain = 2.0 * range_uv / (self._dig_max - self._dig_min)
        self._pending: NDArray[np.float64] = np.empty((0, self._channels))
        self._records = 0
        self.clipped = 0
        self._file = path.open("wb")
        self._file.write(self._header(list(labels), bdf, started))
        self._file.flush()

    @property
    def record_bytes(self) -> int:
        return self._channels * self._fs * self._bytes + ANNOTATION_BYTES

    def write(self, samples_uv: NDArray[np.float64]) -> int:
        """Добавить отсчёты (n, каналы); вернуть, сколько байт ушло в файл."""
        self._pending = np.concatenate([self._pending, samples_uv])
        written = 0
        while len(self._pending) >= self._fs:
            self._write_record(self._pending[: self._fs])
            self._pending = self._pending[self._fs :]
            written += self.record_bytes
        return written

    def close(self) -> None:
        if self._file.closed:
            return
        try:
            rest = len(self._pending)
            if rest:  # неполный блок дополняется нулями, начало дополнения помечено
                full = np.zeros((self._fs, self._channels))
                full[:rest] = self._pending
                self._write_record(full, padding_from=rest / self._fs)
                self._pending = self._pending[:0]
        finally:
            self._file.close()

    def _header(self, labels: list[str], bdf: bool, started: datetime) -> bytes:
        signals = [*labels, "BDF Annotations" if bdf else "EDF Annotations"]
        plain = self._channels
        count = len(signals)
        date = f"{started.day:02d}-{MONTHS[started.month - 1]}-{started.year}"
        head = [
            b"\xffBIOSEMI" if bdf else _field("0", 8),
            _field("X X X X", 80),
            _field(f"Startdate {date} X X X", 80),
            _field(started.strftime("%d.%m.%y"), 8),
            _field(started.strftime("%H.%M.%S"), 8),
            _field(256 * (count + 1), 8),
            _field("BDF+C" if bdf else "EDF+C", 44),
            _field(0, 8),  # число блоков, обновляется по ходу записи
            _field(1, 8),  # длительность блока, с
            _field(count, 4),
        ]
        columns: list[tuple[int, Sequence[object]]] = [
            (16, list(signals)),
            (80, [""] * count),
            (8, ["uV"] * plain + [""]),
            (8, [-self._range] * plain + [-1]),
            (8, [self._range] * plain + [1]),
            (8, [self._dig_min] * count),
            (8, [self._dig_max] * count),
            (80, [""] * count),
            (8, [self._fs] * plain + [ANNOTATION_BYTES // self._bytes]),
            (32, [""] * count),
        ]
        for width, values in columns:
            head.extend(_field(v, width) for v in values)
        return b"".join(head)

    def _digital(self, samples_uv: NDArray[np.float64]) -> bytes:
        clean = np.nan_to_num(samples_uv)
        self.clipped += int(np.count_nonzero(np.abs(clean) > self._range))
        digital = np.rint((clean + self._range) / self._gain) + self._dig_min
        values = np.clip(digital, self._dig_min, self._dig_max).astype("<i4")
        # в блоке сначала все отсчёты первого канала, потом второго; младший байт первым
        raw = values.T.reshape(-1).view(np.uint8).reshape(-1, 4)
        return bytes(raw[:, : self._bytes].tobytes())

    def _write_record(self, block: NDArray[np.float64], padding_from: float | None = None) -> None:
        onset = self._records
        tal = f"+{onset}\x14\x14\x00"
        if padding_from is not None:
            tal += f"+{onset + padding_from:.4f}\x14padding\x14\x00"
        notes = tal.encode("ascii")[:ANNOTATION_BYTES].ljust(ANNOTATION_BYTES, b"\x00")
        self._file.write(self._digital(block) + notes)
        self._file.flush()
        self._records += 1
        end = self._file.tell()
        self._file.seek(RECORD_COUNT_OFFSET)
        self._file.write(_field(self._records, 8))
        self._file.seek(end)
        self._file.flush()
