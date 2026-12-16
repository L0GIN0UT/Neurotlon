using System;
using System.Collections.Generic;

namespace Neurotlon.Games.Darts
{
    // Размер окружности прицела по глазам (shared/game-launch.md, «Дартс: глаза и окружность прицела»). Чистый C#.
    // Сужение 0..1: 0 это самый большой круг, 1 самый маленький.
    //  - Глаза закрыты: цель сужения это среднее value за последние EegAverageSeconds, круг идёт к ней плавно в обе
    //    стороны. В среднее входят только действительные отсчёты с закрытыми глазами этого периода.
    //  - При открытии value падает раньше, чем eyes_closed становится false (гистерезис моста). Поэтому расширяется
    //    круг с запаздыванием CircleTailSeconds: цель это большее из нынешнего среднего и среднего, каким оно было
    //    столько секунд назад. Сужается без запаздывания.
    //  - Открыли: достигнутый размер держится CircleHoldSeconds и за CircleExpandSeconds расширяется до самого большого.
    //  - Снова закрыли: идёт от того размера, который есть, к новому среднему.
    //  - Недействительный отсчёт: глаза считаются в прежнем состоянии; закрытые не открываются, а начатые удержание и
    //    расширение идут своим ходом (они считаются по времени, не по сигналу).
    public sealed class DartsEyesCircle
    {
        const float Snap = 0.005f;      // плавный ход доходит до цели, а не только приближается к ней
        const double TimeSlack = 1e-6;  // ошибка сложения времени

        struct Point
        {
            public double Time;         // секунды действительных отсчётов с закрытыми глазами в этом периоде
            public float Dt, Value;
        }

        readonly DartsTuning t;
        readonly List<Point> values = new List<Point>();    // отсчёты для среднего
        readonly Queue<Point> means = new Queue<Point>();   // прежние средние: первое это среднее CircleTailSeconds назад
        double closedTime;
        float held;                     // размер, с которого идут удержание и расширение
        float sinceOpen;

        // Сужение 0..1.
        public float Narrowness { get; private set; }

        // Глаза закрыты по последнему действительному отсчёту.
        public bool EyesClosed { get; private set; }

        // Записано взвешенной суммой: при Narrowness 1 радиус равен краю зелёной зоны точно, без ошибки округления.
        public float Radius { get { return t.CircleMaxRadius * (1f - Narrowness) + t.CircleMinRadius * Narrowness; } }

        // Круг узкий: сузился не меньше чем на NarrowFrom диапазона.
        public bool IsNarrow { get { return Narrowness >= t.NarrowFrom; } }

        public DartsEyesCircle(DartsTuning tuning)
        {
            t = tuning;
        }

        // value: сигнал eeg 0..1 или null, если отсчёт недействителен. eyesClosed берётся только из действительного.
        public void Step(float dt, float? value, bool eyesClosed)
        {
            if (dt <= 0f) return;
            if (value.HasValue)
            {
                if (eyesClosed && !EyesClosed)
                {
                    values.Clear();
                    means.Clear();
                }
                if (!eyesClosed && EyesClosed)
                {
                    held = Narrowness;
                    sinceOpen = 0f;
                }
                EyesClosed = eyesClosed;
            }
            if (EyesClosed)
            {
                if (!value.HasValue) return;
                float target = Target(dt, Math.Max(0f, Math.Min(1f, value.Value)));
                float k = 1f - (float)Math.Exp(-dt / t.EegSmoothSeconds);
                Narrowness += (target - Narrowness) * k;
                if (Math.Abs(target - Narrowness) < Snap) Narrowness = target;
                return;
            }
            sinceOpen += dt;
            float expanded = Math.Max(0f, Math.Min(1f, (sinceOpen - t.CircleHoldSeconds) / t.CircleExpandSeconds));
            Narrowness = held * (1f - expanded);
        }

        // Добавляет отсчёт и возвращает цель сужения.
        float Target(float dt, float value)
        {
            closedTime += dt;
            values.Add(new Point { Time = closedTime, Dt = dt, Value = value });
            double sum = 0, weight = 0;
            int first = values.Count;
            while (first > 0 && weight < t.EegAverageSeconds - TimeSlack)
            {
                Point p = values[--first];
                double part = Math.Min(p.Dt, t.EegAverageSeconds - weight);
                sum += p.Value * part;
                weight += part;
            }
            values.RemoveRange(0, first);
            float mean = (float)(sum / weight);

            means.Enqueue(new Point { Time = closedTime, Value = mean });
            double tailStart = closedTime - t.CircleTailSeconds + TimeSlack;
            while (means.Count > 1 && means.Peek().Time < tailStart) means.Dequeue();
            return Math.Max(mean, means.Peek().Value);
        }
    }
}
