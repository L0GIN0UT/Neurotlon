using System;
using System.Collections.Generic;

namespace Neurotlon.Games.Darts
{
    // Точка прицела, случайно и плавно гуляющая внутри окружности вокруг центра мишени. Радиус окружности линейно
    // уменьшается с ростом сосредоточения (ЭЭГ). Чистый C# без Unity: тестируется отдельно.
    //
    // Путь точки: равномерный кубический B-сплайн по случайным опорным точкам единичного круга. Точка сплайна есть
    // взвешенное среднее четырёх опорных, поэтому из круга не выходит, а скорость и ускорение непрерывны (нет рывков).
    public sealed class DartsAimCircle
    {
        const double HistorySeconds = 2.0;              // насколько в прошлое можно спросить точку: дольше ожидания силы рывка

        struct Sample
        {
            public double Time;
            public float X, Z;
        }

        readonly DartsTuning t;
        readonly Func<float> random01;
        readonly float[] cx = new float[4];
        readonly float[] cz = new float[4];
        readonly List<Sample> history = new List<Sample>();
        float phase;                                    // ход по текущему участку сплайна 0..1
        double time;

        public float Concentration { get; private set; }
        public float Radius { get; private set; }
        public float X { get; private set; }
        public float Z { get; private set; }

        public DartsAimCircle(DartsTuning tuning, Func<float> random01)
        {
            t = tuning;
            this.random01 = random01;
            for (int i = 0; i < cx.Length; i++) NewControlPoint(i);
            Radius = t.CircleMaxRadius;
            Place();
        }

        // eeg: текущее значение 0..1 или null, если сигнала сейчас нет (артефакт, нет контакта): радиус не меняется.
        public void Step(float dt, float? eeg)
        {
            if (dt <= 0f) return;
            if (eeg.HasValue)
            {
                float k = 1f - (float)Math.Exp(-dt / t.EegSmoothSeconds);
                Concentration += (Math.Max(0f, Math.Min(1f, eeg.Value)) - Concentration) * k;
            }
            Radius = t.CircleMaxRadius + (t.CircleMinRadius - t.CircleMaxRadius) * Concentration;
            phase += dt * t.AimSpeed / t.AimSegmentSeconds;      // aim_speed ускоряет только блуждание, не радиус и историю
            while (phase >= 1f)
            {
                phase -= 1f;
                for (int i = 0; i < cx.Length - 1; i++)
                {
                    cx[i] = cx[i + 1];
                    cz[i] = cz[i + 1];
                }
                NewControlPoint(cx.Length - 1);
            }
            time += dt;
            Place();
        }

        // Где точка была seconds секунд назад (не дальше HistorySeconds), с интерполяцией между кадрами.
        public void PointAgo(float seconds, out float x, out float z)
        {
            double wanted = time - Math.Max(0f, seconds);
            int i = history.Count - 1;
            while (i > 0 && history[i].Time > wanted) i--;
            Sample a = history[i];
            x = a.X;
            z = a.Z;
            if (i == history.Count - 1 || a.Time >= wanted) return;
            Sample b = history[i + 1];
            float k = (float)((wanted - a.Time) / (b.Time - a.Time));
            x = a.X + (b.X - a.X) * k;
            z = a.Z + (b.Z - a.Z) * k;
        }

        // Опорная точка в кольце единичного круга от AimControlInner до 1, равномерно по площади.
        void NewControlPoint(int index)
        {
            double angle = random01() * Math.PI * 2.0;
            double inner = t.AimControlInner * t.AimControlInner;
            double r = Math.Sqrt(inner + (1.0 - inner) * random01());
            cx[index] = (float)(r * Math.Cos(angle));
            cz[index] = (float)(r * Math.Sin(angle));
        }

        void Place()
        {
            float u = phase, v = 1f - u, u2 = u * u, u3 = u2 * u;
            float w0 = v * v * v / 6f;
            float w1 = (3f * u3 - 6f * u2 + 4f) / 6f;
            float w2 = (-3f * u3 + 3f * u2 + 3f * u + 1f) / 6f;
            float w3 = u3 / 6f;
            X = Radius * (w0 * cx[0] + w1 * cx[1] + w2 * cx[2] + w3 * cx[3]);
            Z = Radius * (w0 * cz[0] + w1 * cz[1] + w2 * cz[2] + w3 * cz[3]);
            history.Add(new Sample { Time = time, X = X, Z = Z });
            while (history.Count > 2 && history[1].Time <= time - HistorySeconds) history.RemoveAt(0);
        }
    }
}
