"""Лобный всплеск Fp1/Fp2: признак того, что глаза открылись (веки и взгляд дают в лобных
отведениях крупную волну).

На записях повязки (`docs/decisions.md`, решение про просадки альфы) открытие глаз и моргание дают
в Fp1 и Fp2 синфазную волну 0,5-8 Гц размахом 50-120 мкВ, а при закрытых глазах размах не больше
50 мкВ. Это игровой признак, а не медицинское измерение. Чистый объект без часов; шаги ведёт
вызывающий. Массивы - (n, 2), Fp1 и Fp2, мкВ.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy import signal as sps

BURST_LOW_HZ = 0.5
BURST_HIGH_HZ = 8.0
BURST_WINDOW_S = 0.5
WARMUP_S = 1.0  # столько после старта потока верхний фильтр оседает, всплеск не объявляем


@dataclass(frozen=True)
class BurstCheck:
    """Параметры признака; из `[eeg_scale]`."""

    burst_uv: float
    burst_corr: float


class FrontalBurst:
    """Причинный признак «в Fp1 и Fp2 сейчас всплеск»."""

    def __init__(self, fs: float, check: BurstCheck) -> None:
        if not (math.isfinite(fs) and fs > 2 * BURST_HIGH_HZ):
            raise ValueError("частота дискретизации слишком мала для лобного признака")
        self._check = check
        self._sos = sps.butter(
            2, [BURST_LOW_HZ, BURST_HIGH_HZ], btype="bandpass", fs=fs, output="sos"
        )
        self._window_n = max(4, round(BURST_WINDOW_S * fs))
        self._warm_n = round(WARMUP_S * fs)
        self._zi: NDArray[np.float64] | None = None
        self._seen_n = 0
        self._raw: deque[NDArray[np.float64]] = deque(maxlen=self._window_n)
        self._filtered: deque[NDArray[np.float64]] = deque(maxlen=self._window_n)

    def reset(self) -> None:
        self._zi = None
        self._seen_n = 0
        self._raw.clear()
        self._filtered.clear()

    def push(self, fp_uv: NDArray[np.float64]) -> None:
        """Не-числа в куске (нет канала в потоке или потерянные отсчёты) делают признак
        недоступным, пока они не уйдут из окна."""
        samples = np.asarray(fp_uv, dtype=np.float64)
        if samples.ndim != 2 or samples.shape[1] != 2 or len(samples) == 0:
            return
        finite = np.all(np.isfinite(samples), axis=1)
        clean = np.where(finite[:, None], samples, 0.0)
        if self._zi is None or not bool(finite[0]):
            # старт с установившегося состояния: без звона фильтра от смещения постоянной
            self._zi = sps.sosfilt_zi(self._sos)[:, :, None] * clean[0][None, None, :]
            if not bool(finite[0]):
                self._seen_n = 0
        filtered, self._zi = sps.sosfilt(self._sos, clean, axis=0, zi=self._zi)
        self._raw.extend(np.where(finite[:, None], samples, np.nan))
        self._filtered.extend(filtered)
        self._seen_n = self._seen_n + len(samples) if bool(np.all(finite)) else 0

    def state(self) -> bool | None:
        """True - всплеск в последних 0,5 с; False - нет; None - данных нет (канала нет, обрыв,
        поток только начался)."""
        if len(self._filtered) < self._window_n or self._seen_n < self._warm_n:
            return None
        if not bool(np.all(np.isfinite(np.asarray(self._raw)))):
            return None
        window = np.asarray(self._filtered)
        ptp = np.ptp(window, axis=0)
        if float(np.min(ptp)) < self._check.burst_uv:
            return False
        if float(np.min(np.std(window, axis=0))) <= 0:
            return False
        corr = float(np.corrcoef(window[:, 0], window[:, 1])[0, 1])
        return math.isfinite(corr) and corr >= self._check.burst_corr
