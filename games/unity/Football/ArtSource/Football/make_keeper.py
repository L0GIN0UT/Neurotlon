"""Картинка манекена-вратаря: нарисованный футболист на щите, вырезанном по силуэту.

Запуск: uv run --with pillow --with numpy python -I make_keeper.py <выходной png>

Контур читается из `Assets/Scripts/Football/FootballKeeperShape.cs`: те же точки, обо что бьётся
мяч, вырезают щит (прозрачный фон). Внутри белого щита с тонкой кромкой нарисован вымышленный
футболист: лицо, волосы, футболка с номером, шорты, гетры, бутсы, складки и тени. Только numpy и
Pillow (шрифт встроенный, Aileron, общественное достояние); чужих изображений и логотипов нет.
"""

import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

SHAPE = Path(__file__).resolve().parents[2] / "Assets" / "Scripts" / "Football" / "FootballKeeperShape.cs"
WIDTH, HEIGHT = 0.72, 1.15  # KeeperShape.DesignWidth, DesignHeight
SIZE = (720, 1150)  # пикселей: 1000 на метр
SS = 3  # рисуем крупнее и уменьшаем: гладкие края
K = 1000.0 * SS

BOARD = (244, 244, 240)
EDGE = (120, 124, 132)
SKIN = (226, 172, 132)
SKIN_DARK = (178, 124, 92)
HAIR = (62, 40, 26)
SHIRT = (250, 198, 18)
SHIRT_DARK = (190, 140, 6)
SHORTS = (24, 62, 156)
SHORTS_DARK = (12, 34, 96)
SOCK = (196, 30, 42)
SOCK_DARK = (128, 16, 28)
BOOT = (24, 24, 30)
GLOVE = (38, 190, 100)
GLOVE_DARK = (18, 112, 58)
WHITE = (252, 252, 250)
INK = (40, 28, 24)


def outline() -> list[list[tuple[float, float]]]:
    text = SHAPE.read_text(encoding="utf-8")
    block = text[text.index("// outline-begin") : text.index("// outline-end")]
    polygons = []
    for body in re.findall(r"new\[\] \{([^}]*)\}", block):
        numbers = [float(v.strip().rstrip("f")) for v in body.split(",") if v.strip()]
        polygons.append(list(zip(numbers[::2], numbers[1::2], strict=True)))
    if not polygons:
        raise SystemExit("контур не найден в " + str(SHAPE))
    return polygons


def px(x: float, y: float) -> tuple[float, float]:
    return (x + WIDTH / 2) * K, (HEIGHT - y) * K


def canvas_size() -> tuple[int, int]:
    return SIZE[0] * SS, SIZE[1] * SS


def silhouette() -> Image.Image:
    mask = Image.new("L", canvas_size(), 0)
    d = ImageDraw.Draw(mask)
    for polygon in outline():
        d.polygon([px(*p) for p in polygon], fill=255)
    return mask


class Painter:
    def __init__(self, image: Image.Image) -> None:
        self.image = image

    def shape(self, points: list[tuple[float, float]], fill: tuple[int, ...], edge: tuple[int, ...] | None = None) -> None:
        d = ImageDraw.Draw(self.image, "RGBA")
        d.polygon([px(*p) for p in points], fill=fill)
        if edge:
            d.line([px(*p) for p in [*points, points[0]]], fill=edge, width=int(0.003 * K), joint="curve")

    def oval(self, x: float, y: float, rx: float, ry: float, fill: tuple[int, ...]) -> None:
        d = ImageDraw.Draw(self.image, "RGBA")
        d.ellipse((*px(x - rx, y + ry), *px(x + rx, y - ry)), fill=fill)

    def line(self, points: list[tuple[float, float]], fill: tuple[int, ...], width: float) -> None:
        d = ImageDraw.Draw(self.image, "RGBA")
        d.line([px(*p) for p in points], fill=fill, width=max(1, int(width * K)), joint="curve")

    def soft(self, points: list[tuple[float, float]], colour: tuple[int, int, int], alpha: int, width: float, blur: float) -> None:
        """Размытый штрих: складка или тень."""
        layer = Image.new("RGBA", self.image.size, (*colour, 0))
        ImageDraw.Draw(layer).line([px(*p) for p in points], fill=(*colour, alpha), width=int(width * K), joint="curve")
        self.image.alpha_composite(layer.filter(ImageFilter.GaussianBlur(blur * K)))


def mirrored(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    return [(-x, y) for x, y in points]


def legs(p: Painter) -> None:
    for side in (1, -1):
        def m(points: list[tuple[float, float]], s: int = side) -> list[tuple[float, float]]:
            return [(s * x, y) for x, y in points]

        p.shape(m([(0.003, 0.285), (0.108, 0.285), (0.103, 0.345), (0.122, 0.43), (0.006, 0.43)]), SKIN)
        p.shape(m([(0.004, 0.105), (0.098, 0.105), (0.110, 0.265), (0.106, 0.305), (0.005, 0.305)]), SOCK, SOCK_DARK)
        p.shape(m([(0.006, 0.282), (0.108, 0.282), (0.106, 0.300), (0.006, 0.300)]), WHITE)
        p.soft(m([(0.085, 0.12), (0.100, 0.27)]), SOCK_DARK, 200, 0.022, 0.008)
        p.soft(m([(0.030, 0.13), (0.040, 0.27)]), (255, 110, 110), 120, 0.014, 0.008)
        p.soft(m([(0.090, 0.31), (0.108, 0.42)]), SKIN_DARK, 210, 0.022, 0.008)
        p.soft(m([(0.030, 0.345), (0.060, 0.350)]), SKIN_DARK, 150, 0.012, 0.006)  # колено
        boot = [(0.004, 0.048), (0.120, 0.048), (0.126, 0.074), (0.102, 0.112), (0.060, 0.122), (0.006, 0.112)]
        p.shape(m(boot), BOOT, (0, 0, 0))
        p.line(m([(0.030, 0.062), (0.085, 0.100)]), WHITE, 0.008)
        p.line(m([(0.052, 0.060), (0.103, 0.090)]), WHITE, 0.008)
        for k in range(3):
            p.line(m([(0.020, 0.088 + 0.010 * k), (0.045, 0.094 + 0.010 * k)]), (220, 220, 224), 0.003)
        p.shape(m([(0.006, 0.040), (0.124, 0.040), (0.122, 0.052), (0.006, 0.052)]), (200, 202, 208))
        for k in range(4):
            p.oval(side * (0.022 + 0.028 * k), 0.040, 0.006, 0.005, (90, 92, 98))
    p.line([(0.0, 0.05), (0.0, 0.42)], (60, 30, 24, 200), 0.004)  # ноги сомкнуты


def shorts(p: Painter) -> None:
    right = [(0.0, 0.405), (0.022, 0.392), (0.128, 0.392), (0.150, 0.585), (0.0, 0.585)]
    p.shape(right, SHORTS)
    p.shape(mirrored(right), SHORTS)
    p.line([(0.0, 0.40), (0.0, 0.50)], SHORTS_DARK, 0.006)
    for side in (1, -1):
        p.soft([(side * 0.115, 0.40), (side * 0.138, 0.575)], SHORTS_DARK, 220, 0.030, 0.010)
        p.soft([(side * 0.010, 0.495), (side * 0.095, 0.425)], SHORTS_DARK, 190, 0.012, 0.006)
        p.soft([(side * 0.025, 0.540), (side * 0.100, 0.505)], (90, 130, 220), 150, 0.012, 0.007)
        p.line([(side * 0.122, 0.40), (side * 0.143, 0.57)], WHITE, 0.010)


def shirt(p: Painter) -> None:
    body = [(-0.144, 0.558), (0.144, 0.558), (0.148, 0.682), (0.180, 0.815), (0.140, 0.862), (0.055, 0.893),
            (-0.055, 0.893), (-0.140, 0.862), (-0.180, 0.815), (-0.148, 0.682)]
    p.shape(body, SHIRT, SHIRT_DARK)
    for side in (1, -1):
        p.soft([(side * 0.135, 0.57), (side * 0.138, 0.69), (side * 0.165, 0.80)], SHIRT_DARK, 230, 0.036, 0.012)
        p.soft([(side * 0.150, 0.800), (side * 0.060, 0.735)], SHIRT_DARK, 190, 0.012, 0.007)
        p.soft([(side * 0.135, 0.655), (side * 0.045, 0.610)], SHIRT_DARK, 170, 0.010, 0.006)
        p.soft([(side * 0.080, 0.845), (side * 0.040, 0.760)], (255, 238, 130), 170, 0.018, 0.010)
    p.soft([(-0.13, 0.575), (0.0, 0.590), (0.13, 0.575)], SHIRT_DARK, 160, 0.016, 0.008)
    p.line([(-0.058, 0.892), (-0.030, 0.862), (0.0, 0.848), (0.030, 0.862), (0.058, 0.892)], SHORTS, 0.016)
    font = ImageFont.load_default(size=int(0.15 * K))
    ImageDraw.Draw(p.image).text(px(0.0, 0.700), "1", font=font, fill=SHORTS, anchor="mm", stroke_width=int(0.006 * K), stroke_fill=WHITE)


def arms(p: Painter) -> None:
    for side in (1, -1):
        def m(points: list[tuple[float, float]], s: int = side) -> list[tuple[float, float]]:
            return [(s * x, y) for x, y in points]

        skin = [(0.190, 0.815), (0.280, 0.915), (0.340, 1.045), (0.272, 1.050), (0.222, 0.955), (0.155, 0.880)]
        p.shape(m(skin), SKIN)
        p.soft(m([(0.205, 0.815), (0.285, 0.920), (0.335, 1.035)]), SKIN_DARK, 220, 0.016, 0.006)
        sleeve = [(0.128, 0.860), (0.182, 0.782), (0.248, 0.862), (0.188, 0.936)]
        p.shape(m(sleeve), SHIRT, SHIRT_DARK)
        p.line(m([(0.246, 0.862), (0.188, 0.934)]), SHORTS, 0.013)
        p.soft(m([(0.150, 0.862), (0.205, 0.866)]), SHIRT_DARK, 190, 0.010, 0.005)
        glove = [(0.268, 1.038), (0.342, 1.032), (0.350, 1.108), (0.330, 1.138), (0.280, 1.138), (0.262, 1.100)]
        p.shape(m(glove), GLOVE, GLOVE_DARK)
        p.shape(m([(0.268, 1.036), (0.343, 1.030), (0.344, 1.052), (0.267, 1.058)]), WHITE, GLOVE_DARK)
        for k in range(3):
            x = 0.285 + 0.018 * k
            p.line(m([(x, 1.088), (x + 0.002, 1.134)]), GLOVE_DARK, 0.003)
        p.oval(side * 0.300, 1.078, 0.017, 0.014, (236, 240, 236, 210))


def head(p: Painter) -> None:
    p.shape([(-0.040, 0.875), (0.040, 0.875), (0.040, 0.945), (-0.040, 0.945)], SKIN)
    p.soft([(-0.038, 0.928), (0.0, 0.917), (0.038, 0.928)], SKIN_DARK, 230, 0.018, 0.006)  # тень под подбородком
    for side in (1, -1):
        p.oval(side * 0.083, 1.018, 0.015, 0.022, SKIN)
        p.oval(side * 0.084, 1.018, 0.006, 0.011, (*SKIN_DARK, 200))
    p.oval(0.0, 1.022, 0.082, 0.099, SKIN)
    p.soft([(0.066, 0.975), (0.074, 1.030), (0.066, 1.080)], SKIN_DARK, 170, 0.020, 0.009)
    hair = [(-0.090, 1.018), (-0.092, 1.075), (-0.066, 1.115), (-0.022, 1.130), (0.034, 1.127), (0.076, 1.105),
            (0.092, 1.062), (0.088, 1.018), (0.074, 1.052), (0.050, 1.078), (0.008, 1.088), (-0.030, 1.076), (-0.072, 1.056)]
    p.shape(hair, HAIR)
    for k in range(7):
        x = -0.062 + 0.020 * k
        p.line([(x, 1.090 + 0.004 * (k % 2)), (x + 0.016, 1.120 - 0.002 * k)], (112, 76, 48, 190), 0.003)
    for side in (1, -1):
        p.line([(side * 0.018, 1.048), (side * 0.036, 1.054), (side * 0.054, 1.049)], HAIR, 0.007)
        p.oval(side * 0.034, 1.028, 0.014, 0.0085, WHITE)
        p.oval(side * 0.032, 1.028, 0.0068, 0.0075, (74, 92, 112))
        p.oval(side * 0.032, 1.028, 0.0032, 0.0036, INK)
        p.line([(side * 0.020, 1.034), (side * 0.034, 1.038), (side * 0.049, 1.033)], INK, 0.0028)
        p.oval(side * 0.050, 0.990, 0.016, 0.010, (214, 124, 104, 40))
    p.soft([(0.006, 1.030), (0.012, 0.992)], SKIN_DARK, 200, 0.007, 0.003)
    p.line([(-0.013, 0.986), (0.0, 0.981), (0.013, 0.986)], SKIN_DARK, 0.004)
    p.line([(-0.028, 0.958), (-0.012, 0.953), (0.0, 0.955), (0.012, 0.953), (0.028, 0.958)], (150, 66, 60), 0.0055)
    p.soft([(-0.018, 0.940), (0.018, 0.940)], (246, 204, 170), 150, 0.008, 0.004)


def main(out: Path) -> None:
    mask = silhouette()
    image = Image.new("RGBA", canvas_size(), (*BOARD, 255))
    painter = Painter(image)
    base = [(-0.145, 0.0), (0.145, 0.0), (0.145, 0.035), (-0.145, 0.035)]
    painter.shape(base, (70, 74, 82))
    legs(painter)
    shorts(painter)
    arms(painter)
    shirt(painter)
    head(painter)
    # кромка щита: тонкая серая полоса по краю вырезанного силуэта
    inner = mask.filter(ImageFilter.MinFilter(int(0.004 * K) | 1))
    rim = ImageChops.subtract(mask, inner)
    image.paste(Image.new("RGBA", image.size, (*EDGE, 255)), (0, 0), rim)
    # объём печати: свет сверху слева и лёгкая зернистость
    w, h = image.size
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    light = 1.04 - 0.10 * (yy / h) - 0.05 * (xx / w)
    grain = 1.0 + 0.035 * (np.random.RandomState(7).rand(h // 3, w // 3).repeat(3, 0).repeat(3, 1) - 0.5)
    rgb = np.asarray(image.convert("RGB"), dtype=np.float32) * (light * grain)[..., None]
    result = Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8), "RGB")
    # цвет щита расходится и за вырез, чтобы на краях при сглаживании не было тёмной каймы
    result.putalpha(mask)
    result.resize(SIZE, Image.LANCZOS).save(out)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
