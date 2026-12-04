"""Качество потока датчика: потери пакетов по их номерам и по часам, доля доставки, плоский сигнал.

Чистый код: без SDK и потоков; часы передаёт вызывающий. Номер пакета растёт на единицу и
начинается с нуля после круга, длина которого зависит от датчика (`PACKET_MODULUS`). Callibri шлёт
пакеты по 9 отсчётов, BrainBit (`EegLink`) по 2; потери BrainBit видны и по номерам, и по тому,
сколько отсчётов пришло за время: частота прихода считается по часам, а не по числу отсчётов.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from ..devices.base import PACKET_MODULUS
from ..source import Clock, LinkQuality, LinkStatus

Floats = NDArray[np.float64]
PacketMarks = Sequence[tuple[int, int]]
"""На каждый пакет пачки: его номер и сколько в нём отсчётов."""

LATE_PACKETS = 50  # номер чуть меньше прежнего без паузы: опоздавший повтор
LATE_WINDOW_S = 1.0
LOSS_SLACK_S = 3.0  # потеряно по номерам больше, чем прошло времени плюс запас: счётчик сброшен

EMG_TITLE = "ЭМГ"
EEG_TITLE = "ЭЭГ"
BAD_LINK_REASON = "Плохая связь с датчиком {title}: доходит {percent} %"
RECOVERING_REASON = "Восстанавливаем связь с датчиком {title}…"
GAVE_UP_REASON = "Связь с датчиком не восстановилась: выключите и включите датчик"
FLAT_REASON = (
    "Сигнал ЭМГ плоский: датчик не передаёт сигнал. "
    "Проверьте, что электроды подключены к датчику и прилегают к коже"
)
RAIL_REASON = (
    "Сигнал ЭМГ упирается в предел: электрод отходит или пересох. "
    "Прижмите датчик плотнее или замените электроды и подождите 10 секунд"
)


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
    rail_clear_share: float = 0.3  # насыщение снимается, когда доля ниже этой
    clear_s: float = 2.0  # и держится ниже столько секунд отсчётов: состояние не мигает
    block_on_bad: bool = True  # плохая связь или плоский сигнал: без рывков и калибровки
    # ЭЭГ: доля по часам считается за более длинное окно - паузы прихода сглаживаются
    rate_window_s: float = 10.0
    rate_min_s: float = 3.0  # меньше наблюдали: о доле по часам не судим
    time_gap_s: float = 0.25  # отсчётов не хватает больше чем на столько: разрыв по часам
    ahead_s: float = 0.5  # отсчётов больше, чем прошло времени: привязка к часам заново
    max_gap_s: float = 30.0  # самый длинный разрыв, который заполняется пустыми отсчётами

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
        if not 0 <= self.rail_clear_share < self.rail_share:
            raise ValueError("rail_clear_share: от 0 и меньше rail_share")
        for name in ("clear_s", "rate_window_s", "time_gap_s", "ahead_s", "max_gap_s"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name}: нужно положительное число")
        if not 0 < self.rate_min_s <= self.rate_window_s:
            raise ValueError("rate_min_s: больше 0 и не больше rate_window_s")
        if self.max_fill_packets < 0 or self.min_packets < 1:
            raise ValueError("max_fill_packets не меньше 0, min_packets не меньше 1")
        if self.flat_std_uv < 0:
            raise ValueError("flat_std_uv: нужно число не меньше нуля")


@dataclass(frozen=True)
class PacketStep:
    """Что значит очередной номер: первый, следующий (с потерями), повтор или сброс счётчика."""

    kind: Literal["first", "next", "duplicate", "reset"]
    lost: int = 0


def packet_step(
    prev: int | None, number: int, *, modulus: int, elapsed_s: float, packet_s: float
) -> PacketStep:
    """`elapsed_s` - сколько прошло с прихода пакета `prev`, `packet_s` - длительность пакета,
    `modulus` - длина круга номеров этого датчика."""
    if prev is None:
        return PacketStep("first")
    if elapsed_s >= modulus * packet_s:  # прошёл целый круг: сколько пропало, по номеру не узнать
        return PacketStep("reset")
    delta = (number - prev) % modulus
    if delta == 0:
        return PacketStep("duplicate")
    if delta >= modulus - LATE_PACKETS and elapsed_s < LATE_WINDOW_S:
        return PacketStep("duplicate")
    lost = delta - 1
    plausible = (max(0.0, elapsed_s) + LOSS_SLACK_S) / packet_s
    if delta > modulus // 2 or lost > plausible:
        return PacketStep("reset")
    return PacketStep("next", lost)


class PacketTracker:
    """Помнит прошлый номер; один экземпляр на один поток пакетов."""

    def __init__(self, modulus: int) -> None:
        self.modulus = modulus
        self.reset()

    def reset(self) -> None:
        self.last: int | None = None
        self._at = 0.0

    def push(self, number: int, now: float, packet_s: float) -> PacketStep:
        found = packet_step(
            self.last, number, modulus=self.modulus, elapsed_s=now - self._at, packet_s=packet_s
        )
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


SignalFault = Literal["flat", "rail"]


class FlatDetector:
    """Плоский сигнал или насыщение по последним `flat_window_s` секундам отсчётов (мкВ).

    `flat` - сигнала нет (разброс почти ноль), `rail` - заметная доля отсчётов на пределе входа
    или на одном крайнем значении (так выглядит отходящий или пересохший электрод: постоянная
    составляющая уплывает к пределу). Состояние ставится сразу, а снимается, только когда
    `clear_s` секунд подряд окно чистое (насыщение - ниже `rail_clear_share`): на границе
    порога оно не мигает.
    """

    def __init__(self, cfg: LinkConfig) -> None:
        self._cfg = cfg
        self.reset()

    def reset(self) -> None:
        self._tail: Floats = np.zeros(0)
        self.fault: SignalFault | None = None
        self.std_uv = 0.0
        self.rail = 0.0  # доля отсчётов на пределе
        self._clean_n = 0  # отсчётов подряд, на которых окно чистое

    @property
    def flat(self) -> bool:
        """Сигналом пользоваться нельзя (плоский или в насыщении)."""
        return self.fault is not None

    def push(self, samples_uv: Floats, fs: float) -> None:
        size = max(2, round(fs * self._cfg.flat_window_s))
        self._tail = np.concatenate([self._tail, samples_uv])[-size:]
        if self._tail.size < size:
            return
        cfg = self._cfg
        x = self._tail
        self.std_uv = float(np.std(x))
        at_limit = np.mean(np.abs(x) >= cfg.rail_uv)
        at_min = np.mean(x - x.min() <= cfg.flat_std_uv)
        at_max = np.mean(x.max() - x <= cfg.flat_std_uv)
        self.rail = float(max(at_limit, at_min, at_max))
        found: SignalFault | None = None
        if self.std_uv <= cfg.flat_std_uv:
            found = "flat"
        elif self.rail >= cfg.rail_share:
            found = "rail"
        if found is not None:
            self.fault, self._clean_n = found, 0
            return
        if self.fault is None:
            return
        clean = self.rail < cfg.rail_clear_share
        self._clean_n = self._clean_n + samples_uv.size if clean else 0
        if self._clean_n >= fs * cfg.clear_s:
            self.fault, self._clean_n = None, 0


@dataclass(frozen=True)
class Samples:
    """Непрерывный кусок отсчётов (ЭМГ - мкВ, (n,); ЭЭГ - вольты, (n, 4)).

    `behind` - сколько отсчётов пачки идёт после него."""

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
        self.tracker = PacketTracker(PACKET_MODULUS["callibri"])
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
        quality: LinkQuality = self.flat.fault or self.monitor.level
        return LinkStatus(quality, self.monitor.share)

    def healthy(self) -> bool:
        """Связь годится (сигнал может быть плоским: это электроды, а не связь)."""
        return self.monitor.level != "bad"

    def blocked_reason(self) -> str | None:
        """Почему сигналом сейчас пользоваться нельзя; None - можно (или только предупреждаем)."""
        if not self.cfg.block_on_bad:
            return None
        return link_reason(self.status())


def link_reason(status: LinkStatus, title: str = EMG_TITLE) -> str | None:
    """Текст для плохой связи, восстановления и негодного сигнала; для `ok` и `poor` - None."""
    if status.gave_up:
        return GAVE_UP_REASON
    if status.quality == "flat":
        return FLAT_REASON
    if status.quality == "rail":
        return RAIL_REASON
    if status.quality == "recovering":
        return RECOVERING_REASON.format(title=title)
    if status.quality == "bad":
        percent = round((status.delivery or 0.0) * 100)
        return BAD_LINK_REASON.format(title=title, percent=percent)
    return None


class RateMeter:
    """Доля отсчётов, пришедших за последние `rate_window_s` секунд, от ожидаемой по часам."""

    def __init__(self, cfg: LinkConfig, clock: Clock) -> None:
        self._cfg = cfg
        self._clock = clock
        self.reset()

    def reset(self) -> None:
        self._window: deque[tuple[float, int]] = deque()
        self._count = 0
        self._since: float | None = None  # первый приход после сброса

    def add(self, samples: int) -> None:
        now = self._clock()
        if self._since is None:
            self._since = now
            return  # отсчёты первой пачки накоплены до начала наблюдения
        self._window.append((now, samples))
        self._count += samples

    def share(self, fs: float) -> float | None:
        """None - наблюдали слишком мало."""
        now = self._clock()
        if self._since is None or fs <= 0:
            return None
        limit = now - self._cfg.rate_window_s
        while self._window and self._window[0][0] <= limit:
            self._count -= self._window.popleft()[1]
        span = min(self._cfg.rate_window_s, now - self._since)
        if span < self._cfg.rate_min_s:
            return None
        return min(1.0, self._count / (fs * span))


DUPLICATE_LIMIT = 20  # столько повторных номеров подряд: номерам не верим, только часам


class EegLink:
    """Связь BrainBit: разбирает пачки (n, 4) по номерам отсчётов и по часам.

    Ход отсчётов привязан к часам: пачка, перед которой не хватает отсчётов больше чем на
    `time_gap_s`, получает перед собой `Gap`; так же `catch_up` во время тишины. Обработка
    видит разрыв как пустые отсчёты, и шаги по расписанию идут по реальному времени, а не
    растягиваются при потерях. Доля доставки - по номерам пакетов и по часам, берётся худшая.
    """

    def __init__(self, cfg: LinkConfig, clock: Clock, fs: float) -> None:
        self.cfg = cfg
        self.fs = float(fs)
        self._clock = clock
        self.tracker = PacketTracker(PACKET_MODULUS["brainbit"])
        self.monitor = LinkMonitor(cfg, clock)
        self.rate = RateMeter(cfg, clock)
        self.numbered = True  # номерам можно верить
        self.level: LinkQuality = "ok"
        self.filled = 0  # отсчётов вставлено вместо потерянных (интерполяция и разрывы)
        self._duplicates = 0
        self._t0: float | None = None  # момент отсчёта номер 0 потока
        self._have = 0  # отсчётов потока, считая вставленные
        self._caught = 0  # вставлено в тишине: потеря по номерам после неё уже учтена
        self._last: Floats | None = None

    def reset(self) -> None:
        """Переподключение или перезапуск потока: всё считается заново."""
        self.tracker.reset()
        self.monitor.reset()
        self.rate.reset()
        self.level = "ok"
        self._t0 = None
        self._have = 0
        self._caught = 0
        self._last = None

    def ingest(self, volts: Floats, marks: PacketMarks | None, t: float) -> list[Piece]:
        """Пачка (n, 4), пришедшая в момент `t` (последний отсчёт)."""
        if volts.ndim != 2 or len(volts) == 0:
            return []
        self.rate.add(len(volts))
        usable = self.numbered and marks is not None and sum(c for _, c in marks) == len(volts)
        pieces: list[Piece] = (
            self._by_numbers(volts, marks, t) if usable and marks else [Samples(volts)]
        )
        pieces = self._minus_caught(pieces)
        span = sum(p.data.shape[0] if isinstance(p, Samples) else p.samples for p in pieces)
        if self._t0 is None:
            self._t0 = t - span / self.fs
        missing = round((t - self._t0) * self.fs) - (self._have + span)
        if missing > self.cfg.time_gap_s * self.fs:
            gap = min(missing, round(self.cfg.max_gap_s * self.fs))
            pieces.insert(0, Gap(gap))
            self.filled += gap
            span += gap
            self._last = None
        self._have += span
        if missing < -self.cfg.ahead_s * self.fs or missing > self.cfg.max_gap_s * self.fs:
            self._t0 = t - self._have / self.fs
        self._update_level()
        return _with_behind(pieces)

    def catch_up(self, now: float) -> int:
        """Тишина дольше `time_gap_s`: сколько пустых отсчётов вставить, чтобы догнать часы."""
        if self._t0 is None:
            self._update_level()
            return 0
        missing = round((now - self._t0) * self.fs) - self._have
        self._update_level()
        if missing <= self.cfg.time_gap_s * self.fs:
            return 0
        gap = min(missing, round(self.cfg.max_gap_s * self.fs))
        self._have += gap
        self.filled += gap
        self._caught += gap
        self._last = None
        if missing > gap:
            self._t0 = now - self._have / self.fs
        return gap

    def _minus_caught(self, pieces: list[Piece]) -> list[Piece]:
        """Разрыв по номерам после тишины: часть, уже вставленная `catch_up`, не повторяется."""
        caught, self._caught = self._caught, 0
        out: list[Piece] = []
        for piece in pieces:
            if isinstance(piece, Gap) and caught:
                take = min(piece.samples, caught)
                caught -= take
                self.filled -= take
                if piece.samples > take:
                    out.append(Gap(piece.samples - take))
                continue
            out.append(piece)
        return out

    def _by_numbers(self, volts: Floats, marks: PacketMarks, t: float) -> list[Piece]:
        pieces: list[Piece] = []
        run: list[Floats] = []
        received = lost = start = 0
        for number, count in marks:
            chunk = volts[start : start + count]
            start += count
            if count <= 0:
                continue
            found = self.tracker.push(number, t, count / self.fs)
            if found.kind == "duplicate":
                self._duplicates += 1
                if self._duplicates >= DUPLICATE_LIMIT:
                    self.numbered = False  # номер не растёт: SDK его не заполняет
                run.append(chunk)  # отсчёт настоящий, только номер повторился
                continue
            self._duplicates = 0
            if found.lost:
                hole = found.lost * count
                if found.lost <= self.cfg.max_fill_packets and self._last is not None:
                    line = np.linspace(self._last, chunk[0], hole + 2)[1:-1]
                    run.append(np.asarray(line, dtype=float))
                else:
                    _flush(pieces, run)
                    pieces.append(Gap(hole))
                self.filled += hole
            run.append(chunk)
            self._last = np.asarray(chunk[-1], dtype=float)
            received += 1
            lost += found.lost
        _flush(pieces, run)
        if received:
            self.monitor.add(received, lost)
        return pieces

    def delivery(self) -> float | None:
        """Доля по номерам пакетов; без номеров - по часам. None - пока неизвестна.

        Тишину (датчик не шлёт ничего) номера не видят: её видит самовосстановление по
        `silent_for`, а в расписании она становится разрывом. По часам при номерах доля не
        судится: короткая пауза потока не должна обрывать калибровку."""
        share = self.monitor.share if self.numbered else None
        return share if share is not None else self.rate.share(self.fs)

    def _update_level(self) -> None:
        self.monitor.refresh()
        share = self.delivery()
        if share is not None:
            self.level = link_level(share, self.level, self.cfg)

    def status(self) -> LinkStatus:
        return LinkStatus(self.level, self.delivery())

    def healthy(self) -> bool:
        return self.level != "bad"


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
            behind += len(piece.data)
        else:
            out.append(piece)
            behind += piece.samples
    return out[::-1]
