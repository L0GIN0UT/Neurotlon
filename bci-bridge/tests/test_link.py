"""Связь с датчиком ЭМГ: потери по номерам пакетов, доля доставки, плоский сигнал."""

import numpy as np
import pytest

from neurotlon_bridge.devices.base import PACKET_MODULUS
from neurotlon_bridge.devices.fakes import FakeClock
from neurotlon_bridge.processing.link import (
    EmgLink,
    FlatDetector,
    Gap,
    LinkConfig,
    LinkMonitor,
    PacketTracker,
    Samples,
    packet_step,
)

PACKET_S = 0.009


def step(prev: int | None, number: int, elapsed: float = 0.009) -> tuple[str, int]:
    found = packet_step(
        prev, number, modulus=PACKET_MODULUS["callibri"], elapsed_s=elapsed, packet_s=PACKET_S
    )
    return found.kind, found.lost


def test_first_and_consecutive_packets_lose_nothing() -> None:
    assert step(None, 17) == ("first", 0)
    assert step(17, 18) == ("next", 0)


def test_skipped_numbers_are_lost_packets() -> None:
    assert step(10, 14) == ("next", 3)


def test_counter_wraps_after_65500() -> None:
    assert PACKET_MODULUS["callibri"] == 65501
    assert step(65500, 0) == ("next", 0)
    assert step(65499, 2) == ("next", 3)


def test_repeated_and_late_packets_are_duplicates() -> None:
    assert step(100, 100) == ("duplicate", 0)
    assert step(100, 98) == ("duplicate", 0)


def test_counter_restart_is_a_reset_not_a_loss() -> None:
    assert step(30000, 0) == ("reset", 0)
    assert step(64000, 0) == ("reset", 0)  # вперёд на 1500 пакетов без паузы так не бывает
    assert step(30, 0, elapsed=2.5) == ("reset", 0)


def test_long_loss_with_a_matching_pause_is_counted() -> None:
    assert step(100, 1101, elapsed=9.0) == ("next", 1000)


def test_tracker_remembers_the_last_number_until_reset() -> None:
    tracker = PacketTracker(PACKET_MODULUS["callibri"])
    assert tracker.push(5, 0.0, PACKET_S).kind == "first"
    assert tracker.push(5, 0.0, PACKET_S).kind == "duplicate"
    assert tracker.push(8, 0.01, PACKET_S).lost == 2
    tracker.reset()
    assert tracker.push(0, 0.02, PACKET_S).kind == "first"


class Feed:
    """Пакеты в монитор: каждые 0,1 с одиннадцать пакетов, часть потеряна."""

    def __init__(self, monitor: LinkMonitor, clock: FakeClock) -> None:
        self.monitor = monitor
        self.clock = clock
        self.rng = np.random.default_rng(1)

    def run(self, seconds: float, share: float, burst_s: float = 0.1) -> list[str]:
        seen: list[str] = []
        carry = 0.0
        for _ in range(round(seconds / burst_s)):
            self.clock.advance(burst_s)
            total = round(burst_s / PACKET_S)
            carry += total * share
            got = int(carry)
            carry -= got
            self.monitor.add(got, total - got)
            seen.append(self.monitor.level)
        return seen


@pytest.fixture
def feed() -> Feed:
    clock = FakeClock()
    return Feed(LinkMonitor(LinkConfig(), clock), clock)


@pytest.mark.parametrize(("share", "level"), [(1.0, "ok"), (0.95, "ok"), (0.85, "poor")])
def test_monitor_level_by_delivery(feed: Feed, share: float, level: str) -> None:
    feed.run(8.0, share)
    assert feed.monitor.level == level
    assert feed.monitor.share == pytest.approx(share, abs=0.02)


def test_monitor_sees_half_of_the_packets_within_the_window_and_recovers(feed: Feed) -> None:
    feed.run(6.0, 1.0)
    feed.run(3.0, 0.52)
    assert feed.monitor.level == "bad"
    feed.run(8.0, 0.52)
    assert feed.monitor.share == pytest.approx(0.52, abs=0.02)
    levels = feed.run(8.0, 1.0)
    assert levels[-1] == "ok"
    assert feed.monitor.share == pytest.approx(1.0)


def test_monitor_hysteresis_does_not_flap_around_the_threshold(feed: Feed) -> None:
    feed.run(6.0, 0.78)
    levels = set()
    for _ in range(10):
        levels.update(feed.run(2.0, 0.81))
    assert levels == {"bad"}
    assert feed.run(8.0, 0.91)[-1] == "poor"
    assert feed.run(8.0, 0.96)[-1] == "ok"


def test_monitor_handles_bursty_arrival(feed: Feed) -> None:
    feed.run(10.0, 0.52, burst_s=1.0)
    assert feed.monitor.level == "bad"


def test_monitor_does_not_judge_a_handful_of_packets_and_keeps_level_in_silence(
    feed: Feed,
) -> None:
    feed.monitor.add(3, 7)
    assert feed.monitor.share is None
    assert str(feed.monitor.level) == "ok"
    feed.run(6.0, 0.5)
    feed.clock.advance(60)
    feed.monitor.refresh()
    assert feed.monitor.share is None and str(feed.monitor.level) == "bad"
    feed.monitor.reset()
    assert str(feed.monitor.level) == "ok"


def test_noise_is_not_flat() -> None:
    detector = FlatDetector(LinkConfig())
    rng = np.random.default_rng(0)
    for _ in range(300):
        detector.push(-10_000 + rng.normal(0, 3.0, 20), 1000)
    assert not detector.flat


@pytest.mark.parametrize("value", [-12604.1682, 0.0, 431.5])
def test_constant_signal_is_flat_and_recovers(value: float) -> None:
    detector = FlatDetector(LinkConfig())
    for _ in range(100):
        detector.push(np.full(20, value), 1000)
    assert detector.flat
    rng = np.random.default_rng(0)
    for _ in range(175):  # окно 1,5 с очищается, затем 2 с чистого сигнала снимают состояние
        detector.push(rng.normal(0, 5.0, 20), 1000)
    assert not detector.flat


def test_signal_mostly_at_the_limit_is_flat() -> None:
    detector = FlatDetector(LinkConfig())
    rng = np.random.default_rng(0)
    for _ in range(100):
        moving = -12400 + rng.normal(0, 50.0, 20)
        detector.push(np.where(rng.random(20) < 0.85, -12604.1682, moving), 1000)
    assert detector.flat and detector.std_uv > 1.0


def test_short_signal_is_not_judged() -> None:
    detector = FlatDetector(LinkConfig())
    detector.push(np.zeros(200), 1000)
    assert not detector.flat


def link(clock: FakeClock) -> EmgLink:
    return EmgLink(LinkConfig(), clock)


def marks(*numbers: int) -> list[tuple[int, int]]:
    return [(n, 9) for n in numbers]


def test_short_loss_is_filled_by_interpolation_keeping_the_time_scale() -> None:
    clock = FakeClock()
    data = np.concatenate([np.full(9, 0.0), np.full(9, 30.0)])
    pieces = link(clock).ingest(data, marks(1, 4), 0.0, 1000)
    assert len(pieces) == 1
    only = pieces[0]
    assert isinstance(only, Samples) and only.behind == 0
    assert only.data.size == 36
    assert np.all(np.diff(only.data[8:28]) > 0)


def test_long_loss_splits_the_batch_into_a_gap() -> None:
    clock = FakeClock()
    pieces = link(clock).ingest(np.arange(18.0), marks(1, 12), 0.0, 1000)
    assert [type(p) for p in pieces] == [Samples, Gap, Samples]
    first, gap, last = pieces
    assert isinstance(first, Samples) and isinstance(gap, Gap) and isinstance(last, Samples)
    assert gap.samples == 90 and first.behind == 99 and last.behind == 0


def test_duplicates_are_dropped() -> None:
    clock = FakeClock()
    source = link(clock)
    pieces = source.ingest(np.arange(27.0), marks(1, 1, 2), 0.0, 1000)
    assert isinstance(pieces[0], Samples) and pieces[0].data.size == 18


def test_batches_without_numbers_pass_through() -> None:
    pieces = link(FakeClock()).ingest(np.arange(20.0), None, 0.0, 1000)
    assert len(pieces) == 1 and isinstance(pieces[0], Samples)


def test_status_and_reason() -> None:
    clock = FakeClock()
    source = link(clock)
    rng = np.random.default_rng(0)
    number = 0
    for _ in range(600):
        clock.advance(0.018)
        source.ingest(rng.normal(0, 5.0, 9), marks(number), clock(), 1000)
        number += 2
    status = source.status()
    assert status.quality == "bad"
    assert status.delivery == pytest.approx(0.5, abs=0.01)
    assert source.blocked_reason() == "Плохая связь с датчиком ЭМГ: доходит 50 %"
    source.reset()
    assert source.status().quality == "ok" and source.blocked_reason() is None


def test_warning_only_when_blocking_is_switched_off() -> None:
    clock = FakeClock()
    source = EmgLink(LinkConfig(block_on_bad=False), clock)
    for _ in range(200):
        clock.advance(0.05)
        source.ingest(np.zeros(180), marks(*range(0, 20)), clock(), 1000)
    assert source.status().quality == "flat"
    assert source.blocked_reason() is None


@pytest.mark.parametrize(
    "kwargs",
    [{"window_s": 0}, {"bad_share": 0.95}, {"warn_share": 1.5}, {"max_fill_packets": -1}],
)
def test_config_bounds(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        LinkConfig(**kwargs)  # type: ignore[arg-type]
