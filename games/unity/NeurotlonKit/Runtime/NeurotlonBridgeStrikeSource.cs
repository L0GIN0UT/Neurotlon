using System;

namespace Neurotlon
{
    // IStrikeSource поверх клиента моста.
    //
    // Рывок: событие burst; у моста без burst — уровень поднялся от offLevel и ниже до onLevel и выше. Сила: из сообщения
    // strike с тем же seq (мост с функцией strike, приходит примерно через 0,3 с). Без этой функции, а также если strike не
    // пришёл за StrikeTimeoutSeconds или связь пересоздана, действует временная оценка: максимум уровня сигнала за
    // EstimateWindowSeconds после рывка. Рывок при этом не теряется.
    // Сигналов может быть несколько (футбол с двумя датчиками): засчитывается рывок любого, сила — наибольшая по тем,
    // на которых рывок был.
    public sealed class NeurotlonBridgeStrikeSource : IStrikeSource
    {
        public const float EstimateWindowSeconds = 0.3f;
        public const float DefaultStrikeTimeoutSeconds = 1f;
        const float Epsilon = 1e-4f;                    // допуск на накопление float

        readonly NeurotlonBridge bridge;
        readonly float onLevel;
        readonly float offLevel;
        readonly string[] signals;
        readonly bool[] armed;          // уровень опускался до offLevel: следующий подъём до onLevel считается рывком
        readonly bool[] struck;         // на этих сигналах был текущий рывок
        readonly int[] seqs;            // номера burst текущего рывка
        readonly float[] peaks;         // временная оценка силы по каждому сигналу
        bool collecting;
        bool windowClosed;
        bool awaitingStrike;
        int generation;
        float elapsed;
        double polledAt = double.NegativeInfinity;
        int controlEpoch;

        // Сколько ждать strike после рывка; задаёт игра.
        public float StrikeTimeoutSeconds { get; set; }

        public float LagSeconds { get; private set; }

        // true: рывок, пришедший при закрытых глазах, не засчитывается вместе со своим strike (дартс).
        public bool IgnoreWithEyesClosed { get; set; }

        // onLevel, offLevel: пороги уровня для моста без burst, задаёт игра. signals: хотя бы один.
        public NeurotlonBridgeStrikeSource(NeurotlonBridge bridge, float onLevel, float offLevel, params string[] signals)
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
            seqs = new int[signals.Length];
            peaks = new float[signals.Length];
            StrikeTimeoutSeconds = DefaultStrikeTimeoutSeconds;
        }

        public float? Poll(float dt, bool ready)
        {
            // перерыв в опросе (пауза игры) и запрет управления: начатый до них рывок и взвод порога недействительны
            double now = bridge.ClockSeconds;
            if (now - polledAt > NeurotlonBridge.StaleSeconds || controlEpoch != bridge.ControlEpoch)
            {
                collecting = false;
                Array.Clear(armed, 0, armed.Length);
            }
            polledAt = now;
            controlEpoch = bridge.ControlEpoch;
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
            if (collecting) elapsed += dt;
            else
            {
                Array.Clear(struck, 0, struck.Length);
                Array.Clear(peaks, 0, peaks.Length);
            }
            bool any = TakeBursts();
            if (!collecting)
            {
                if (!any) return null;
                collecting = true;
                windowClosed = false;
                elapsed = 0f;
                generation = bridge.BurstGeneration;
                awaitingStrike = bridge.BurstSupported && bridge.StrikeSupported;
            }
            Estimate();
            float? force = awaitingStrike && bridge.BurstGeneration == generation ? FromBridge() : FromEstimate();
            if (!force.HasValue) return null;
            collecting = false;
            LagSeconds = elapsed;
            return force;
        }

        // Забрать рывки этого кадра. Пока открыто окно оценки, к рывку может присоединиться другой датчик; повторы и более
        // поздние события выбрасываются: одно напряжение — один рывок.
        bool TakeBursts()
        {
            bool any = false;
            for (int i = 0; i < signals.Length; i++)
            {
                bool crossed = Crossed(i);
                int seq = 0;
                bool eyesClosed = false;
                bool fired = bridge.BurstSupported ? bridge.TryTakeBurst(signals[i], out seq, out eyesClosed) : crossed;
                bridge.DiscardBursts(signals[i]);
                if (!bridge.BurstSupported) eyesClosed = bridge.EyesClosed;
                if (eyesClosed && IgnoreWithEyesClosed) continue;
                if (!fired || (collecting && (windowClosed || struck[i]))) continue;
                struck[i] = true;
                seqs[i] = seq;
                any = true;
            }
            return any;
        }

        // Временная оценка силы: максимум уровня за окно после рывка. Единственное место, где она считается.
        void Estimate()
        {
            if (windowClosed) return;
            for (int i = 0; i < signals.Length; i++)
            {
                if (struck[i]) peaks[i] = Math.Max(peaks[i], bridge.Value(signals[i]) ?? 0f);
            }
            windowClosed = elapsed >= EstimateWindowSeconds - Epsilon;
        }

        float? FromEstimate()
        {
            if (!windowClosed) return null;
            float force = 0f;
            for (int i = 0; i < signals.Length; i++)
            {
                if (struck[i]) force = Math.Max(force, peaks[i]);
            }
            return force;
        }

        // Сила от моста; по истечении срока для датчиков без strike берётся оценка.
        float? FromBridge()
        {
            bool timedOut = elapsed >= StrikeTimeoutSeconds - Epsilon;
            float force = 0f;
            for (int i = 0; i < signals.Length; i++)
            {
                if (!struck[i]) continue;
                float? sent = bridge.StrikeForce(signals[i], seqs[i]);
                if (!sent.HasValue && !timedOut) return null;
                force = Math.Max(force, sent ?? peaks[i]);
            }
            return force;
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
