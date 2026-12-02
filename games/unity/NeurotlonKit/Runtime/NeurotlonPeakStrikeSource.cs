using System;

namespace Neurotlon
{
    // ВРЕМЕННАЯ реализация: заменить, когда в shared/ появится сообщение о рывке с силой.
    //
    // Рывок: событие burst моста; у моста без burst — уровень поднялся от offLevel и ниже до onLevel и выше. После него
    // WindowSeconds копится максимум уровня сигнала, он и есть сила. Сигналов может быть несколько (футбол с двумя
    // датчиками): засчитывается рывок любого, сила — максимум по тем, на которых рывок был.
    public sealed class NeurotlonPeakStrikeSource : IStrikeSource
    {
        public const float WindowSeconds = 0.3f;

        readonly NeurotlonBridge bridge;
        readonly float onLevel;
        readonly float offLevel;
        readonly string[] signals;
        readonly bool[] armed;          // уровень опускался до offLevel: следующий подъём до onLevel считается рывком
        readonly bool[] struck;         // на этих сигналах был текущий рывок
        bool collecting;
        float elapsed;
        float peak;
        double polledAt = double.NegativeInfinity;

        // onLevel, offLevel: пороги уровня для моста без burst, задаёт игра. signals: хотя бы один.
        public NeurotlonPeakStrikeSource(NeurotlonBridge bridge, float onLevel, float offLevel, params string[] signals)
        {
            if (bridge == null) throw new ArgumentNullException("bridge");
            if (signals == null || signals.Length == 0) throw new ArgumentException("нужен хотя бы один сигнал", "signals");
            if (offLevel > onLevel) throw new ArgumentException("offLevel не больше onLevel", "offLevel");
            this.bridge = bridge;
            this.onLevel = onLevel;
            this.offLevel = offLevel;
            this.signals = (string[])signals.Clone();
            armed = new bool[signals.Length];
            struck = new bool[signals.Length];
        }

        public float? Poll(float dt, bool ready)
        {
            // перерыв в опросе (пауза игры): начатый до него рывок и взвод порога недействительны
            double now = bridge.ClockSeconds;
            if (now - polledAt > NeurotlonBridge.StaleSeconds)
            {
                collecting = false;
                Array.Clear(armed, 0, armed.Length);
            }
            polledAt = now;
            if (!ready)
            {
                collecting = false;
                for (int i = 0; i < signals.Length; i++)
                {
                    Crossed(i);                             // следим за уровнем: готовность не должна сама стать рывком
                    bridge.DiscardBursts(signals[i]);
                }
                return null;
            }
            if (!collecting) Array.Clear(struck, 0, struck.Length);
            bool any = false;
            for (int i = 0; i < signals.Length; i++)
            {
                bool crossed = Crossed(i);
                bool fired = bridge.BurstSupported ? bridge.TryTakeBurst(signals[i]) : crossed;
                bridge.DiscardBursts(signals[i]);           // одно напряжение — один рывок
                if (!fired) continue;
                struck[i] = true;
                any = true;
            }
            if (collecting) elapsed += dt;
            else if (any)
            {
                collecting = true;
                elapsed = 0f;
                peak = 0f;
            }
            else return null;
            for (int i = 0; i < signals.Length; i++)
            {
                if (struck[i]) peak = Math.Max(peak, bridge.Value(signals[i]) ?? 0f);
            }
            if (elapsed < WindowSeconds - 1e-4f) return null;       // допуск на накопление float
            collecting = false;
            return peak;
        }

        // Пересечение порога снизу вверх. Нет значения сигнала: состояние не меняется.
        bool Crossed(int i)
        {
            float? value = bridge.Value(signals[i]);
            if (!value.HasValue) return false;
            if (value.Value >= onLevel)
            {
                bool crossed = armed[i];
                armed[i] = false;
                return crossed;
            }
            if (value.Value <= offLevel) armed[i] = true;
            return false;
        }
    }
}
