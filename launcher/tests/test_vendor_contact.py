"""Посадка электродов по оценке NeuroPlayPro: разбор ответа и откат на оценку моста."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import pytest

from neurotlon_contracts.electrodes import Electrode, to_items
from neurotlon_launcher.vendor_contact import VendorContact, grade_percent, parse_reading

NAMES = ["O1", "T3", "Fp1", "Fp2", "T4", "O2"]
STREAM = "NeuroPlay-6C (0212) NeuroPlay-6C (0212)EEG"
OURS = to_items(
    [
        Electrode("Fp1", "unstable", "noise"),
        Electrode("Fp2", "bad", "mains"),
        Electrode("T3", "unstable", "mains"),
        Electrode("T4", "none"),
        Electrode("O1", "bad", "flat"),
        Electrode("O2", "unstable", "noise"),
    ]
)


def answer(**changes: Any) -> dict[str, Any]:
    info: dict[str, Any] = {
        "result": True,
        "currentChannelsNames": NAMES,
        "quality": [95, 90, 89.9, 20, 100, 19],
        "device": {"model": "NeuroPlay", "name": "NeuroPlay-6C (0212)"},
    }
    info.update(changes)
    return {k: v for k, v in info.items() if v is not None}


def qualities(items: list[dict[str, str]] | None) -> dict[str, str]:
    assert items is not None
    return {i["name"]: i["quality"] for i in items}


def rated(info: Mapping[str, Any] | None, stream: str = STREAM) -> list[dict[str, str]] | None:
    contact = VendorContact("stand")
    contact.expect_stream(stream)
    contact.update(info)
    return contact.rate(OURS)


@pytest.mark.parametrize(
    ("percent", "expected"),
    [
        (100, "good"),
        (90, "good"),
        (89.9, "unstable"),
        (20, "unstable"),
        (19.9, "bad"),
        (0, "bad"),
    ],
)
def test_percent_thresholds(percent: float, expected: str) -> None:
    assert grade_percent(percent) == expected


def test_vendor_grades_are_matched_by_channel_name() -> None:
    items = rated(answer())
    assert qualities(items) == {
        "Fp1": "unstable",  # 89.9
        "Fp2": "unstable",  # 20
        "T3": "good",  # 90
        "T4": "none",  # сигнала нет: оценке программы не верим
        "O1": "bad",  # плоский канал плох всегда
        "O2": "bad",  # 19
    }
    assert items is not None
    assert [i.get("reason") for i in items if i["name"] in ("T3", "O2")] == [None, None]
    assert next(i for i in items if i["name"] == "O1")["reason"] == "flat"


def test_channel_names_ignore_case_and_extra_channels() -> None:
    info = answer(currentChannelsNames=["o1", "o2", "C3"], quality=[50, 95, 0])
    assert qualities(rated(info))["O2"] == "good"
    assert qualities(rated(info))["T3"] == "unstable"  # канала в ответе нет: наша оценка


@pytest.mark.parametrize(
    "info",
    [
        None,
        {},
        answer(result=False),
        {k: v for k, v in answer().items() if k != "quality"},
        answer(quality="good"),
        answer(quality={"O1": 90}),
        answer(quality=[95, 95]),
        answer(quality=["95"] * 6),
        answer(quality=[True] * 6),
        answer(quality=[101] * 6),
        answer(quality=[-1] * 6),
        answer(quality=[float("nan")] * 6),
        answer(currentChannelsNames="O1"),
        answer(currentChannelsNames=[1, 2, 3, 4, 5, 6]),
        answer(currentChannelsNames=["O1", "O1", "Fp1", "Fp2", "T4", "O2"]),
        answer(currentChannelsNames=["C3", "C4", "Fp1", "Fp2", "T4", "O2"]),
        answer(device={"model": "Callibri"}),
        answer(device={"model": "NeuroPlay", "name": "NeuroPlay-6C (0999)"}),
    ],
)
def test_anything_unexpected_keeps_our_grades(info: dict[str, Any] | None) -> None:
    assert rated(info) == OURS


@pytest.mark.parametrize("info", [answer(device="x"), answer(device={"name": "NP6 (0212)"})])
def test_a_missing_model_or_device_is_tolerated(info: dict[str, Any]) -> None:
    assert rated(info) != OURS


@pytest.mark.parametrize("stream", ["", "OpenBCI EEG"])
def test_a_stream_of_another_device_keeps_our_grades(stream: str) -> None:
    assert rated(answer(), stream) == OURS


def test_a_stream_of_another_computer_keeps_our_grades() -> None:
    contact = VendorContact("stand")
    contact.update(answer())
    assert contact.rate(OURS, stream=STREAM, host="other") == OURS
    assert contact.rate(OURS, stream=STREAM, host="STAND") != OURS


def test_items_that_are_not_electrodes_pass_through() -> None:
    contact = VendorContact("stand")
    assert contact.rate(None) is None
    assert contact.rate([]) == []


def test_the_source_is_logged_once_per_change(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    contact = VendorContact("stand")
    contact.expect_stream(STREAM)
    for info in (None, None, answer(), answer(), answer(quality=None)):
        contact.update(info)
        contact.rate(OURS)
        contact.rate(OURS)
    lines = [r.message for r in caplog.records if r.message.startswith("контакт")]
    assert lines == [
        "контакт по сигналу (NeuroPlayPro не отвечает)",
        "контакт по NeuroPlayPro",
        "контакт по сигналу (в ответе нет массива quality)",
    ]


def test_the_raw_answer_is_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    contact = VendorContact("stand")
    contact.update(answer(result=False))
    contact.update(answer())
    contact.update(answer())
    dumps = [r.message for r in caplog.records if "currentdeviceinfo" in r.message]
    assert len(dumps) == 1
    assert '"quality": [95, 90, 89.9, 20, 100, 19]' in dumps[0]
    assert '"keys"' in dumps[0]


def test_reading_keeps_the_device_name() -> None:
    reading, why = parse_reading(answer())
    assert why == ""
    assert reading is not None and reading.device_name == "NeuroPlay-6C (0212)"
