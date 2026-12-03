"""Разовый разбор записей сырой ЭЭГ прежнего проекта neuro-biathlon (только чтение).

    uv run python -I bci-bridge/tools/eeg_offline.py <папка recordings>

Печатает спектр до 125 Гц (есть ли содержимое выше 45 Гц) и нулевой тест: на записи без задачи
A-B-A-B из подряд идущих отрезков, старое правило приёма и новое. Названия папок записей не
выводятся (в них имена людей): записи нумеруются по порядку. Файлы только читаются, ничего не
сохраняется.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections.abc import Iterator
from dataclasses import dataclass, replace
from io import TextIOWrapper
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from scipy import signal as sps

from neurotlon_bridge.processing import alpha
from neurotlon_bridge.processing.eeg_blocks import (
    BandFilter,
    EegBlocksConfig,
    EegTask,
    Window,
    evaluate_blocks,
    window_features,
)

FS = 250.0
CHANNEL_NAMES = ("O1", "O2", "T3", "T4")
MIN_SAMPLES = 1000
TASKS: tuple[EegTask, ...] = ("attention", "count")
BANDS_HZ = (
    (1, 8),
    (8, 13),
    (14, 30),
    (30, 45),
    (45, 55),
    (55, 60),
    (60, 70),
    (70, 80),
    (80, 90),
    (90, 95),
    (95, 105),
    (105, 115),
    (115, 124),
)
OFFSET_STEP_S = 1.0
EMG_BANDS_HZ = ((60.0, 90.0), (70.0, 90.0))  # по умолчанию и без линии у 66 Гц
LINE_OVER_BACKGROUND = 6.0  # во столько раз пик выше фона, чтобы считаться узкой линией


@dataclass(frozen=True)
class Recording:
    number: int
    raw_uv: NDArray[np.float64]  # (n, 4)
    times: NDArray[np.float64]
    segments: tuple[tuple[float, str], ...]  # (время начала, вид участка игры)


def _segment_kind(data: str) -> str:
    try:
        name = str(json.loads(data).get("segment", ""))
    except (ValueError, AttributeError):
        return ""
    return name.rstrip("0123456789_ ")


def _segments(folder: Path) -> tuple[tuple[float, str], ...]:
    events = folder / "events.csv"
    if not events.is_file():
        return ()
    with events.open(encoding="utf-8", newline="") as handle:
        return tuple(
            (float(row["t"]), _segment_kind(row["data"]))
            for row in csv.DictReader(handle)
            if row["event"] == "segment_start"
        )


def recordings(root: Path) -> Iterator[Recording]:
    number = 0
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        path = folder / "eeg_raw.csv"
        if not path.is_file():
            continue
        with path.open(encoding="utf-8", newline="") as handle:
            rows = [
                [float(row[name]) for name in ("t", *CHANNEL_NAMES)]
                for row in csv.DictReader(handle)
            ]
        if len(rows) < MIN_SAMPLES:
            continue
        number += 1
        data = np.asarray(rows, dtype=np.float64)
        yield Recording(number, data[:, 1:], data[:, 0], _segments(folder))


def print_spectrum(items: list[Recording]) -> None:
    print("\n== Спектр сырого сигнала (Уэлч 1 с, линейный детренд), log10 мкВ^2/Гц ==")
    print("медиана по окнам и 4 каналам")
    header = " ".join(f"{low}-{high}".rjust(7) for low, high in BANDS_HZ)
    print("запись  с   " + header)
    for item in items:
        n = int(FS)
        psd = []
        for start in range(0, len(item.raw_uv) - n + 1, n // 2):
            freqs, p = sps.welch(
                item.raw_uv[start : start + n], fs=FS, nperseg=n, detrend="linear", axis=0
            )
            psd.append(p)
        median = np.median(np.asarray(psd), axis=0).mean(axis=1)
        cells = []
        for low, high in BANDS_HZ:
            mask = (freqs >= low) & (freqs < high)
            cells.append(f"{np.log10(np.mean(median[mask])):7.2f}")
        print(f"{item.number:>4} {len(item.raw_uv) / FS:4.0f}  " + " ".join(cells))
    print("\nПо каналам, все записи вместе (медиана по окнам):")
    whole = []
    for item in items:
        n = int(FS)
        for start in range(0, len(item.raw_uv) - n + 1, n):
            freqs, p = sps.welch(
                item.raw_uv[start : start + n], fs=FS, nperseg=n, detrend="linear", axis=0
            )
            whole.append(p)
    median = np.median(np.asarray(whole), axis=0)
    print("канал   " + header)
    for index, name in enumerate(CHANNEL_NAMES):
        cells = [
            f"{np.log10(np.mean(median[(freqs >= low) & (freqs < high), index])):7.2f}"
            for low, high in BANDS_HZ
        ]
        print(f"{name:>5}   " + " ".join(cells))


def print_lines(items: list[Recording]) -> None:
    """Узкие линии выше 40 Гц: пик спектра (сегменты 4 с) намного выше соседнего фона."""
    print("\n== Узкие линии 40-124 Гц: частота (log10 пика / фона), среднее по 4 каналам ==")
    for item in items:
        freqs, power = sps.welch(
            item.raw_uv, fs=FS, nperseg=int(4 * FS), detrend="linear", axis=0, average="median"
        )
        mean = power.mean(axis=1)
        found = []
        for i in np.flatnonzero((freqs >= 40) & (freqs <= 124)):
            floor = float(np.median(mean[i - 16 : i + 17]))
            if mean[i] > LINE_OVER_BACKGROUND * floor and mean[i] == mean[i - 2 : i + 3].max():
                found.append(f"{freqs[i]:.2f} ({np.log10(mean[i]):.1f}/{np.log10(floor):.1f})")
        print(f"{item.number:>4}  " + ", ".join(found))


def _windows(item: Recording, cfg: EegBlocksConfig) -> list[tuple[int, Window]]:
    filtered = BandFilter(FS, cfg).push(item.raw_uv)
    n = round(cfg.window_s * FS)
    return [
        (
            start,
            window_features(item.raw_uv[start : start + n], filtered[start : start + n], FS, cfg),
        )
        for start in range(0, len(item.raw_uv) - n + 1, n)
    ]


def print_emg_index(items: list[Recording], cfg: EegBlocksConfig) -> None:
    """Отзывается ли E на мышцы: участки игры с движением (`lap`) против прицеливания (`range`)."""
    print(f"полоса {cfg.emg_low_hz:g}-{cfg.emg_high_hz:g} Гц")
    print("запись участок  окон  медиана E  разброс  артефакт по амплитуде, %")
    for item in items:
        if not item.segments:
            continue
        by_kind: dict[str, list[Window]] = {}
        for start, window in _windows(item, cfg):
            moment = item.times[start]
            kinds = [kind for begin, kind in item.segments if begin <= moment]
            if kinds:
                by_kind.setdefault(kinds[-1], []).append(window)
        for kind, windows in sorted(by_kind.items()):
            e = np.asarray([w.emg for w in windows])
            spread = alpha.robust_spread(e)
            broken = 100 * np.mean([w.artifact is not None for w in windows])
            print(
                f"{item.number:>4}  {kind:<8} {len(windows):4}  {np.median(e):9.2f}"
                f"  {spread:7.2f}  {broken:6.0f}"
            )


def new_rule(
    item: Recording, cfg: EegBlocksConfig, block_s: float, skip_s: float
) -> Iterator[tuple[EegTask, str]]:
    """Все сдвиги A-B-A-B из четырёх подряд идущих отрезков; итог - принято или причина."""
    filtered = BandFilter(FS, cfg).push(item.raw_uv)
    block_n, skip_n, window_n = round(block_s * FS), round(skip_s * FS), round(cfg.window_s * FS)
    for offset in range(0, len(item.raw_uv) - 4 * block_n + 1, round(OFFSET_STEP_S * FS)):
        blocks = []
        for index in range(4):
            begin = offset + index * block_n
            blocks.append(
                [
                    window_features(
                        item.raw_uv[s : s + window_n], filtered[s : s + window_n], FS, cfg
                    )
                    for s in range(begin + skip_n, begin + block_n - window_n + 1, window_n)
                ]
            )
        for task in TASKS:
            yield task, evaluate_blocks(blocks, task, cfg).failure or "accepted"


def old_rule(item: Recording, segment_s: float) -> Iterator[str]:
    """Правило `alpha.py`: пары соседних отрезков «покой», «задача» без всякой задачи."""
    cfg = alpha.AlphaConfig()
    band = sps.butter(4, [cfg.band_low_hz, cfg.band_high_hz], btype="bandpass", fs=FS, output="sos")
    b, a = sps.iirnotch(cfg.notch_hz, cfg.notch_q, fs=FS)
    sos = np.vstack([band, sps.tf2sos(b, a)])
    samples = item.raw_uv[:, : alpha.ANALYSIS_CHANNELS]
    zi = sps.sosfilt_zi(sos)[:, :, None] * samples[0][None, None, :]
    filtered, _ = sps.sosfilt(sos, samples, axis=0, zi=zi)
    window_n, step_n = round(cfg.window_s * FS), round(cfg.step_s * FS)
    ratios: dict[int, float] = {}  # конец окна -> бета/альфа
    for end in range(window_n, len(filtered) + 1, step_n):
        window = filtered[end - window_n : end]
        if alpha.window_artifact(window, cfg) is None:
            value = alpha.window_metrics(window, FS, cfg).beta_alpha
            if np.isfinite(value):
                ratios[end] = value
    segment_n = round(segment_s * FS)
    for offset in range(0, len(filtered) - 2 * segment_n + 1, round(OFFSET_STEP_S * FS)):
        middle, finish = offset + segment_n, offset + 2 * segment_n
        rest = [v for end, v in ratios.items() if offset + window_n <= end <= middle]
        task = [v for end, v in ratios.items() if middle + window_n <= end <= finish]
        scale = alpha.rest_ratio(rest, cfg)
        if scale is None:
            yield "noise"
            continue
        try:
            alpha.focus_level(scale, task, cfg)
        except ValueError:
            yield "rejected"
        else:
            yield "accepted"


def _share(outcomes: list[str]) -> str:
    if not outcomes:
        return "нет отрезков (записи коротки)"
    accepted = outcomes.count("accepted")
    detail = ", ".join(
        f"{name} {outcomes.count(name)}" for name in sorted(set(outcomes)) if name != "accepted"
    )
    return (
        f"принято {accepted} из {len(outcomes)} ({100 * accepted / len(outcomes):.0f} %); {detail}"
    )


def print_old_rule(items: list[Recording]) -> None:
    for segment_s in (15.0, 20.0):
        outcomes = [r for item in items for r in old_rule(item, segment_s)]
        print(f"старое правило, пары отрезков по {segment_s:g} с: {_share(outcomes)}")


def print_new_rule(items: list[Recording], cfg: EegBlocksConfig) -> None:
    for block_s, skip_s in ((15.0, 3.0), (12.0, 0.0)):
        used = [i.number for i in items if len(i.raw_uv) >= 4 * block_s * FS]
        results = [r for item in items for r in new_rule(item, cfg, block_s, skip_s)]
        print(f"новое правило, 4 x {block_s:g} с, пропуск {skip_s:g} с, записи {used}:")
        for task in TASKS:
            print(f"  {task}: {_share([outcome for name, outcome in results if name == task])}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("recordings", type=Path, help="папка recordings (только чтение)")
    args = parser.parse_args(argv)
    if isinstance(sys.stdout, TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        items = list(recordings(args.recordings))
    except (OSError, KeyError, ValueError) as exc:
        # без текста ошибки: в нём может быть путь с именем человека
        print(f"не удалось прочитать записи: {type(exc).__name__}", file=sys.stderr)
        return 1
    if not items:
        print("записей с сырой ЭЭГ не найдено", file=sys.stderr)
        return 1
    cfg = EegBlocksConfig()
    bands = [replace(cfg, emg_low_hz=low, emg_high_hz=high) for low, high in EMG_BANDS_HZ]
    print(f"записей с сырой ЭЭГ: {len(items)}")
    print_spectrum(items)
    print_lines(items)
    print("\n== Индекс мышечных помех E по участкам игры, окна 1 с ==")
    for band in bands:
        print_emg_index(items, band)
    print("\n== Нулевой тест: задачи нет, принятая калибровка ложная ==")
    print(f"сдвиг начала {OFFSET_STEP_S:g} с: отрезки пересекаются, пробы не независимы")
    print_old_rule(items)
    for band in bands:
        print(f"-- полоса помех {band.emg_low_hz:g}-{band.emg_high_hz:g} Гц --")
        print_new_rule(items, band)
    print("-- без мышечного контроля, для сравнения --")
    print_new_rule(items, replace(cfg, emg_max_delta=1e9, emg_sigma_k=1e9))
    return 0


if __name__ == "__main__":
    sys.exit(main())
