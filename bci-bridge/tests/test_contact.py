"""Посадка электродов по самому сигналу: чистые функции и монитор с гистерезисом (синтетика)."""

import numpy as np
import pytest
from numpy.typing import NDArray

from neurotlon_bridge.devices.fakes import FakeClock
from neurotlon_bridge.processing.contact import (
    ContactConfig,
    ContactMonitor,
    ElectrodeMetrics,
    assess,
    grade,
    measure,
)
from neurotlon_contracts.electrodes import NO_DATA, Electrode

FS = 250.0
CFG = ContactConfig()
N = int(FS * CFG.window_s)


def channel(
    *,
    offset_v: float = 0.30,
    drift_v_s: float = 0.0,
    eeg_uv: float = 7.0,
    mains_uv: float = 3.0,
    seed: int = 1,
    n: int = N,
) -> NDArray[np.float64]:
    """Один канал в вольтах: смещение, дрейф, шум "ЭЭГ" (RMS) и сеть 50 Гц (RMS)."""
    rng = np.random.default_rng(seed)
    t = np.arange(n) / FS
    noise = np.zeros(n)
    for hz in (4.0, 6.5, 10.0, 17.0, 23.0):
        noise += np.sin(2 * np.pi * hz * t + rng.uniform(0, 2 * np.pi))
    noise *= eeg_uv / np.sqrt(np.mean(noise**2)) if eeg_uv else 0.0
    mains = mains_uv * np.sqrt(2) * np.sin(2 * np.pi * 50.0 * t + 0.3)
    hiss = rng.normal(0, 0.05, n) * bool(eeg_uv)
    volts: NDArray[np.float64] = offset_v + drift_v_s * t + (noise + mains + hiss) * 1e-6
    return volts


def window(*columns: NDArray[np.float64]) -> NDArray[np.float64]:
    return np.column_stack(columns)


def good_window(**changes: NDArray[np.float64]) -> NDArray[np.float64]:
    columns = {name: channel(seed=i) for i, name in enumerate(("O1", "O2", "T3", "T4"))}
    columns.update(changes)
    return window(*columns.values())


def graded(volts: NDArray[np.float64]) -> dict[str, tuple[str, str | None]]:
    return {e.name: (e.quality, e.reason) for e in assess(volts, FS, CFG)}


def test_measure_separates_mains_from_the_filtered_signal() -> None:
    m = measure(good_window(O2=channel(mains_uv=160, eeg_uv=7)), FS, CFG)[1]
    assert m.mains_uv == pytest.approx(160, rel=0.05)
    assert m.band_uv == pytest.approx(7, rel=0.15)
    assert m.offset_v == pytest.approx(0.30, abs=0.001)
    assert m.rail_share == 0.0


def test_offset_drift_is_not_taken_for_signal() -> None:
    m = measure(good_window(O1=channel(drift_v_s=0.0006)), FS, CFG)[0]
    assert m.band_uv == pytest.approx(7, rel=0.2)
    assert m.mains_uv == pytest.approx(3, rel=0.2)


def test_a_clean_signal_is_good_on_every_electrode() -> None:
    assert graded(good_window()) == {n: ("good", None) for n in ("O1", "O2", "T3", "T4")}


@pytest.mark.parametrize(
    ("column", "expected"),
    [
        (channel(mains_uv=60), ("unstable", "mains")),
        (channel(mains_uv=300), ("bad", "mains")),
        (channel(eeg_uv=70), ("unstable", "noise")),
        (channel(eeg_uv=400), ("bad", "noise")),
        (channel(offset_v=0.38), ("unstable", "offset")),
        (channel(offset_v=-0.38), ("unstable", "offset")),
        (channel(offset_v=0.395), ("bad", "offset")),
        (np.full(N, 0.4), ("bad", "rail")),
        (np.full(N, -0.4), ("bad", "rail")),
        (np.full(N, 0.21), ("bad", "flat")),
        (np.zeros(N), ("bad", "flat")),
    ],
)
def test_one_failing_electrode_is_graded_alone(
    column: NDArray[np.float64], expected: tuple[str, str]
) -> None:
    result = graded(good_window(T4=column))
    assert result["T4"] == expected
    assert result["O1"] == ("good", None)


def test_a_few_samples_on_the_rail_are_enough_for_saturation() -> None:
    column = channel()
    column[:20] = 0.4  # 4 % окна
    assert graded(good_window(O2=column))["O2"] == ("bad", "rail")


def test_grade_takes_the_worst_reason_first() -> None:
    metrics = ElectrodeMetrics(offset_v=0.38, rail_share=0.0, raw_uv=100, mains_uv=400, band_uv=60)
    assert grade(metrics, CFG) == ("bad", "mains")


def test_not_finite_samples_are_no_signal() -> None:
    column = channel()
    column[10] = np.nan
    assert graded(good_window(O1=column))["O1"] == ("bad", "flat")


@pytest.mark.parametrize(
    "changes",
    [
        {"mains_warn_uv": 200.0},  # выше порога «плохо»
        {"offset_warn_v": 0.0},
        {"window_s": 0.1},
        {"worse_count": 0},
        {"band_high_hz": 1.0},
        {"mains_bad_uv": float("nan")},
    ],
)
def test_config_rejects_nonsense(changes: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        ContactConfig(**changes)  # type: ignore[arg-type]


# --- монитор ---


class Feed:
    def __init__(self) -> None:
        self.clock = FakeClock()
        self.monitor = ContactMonitor(FS, CFG, self.clock)

    def run(self, seconds: float, o2_mains: float = 3.0) -> tuple[Electrode, ...]:
        """Подавать пачки по 0,1 с и читать оценку, как это делает мост."""
        step = int(FS * 0.1)
        volts = good_window(O2=channel(mains_uv=o2_mains, seed=1))
        out = self.monitor.read()
        for i in range(round(seconds / 0.1)):
            start = (i * step) % (N - step + 1)
            self.clock.advance(0.1)
            self.monitor.push(volts[start : start + step])
            out = self.monitor.read()
        return out


def quality(electrodes: tuple[Electrode, ...], name: str) -> str:
    return next(e.quality for e in electrodes if e.name == name)


def test_monitor_has_no_data_before_a_full_window() -> None:
    feed = Feed()
    assert feed.monitor.read() == NO_DATA
    assert feed.run(1.0) == NO_DATA


def test_monitor_grades_once_the_window_is_full() -> None:
    feed = Feed()
    assert [e.quality for e in feed.run(2.5)] == ["good"] * 4


def test_monitor_needs_two_evaluations_to_show_a_worse_contact() -> None:
    feed = Feed()
    feed.run(4.0)
    bad = good_window(O2=channel(mains_uv=400))
    feed.clock.advance(CFG.step_s)
    feed.monitor.push(bad)
    assert quality(feed.monitor.read(), "O2") == "good"  # одна оценка ничего не меняет
    feed.clock.advance(CFG.step_s)
    feed.monitor.push(bad)
    assert quality(feed.monitor.read(), "O2") == "bad"


def test_monitor_worsens_quickly_and_improves_slowly() -> None:
    feed = Feed()
    feed.run(4.0)
    assert quality(feed.run(4.0, o2_mains=400), "O2") == "bad"
    # окно 2 с ещё содержит помеху, затем четыре оценки подряд
    assert quality(feed.run(2.5), "O2") != "good"
    assert quality(feed.run(4.0), "O2") == "good"


def test_monitor_forgets_everything_when_the_data_stops() -> None:
    feed = Feed()
    feed.run(4.0)
    feed.clock.advance(CFG.stale_s + 0.1)
    assert feed.monitor.read() == NO_DATA
    assert feed.run(1.0) == NO_DATA  # окно набирается заново


def test_monitor_reset_returns_to_no_data() -> None:
    feed = Feed()
    feed.run(4.0)
    feed.monitor.reset()
    assert feed.monitor.read() == NO_DATA


def test_monitor_ignores_batches_of_the_wrong_shape() -> None:
    feed = Feed()
    feed.monitor.push(np.zeros((100, 1)))
    feed.monitor.push(np.zeros(100))
    assert feed.monitor.read() == NO_DATA


def test_monitor_keeps_the_last_numbers_for_the_recording() -> None:
    feed = Feed()
    assert feed.monitor.metrics() is None
    feed.run(3.0, o2_mains=300)
    metrics = feed.monitor.metrics()
    assert metrics is not None
    assert metrics["O2"].mains_uv > 200
