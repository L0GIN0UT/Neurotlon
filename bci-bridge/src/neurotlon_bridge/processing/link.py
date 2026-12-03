"""Качество потока ЭМГ: потери пакетов по их номерам, доля доставки, плоский сигнал.

Чистый код: без SDK и потоков; часы передаёт вызывающий. Callibri шлёт пакеты по 9 отсчётов,
номер растёт на единицу и после 65500 начинается с нуля.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from ..source import Clock, LinkQuality, LinkStatus

Floats = NDArray[np.float64]
PacketMarks = Sequence[tuple[int, int]]
"""На каждый пакет пачки: его номер и сколько в нём отсчётов."""

PACKET_MODULUS = 65501
LATE_PACKETS = 50  # номер чуть меньше прежнего без паузы: опоздавший повтор
LATE_WINDOW_S = 1.0
LOSS_SLACK_S = 3.0  # потеряно по номерам больше, чем прошло времени плюс запас: счётчик сброшен

BAD_LINK_REASON = "Плохая связь с датчиком ЭМГ: доходит {percent} %"
FLAT_REASON = "Сигнал ЭМГ плоский: проверьте электроды"


@dataclass(frozen=True)
class LinkConfig:
    """Раздел `[link]` в `bridge.toml`."""

    window_s: float = 5.0  # за какое время считается доля доставки
    min_packets: int = 100  # меньше пакетов в окне: об уровне не судим
    warn_share: float = 0.9
    bad_share: float = 0.8
    hysteresis: float = 0.03  # на столько выше порога доля должна подняться, чтобы уровень снялся
    max_fill_packets: int = 5  # потеря не длиннее заполняется интерполяцией
    flat_window_s: float = 1.5
    flat_std_uv: float = 0.01  # разброс меньше: сигнал стоит
    rail_uv: float = 12600.0  # модуль отсчёта не меньше: предел входа
    rail_share: float = 0.6  # доля отсчётов на пределе или на одном крайнем значении
    block_on_bad: bool = True  # плохая связь или плоский сигнал: без рывков и калибровки

    def __post_init__(self) -> None:
        for name in ("window_s", "flat_window_s", "rail_uv"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name}: нужно положительное число")
        if not 0 < self.bad_share <= self.warn_share <= 1:
            raise ValueError("нужно 0 < bad_share <= warn_share <= 1")
        if not 0 <= self.hysteresis < 0.2:
            raise ValueError("hysteresis: нужно число от 0 до 0.2")
        if not 0 < self.rail_share <= 1:
            raise ValueError("rail_share: нужно число больше 0 и не больше 1")
        if self.max_fill_packets < 0 or self.min_packets < 1:
            raise ValueError("max_fill_packets не меньше 0, min_packets не меньше 1")
        if self.flat_std_uv < 0:
            raise ValueError("flat_std_uv: нужно число не меньше нуля")


@dataclass(frozen=True)
class PacketStep:
    """Что значит очередной номер: первый, следующий (с потерями), повтор или сброс счётчика."""

    kind: Literal["first", "next", "duplicate", "reset"]
    lost: int = 0


def packet_step(prev: int | None, number: int, *, elapsed_s: float, packet_s: float) -> PacketStep:
    """`elapsed_s` - сколько прошло с прихода пакета `prev`, `packet_s` - длительность пакета."""
    if prev is None:
        return PacketStep("first")
    delta = (number - prev) % PACKET_MODULUS
    if delta == 0:
        return PacketStep("duplicate")
    if delta >= PACKET_MODULUS - LATE_PACKETS and elapsed_s < LATE_WINDOW_S:
        return PacketStep("duplicate")
    lost = delta - 1
    plausible = (max(0.0, elapsed_s) + LOSS_SLACK_S) / packet_s
    if delta > PACKET_MODULUS // 2 or lost > plausible:
        return PacketStep("reset")
    return PacketStep("next", lost)


class PacketTracker:
    """Помнит прошлый номер; один экземпляр на один поток пакетов."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.last: int | None = None
        self._at = 0.0

    def push(self, number: int, now: float, packet_s: float) -> PacketStep:
        found = packet_step(self.last, number, elapsed_s=now - self._at, packet_s=packet_s)
        if found.kind != "duplicate":
            self.last = number
            self._at = now
        return found


class LinkMonitor:
    """Доля доставленных пакетов за последние `window_s` и уровень связи с гистерезисом."""

    def __init__(self, cfg: LinkConfig, clock: Clock) -> None:
        self._cfg = cfg
        self._clock = clock
        self.reset()

    def reset(self) -> None:
        self._window: deque[tuple[float, int, int]] = deque()
        self.received = 0
        self.lost = 0
        self.level: LinkQuality = "ok"

    @property
    def share(self) -> float | None:
        """None - пакетов в окне слишком мало."""
        total = self.received + self.lost
        return None if total < self._cfg.min_packets else self.received / total

    def add(self, received: int, lost: int) -> None:
        self._window.append((self._clock(), received, lost))
        self.received += received
        self.lost += lost
        self.refresh()

    def refresh(self) -> None:
        """Выбросить старое и пересчитать уровень; в тишине уровень остаётся прежним."""
        limit = self._clock() - self._cfg.window_s
        while self._window and self._window[0][0] <= limit:
            _, received, lost = self._window.popleft()
            self.received -= received
            self.lost -= lost
        share = self.share
        if share is not None:
            self.level = link_level(share, self.level, self._cfg)


def link_level(share: float, previous: LinkQuality, cfg: LinkConfig) -> LinkQuality:
    """Уровень по доле доставки; снимается он только с запасом `hysteresis`."""
    if share < cfg.bad_share or (previous == "bad" and share < cfg.bad_share + cfg.hysteresis):
        return "bad"
    if share < cfg.warn_share or (previous != "ok" and share < cfg.warn_share + cfg.hysteresis):
        return "poor"
    return "ok"


class FlatDetector:
    """Насыщение или плоский сигнал по последним `flat_window_s` секундам отсчётов (мкВ)."""

    def __init__(self, cfg: LinkConfig) -> None:
        self._cfg = cfg
        self.reset()

    def reset(self) -> None:
        self._tail: Floats = np.zeros(0)
        self.flat = False
        self.std_uv = 0.0
        self.rail = 0.0  # доля отсчётов на пределе

    def push(self, samples_uv: Floats, fs: float) -> None:
        size = max(2, round(fs * self._cfg.flat_window_s))
        self._tail = np.concatenate([self._tail, samples_uv])[-size:]
        if self._tail.size < size:
            return
        x = self._tail
        self.std_uv = float(np.std(x))
        at_limit = np.mean(np.abs(x) >= self._cfg.rail_uv)
        at_min = np.mean(x - x.min() <= self._cfg.flat_std_uv)
        at_max = np.mean(x.max() - x <= self._cfg.flat_std_uv)
        self.rail = float(max(at_limit, at_min, at_max))
        self.flat = self.std_uv <= self._cfg.flat_std_uv or self.rail >= self._cfg.rail_share


@dataclass(frozen=True)
class Samples:
    """Непрерывный кусок отсчётов (мкВ); `behind` - сколько отсчётов пачки идёт после него."""

    data: Floats
    behind: int = 0


@dataclass(frozen=True)
class Gap:
    """Разрыв, который не заполнить: сколько отсчётов пропало (0 - сколько, неизвестно)."""

    samples: int


Piece = Samples | Gap


class EmgLink:
    """Связь одного Callibri: разбирает пачки по номерам пакетов и следит за качеством."""

    def __init__(self, cfg: LinkConfig, clock: Clock) -> None:
        self.cfg = cfg
        self.tracker = PacketTracker()
        self.monitor = LinkMonitor(cfg, clock)
        self.flat = FlatDetector(cfg)
        self._last: float | None = None

    def reset(self) -> None:
        """Переподключение: номера, окно и сигнал считаются заново."""
        self.tracker.reset()
        self.monitor.reset()
        self.flat.reset()
        self._last = None

    def ingest(
        self, data_uv: Floats, marks: PacketMarks | None, t: float, fs: float
    ) -> list[Piece]:
        """Пачка, пришедшая в момент `t`. Короткие потери заполнены, длинные стали `Gap`."""
        if data_uv.size == 0:
            return []
        if marks is None or sum(count for _, count in marks) != data_uv.size:
            self.flat.push(data_uv, fs)
            return [Samples(data_uv)]
        pieces: list[Piece] = []
        run: list[Floats] = []
        real: list[Floats] = []
        received = lost = start = 0
        for number, count in marks:
            chunk = data_uv[start : start + count]
            start += count
            if count <= 0:
                continue
            found = self.tracker.push(number, t, count / fs)
            if found.kind == "duplicate":
                continue
            if found.kind == "reset" or found.lost:
                fill = self._fill(found, chunk)
                if fill is None:
                    _flush(pieces, run)
                    pieces.append(Gap(found.lost * count))
                    self._last = None
                else:
                    run.append(fill)
            run.append(chunk)
            real.append(chunk)
            self._last = float(chunk[-1])
            received += 1
            lost += found.lost
        _flush(pieces, run)
        if real:
            self.flat.push(np.concatenate(real), fs)
            self.monitor.add(received, lost)
        return _with_behind(pieces)

    def _fill(self, found: PacketStep, chunk: Floats) -> Floats | None:
        """Прямая от прошлого отсчёта до первого нового; None - такую потерю не заполнить."""
        if found.kind == "reset" or found.lost > self.cfg.max_fill_packets or self._last is None:
            return None
        line = np.linspace(self._last, float(chunk[0]), found.lost * chunk.size + 2)
        return np.asarray(line[1:-1], dtype=float)

    def status(self) -> LinkStatus:
        quality: LinkQuality = "flat" if self.flat.flat else self.monitor.level
        return LinkStatus(quality, self.monitor.share)

    def blocked_reason(self) -> str | None:
        """Почему сигналом сейчас пользоваться нельзя; None - можно (или только предупреждаем)."""
        if not self.cfg.block_on_bad:
            return None
        return link_reason(self.status())


def link_reason(status: LinkStatus) -> str | None:
    """Текст для плохой связи и плоского сигнала; для `ok` и `poor` причины нет."""
    if status.quality == "flat":
        return FLAT_REASON
    if status.quality == "bad":
        return BAD_LINK_REASON.format(percent=round((status.delivery or 0.0) * 100))
    return None


def _flush(pieces: list[Piece], run: list[Floats]) -> None:
    if run:
        pieces.append(Samples(np.concatenate(run)))
        run.clear()


def _with_behind(pieces: list[Piece]) -> list[Piece]:
    out: list[Piece] = []
    behind = 0
    for piece in reversed(pieces):
        if isinstance(piece, Samples):
            out.append(Samples(piece.data, behind))
            behind += piece.data.size
        else:
            out.append(piece)
            behind += piece.samples
    return out[::-1]
