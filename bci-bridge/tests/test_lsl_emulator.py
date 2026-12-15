"""Поддельная повязка и настоящий путь по LSL: поток, поиск, подключение, отсчёты."""

import threading
import time
import uuid
from typing import Any

import numpy as np
import pytest

from neurotlon_bridge.devices.base import SensorHandlers
from neurotlon_bridge.devices.lsl_backend import LslBackend
from neurotlon_bridge.lsl_emulator import (
    AUTO_PERIOD_S,
    CHANNELS,
    HeadbandSignal,
    stream,
)


def alpha_share(chunk: np.ndarray) -> float:
    column = chunk[:, CHANNELS.index("O1")]
    spectrum = np.abs(np.fft.rfft(column)) ** 2
    freqs = np.fft.rfftfreq(len(column), 1 / 125)
    return float(spectrum[(freqs >= 8) & (freqs <= 13)].sum() / spectrum.sum())


def test_closing_the_eyes_raises_the_occipital_alpha() -> None:
    signal = HeadbandSignal()
    opened = signal.next_chunk(2.0)
    signal.toggle()
    closed = signal.next_chunk(2.0)
    assert opened.shape == (250, 6)
    assert alpha_share(closed) > alpha_share(opened) + 0.3


def test_the_scenario_closes_the_eyes_by_itself() -> None:
    signal = HeadbandSignal(auto=True)
    seen = []
    for _ in range(round(2 * AUTO_PERIOD_S)):
        signal.next_chunk(1.0)
        seen.append(signal.closed)
    assert seen[:4] == [False] * 4 and seen[4:8] == [True] * 4 and seen[8] is False


def test_the_stream_is_pushed_until_stopped() -> None:
    sent: list[Any] = []
    stop = threading.Event()

    class Outlet:
        def push_chunk(self, rows: Any) -> None:
            sent.append(rows)
            if len(sent) == 3:
                stop.set()

    stream(HeadbandSignal(), stop, outlet_factory=lambda _source: Outlet())
    assert len(sent) == 3 and len(sent[0][0]) == 6


def test_a_real_stream_is_found_and_read() -> None:
    """Настоящий `pylsl` на этом компьютере: без него проверка пропускается."""
    pytest.importorskip("pylsl")
    source_id = f"neurotlon-test-{uuid.uuid4().hex}"
    stop = threading.Event()
    thread = threading.Thread(
        target=stream, args=(HeadbandSignal(), stop), kwargs={"source_id": source_id}, daemon=True
    )
    thread.start()
    blocks: list[np.ndarray] = []
    marks: list[np.ndarray] = []

    def on_samples(rows: Any, packets: Any = None, stamps: Any = None) -> None:
        blocks.append(np.asarray(rows))
        marks.append(np.asarray(stamps))

    handlers = SensorHandlers(on_samples, lambda _s: None, lambda _v: None, lambda _ok: None)
    try:
        backend = LslBackend()
        sensor = backend.open_sensor("", "lsl", handlers, address=source_id)
        assert sensor.sampling_hz == 125
        assert sensor.channel_labels == CHANNELS
        sensor.start_signal()
        deadline = time.monotonic() + 5
        while sum(map(len, blocks)) < 125 and time.monotonic() < deadline:
            time.sleep(0.05)
        sensor.close()
    finally:
        stop.set()
        thread.join(2)
    data, times = np.concatenate(blocks), np.concatenate(marks)
    assert len(data) >= 125 and data.shape[1] == 6
    assert 1e-6 < float(np.std(data)) < 5e-5  # вольты
    assert float(np.median(np.diff(times))) == pytest.approx(1 / 125, abs=2e-3)
    assert float(np.max(np.diff(times))) < 0.1
