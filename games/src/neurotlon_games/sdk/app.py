"""Основа игры на pygame-ce: игровой код пишет только `update`, `draw` и `result`.

Базовый класс сам: открывает окно, ждёт мост, проверяет, что датчики откалиброваны (калибровку
проводит лаунчер, игра её не запускает), отсчитывает «3-2-1», ведёт таймер и показывает его,
обрабатывает Esc (прервать с подтверждением) и потерю датчика (пауза, через 30 с — `aborted`),
в конце пишет `result.json` и выходит.

`pygame` импортируется внутри методов, чтобы `neurotlon_games.sdk` можно было
импортировать и тестировать без окна.
"""

from __future__ import annotations

import argparse
import logging
import math
import os
import sys
from collections.abc import Callable, Sequence
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .launch import LaunchError, LaunchInfo
from .result import ResultEntry, ResultError, ResultWriter
from .signals import Signals
from .timer import Timer

if TYPE_CHECKING:
    import pygame

log = logging.getLogger(__name__)

TIME_SCALE_ENV = "NEUROTLON_TIME_SCALE"
WINDOW_SIZE = (1280, 720)

BACKGROUND = (18, 20, 28)
TEXT = (235, 238, 245)
MUTED = (150, 156, 170)
ACCENT = (80, 200, 140)
WARN = (240, 180, 60)
DANGER = (230, 90, 90)

# Причины `aborted`, когда нет калибровки; те же тексты в кит Unity (NeurotlonReadiness.cs).
NOT_CALIBRATED_REASON = "датчики не откалиброваны: пройдите калибровку в лаунчере"
CALIBRATION_RESET_REASON = "калибровка датчиков сброшена"


class Phase(Enum):
    CONNECTING = "connecting"
    COUNTDOWN = "countdown"
    PLAYING = "playing"
    SENSOR_LOST = "sensor_lost"
    CONFIRM_ABORT = "confirm_abort"
    FINISHED = "finished"


def draw_text(
    surface: pygame.Surface,
    text: str,
    size: int,
    center: tuple[int, int],
    color: tuple[int, int, int] = TEXT,
) -> None:
    """Текст шрифтом pygame по умолчанию (кириллица есть), по центру точки."""
    import pygame

    font = pygame.font.Font(None, size)
    image = font.render(text, True, color)
    surface.blit(image, image.get_rect(center=center))


def draw_bar(
    surface: pygame.Surface,
    rect: tuple[int, int, int, int],
    value: float,
    color: tuple[int, int, int] = ACCENT,
) -> None:
    """Горизонтальная шкала 0…1."""
    import pygame

    x, y, w, h = rect
    pygame.draw.rect(surface, (50, 54, 66), rect, border_radius=6)
    filled = int(w * min(1.0, max(0.0, value)))
    if filled > 0:
        pygame.draw.rect(surface, color, (x, y, filled, h), border_radius=6)


def time_scale_from_env() -> float:
    """Только для проверок и разработки: `NEUROTLON_TIME_SCALE=5` ускоряет таймеры в 5 раз."""
    try:
        value = float(os.environ.get(TIME_SCALE_ENV, "1"))
    except ValueError:
        return 1.0
    return value if math.isfinite(value) and value > 0 else 1.0


class GameApp:
    """Наследник реализует `update`, `draw`, `result`; остальное — на базовом классе."""

    title = "Нейротлон"
    connect_timeout_s = 15.0
    countdown_s = 3
    lost_abort_s = 30.0
    calibration_lost_abort_s = (
        2.0  # `not_calibrated` в `sample` дольше этого: мост потерял калибровку
    )
    finish_show_s = 2.0
    failure_show_s = 3.0  # «Игра прервана» до закрытия
    confirm_guard_s = 0.5  # после открытия «Прервать игру?» клавиши не действуют

    def __init__(
        self, launch: LaunchInfo, signals: Signals, *, time_scale: float | None = None
    ) -> None:
        self.launch = launch
        self.signals = signals
        self.timer = Timer(launch.duration_s)
        self._writer = ResultWriter(launch)
        self._scale = time_scale if time_scale is not None else time_scale_from_env()
        self._phase = Phase.CONNECTING
        self._resume_phase = Phase.PLAYING  # куда вернуться из паузы без датчика
        self._confirm_return = Phase.PLAYING  # куда вернуться из «Прервать игру?»
        self._started = False
        self._waited_s = 0.0
        self._countdown_left = float(self.countdown_s)
        self._lost_s = 0.0
        self._lost_names: list[str] = []
        self._uncalibrated_s = 0.0
        self._finished_s = 0.0
        self._confirm_s = 0.0
        self._aborted = False
        self._written_reason: str | None = None

    # --- что реализует игра ---

    def start(self) -> None:
        """Вызывается один раз, когда отсчёт закончился и игра начинается."""

    def update(self, dt: float, signals: Signals) -> None:
        raise NotImplementedError

    def draw(self, surface: pygame.Surface) -> None:
        raise NotImplementedError

    def result(self) -> Sequence[ResultEntry]:
        """Записи по участникам `launch.participants`; зовётся один раз, когда время вышло."""
        raise NotImplementedError

    # --- состояние ---

    @property
    def phase(self) -> Phase:
        return self._phase

    @property
    def done(self) -> bool:
        """Результат записан и можно закрывать окно."""
        if self._phase is not Phase.FINISHED:
            return False
        show_s = self.failure_show_s if self._aborted else self.finish_show_s
        return self._finished_s >= show_s

    @property
    def aborted_reason(self) -> str | None:
        return self._written_reason if self._aborted else None

    @property
    def countdown_number(self) -> int:
        return max(1, math.ceil(self._countdown_left))

    # --- шаг ---

    def tick(self, dt: float, events: Sequence[Any] = ()) -> None:
        """Один кадр логики; `dt` в секундах реального времени."""
        self._handle_events(events)
        self._watch_calibration(dt)
        match self._phase:
            case Phase.CONNECTING:
                self._tick_connecting(dt)
            case Phase.COUNTDOWN:
                self._tick_countdown(dt * self._scale)
            case Phase.PLAYING:
                self._tick_playing(dt * self._scale)
            case Phase.SENSOR_LOST:
                self._tick_lost(dt * self._scale)
            case Phase.FINISHED:
                self._finished_s += dt * self._scale
            case Phase.CONFIRM_ABORT:
                self._confirm_s += dt

    def abort(self, reason: str) -> None:
        """Записать `aborted` и закончить."""
        if self._phase is Phase.FINISHED:
            return
        self._writer.write_aborted(reason)
        self._written_reason = reason
        self._aborted = True
        self._phase = Phase.FINISHED

    def _handle_events(self, events: Sequence[Any]) -> None:
        import pygame

        for event in events:
            if self._phase is Phase.FINISHED:
                return
            if event.type == pygame.QUIT:
                self.abort("окно игры закрыто")
            elif event.type == pygame.KEYDOWN:
                self._handle_key(event.key)

    def _handle_key(self, key: int) -> None:
        """Esc открывает «Прервать игру?»; в нём Enter продолжает, Esc прерывает."""
        import pygame

        if self._phase is not Phase.CONFIRM_ABORT:
            if key == pygame.K_ESCAPE:
                self._confirm_return = self._phase
                self._phase = Phase.CONFIRM_ABORT
                self._confirm_s = 0.0
        elif self._confirm_s < self.confirm_guard_s:
            return
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self._phase = self._confirm_return
        elif key == pygame.K_ESCAPE:
            self.abort("игра прервана оператором")

    def _tick_connecting(self, dt: float) -> None:
        if self.signals.connected and all(
            self.signals.sensor_state(n) is not None for n in self.signals.names
        ):
            self._enter_countdown()
            return
        self._waited_s += dt
        if self._waited_s >= self.connect_timeout_s:
            self.abort("нет связи с BCI-мостом")

    def _enter_countdown(self) -> None:
        """Мост ответил: датчики должны быть откалиброваны лаунчером (или эмулироваться)."""
        if self.signals.uncalibrated():
            self.abort(NOT_CALIBRATED_REASON)
        else:
            self._phase = Phase.COUNTDOWN

    def _watch_calibration(self, dt: float) -> None:
        """Мост перезапустился и калибровку не вернул: `not_calibrated` дольше 2 с — `aborted`."""
        if self._phase not in (Phase.COUNTDOWN, Phase.PLAYING, Phase.SENSOR_LOST):
            self._uncalibrated_s = 0.0
            return
        if not self.signals.calibration_lost():
            self._uncalibrated_s = 0.0
            return
        self._uncalibrated_s += dt
        if self._uncalibrated_s > self.calibration_lost_abort_s:
            self.abort(CALIBRATION_RESET_REASON)

    def _tick_countdown(self, dt: float) -> None:
        if self._enter_lost_if_needed(Phase.COUNTDOWN):
            return
        self._countdown_left -= dt
        if self._countdown_left <= 0:
            self._started = True
            self.start()
            self._phase = Phase.PLAYING

    def _tick_playing(self, dt: float) -> None:
        if self._enter_lost_if_needed(Phase.PLAYING):
            return
        self.timer.tick(dt)
        self.update(dt, self.signals)
        if self.timer.expired:
            self._finish()

    def _enter_lost_if_needed(self, came_from: Phase) -> bool:
        lost = self.signals.lost_signals()
        if not lost:
            return False
        self._lost_names = lost
        self._lost_s = 0.0
        self._resume_phase = came_from
        self._phase = Phase.SENSOR_LOST
        return True

    def _tick_lost(self, dt: float) -> None:
        lost = self.signals.lost_signals()
        if not lost:
            self._phase = self._resume_phase
            return
        self._lost_names = lost
        self._lost_s += dt
        if self._lost_s >= self.lost_abort_s:
            self.abort(f"датчик не вернулся за {self.lost_abort_s:g} с: {', '.join(lost)}")

    def _finish(self) -> None:
        try:
            self._writer.write_finished(self.result())
        except ResultError as exc:
            log.error("игра вернула недопустимый результат: %s", exc)
            self.abort(f"недопустимый результат игры: {exc}")
            return
        self._phase = Phase.FINISHED

    # --- отрисовка ---

    def render(self, surface: pygame.Surface) -> None:
        import pygame

        surface.fill(BACKGROUND)
        width, height = surface.get_size()
        mid = (width // 2, height // 2)
        match self._phase:
            case Phase.CONNECTING:
                draw_text(surface, "Подключение к датчикам…", 56, mid)
            case Phase.COUNTDOWN:
                draw_text(surface, "Приготовьтесь", 56, (mid[0], mid[1] - 120), MUTED)
                draw_text(surface, str(self.countdown_number), 280, mid, ACCENT)
            case Phase.PLAYING:
                self.draw(surface)
                self._render_hud(surface, width)
            case Phase.SENSOR_LOST | Phase.CONFIRM_ABORT:
                if self._started:
                    self.draw(surface)
                    self._render_hud(surface, width)
                veil = pygame.Surface((width, height), pygame.SRCALPHA)
                veil.fill((0, 0, 0, 190))
                surface.blit(veil, (0, 0))
                if self._phase is Phase.SENSOR_LOST:
                    self._render_lost(surface, mid)
                else:
                    draw_text(surface, "Прервать игру?", 80, (mid[0], mid[1] - 40), WARN)
                    draw_text(surface, "Enter — играть дальше", 44, (mid[0], mid[1] + 40))
                    draw_text(surface, "Esc — прервать", 44, (mid[0], mid[1] + 90))
            case Phase.FINISHED:
                text = "Игра прервана" if self._aborted else "Игра окончена"
                draw_text(surface, text, 96, mid, DANGER if self._aborted else ACCENT)

    def _render_hud(self, surface: pygame.Surface, width: int) -> None:
        draw_text(surface, self.timer.label(), 72, (width // 2, 40))

    def _render_lost(self, surface: pygame.Surface, mid: tuple[int, int]) -> None:
        left = max(0, math.ceil(self.lost_abort_s - self._lost_s))
        draw_text(surface, "Датчик потерян", 90, (mid[0], mid[1] - 60), DANGER)
        draw_text(surface, "Игра на паузе, проверьте датчик", 44, mid)
        draw_text(
            surface,
            f"Если связь не вернётся, игра прервётся через {left} с",
            36,
            (mid[0], mid[1] + 60),
            MUTED,
        )

    # --- запуск ---

    def run(self, *, windowed: bool = False) -> int:
        """Окно и цикл до конца игры; возвращает код выхода процесса."""
        import pygame

        pygame.init()
        try:
            fullscreen = self.launch.fullscreen and not windowed
            if fullscreen:
                screen = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
                pygame.mouse.set_visible(False)
            else:
                screen = pygame.display.set_mode(WINDOW_SIZE)
            pygame.display.set_caption(self.title)
            clock = pygame.time.Clock()
            while not self.done:
                dt = clock.tick(60) / 1000.0
                self.tick(dt, pygame.event.get())
                self.render(screen)
                pygame.display.flip()
        finally:
            pygame.quit()
        return 0


def run_game(
    factory: Callable[[LaunchInfo, Signals], GameApp], argv: Sequence[str] | None = None
) -> int:
    """Точка входа игры: `--launch` -> мост -> игра -> код выхода."""
    parser = argparse.ArgumentParser(description="Игра Нейротлона")
    parser.add_argument("--launch", required=True, help="путь к launch.json")
    parser.add_argument("--windowed", action="store_true", help="в окне (разработка)")
    # `neurotlon-game-check --trial-seconds` дописывает его к любой игре
    parser.add_argument("--trial-seconds", type=float, help="параметр Unity-игр, не используется")
    parser.add_argument("--tutorial-read-seconds", type=float, help="то же: здесь нет обучения")
    args = parser.parse_args(argv)
    try:
        launch = LaunchInfo.from_file(Path(args.launch))
    except LaunchError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2
    signals = Signals.connect(launch)
    try:
        return factory(launch, signals).run(windowed=args.windowed)
    finally:
        signals.close()
