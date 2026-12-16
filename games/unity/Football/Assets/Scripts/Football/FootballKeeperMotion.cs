using System;
using System.Collections.Generic;

namespace Neurotlon.Games.Football
{
    // Один рывок манекена: плавный разгон до Multiplier обычной скорости, удержание и такое же плавное торможение.
    public struct KeeperBurst
    {
        public float Start, RampUp, Hold, RampDown;     // секунды хода манекена
        public float Multiplier;

        public float End { get { return Start + RampUp + Hold + RampDown; } }

        // Добавка пути сверх обычного хода за первые seconds рывка, в секундах обычного хода.
        public float ExtraAt(float seconds)
        {
            float boost = Multiplier - 1f;
            if (seconds <= 0f) return 0f;
            if (seconds < RampUp)
            {
                float u = seconds / RampUp;
                return boost * RampUp * u * u * u * (1f - u * 0.5f);
            }
            if (seconds < RampUp + Hold) return boost * (RampUp * 0.5f + seconds - RampUp);
            float v = Math.Min(1f, (seconds - RampUp - Hold) / RampDown);
            return boost * (RampUp * 0.5f + Hold + RampDown * (v - v * v * v * (1f - v * 0.5f)));
        }

        // Во сколько раз манекен сейчас быстрее обычного.
        public float MultiplierAt(float seconds)
        {
            if (seconds <= 0f || seconds >= End - Start) return 1f;
            float k = 1f;
            if (seconds < RampUp) k = Smooth(seconds / RampUp);
            else if (seconds > RampUp + Hold) k = 1f - Smooth((seconds - RampUp - Hold) / RampDown);
            return 1f + (Multiplier - 1f) * k;
        }

        static float Smooth(float u)
        {
            return u * u * (3f - 2f * u);
        }
    }

    // Ход манекена как чистая функция времени: обычная скорость и, если задано зерно, случайные рывки. Расписание строится
    // из зерна по порядку, поэтому удар (положение в будущем), картинка и отскоки видят один и тот же ход. Без зерна
    // (обучение, проба) скорость постоянна.
    public sealed class KeeperMotion
    {
        const float ShortestRamp = 0.01f;

        readonly FootballTuning t;
        readonly bool bursting;
        readonly List<KeeperBurst> bursts = new List<KeeperBurst>();
        readonly List<float> extraBefore = new List<float>();     // добавка пути всех прежних рывков
        float extraTotal;
        ulong state;

        public KeeperMotion(FootballTuning tuning, int? seed = null)
        {
            t = tuning;
            bursting = seed.HasValue;
            state = seed.HasValue ? (ulong)(uint)seed.Value : 0UL;
        }

        public bool Bursting { get { return bursting; } }

        public float MaxSpeed { get { return t.KeeperSpeed * (bursting ? Math.Max(1f, t.KeeperBurstSpeedMax) : 1f); } }

        // Зерно из session_id (FNV-1a): не зависит от запуска и платформы, в отличие от string.GetHashCode.
        public static int SeedFrom(string sessionId)
        {
            uint hash = 2166136261u;
            foreach (char c in sessionId ?? "") hash = unchecked((hash ^ c) * 16777619u);
            return unchecked((int)hash);
        }

        // Отклонение от середины ворот (вправо с места игрока) через seconds после начала.
        public float OffsetAt(float seconds)
        {
            int i = IndexAt(seconds);
            float extra = i < 0 ? 0f : extraBefore[i] + bursts[i].ExtraAt(seconds - bursts[i].Start);
            return KeeperPath.OffsetAt(seconds + extra, t.EffectiveKeeperAmplitude, t.KeeperSpeed);
        }

        // Скорость хода без знака, м/с.
        public float SpeedAt(float seconds)
        {
            int i = IndexAt(seconds);
            return t.KeeperSpeed * (i < 0 ? 1f : bursts[i].MultiplierAt(seconds - bursts[i].Start));
        }

        // Рывки, начавшиеся не позже seconds.
        public IList<KeeperBurst> BurstsUntil(float seconds)
        {
            return bursts.GetRange(0, IndexAt(seconds) + 1);
        }

        // Последний рывок, начавшийся не позже seconds, или −1. Расписание достраивается до этого времени.
        int IndexAt(float seconds)
        {
            if (!bursting) return -1;
            while (bursts.Count == 0 || bursts[bursts.Count - 1].Start <= seconds) AddBurst();
            int i = bursts.Count - 1;
            while (i >= 0 && bursts[i].Start > seconds) i--;
            return i;
        }

        void AddBurst()
        {
            float previousEnd = bursts.Count > 0 ? bursts[bursts.Count - 1].End : 0f;
            var burst = new KeeperBurst();
            float pauseMin = t.KeeperBurstPauseMin, pauseMax = t.KeeperBurstPauseMax;
            if (bursts.Count == 0)
            {
                pauseMax = Math.Min(pauseMax, t.KeeperFirstBurstBy);          // первый рывок ждать не заставляет
                pauseMin = Math.Min(pauseMin, pauseMax);
            }
            burst.Start = previousEnd + Math.Max(ShortestRamp, Next(pauseMin, pauseMax));
            burst.Multiplier = Next(t.KeeperBurstSpeedMin, t.KeeperBurstSpeedMax);
            burst.RampUp = Math.Max(ShortestRamp, Next(t.KeeperBurstRampMin, t.KeeperBurstRampMax));
            burst.Hold = Next(t.KeeperBurstHoldMin, t.KeeperBurstHoldMax);
            burst.RampDown = Math.Max(ShortestRamp, Next(t.KeeperBurstRampMin, t.KeeperBurstRampMax));
            bursts.Add(burst);
            extraBefore.Add(extraTotal);
            extraTotal += burst.ExtraAt(burst.End - burst.Start);
        }

        // SplitMix64: равномерное число от min до max, одна и та же последовательность для одного зерна везде.
        float Next(float min, float max)
        {
            unchecked
            {
                state += 0x9E3779B97F4A7C15UL;
                ulong z = state;
                z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9UL;
                z = (z ^ (z >> 27)) * 0x94D049BB133111EBUL;
                z ^= z >> 31;
                return min + (max - min) * ((z >> 40) / 16777216f);
            }
        }
    }
}
