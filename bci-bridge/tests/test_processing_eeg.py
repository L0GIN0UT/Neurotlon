"""`EegProcessor`: калибровка по часам отсчётов, значение в игре, закрытые глаза, задержка."""

import numpy as np
import pytest

from neurotlon_bridge.devices.fakes import EEG_FS as FS
from neurotlon_bridge.devices.fakes import FakeClock, synthetic_eeg_uv
from neurotlon_bridge.processing.eeg import EegProcessor
from neurotlon_bridge.processing.eyes import EyesConfig, EyesScale
from neurotlon_bridge.processing.trace import TraceRow
from neurotlon_contracts.eeg_blocks import BLOCK_S, PREP_S

CHUNK_S = 0.04
SLOT_S = PREP_S + BLOCK_S
STEP_S = 4 * SLOT_S


class Rig:
    def __init__(self, cfg: EyesConfig | None = None, trace: object = None) -> None:
        self.clock = FakeClock(100.0)
        self.proc = EegProcessor(cfg or EyesConfig(), FS, self.clock, trace)  # type: ignore[arg-type]
        self.sent = 0

    def feed(self, seconds: float, closed: bool, **kwargs: float) -> None:
        chunk = round(CHUNK_S * FS)
        for _ in range(round(seconds / CHUNK_S)):
            data = synthetic_eeg_uv(CHUNK_S, closed, start=self.sent, **kwargs)  # type: ignore[arg-type]
            self.sent += chunk
            self.clock.advance(CHUNK_S)
            self.proc.push(data)

    def calibrate(self, closed_uv: float = 12.0, **kwargs: float) -> None:
        self.proc.start_calibration()
        for closed in (False, True, False, True):
            # человек закрывает глаза во время подготовки
            self.feed(SLOT_S, closed, alpha_uv=closed_uv if closed else 3.0, **kwargs)


class Rows:
    def __init__(self) -> None:
        self.rows: list[TraceRow] = []

    def write(self, row: TraceRow) -> None:
        self.rows.append(row)


def test_without_calibration_there_is_no_value() -> None:
    rig = Rig()
    rig.feed(2, True)
    assert rig.proc.reading().reason == "not_calibrated"
    assert rig.proc.status() is None


def test_progress_reports_blocks_preparation_and_phases() -> None:
    rig = Rig()
    rig.proc.start_calibration()
    rig.feed(1, False)
    first = rig.proc.status()
    assert first is not None and first.status == "running"
    assert (first.segment, first.phase) == (1, "open")
    assert first.prep_left_s == pytest.approx(2.0, abs=0.1)
    assert first.phase_left_s == BLOCK_S
    rig.feed(SLOT_S + PREP_S, True)  # 4 с после начала второго блока
    second = rig.proc.status()
    assert second is not None and (second.segment, second.phase) == (2, "closed")
    assert second.prep_left_s is None
    assert second.phase_left_s == pytest.approx(BLOCK_S - 1, abs=0.1)


def test_good_calibration_gives_zero_open_and_one_closed() -> None:
    rig = Rig()
    rig.calibrate()
    status = rig.proc.status()
    assert status is not None and (status.status, status.fallback) == ("done", False)
    assert rig.proc.calibrated and rig.proc.focused
    rig.feed(3, False)
    opened = rig.proc.reading()
    assert opened.valid and opened.value < 0.2 and opened.eyes_closed is False
    rig.feed(3, True)
    closed = rig.proc.reading()
    assert closed.valid and closed.value > 0.8 and closed.eyes_closed is True


def test_reaction_to_opening_the_eyes_is_within_a_second() -> None:
    rig = Rig()
    rig.calibrate()
    rig.feed(5, True)
    assert rig.proc.reading().eyes_closed is True
    waited = 0.0
    while rig.proc.reading().eyes_closed:
        rig.feed(CHUNK_S, False)
        waited += CHUNK_S
        assert waited < 2.0
    assert waited <= 1.05  # на записях живого человека 0,5…0,7 с


def test_no_difference_offers_the_simplified_scale() -> None:
    rig = Rig()
    rig.calibrate(closed_uv=3.0)
    status = rig.proc.status()
    assert status is not None and (status.status, status.fallback) == ("failed", True)
    assert status.reason is not None and "нет разницы" in status.reason
    assert rig.proc.calibrated and not rig.proc.focused
    scale = rig.proc.export_scale()
    assert scale is not None and scale.high - scale.low == pytest.approx(0.5)


def test_noise_everywhere_leaves_no_scale() -> None:
    rig = Rig()
    rig.calibrate(noise_uv=300.0)
    status = rig.proc.status()
    assert status is not None and (status.status, status.fallback) == ("failed", False)
    assert status.reason is not None and "помех" in status.reason
    assert not rig.proc.calibrated


def test_lost_data_is_blamed_on_the_link_and_the_clock_keeps_going() -> None:
    rig = Rig()
    rig.proc.start_calibration()
    rig.feed(SLOT_S, False)
    for _ in range(3):
        rig.clock.advance(SLOT_S)
        rig.proc.gap(round(SLOT_S * FS))
    status = rig.proc.status()
    assert status is not None and status.status == "failed"
    assert status.reason is not None and "связь" in status.reason


def test_artifact_keeps_the_value_but_marks_it_invalid() -> None:
    rig = Rig()
    rig.calibrate()
    rig.feed(2, True)
    rig.feed(0.4, True, noise_uv=300.0)
    reading = rig.proc.reading()
    assert (reading.valid, reading.reason, reading.eyes_closed) == (False, "artifact", None)


def test_after_a_pause_the_window_is_collected_again() -> None:
    rig = Rig()
    rig.calibrate()
    rig.clock.advance(5)
    rig.feed(0.4, True)
    assert rig.proc.reading().reason == "stale"
    rig.feed(2, True)
    assert rig.proc.reading().valid


def test_new_calibration_and_reset_forget_the_scale() -> None:
    rig = Rig()
    rig.calibrate()
    rig.proc.start_calibration()
    assert not rig.proc.calibrated
    rig.proc.reset()
    assert rig.proc.status() is None and not rig.proc.calibrated


def test_abort_fails_only_a_running_step() -> None:
    rig = Rig()
    rig.proc.abort("датчик отключён")
    assert rig.proc.status() is None
    rig.proc.start_calibration()
    rig.proc.abort("датчик отключён")
    status = rig.proc.status()
    assert status is not None and (status.status, status.reason) == ("failed", "датчик отключён")


def test_scale_restores() -> None:
    rig = Rig()
    rig.proc.restore_scale(EyesScale(0.9, 2.0, True))
    assert rig.proc.calibrated and rig.proc.focused
    rig.feed(2, True)
    assert rig.proc.reading().valid


def test_another_sampling_rate_keeps_the_scale_and_collects_the_window_again() -> None:
    rig = Rig()
    rig.calibrate()
    rig.proc.set_fs(250.0)
    assert rig.proc.calibrated and rig.proc.reading().reason == "stale"
    with pytest.raises(ValueError):
        rig.proc.set_fs(60.0)


def test_marks_and_trace_describe_the_calibration() -> None:
    rows = Rows()
    rig = Rig(trace=rows)
    rig.calibrate()
    marks = rig.proc.drain_marks()
    names = [m.name for m in marks]
    assert names.count("block_start") == names.count("block_end") == 4
    assert names.count("block_summary") == 4 and names[-1] == "blocks_result"
    assert marks[-1].numbers["auc"] > 0.9
    assert rig.proc.drain_marks() == []
    assert {row.phase for row in rows.rows} == {"blocks"}
    assert {"prep1", "open1", "closed2"} <= {row.label for row in rows.rows}
    rig.feed(1, True)
    assert rows.rows[-1].phase == "live" and rows.rows[-1].closed
    assert np.isfinite(rows.rows[-1].s)
