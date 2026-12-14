"""Закрашивает чужую надпись на трибуне в панораме стадиона (Poly Haven, `orlando_stadium_2k.hdr`).

    python -I patch_stadium_sky.py <входной.hdr> [<выходной.hdr>]

Без второго аргумента файл правится на месте. Меняются только пиксели надписи на белой полосе трибуны:
строки с ней перекодируются, все остальные байты файла (небо, свет, диапазон HDR) копируются как есть.
Заливка берётся из той же полосы по бокам от надписи, поэтому повторный запуск ничего не меняет.
"""

import sys

import numpy as np

WIDTH, HEIGHT = 2048, 1024
# Прямоугольник надписи «STADIUM MANAGEMENT SA» в пикселях панорамы: [x0, x1) x [y0, y1).
X0, X1, Y0, Y1 = 982, 1055, 471, 476
# Чистые участки той же белой полосы: образцы яркости по краям и фактуры.
LEFT = slice(940, X0)
RIGHT = slice(X1, 1094)
EDGE = 6  # по стольким пикселям рядом с надписью берётся цвет краёв заливки


def read_scanline(data, pos):
    """Одна строка Radiance RGBE в RLE нового вида: (WIDTH x 4, конец строки)."""
    if data[pos:pos + 4] != bytes((2, 2, WIDTH >> 8, WIDTH & 255)):
        raise ValueError("ожидается RLE-строка Radiance шириной %d" % WIDTH)
    pos += 4
    line = np.zeros((WIDTH, 4), np.uint8)
    for channel in range(4):
        x = 0
        while x < WIDTH:
            count = data[pos]
            pos += 1
            if count > 128:
                count -= 128
                line[x:x + count, channel] = data[pos]
                pos += 1
            else:
                line[x:x + count, channel] = np.frombuffer(data, np.uint8, count, pos)
                pos += count
            x += count
    return line, pos


def write_scanline(line):
    out = bytearray((2, 2, WIDTH >> 8, WIDTH & 255))
    for channel in range(4):
        values = line[:, channel].tobytes()
        x = 0
        literal = 0  # начало ещё не записанных неповторяющихся байт
        while x < WIDTH:
            run = 1
            while x + run < WIDTH and run < 127 and values[x + run] == values[x]:
                run += 1
            if run < 4:
                x += run
                continue
            write_literal(out, values[literal:x])
            out += bytes((128 + run, values[x]))
            x += run
            literal = x
        write_literal(out, values[literal:])
    return bytes(out)


def write_literal(out, values):
    for start in range(0, len(values), 128):
        chunk = values[start:start + 128]
        out.append(len(chunk))
        out += chunk


def to_float(rgbe):
    scale = np.where(rgbe[:, 3:] > 0, np.ldexp(1.0, rgbe[:, 3:].astype(int) - 136), 0.0)
    return rgbe[:, :3] * scale


def to_rgbe(rgb):
    peak = rgb.max(axis=1)
    mantissa, exponent = np.frexp(peak)
    scale = np.where(peak > 1e-32, mantissa * 256.0 / np.maximum(peak, 1e-32), 0.0)
    out = np.zeros((len(rgb), 4), np.uint8)
    out[:, :3] = np.clip(rgb * scale[:, None], 0, 255)
    out[:, 3] = np.where(peak > 1e-32, exponent + 128, 0)
    return out


def paint(line):
    """Заливка надписи в одной строке: переход между цветами по бокам плюс зерно чистой полосы."""
    rgb = to_float(line)
    left, right = rgb[LEFT], rgb[RIGHT]
    a, b = np.median(left[-EDGE:], axis=0), np.median(right[:EDGE], axis=0)
    t = np.linspace(0.0, 1.0, X1 - X0)[:, None]
    grain = np.concatenate([left / left.mean(axis=0), right / right.mean(axis=0)])
    grain = np.clip(grain, 0.93, 1.07)  # без стыков и светлых точек из соседних деталей
    patch = (a + (b - a) * t) * grain[np.arange(X1 - X0) % len(grain)]
    line = line.copy()
    line[X0:X1] = to_rgbe(patch)
    return line


def patch(data):
    header_end = data.index(b"\n\n") + 2
    size_end = data.index(b"\n", header_end) + 1
    if data[header_end:size_end].split() != [b"-Y", b"%d" % HEIGHT, b"+X", b"%d" % WIDTH]:
        raise ValueError("ожидается панорама %d x %d" % (WIDTH, HEIGHT))
    out = [data[:size_end]]
    pos = size_end
    for y in range(HEIGHT):
        line, end = read_scanline(data, pos)
        out.append(write_scanline(paint(line)) if Y0 <= y < Y1 else data[pos:end])
        pos = end
    out.append(data[pos:])
    return b"".join(out)


def main(argv):
    if len(argv) not in (2, 3):
        print(__doc__)
        return 2
    with open(argv[1], "rb") as source:
        data = source.read()
    result = patch(data)
    with open(argv[-1], "wb") as target:
        target.write(result)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
