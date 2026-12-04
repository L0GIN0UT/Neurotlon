"""Шаг `blocks` и проба на уровне протокола, сервера, клиента и эмулятора."""

import asyncio
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from neurotlon_bridge import protocol
from neurotlon_bridge.client import BridgeClient
from neurotlon_bridge.emulator import FAIL_KEY, EmulatedSource
from neurotlon_bridge.server import BridgeServer, BridgeThread, features_for
from neurotlon_bridge.source import (
    BlockRound,
    CalibrationRefused,
    CalibrationStep,
    EegMethod,
    Segment,
    TrialResult,
    steps_for,
)
from neurotlon_contracts.eeg_blocks import DotSpeed, EegTask

SCHEMA = json.loads(
    (Path(__file__).resolve().parents[2] / "shared" / "bridge-protocol.schema.json").read_text(
        encoding="utf-8"
    )
)


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


# --- протокол ---


@pytest.mark.parametrize(
    "message",
    [
        protocol.Calibrate("eeg", "blocks"),
        protocol.Calibrate("eeg", "blocks", task="count"),
        protocol.Calibration("eeg", "blocks", "running", 0.1, None, 1, "rest", 15.0, 2.5),
        protocol.Calibration("eeg", "blocks", "running", 0.4, None, 2, "task", 7.0),
        protocol.Calibration("eeg", "blocks", "failed", reason="помехи", fallback=True),
        protocol.Trial("eeg", "start"),
        protocol.Trial("eeg", "end"),
        protocol.Trial("eeg", "applied"),
        protocol.Trial("eeg", "kept", "проба короче 30 с"),
        protocol.Hello(
            (("eeg", "connected"),),
            features=("eeg_blocks", "eeg_trial"),
            eeg_task="count",
            focused=("eeg",),
        ),
    ],
)
def test_roundtrip_matches_the_schema(message: protocol.Message) -> None:
    Draft202012Validator(SCHEMA).validate(protocol.to_dict(message))
    assert protocol.decode(protocol.encode(message)) == message


def test_unity_style_empty_fields_are_ignored() -> None:
    line = '{"type":"calibrate","signal":"eeg","step":"blocks","task":"","duration_s":0}'
    assert protocol.decode(line) == protocol.Calibrate("eeg", "blocks")
    line = '{"type":"calibrate","signal":"emg","step":"rest","task":"gaze"}'
    assert protocol.decode(line) == protocol.Calibrate("emg", "rest")
    line = '{"type":"trial","signal":"eeg","event":"end","reason":""}'
    assert protocol.decode(line) == protocol.Trial("eeg", "end")


@pytest.mark.parametrize(
    "line",
    [
        '{"type":"calibrate","signal":"eeg","step":"blocks","task":"gaze"}',
        '{"type":"trial","signal":"emg","event":"start"}',
        '{"type":"trial","signal":"eeg","event":"stop"}',
        '{"type":"trial","signal":"eeg"}',
    ],
)
def test_bad_messages_are_rejected(line: str) -> None:
    with pytest.raises(ValueError):
        protocol.decode(line)


# --- функции и шаги ---


@pytest.mark.parametrize(
    ("signals", "method", "offered"),
    [
        (("eeg", "emg"), "alpha", True),
        (("eeg", "emg"), None, True),
        (("eeg", "emg"), "emotions", False),
        (("emg_left", "emg_right"), "alpha", False),
    ],
)
def test_blocks_and_trial_are_offered_only_for_alpha_eeg(
    signals: tuple[str, ...], method: EegMethod | None, offered: bool
) -> None:
    features = features_for(signals, method)
    assert ("eeg_blocks" in features, "eeg_trial" in features) == (offered, offered)
    assert "eeg_focus" not in features and "strike" in features


def test_eeg_steps() -> None:
    assert steps_for("eeg") == {"baseline", "blocks"}
    assert "blocks" not in steps_for("emg")


# --- эмулятор ---


def test_emulator_walks_through_the_blocks() -> None:
    clock = Clock()
    src = EmulatedSource("darts", clock, speed=4.0)
    src.start_blocks("count")
    seen: list[tuple[Any, ...]] = []
    for at in (0.25, 1.0, 5.75, 13.0, 17.9):
        clock.now = at
        status = src.calibration_status("eeg")
        assert status is not None and status.status == "running"
        seen.append((status.segment, status.phase, status.prep_left_s, status.phase_left_s))
        assert status.progress == pytest.approx(at * 4 / 72)
    assert seen[0] == (1, "rest", pytest.approx(2.0), 15.0)
    assert seen[1] == (1, "rest", None, pytest.approx(14.0))
    assert seen[2] == (2, "task", None, pytest.approx(13.0))
    assert (seen[3][0], seen[3][1]) == (3, "rest")
    assert (seen[4][0], seen[4][1]) == (4, "task")
    assert src.eeg_task() is None
    clock.now = 18.0
    status = src.calibration_status("eeg")
    assert status is not None and (status.step, status.status) == ("blocks", "done")
    assert src.eeg_task() == "count"
    assert not src.is_calibrated("eeg") and not src.is_focused("eeg")
    src.reset()
    assert src.eeg_task() is None


def test_emulator_blocks_can_fail_and_trial_changes_nothing() -> None:
    clock = Clock()
    src = EmulatedSource("darts", clock)
    src.start_calibration("eeg", "blocks")
    src.set_keys({FAIL_KEY})
    status = src.calibration_status("eeg")
    assert status is not None and (status.status, status.fallback) == ("failed", False)
    assert src.eeg_task() is None
    src.start_trial()
    result = src.end_trial()
    assert not result.applied and result.reason
    src.cancel_trial()


def test_emulator_keeps_the_old_order_for_direct_calls_only() -> None:
    """Проверка игр калибрует эмулятор напрямую; по сокету `focus` отклоняет сервер."""
    clock = Clock()
    src = EmulatedSource("darts", clock)
    with pytest.raises(CalibrationRefused, match="baseline"):
        src.start_calibration("eeg", "focus")
    src.start_calibration("eeg", "baseline", duration_s=5)
    clock.now = 6.0
    src.start_calibration("eeg", "focus", duration_s=8)
    clock.now = 15.0
    status = src.calibration_status("eeg")
    assert status is not None and (status.step, status.status) == ("focus", "done")


# --- сервер ---


class Source(EmulatedSource):
    def __init__(self, speed: float = 1.0) -> None:
        super().__init__("darts", time.monotonic, speed)
        self.calls: list[str] = []
        self.result = TrialResult(True)
        self.fail_trial = False

    def start_calibration(
        self,
        signal: str,
        step: CalibrationStep,
        segments: tuple[Segment, ...] | None = None,
        duration_s: float | None = None,
    ) -> None:
        self.calls.append(step)
        super().start_calibration(signal, step, segments, duration_s)

    def start_blocks(
        self,
        task: EegTask,
        dot_speed: DotSpeed | float | None = None,
        round_: BlockRound | None = None,
    ) -> None:
        self.calls.append(f"task:{task}")
        super().start_blocks(task, dot_speed, round_)

    def start_trial(self) -> None:
        self.calls.append("start")
        if self.fail_trial:
            raise RuntimeError("замок завис")

    def end_trial(self) -> TrialResult:
        self.calls.append("end")
        if self.fail_trial:
            raise RuntimeError("замок завис")
        return self.result

    def cancel_trial(self) -> None:
        self.calls.append("cancel")

    def eeg_task(self) -> EegTask | None:
        return "count"


def wait_for(check: Callable[[], bool]) -> bool:
    deadline = time.monotonic() + 5
    while not check() and time.monotonic() < deadline:
        time.sleep(0.01)
    return check()


def talk(
    source: EmulatedSource,
    requests: list[dict[str, Any]],
    answers: int,
    method: EegMethod = "alpha",
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """`hello` и первые `answers` сообщений `calibration` и `trial` в ответ на запросы."""

    async def main() -> tuple[dict[str, Any], list[dict[str, Any]]]:
        server = BridgeServer(source, port=0, rate_hz=100, eeg_method=method)
        await server.start()
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
            hello = json.loads(await reader.readline())
            for request in requests:
                writer.write(json.dumps(request).encode() + b"\n")
            got: list[dict[str, Any]] = []
            while len(got) < answers:
                msg = json.loads(await asyncio.wait_for(reader.readline(), 5))
                Draft202012Validator(SCHEMA).validate(msg)
                if msg["type"] in ("calibration", "trial"):
                    got.append(msg)
            writer.close()
            deadline = time.monotonic() + 5
            while server.has_client and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            return hello, got
        finally:
            await server.stop()

    return asyncio.run(main())


BLOCKS: dict[str, Any] = {"type": "calibrate", "signal": "eeg", "step": "blocks"}
END: dict[str, Any] = {"type": "trial", "signal": "eeg", "event": "end"}
START: dict[str, Any] = END | {"event": "start"}


@pytest.mark.parametrize(("task", "passed"), [(None, "attention"), ("count", "count")])
def test_server_starts_blocks_with_the_task(task: str | None, passed: str) -> None:
    source = Source()
    request = BLOCKS if task is None else BLOCKS | {"task": task}
    hello, [running] = talk(source, [request], 1)
    assert hello["eeg_task"] == "count" and hello["focused"] == []
    assert (running["status"], running["segment"], running["phase"]) == ("running", 1, "rest")
    assert running["phase_left_s"] == 15 and 0 < running["prep_left_s"] <= 3
    assert source.calls[:2] == [f"task:{passed}", "blocks"]


def test_server_reports_applied_and_kept_and_cancels_on_disconnect() -> None:
    source = Source()
    _, [applied] = talk(source, [START, END], 1)
    assert applied == {"type": "trial", "signal": "eeg", "event": "applied"}
    assert source.calls == ["start", "end", "cancel"]
    source.calls.clear()
    source.result = TrialResult(False, "проба короче 30 с")
    _, [kept] = talk(source, [END], 1)
    assert (kept["event"], kept["reason"]) == ("kept", "проба короче 30 с")


def test_server_survives_a_failing_trial() -> None:
    source = Source()
    source.fail_trial = True
    _, [kept] = talk(source, [START, END], 1)
    assert kept["event"] == "kept" and "внутренняя ошибка" in kept["reason"]


@pytest.mark.parametrize(
    ("method", "request_", "reason"),
    [
        ("alpha", BLOCKS | {"step": "focus"}, "шаг заменён шагом blocks"),
        (
            "emotions",
            BLOCKS,
            "метод emotions не умеет шаг blocks: выберите в настройках метод alpha",
        ),
        ("alpha", BLOCKS | {"signal": "emg", "step": "rest"} | {"step": "baseline"}, "emg"),
    ],
)
def test_server_refuses_with_a_reason(
    method: EegMethod, request_: dict[str, Any], reason: str
) -> None:
    source = Source()
    _, [failed] = talk(source, [request_], 1, method)
    assert failed["status"] == "failed" and reason in failed["reason"]
    assert not any(c.startswith(("task", "blocks", "focus", "baseline")) for c in source.calls)


def test_emulator_server_answers_the_trial() -> None:
    hello, [kept] = talk(EmulatedSource("darts", time.monotonic), [START, END], 1)
    assert "eeg_task" not in hello
    assert kept["event"] == "kept"


def test_server_without_eeg_answers_kept() -> None:
    source = EmulatedSource("pong", time.monotonic)
    hello, [kept] = talk(source, [END], 1)
    assert "eeg_trial" not in hello["features"] and "focused" not in hello
    assert kept["event"] == "kept"


# --- клиент ---


def test_client_runs_blocks_and_trial() -> None:
    source = Source(speed=2.0)
    server = BridgeServer(source, port=0, calibration_interval_s=0.01)
    thread = BridgeThread(server)
    thread.start()
    client = BridgeClient(port=server.port)
    try:
        assert wait_for(lambda: "eeg_blocks" in client.features)
        assert client.eeg_task == "count"
        assert client.calibrate("eeg", "blocks", task="count")

        def counting() -> bool:
            status = client.calibration("eeg")
            return status is not None and status.prep_left_s is not None

        assert wait_for(counting)
        assert client.trial("start") and client.trial("end")
        results: list[protocol.Trial] = []

        def answered() -> bool:
            results.extend(client.trials())
            return bool(results)

        assert wait_for(answered)
        assert results == [protocol.Trial("eeg", "applied")]
    finally:
        client.close()
        thread.stop()
    assert "task:count" in source.calls
