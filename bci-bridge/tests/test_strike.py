"""Сила удара: окно по номерам точек, синтетический ЭМГ, отмена, мост по сокету."""

import json
import socket
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from neurotlon_bridge import scripted
from neurotlon_bridge.emulator import EmulatedSource
from neurotlon_bridge.processing.burst import BurstConfig, BurstDetector
from neurotlon_bridge.processing.emg import EmgConfig, EmgProcessor
from neurotlon_bridge.server import BridgeServer, BridgeThread
from neurotlon_bridge.source import BurstEvent, StrikeEvent

STEP_MS = 20.0
WINDOW_PTS = 15  # 300 мс
WEAK_SIGMA = 43.0
REST_SIGMA = 3.0
STRONG_SIGMA = 100.0


class Rig:
    """Канал ЭМГ на белом шуме: сигма задаёт силу мышцы; калибровка шагом `cycle`."""

    def __init__(self, fs: int, seed: int = 0) -> None:
        self.fs = fs
        self.proc = EmgProcessor(EmgConfig(fs_nominal=fs, settle_s=0.0, transition_s=0.5), fs)
        self.rng = np.random.default_rng(seed)
        self.t = 0.0

    def feed(self, seconds: float, sigma: float, chunk: int | None = None) -> None:
        total = round(seconds * self.fs)
        done = 0
        while done < total:
            n = min(chunk or self.fs // 50, total - done)
            self.t += n / self.fs
            self.proc.push(self.rng.normal(0.0, sigma, n), self.t)
            done += n
        self.proc.update(self.t)

    def calibrate(self) -> None:
        self.proc.start_calibration("cycle", self.t)
        for sigma in (REST_SIGMA, STRONG_SIGMA) * 2:
            self.feed(5.0, sigma)
        self.feed(0.1, REST_SIGMA)
        status = self.proc.calibration_status()
        assert status is not None and status.status == "done"

    def calm(self, seconds: float = 1.5) -> None:
        self.feed(seconds, REST_SIGMA)


def calm_then(levels: list[float], cfg: BurstConfig | None = None) -> BurstDetector:
    detector = BurstDetector(cfg or BurstConfig(), STEP_MS)
    detector.push([0.0] * 40)
    detector.push(levels)
    return detector


def test_strike_is_the_peak_of_the_window_after_the_burst() -> None:
    detector = BurstDetector(BurstConfig(), STEP_MS)
    detector.push([0.0] * 40)
    (hit,) = detector.push([0.6, 0.6, 0.6])
    assert detector.take_strikes() == []
    detector.push([0.7] * (WINDOW_PTS - 1))
    assert detector.take_strikes() == []  # окно ещё не закрыто
    detector.push([0.9])
    (strike,) = detector.take_strikes()
    assert (strike.burst_index, strike.index) == (hit.index, hit.index + WINDOW_PTS)
    assert strike.force == pytest.approx(0.9)
    assert detector.take_strikes() == []


def test_points_after_the_window_do_not_change_the_force() -> None:
    detector = calm_then([0.6] * (3 + WINDOW_PTS) + [1.0] * 10)
    (strike,) = detector.take_strikes()
    assert strike.force == pytest.approx(0.6)


def test_peak_includes_the_confirming_points() -> None:
    detector = calm_then([0.95, 0.9, 0.55] + [0.5] * WINDOW_PTS)
    (strike,) = detector.take_strikes()
    assert strike.force == pytest.approx(0.95)


@pytest.mark.parametrize("action", ["skip", "reset", "cancel_strike"])
def test_open_window_is_cancelled(action: str) -> None:
    detector = calm_then([0.8] * 5)
    if action == "skip":
        detector.skip(0)
    else:
        getattr(detector, action)()
    detector.push([0.8] * 40)
    assert detector.take_strikes() == []


def test_window_longer_than_the_pause_still_gives_one_strike_per_burst() -> None:
    cfg = BurstConfig(strike_window_ms=2000, min_interval_ms=0)
    detector = calm_then([0.7] * 5 + [0.0] * 40 + [0.9] * 5, cfg)
    detector.push([0.0] * 110)
    first, second = detector.take_strikes()
    assert first.burst_index < second.burst_index
    assert second.force == pytest.approx(0.9)


def test_strike_window_must_be_positive() -> None:
    with pytest.raises(ValueError):
        BurstConfig(strike_window_ms=0)


# --- EmgProcessor ---


def contraction(sigma: float, chunk: int | None = None, fs: int = 1000) -> Rig:
    rig = Rig(fs, seed=3)
    rig.calibrate()
    rig.calm()
    rig.feed(1.0, sigma, chunk=chunk)
    rig.calm(0.8)
    return rig


def events_of(rig: Rig) -> tuple[list[BurstEvent], list[StrikeEvent]]:
    strikes = rig.proc.drain_strikes()
    return rig.proc.drain_bursts(), strikes


@pytest.mark.parametrize("fs", [500, 1000])
def test_strong_and_weak_contractions_differ_in_force(fs: int) -> None:
    (_, strong), (_, weak) = (
        events_of(contraction(STRONG_SIGMA, fs=fs)),
        events_of(contraction(WEAK_SIGMA, fs=fs)),
    )
    assert len(strong) == len(weak) == 1
    assert strong[0].force > 0.9
    assert 0.3 <= weak[0].force < 0.5


def test_strike_belongs_to_its_burst_and_comes_300_ms_later() -> None:
    bursts, strikes = events_of(contraction(STRONG_SIGMA))
    assert [s.key for s in strikes] == [b.key for b in bursts]
    assert strikes[0].t_s - bursts[0].t_s == pytest.approx(0.3, abs=0.02)


@pytest.mark.parametrize("chunk", [7, 33, 100, 500, 2000])
def test_force_does_not_depend_on_batch_size(chunk: int) -> None:
    reference = events_of(contraction(STRONG_SIGMA, chunk=20))[1][0]
    bursts, strikes = events_of(contraction(STRONG_SIGMA, chunk=chunk))
    assert len(bursts) == len(strikes) == 1
    assert strikes[0].force == pytest.approx(reference.force, abs=0.02)
    assert strikes[0].t_s - bursts[0].t_s == pytest.approx(0.3, abs=0.02)


def edge() -> Rig:
    """Сокращение началось, `burst` есть, окно силы ещё открыто."""
    rig = Rig(1000, seed=4)
    rig.calibrate()
    rig.calm()
    rig.feed(0.3, STRONG_SIGMA)
    assert len(rig.proc.drain_bursts()) == 1
    assert rig.proc.drain_strikes() == []
    return rig


@pytest.mark.parametrize("action", ["reset", "reset_stream", "contact", "calibrate", "set_fs"])
def test_no_strike_after_reset_loss_or_calibration(action: str) -> None:
    rig = edge()
    if action == "contact":
        rig.proc.set_contact(False)
        rig.proc.set_contact(True)
    elif action == "calibrate":
        rig.proc.start_calibration("cycle", rig.t)
    elif action == "set_fs":
        rig.proc.set_fs(500)
    else:
        getattr(rig.proc, action)()
    rig.feed(1.0, STRONG_SIGMA)
    assert rig.proc.drain_strikes() == []


@pytest.mark.parametrize("tick", [True, False])
def test_no_strike_across_a_pause_in_the_data(tick: bool) -> None:
    rig = edge()
    rig.t += 1.0
    if tick:
        rig.proc.update(rig.t)
    rig.feed(0.5, STRONG_SIGMA)
    assert rig.proc.drain_strikes() == []


def test_no_strike_without_calibration() -> None:
    rig = Rig(1000)
    rig.calm()
    rig.feed(1.0, STRONG_SIGMA)
    rig.feed(0.5, REST_SIGMA)
    assert rig.proc.drain_strikes() == []


# --- эмулятор и сценарий ---


class FakeClock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def hold(src: EmulatedSource, clock: FakeClock, keys: set[str], seconds: float) -> None:
    src.set_keys(keys)
    for _ in range(round(seconds / 0.02)):
        clock.now += 0.02
        src.tick(0.02)


@pytest.mark.parametrize(
    ("key", "low", "high"), [("emg", 0.9, 1.0), ("emg_mid", 0.66, 0.71), ("emg_weak", 0.3, 0.39)]
)
def test_emulator_gives_forces_of_different_strength(key: str, low: float, high: float) -> None:
    clock = FakeClock()
    src = EmulatedSource("darts", clock)
    hold(src, clock, set(), 1.0)
    hold(src, clock, {key}, 0.8)
    (strike,) = src.drain_strikes("emg")
    (burst,) = src.drain_bursts("emg")
    assert strike.key == burst.key
    assert low <= strike.force <= high


@pytest.mark.parametrize("action", ["reset", "calibrate"])
def test_emulator_cancels_the_open_window(action: str) -> None:
    clock = FakeClock()
    src = EmulatedSource("darts", clock)
    hold(src, clock, set(), 1.0)
    hold(src, clock, {"emg"}, 0.24)
    assert src.drain_bursts("emg")
    if action == "reset":
        src.reset()
    else:
        src.start_calibration("emg", "cycle")
    hold(src, clock, {"emg"}, 1.0)
    assert src.drain_strikes("emg") == []


def default_reach_force() -> float:
    """Порог долёта по умолчанию из контракта: эмулятор даёт силы по обе стороны от него."""
    path = Path(__file__).parents[2] / "shared" / "game-launch.schema.json"
    schema = json.loads(path.read_text(encoding="utf-8"))
    return float(schema["$defs"]["ReachForce"]["default"])


@pytest.mark.parametrize(
    ("profile", "signals"),
    [("darts", None), ("football", ("emg_left", "emg_right")), ("football", ("emg",))],
)
def test_scripted_input_gives_weak_and_strong_strikes(
    profile: str, signals: tuple[str, ...] | None
) -> None:
    clock = FakeClock()
    src = EmulatedSource(profile, clock, signals=signals)
    muscles = [s for s in src.signals() if s != "eeg"]
    forces: dict[str, list[float]] = {s: [] for s in muscles}
    bursts = dict.fromkeys(muscles, 0)
    for i in range(round(2 * scripted.CYCLE_S / scripted.TICK_S)):
        src.set_keys(scripted.keys_at(profile, i * scripted.TICK_S, signals))
        clock.now += scripted.TICK_S
        src.tick(scripted.TICK_S)
        for name in muscles:
            forces[name] += [s.force for s in src.drain_strikes(name)]
            bursts[name] += len(src.drain_bursts(name))
    for name in muscles:
        assert len(forces[name]) == bursts[name] >= 7
        assert min(forces[name]) < default_reach_force() and max(forces[name]) > 0.9


# --- мост по сокету ---


def read_messages(sock_file: Any, until: str) -> list[dict[str, Any]]:
    seen: list[dict[str, Any]] = []
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        message = json.loads(sock_file.readline())
        if message["type"] in ("burst", "strike"):
            seen.append(message)
            if message["type"] == until:
                return seen
    raise AssertionError(f"нет сообщения {until}: {seen}")


def test_server_sends_strike_with_the_seq_of_its_burst() -> None:
    src = EmulatedSource("darts", time.monotonic)
    server = BridgeServer(src, port=0)
    thread = BridgeThread(server)
    thread.start()
    try:
        with socket.create_connection(("127.0.0.1", server.port), timeout=5.0) as sock:
            lines = sock.makefile("rb")
            hello = json.loads(lines.readline())
            assert "strike" in hello["features"]
            clock = [0.0]

            def drive(keys: set[str], seconds: float) -> None:
                src.set_keys(keys)
                for _ in range(round(seconds / 0.02)):
                    clock[0] += 0.02
                    src.tick(0.02)

            for number, key in enumerate(("emg", "emg_weak"), start=1):
                drive(set(), 1.5)
                drive({key}, 0.8)  # burst и strike готовы в одной пачке
                burst, strike = read_messages(lines, "strike")
                assert (burst["type"], burst["seq"]) == ("burst", number)
                assert (strike["signal"], strike["seq"]) == ("emg", number)
                assert strike["t_ms"] >= burst["t_ms"]
                assert 0.0 <= strike["force"] <= 1.0
    finally:
        thread.stop()


class Queued(EmulatedSource):
    """Эмулятор, чьи события резкого сокращения задаёт тест; `reset` очередь не чистит."""

    def __init__(self) -> None:
        super().__init__("darts", time.monotonic)
        self.bursts: list[BurstEvent] = []
        self.strikes: list[StrikeEvent] = []

    def drain_bursts(self, signal: str) -> list[BurstEvent]:
        if signal != "emg":
            return []
        out, self.bursts = self.bursts, []
        return out

    def drain_strikes(self, signal: str) -> list[StrikeEvent]:
        if signal != "emg":
            return []
        out, self.strikes = self.strikes, []
        return out


@contextmanager
def connected(source: Queued) -> Iterator[tuple[socket.socket, Any]]:
    thread = BridgeThread(server := BridgeServer(source, port=0))
    thread.start()
    try:
        with socket.create_connection(("127.0.0.1", server.port), timeout=5.0) as sock:
            lines = sock.makefile("rb")
            assert json.loads(lines.readline())["type"] == "hello"
            yield sock, lines
    finally:
        thread.stop()


def test_new_client_gets_no_strike_without_its_own_burst() -> None:
    source = Queued()
    source.bursts = [BurstEvent(time.monotonic(), 0.5, key=7)]  # до подключения
    with connected(source) as (_, lines):
        source.strikes = [StrikeEvent(time.monotonic(), 0.9, key=7)]  # окно закрылось после
        time.sleep(0.2)
        source.bursts = [BurstEvent(time.monotonic(), 0.5, key=8)]
        time.sleep(0.2)
        source.strikes = [StrikeEvent(time.monotonic(), 0.6, key=8)]
        burst, strike = read_messages(lines, "strike")
        assert (burst["type"], burst["seq"]) == ("burst", 1)
        assert (strike["seq"], strike["force"]) == (1, 0.6)


def test_reset_forgets_bursts_waiting_for_a_strike() -> None:
    source = Queued()
    with connected(source) as (sock, lines):
        source.bursts = [BurstEvent(time.monotonic(), 0.5, key=1)]
        (first,) = read_messages(lines, "burst")
        sock.sendall(b'{"type":"reset"}\n')
        time.sleep(0.2)
        source.strikes = [StrikeEvent(time.monotonic(), 0.9, key=1)]
        time.sleep(0.2)
        source.bursts = [BurstEvent(time.monotonic(), 0.5, key=2)]
        (second,) = read_messages(lines, "burst")  # strike прежнего сокращения не пришёл
        assert (first["seq"], second["seq"]) == (1, 2)


# --- доступность: рывок от 0,3 личного максимума ---


def test_weak_jerk_of_a_third_of_the_maximum_gives_burst_and_strike() -> None:
    detector = BurstDetector(BurstConfig(), STEP_MS)
    detector.push([0.02] * 40)
    hits = detector.push([0.12] + [0.33] * 25 + [0.02] * 30)
    (strike,) = detector.take_strikes()
    assert len(hits) == 1
    assert strike.force == pytest.approx(0.33)


def test_jerk_below_the_threshold_gives_nothing() -> None:
    detector = BurstDetector(BurstConfig(), STEP_MS)
    detector.push([0.02] * 40)
    assert detector.push([0.12] + [0.22] * 25 + [0.02] * 30) == []
    assert detector.take_strikes() == []


def test_default_thresholds_are_consistent() -> None:
    cfg = BurstConfig()
    assert (cfg.fire_level, cfg.min_rise, cfg.arm_level, cfg.release_level) == (
        0.3,
        0.22,
        0.15,
        0.15,
    )
    assert cfg.arm_level < cfg.fire_level and cfg.release_level < cfg.fire_level
    assert (cfg.confirm_points, cfg.min_interval_ms) == (3, 400.0)


def test_weak_sharp_contraction_on_synthetic_emg() -> None:
    bursts, strikes = events_of(contraction(36.0))
    assert len(bursts) == len(strikes) == 1
    assert strikes[0].force == pytest.approx(0.36, abs=0.06)


def test_contraction_far_below_the_threshold_gives_nothing() -> None:
    assert events_of(contraction(22.0)) == ([], [])


@pytest.mark.parametrize("seed", range(5))
@pytest.mark.parametrize(
    ("fs", "ratio"), [(1000, 2.0), (1000, 2.5), (1000, 35.0), (500, 3.0), (500, 35.0)]
)
def test_a_minute_of_rest_noise_after_calibration_gives_no_burst(
    fs: int, ratio: float, seed: int
) -> None:
    """Шум покоя при максимуме в `ratio` раз выше него; 2,0 — предел `calib_min_ratio`.
    На 500 Гц при отношении около 2 редкие ложные рывки возможны (см. README)."""
    rig = Rig(fs, seed=seed)
    rig.calibrate()
    rest = rig.proc.rest
    assert rest is not None
    rig.proc.restore_calibration(rest, ratio * rest)
    rig.feed(60.0, REST_SIGMA, chunk=fs // 5)
    assert rig.proc.drain_bursts() == []
