"""Проверка расчёта по глазам на записях EEG-Lab «глаза открыты / закрыты» (только чтение).

    uv run python bci-bridge/tools/eeg_offline.py <папка записи> [<папка записи> ...]

Папка записи: `eeg.csv` (index, timestamp, каналы) и `events.csv` с этапами `rest` и
`eyes_closed` по очереди. Печатает приём калибровки (AUC, отношение альфы «закрыты/открыты»),
долю верного `eyes_closed` по этапам и задержку реакции на смену этапа (в неё входит и реакция
человека на команду). Названия папок не выводятся (в них имена людей), ничего не сохраняется:
это биосигналы, в репозиторий они не копируются.
"""

from __future__ import annotations

import argparse
import csv
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from neurotlon_bridge.processing.eeg import EegProcessor
from neurotlon_bridge.processing.eyes import (
    BandFilter,
    Evaluation,
    EyesConfig,
    Window,
    evaluate,
    window_features,
)
from neurotlon_contracts.eeg_blocks import SKIP_S

CHUNK = 5  # отсчётов за раз, как с прибора


@dataclass(frozen=True)
class Recording:
    o_uv: NDArray[np.float64]  # (n, 2)
    t: NDArray[np.float64]
    stages: list[tuple[float, float, bool]]  # начало, конец, глаза закрыты
    fs: float


def load(folder: Path) -> Recording:
    with (folder / "eeg.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    o_uv = np.array([[float(r["O1"]), float(r["O2"])] for r in rows])
    t = np.array([float(r["timestamp"]) for r in rows])
    with (folder / "events.csv").open(encoding="utf-8", newline="") as handle:
        events = list(csv.DictReader(handle))
    starts = [e for e in events if e["event"] == "stage_start"]
    ends = [e for e in events if e["event"] == "stage_end"]
    stages = [
        (float(a["timestamp"]), float(b["timestamp"]), a["stage_kind"] == "eyes_closed")
        for a, b in zip(starts, ends, strict=True)
    ]
    return Recording(o_uv, t, stages, float(round(1.0 / np.median(np.diff(t)))))


def calibrate(rec: Recording, cfg: EyesConfig) -> Evaluation:
    filtered = BandFilter(rec.fs, cfg).push(rec.o_uv)
    size, step = round(cfg.window_s * rec.fs), max(1, int(cfg.step_s * rec.fs))
    blocks: list[list[Window]] = [[] for _ in rec.stages]
    for end in range(size, len(rec.t) + 1, step):
        first, last = rec.t[end - size], rec.t[end - 1]
        for block, (start, stop, _closed) in zip(blocks, rec.stages, strict=True):
            if first >= start + SKIP_S and last <= stop:
                window = (rec.o_uv[end - size : end], filtered[end - size : end])
                block.append(window_features(*window, rec.fs, cfg))
    return evaluate(blocks, cfg)


def replay(rec: Recording, found: Evaluation, cfg: EyesConfig) -> NDArray[np.bool_]:
    """`eyes_closed` после каждой пачки, растянутый на отсчёты."""
    assert found.scale is not None
    now = [0.0]
    processor = EegProcessor(cfg, rec.fs, lambda: now[0])
    processor.restore_scale(found.scale)
    states = np.zeros(len(rec.t), dtype=bool)
    state = False
    for start in range(0, len(rec.t), CHUNK):
        chunk = rec.o_uv[start : start + CHUNK]
        now[0] += len(chunk) / rec.fs
        processor.push(chunk)
        reading = processor.reading()
        if reading.eyes_closed is not None:
            state = reading.eyes_closed
        states[start : start + CHUNK] = state
    return states


def report(number: int, rec: Recording, found: Evaluation, states: NDArray[np.bool_]) -> str:
    scale = found.scale
    assert scale is not None
    lines = [
        f"запись {number}: {rec.fs:g} Гц, приём {'пройден' if found.failure is None else 'нет'}, "
        f"AUC {found.auc:.3f}, альфа закрыты/открыты {10 ** (scale.high - scale.low):.1f} раз"
    ]
    for start, stop, closed in rec.stages:
        inside = (rec.t >= start) & (rec.t <= stop)
        steady = inside & (rec.t >= start + SKIP_S)
        changed = np.flatnonzero(inside & (states == closed))
        delay = "не сменилось" if len(changed) == 0 else f"{rec.t[changed[0]] - start:.1f} с"
        title = "закрыты" if closed else "открыты"
        right = np.mean(states[steady] == closed)
        lines.append(f"  {title}: верно {right:.0%}, смена через {delay}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recordings", nargs="+", type=Path)
    args = parser.parse_args(argv)
    cfg = EyesConfig()
    for number, folder in enumerate(args.recordings, start=1):
        rec = load(folder)
        found = calibrate(rec, cfg)
        if found.scale is None:
            print(f"запись {number}: шкалы нет ({found.failure})")
            continue
        print(report(number, rec, found, replay(rec, found, cfg)))
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    sys.exit(main())
