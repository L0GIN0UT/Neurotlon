using System;

namespace Neurotlon.Games.Football
{
    // Сколько датчиков ЭМГ ведут мяч. Two: emg_left (Датчик 1) влево, emg_right (Датчик 2) вправо.
    // One (запасной режим): один датчик emg, расслабление ведёт к левому краю, напряжение к правому.
    public enum SensorMode { One, Two }

    public static class SensorSetup
    {
        // signals: NeurotlonLaunch.Signals футбола, то есть emg_left и emg_right (в этом порядке) или один emg.
        public static SensorMode ModeFor(string[] signals)
        {
            return signals.Length == 2 ? SensorMode.Two : SensorMode.One;
        }
    }

    // Уровни мышц 0…1, null: сигнала сейчас нет. First: Датчик 1 (в режиме One единственный), Second: Датчик 2.
    public struct Muscles
    {
        public readonly float? First;
        public readonly float? Second;

        public Muscles(float? first, float? second = null)
        {
            First = first;
            Second = second;
        }
    }

    // Руление мячом на змейке: новое положение мяча поперёк полосы.
    public interface ISteering
    {
        float Step(float x, float dt, Muscles muscles);
    }

    // Два датчика: напряжение задаёт скорость в свою сторону, расслабленные мышцы оставляют мяч на месте.
    public sealed class TwoSensorSteering : ISteering
    {
        readonly FootballTuning t;

        public TwoSensorSteering(FootballTuning tuning) { t = tuning; }

        public float Step(float x, float dt, Muscles muscles)
        {
            return x + (Effort(muscles.Second) - Effort(muscles.First)) * t.SteerSpeed * dt;
        }

        float Effort(float? level)
        {
            if (!level.HasValue) return 0f;
            return Math.Max(0f, Math.Min(1f, (level.Value - t.SteerDeadZone) / (1f - t.SteerDeadZone)));
        }
    }

    // Один датчик: уровень напряжения задаёт положение (0: левый край, 1: правый). Пока мышцу ни разу не напрягли, мяч
    // стоит: расслабление без действия игрока влево не ведёт. Новая песочница или элемент: новое руление.
    public sealed class OneSensorSteering : ISteering
    {
        public const float TenseLevel = 0.5f;       // с этого уровня мышца напряжена: мяч пошёл бы вправо

        readonly FootballTuning t;
        bool tensed;

        public OneSensorSteering(FootballTuning tuning) { t = tuning; }

        public float Step(float x, float dt, Muscles muscles)
        {
            if (!muscles.First.HasValue) return x;
            float level = Math.Max(0f, Math.Min(1f, muscles.First.Value));
            tensed |= level >= TenseLevel;
            if (!tensed) return x;
            float target = (level * 2f - 1f) * t.LateralMax;
            return x + (target - x) * (1f - (float)Math.Exp(-dt / t.SteerResponseSeconds));
        }
    }

    public static class Steering
    {
        public static ISteering Create(SensorMode mode, FootballTuning tuning)
        {
            if (mode == SensorMode.Two) return new TwoSensorSteering(tuning);
            return new OneSensorSteering(tuning);
        }
    }
}
