"""Эмулятор проходит круги калибровки по заданным результатам."""

import pytest

from neurotlon_bridge.__main__ import build_parser, main
from neurotlon_bridge.emulator import FAIL_KEY, EmulatedSource
from neurotlon_bridge.emulator_rounds import parse_script
from neurotlon_bridge.source import BlockRound, CalibrationProgress


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def make(script: str) -> tuple[EmulatedSource, Clock]:
    clock = Clock()
    source = EmulatedSource("darts", clock, rounds=parse_script(script))
    return source, clock


def circle(
    source: EmulatedSource, clock: Clock, number: int, verify: bool = False
) -> CalibrationProgress:
    source.start_blocks("attention", None, BlockRound(number, verify))
    running = source.calibration_status("eeg")
    assert running is not None and (running.status, running.verdict) == ("running", None)
    clock.now += 100
    status = source.calibration_status("eeg")
    assert status is not None
    return status


def test_the_owner_scenario_with_four_rounds() -> None:
    source, clock = make("0.52,0.66,0.74,0.71")
    seen = [
        circle(source, clock, 1),
        circle(source, clock, 2),
        circle(source, clock, 3),
        circle(source, clock, 4, verify=True),
    ]
    assert [s.verdict for s in seen] == ["weak", "weak", "candidate", "confirmed"]
    assert [s.auc for s in seen] == [0.52, 0.66, 0.74, 0.71]
    assert seen[-1].status == "done" and seen[-1].verify
    assert source.is_calibrated("eeg") and source.is_focused("eeg")
    assert source.eeg_task() == "attention"


def test_disturbed_and_link_rounds() -> None:
    source, clock = make("0.8,link,noise")
    assert circle(source, clock, 1).verdict == "candidate"
    link = circle(source, clock, 2, verify=True)
    assert (link.verdict, link.auc, link.verify) == ("link", None, True)
    noise = circle(source, clock, 2, verify=True)
    assert (noise.verdict, noise.verify, noise.fallback) == ("disturbed", True, True)
    assert circle(source, clock, 3, verify=True).verify is False  # кандидат забыт
    assert source.is_calibrated("eeg") is False or source.is_focused("eeg") is False


def test_the_last_entry_repeats_and_reset_starts_over() -> None:
    source, clock = make("0.5")
    assert circle(source, clock, 1).verdict == "weak"
    assert circle(source, clock, 2).verdict == "weak"
    assert source.is_calibrated("eeg") and not source.is_focused("eeg")
    source.reset()
    assert not source.is_calibrated("eeg")


def test_scripted_emulator_looks_like_sensors_to_the_launcher() -> None:
    source, clock = make("0.8")
    assert source.state("eeg") == "connected" and source.state("emg") == "connected"
    source.start_calibration("emg", "cycle")
    assert not source.is_calibrated("emg")
    clock.now += 100
    assert source.is_calibrated("emg") and not source.is_focused("emg")


def test_failure_key_leaves_a_round_without_verdict() -> None:
    source, clock = make("0.8")
    source.start_blocks("attention", None, BlockRound(1))
    source.set_keys({FAIL_KEY})
    clock.now += 100
    status = source.calibration_status("eeg")
    assert status is not None and (status.status, status.verdict) == ("failed", None)


def test_plain_emulator_confirms_in_two_rounds_and_stays_emulated() -> None:
    clock = Clock()
    source = EmulatedSource("darts", clock)
    assert circle(source, clock, 1).verdict == "candidate"
    assert circle(source, clock, 2, verify=True).verdict == "confirmed"
    assert source.state("eeg") == "emulated" and not source.is_calibrated("eeg")


@pytest.mark.parametrize("text", ["", "0.5,", "1.2", "fine", "nan"])
def test_bad_script(text: str) -> None:
    with pytest.raises(ValueError):
        parse_script(text)


def test_script_argument_needs_the_emulator(capsys: pytest.CaptureFixture[str]) -> None:
    args = build_parser().parse_args(["--profile", "darts", "--emulate", "--eeg-rounds", "0.8"])
    assert args.eeg_rounds == "0.8"
    assert main(["--profile", "darts", "--emulate", "--eeg-rounds", "fine"]) != 0
    assert "--eeg-rounds" in capsys.readouterr().err
