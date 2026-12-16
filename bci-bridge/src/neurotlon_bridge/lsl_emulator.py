"""Поддельная повязка: поток LSL из 6 каналов, как у NeuroPlay-6C.

Для проверки всего пути без прибора: поиск, подключение, посадка, калибровка и игра идут тем же
кодом, что и с настоящим потоком. `neurotlon-bridge --lsl-emulator`: Enter в окне консоли
переключает «глаза закрыты», с `--auto` они переключаются сами. Это не модель мозга: белый шум
и альфа 10 Гц на затылке, сильная при закрытых глазах.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any, TextIO

import numpy as np
from numpy.typing import NDArray

from .devices.fakes import EEG_FS, synthetic_eeg_uv

STREAM_NAME = "NeuroPlay-6C (emulator)"
SOURCE_ID = f"{STREAM_NAME}EEG"
CHANNELS = ("O1", "T3", "Fp1", "Fp2", "T4", "O2")  # порядок NeuroPlayPro
CHUNK_S = 0.04
AUTO_PERIOD_S = 8.0  # половину периода глаза открыты, половину закрыты
NOISE_UV = 3.0
BLINK_S = 0.6  # смена глаз открыты/закрыты даёт лобный всплеск, как у человека
BLINK_UV = 60.0
BLINK_HZ = 3.0


class HeadbandSignal:
    """Отсчёты 6 каналов в мкВ по частям; `closed` меняет альфу на O1 и O2, а каждая смена -
    синфазный всплеск на Fp1 и Fp2."""

    def __init__(self, *, auto: bool = False) -> None:
        self.closed = False
        self._auto = auto
        self._sent = 0
        self._was_closed = False
        self._blink_left = 0
        self._rng = np.random.default_rng(6)

    def toggle(self) -> None:
        self.closed = not self.closed

    def next_chunk(self, seconds: float = CHUNK_S) -> NDArray[np.float64]:
        if self._auto:
            self.closed = (self._sent / EEG_FS) % AUTO_PERIOD_S >= AUTO_PERIOD_S / 2
        if self.closed != self._was_closed:
            self._was_closed = self.closed
            self._blink_left = round(BLINK_S * EEG_FS)
        occipital = synthetic_eeg_uv(seconds, self.closed, start=self._sent, noise_uv=NOISE_UV)
        out = self._rng.normal(0.0, NOISE_UV, (len(occipital), len(CHANNELS)))
        out[:, CHANNELS.index("O1")] = occipital[:, 0]
        out[:, CHANNELS.index("O2")] = occipital[:, 1]
        blink = min(self._blink_left, len(out))
        if blink:
            t = (self._sent + np.arange(blink)) / EEG_FS
            wave = BLINK_UV * np.sin(2 * np.pi * BLINK_HZ * t)
            out[:blink, CHANNELS.index("Fp1")] += wave
            out[:blink, CHANNELS.index("Fp2")] += wave
            self._blink_left -= blink
        self._sent += len(occipital)
        return out


def _outlet(source_id: str) -> Any:
    import pylsl

    info = pylsl.StreamInfo(STREAM_NAME, "EEG", len(CHANNELS), EEG_FS, pylsl.cf_float32, source_id)
    info.set_channel_labels(list(CHANNELS))
    info.set_channel_units(["microvolts"] * len(CHANNELS))
    info.set_channel_types(["EEG"] * len(CHANNELS))
    return pylsl.StreamOutlet(info)


def stream(
    signal: HeadbandSignal,
    stop: threading.Event,
    *,
    source_id: str = SOURCE_ID,
    outlet_factory: Callable[[str], Any] = _outlet,
) -> None:
    """Слать поток в темпе настоящего времени, пока не попросят остановиться."""
    outlet = outlet_factory(source_id)
    next_t = time.monotonic()
    while not stop.is_set():
        outlet.push_chunk(signal.next_chunk().tolist())
        next_t += CHUNK_S
        stop.wait(max(0.0, next_t - time.monotonic()))


def run(auto: bool, commands: TextIO) -> None:
    """Командная строка: Enter переключает глаза. Конец ввода или Ctrl+C останавливает, а с `auto`
    поток идёт и без ввода (запуск из скрипта), до Ctrl+C."""
    signal = HeadbandSignal(auto=auto)
    stop = threading.Event()
    thread = threading.Thread(target=stream, args=(signal, stop), name="lsl-emulator", daemon=True)
    thread.start()
    print(
        f"Поток LSL «{STREAM_NAME}» идёт. "
        + ("Глаза переключаются сами." if auto else "Enter: закрыть или открыть глаза."),
        flush=True,
    )
    try:
        while commands.readline():
            if not auto:
                signal.toggle()
                print("глаза закрыты" if signal.closed else "глаза открыты", flush=True)
        if auto:
            thread.join()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        thread.join(timeout=2)
