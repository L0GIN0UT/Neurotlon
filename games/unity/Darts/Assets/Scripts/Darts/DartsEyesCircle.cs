using System;

namespace Neurotlon.Games.Darts
{
    // Размер окружности прицела по глазам (shared/game-launch.md, «Дартс: глаза и окружность прицела»). Чистый C#.
    // Сужение 0..1: 0 это самый большой круг, 1 самый маленький.
    //  - Глаза закрыты: круг только сужается. Цель сужения это наибольший value за этот период закрытых глаз, круг
    //    идёт к ней плавно. К моменту открытия value уже упал (гистерезис моста), поэтому на размер это не влияет.
    //    value от FullValue считается максимумом: круг доходит до зелёной зоны.
    //  - Открыли: достигнутый размер держится CircleHoldSeconds и за CircleExpandSeconds расширяется до самого большого.
    //  - Снова закрыли: сужается от того размера, который есть.
    //  - Недействительный отсчёт: глаза считаются в прежнем состоянии; закрытые не открываются, а начатые удержание и
    //    расширение идут своим ходом (они считаются по времени, не по сигналу).
    public sealed class DartsEyesCircle
    {
        const float Snap = 0.005f;      // плавный ход доходит до цели, а не только приближается к ней

        readonly DartsTuning t;
        float target;                   // самый узкий за текущий период закрытых глаз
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
                if (eyesClosed && !EyesClosed) target = Narrowness;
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
                float level = value.Value >= t.FullValue ? 1f : Math.Max(0f, value.Value);
                target = Math.Max(target, level);
                float k = 1f - (float)Math.Exp(-dt / t.EegSmoothSeconds);
                Narrowness += (target - Narrowness) * k;
                if (target - Narrowness < Snap) Narrowness = target;
                return;
            }
            sinceOpen += dt;
            float expanded = Math.Max(0f, Math.Min(1f, (sinceOpen - t.CircleHoldSeconds) / t.CircleExpandSeconds));
            Narrowness = held * (1f - expanded);
        }
    }
}
