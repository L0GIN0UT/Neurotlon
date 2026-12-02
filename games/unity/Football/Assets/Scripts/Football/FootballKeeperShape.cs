using System;

namespace Neurotlon.Games.Football
{
    // Касание мяча о щит манекена. Нормаль: x вправо с места игрока, y вверх, d вдоль полёта мяча (от игрока).
    public struct KeeperContact
    {
        public float X, Y, D;
        public float Depth;             // на сколько мяч вошёл в щит, м
    }

    // Силуэт манекена-вратаря: щит, вырезанный по контуру нарисованного футболиста. Одни и те же точки задают, обо что
    // бьётся мяч (правила и физика), и что видно: по ним ArtSource/Football/make_keeper.py вырезает картинку.
    // Чистый C#: без Unity.
    public static class KeeperShape
    {
        public const float DesignWidth = 0.72f;         // размеры, в которых записан контур; под настройки он растягивается
        public const float DesignHeight = 1.15f;
        public const float Thickness = 0.02f;           // толщина щита, м

        // Многоугольники в метрах: пары (x, y), x от середины фигуры вправо с места игрока, y от травы вверх.
        // Скрипт картинки читает строки между пометками, по многоугольнику на строку.
        public static readonly float[][] Outline =
        {
            // outline-begin
            new[] { -0.145f, 0.000f, 0.145f, 0.000f, 0.145f, 0.035f, -0.145f, 0.035f },                                   // опора
            new[] { -0.135f, 0.030f, 0.135f, 0.030f, 0.138f, 0.075f, 0.115f, 0.125f, -0.115f, 0.125f, -0.138f, 0.075f },   // бутсы
            new[] { -0.110f, 0.110f, 0.110f, 0.110f, 0.122f, 0.270f, 0.116f, 0.340f, 0.136f, 0.440f, -0.136f, 0.440f, -0.116f, 0.340f, -0.122f, 0.270f },   // ноги вместе
            new[] { -0.136f, 0.420f, 0.136f, 0.420f, 0.164f, 0.590f, -0.164f, 0.590f },                                   // шорты
            new[] { -0.158f, 0.575f, 0.158f, 0.575f, 0.162f, 0.680f, 0.196f, 0.815f, 0.150f, 0.870f, 0.062f, 0.905f, -0.062f, 0.905f, -0.150f, 0.870f, -0.196f, 0.815f, -0.162f, 0.680f },   // футболка
            new[] { 0.130f, 0.865f, 0.185f, 0.770f, 0.285f, 0.890f, 0.360f, 1.040f, 0.360f, 1.115f, 0.332f, 1.150f, 0.278f, 1.150f, 0.252f, 1.105f, 0.250f, 1.035f, 0.200f, 0.945f },   // правая рука
            new[] { -0.130f, 0.865f, -0.185f, 0.770f, -0.285f, 0.890f, -0.360f, 1.040f, -0.360f, 1.115f, -0.332f, 1.150f, -0.278f, 1.150f, -0.252f, 1.105f, -0.250f, 1.035f, -0.200f, 0.945f },   // левая рука
            new[] { -0.052f, 0.880f, 0.052f, 0.880f, 0.052f, 0.945f, -0.052f, 0.945f },                                   // шея
            new[] { -0.055f, 0.915f, 0.055f, 0.915f, 0.100f, 0.965f, 0.110f, 1.035f, 0.090f, 1.100f, 0.045f, 1.135f, -0.045f, 1.135f, -0.090f, 1.100f, -0.110f, 1.035f, -0.100f, 0.965f },   // голова
            // outline-end
        };

        // Расстояние в плоскости щита от точки до силуэта, растянутого в (sx, sy); 0 внутри. (nearX, nearY) — ближайшая точка.
        public static float Distance(float x, float y, float sx, float sy, out float nearX, out float nearY)
        {
            float best = float.MaxValue;
            nearX = x;
            nearY = y;
            foreach (var polygon in Outline)
            {
                int n = polygon.Length / 2;
                bool inside = false;
                float local = float.MaxValue, lx = x, ly = y;
                for (int i = 0, j = n - 1; i < n; j = i++)
                {
                    float ax = polygon[2 * j] * sx, ay = polygon[2 * j + 1] * sy;
                    float bx = polygon[2 * i] * sx, by = polygon[2 * i + 1] * sy;
                    if ((ay > y) != (by > y) && x < ax + (bx - ax) * (y - ay) / (by - ay)) inside = !inside;
                    float dx = bx - ax, dy = by - ay, length = dx * dx + dy * dy;
                    float k = length > 0f ? Math.Max(0f, Math.Min(1f, ((x - ax) * dx + (y - ay) * dy) / length)) : 0f;
                    float px = ax + dx * k, py = ay + dy * k;
                    float d = (float)Math.Sqrt((x - px) * (x - px) + (y - py) * (y - py));
                    if (d < local) { local = d; lx = px; ly = py; }
                }
                if (inside)
                {
                    nearX = x;
                    nearY = y;
                    return 0f;
                }
                if (local < best) { best = local; nearX = lx; nearY = ly; }
            }
            return best;
        }

        // Касается ли мяч щита. x: от середины фигуры вправо, y: высота центра мяча, d: центр мяча относительно плоскости
        // щита вдоль полёта (меньше нуля — перед щитом). Размеры фигуры берутся из настроек.
        public static bool Touches(FootballTuning t, float x, float y, float d, out KeeperContact contact)
        {
            contact = new KeeperContact();
            float r = t.BallRadius, half = Thickness * 0.5f;
            float gap = Math.Max(0f, Math.Abs(d) - half);
            if (gap >= r) return false;
            float nearX, nearY;
            float flat = Distance(x, y, t.EffectiveKeeperWidth / DesignWidth, t.KeeperHeight / DesignHeight, out nearX, out nearY);
            float length = (float)Math.Sqrt(flat * flat + gap * gap);
            if (length >= r) return false;
            float side = d > 0f ? 1f : -1f;
            if (length > 1e-5f)
            {
                contact.X = (x - nearX) / length;
                contact.Y = (y - nearY) / length;
                contact.D = side * gap / length;
                contact.Depth = r - length;
            }
            else
            {
                contact.D = side;                       // центр мяча в самом щите: выталкиваем с той стороны, где он
                contact.Depth = r + half - Math.Abs(d);
            }
            return true;
        }
    }
}
