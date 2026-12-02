"""Лицо мишени дартса по зонам очков: python -I make_face.py <выходной png>.

Без секторов и номеров 1-20: зелёный центр «2», оранжевое кольцо «1», красное внешнее кольцо «0», тонкие светлые границы.
Радиусы совпадают с `DartsTuning` (Assets/Scripts/Darts/DartsRules.cs), цвета зон 2 и 1 с `DartsGame`. Квадрат текстуры
накрывает диск мишени целиком (развёртка в build_darts.py). Материал без освещения. Цифры белые в тёмной обводке, стоят ниже центра
и не закрывают середину.
Только numpy и Pillow (шрифт встроенный, Aileron, общественное достояние), без внешних файлов.
"""

import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

SIZE = 2048
SCALE = 2  # рисуем крупнее и уменьшаем: гладкие края

BOARD_RADIUS = 0.3608  # м, DartsTuning.BoardRadius
ONE_RADIUS = 0.1712  # DartsTuning.OnePointRadius
TWO_RADIUS = 0.080  # DartsTuning.TwoPointRadius
BORDER = 0.0036  # толщина светлой границы зон, м

GREEN = (24, 190, 78)  # зелёный DartsGame.ZoneTwo, темнее: на нём читаются белые цифра и прицел
ORANGE = (240, 132, 6)  # DartsGame.ZoneOne
RED = (196, 30, 40)  # 0 очков
LINE = (240, 240, 232)

# цифра, высота (м), на сколько ниже центра мишени (м)
DIGITS = (("2", 0.052, 0.040), ("1", 0.062, 0.126), ("0", 0.080, 0.248))
DIGIT_FILL = (255, 255, 255, 255)
DIGIT_EDGE = (20, 14, 12, 255)
FILL_WEIGHT = 0.045  # утолщение белой цифры, доля высоты
EDGE_WIDTH = 0.150  # тёмная обводка вместе с утолщением, доля высоты


def pixels(metres: float, n: int) -> float:
    return metres / (2.0 * BOARD_RADIUS) * n


def disc(draw: ImageDraw.ImageDraw, n: int, radius: float, colour: tuple[int, int, int]) -> None:
    r, c = pixels(radius, n), n / 2.0
    draw.ellipse((c - r, c - r, c + r, c + r), fill=(*colour, 255))


def digit(image: Image.Image, text: str, height: float, below: float) -> None:
    n = image.width
    target = pixels(height, n)
    probe = ImageFont.load_default(size=1000)
    box = probe.getbbox(text)
    font = ImageFont.load_default(size=int(1000 * target / (box[3] - box[1])))
    draw = ImageDraw.Draw(image)
    at = (n / 2.0, n / 2.0 + pixels(below, n))
    for colour, width in ((DIGIT_EDGE, EDGE_WIDTH), (DIGIT_FILL, FILL_WEIGHT)):
        draw.text(at, text, font=font, fill=colour, anchor="mm", stroke_width=int(target * width), stroke_fill=colour)


def main(out: Path) -> None:
    n = SIZE * SCALE
    image = Image.new("RGBA", (n, n), (*RED, 255))
    draw = ImageDraw.Draw(image)
    for radius, colour in (
        (ONE_RADIUS + BORDER / 2, LINE),
        (ONE_RADIUS - BORDER / 2, ORANGE),
        (TWO_RADIUS + BORDER / 2, LINE),
        (TWO_RADIUS - BORDER / 2, GREEN),
    ):
        disc(draw, n, radius, colour)
    for text, height, below in DIGITS:
        digit(image, text, height, below)
    flat = np.asarray(image.convert("RGB").resize((SIZE, SIZE), Image.LANCZOS), dtype=np.float32)
    # лёгкая зернистость ткани, чтобы лицо не выглядело плоской заливкой рядом с деревом
    rng = np.random.RandomState(4)
    coarse = Image.fromarray((rng.rand(SIZE // 4, SIZE // 4) * 255).astype(np.uint8)).resize((SIZE, SIZE), Image.BICUBIC)
    grain = 0.93 + 0.07 * np.asarray(coarse, dtype=np.float32) / 255.0 + 0.05 * (rng.rand(SIZE, SIZE) - 0.5)
    Image.fromarray(np.clip(flat * grain[..., None], 0, 255).astype(np.uint8), "RGB").save(out)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
