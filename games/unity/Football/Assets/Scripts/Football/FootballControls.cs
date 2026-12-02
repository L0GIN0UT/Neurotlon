using System;

namespace Neurotlon.Games.Football
{
    // Сколько датчиков ЭМГ ведут мяч. Two: emg_left (Датчик 1) влево, emg_right (Датчик 2) вправо.
    // One (запасной режим): один датчик emg, расслабление ведёт к левому краю, напряжение к правому.
    public enum SensorMode { One, Two }

    public static class SensorSetup
    {
        public const string SensorsArg = "--sensors";           // служебный параметр проверки: 1 или 2

        // state: состояние датчика у моста по имени сигнала (null: такого сигнала нет в hello).
        public static SensorMode Detect(Func<string, string> state, string[] args)
        {
            for (int i = 0; i < args.Length - 1; i++)
            {
                if (args[i] != SensorsArg) continue;
                if (args[i + 1] == "1") return SensorMode.One;
                if (args[i + 1] == "2") return SensorMode.Two;
            }
            // Сюда добавить признак режима из launch.json, когда он появится в контракте.
            bool both = state(NeurotlonProtocol.SignalEmgLeft) != null && state(NeurotlonProtocol.SignalEmgRight) != null;
            return both ? SensorMode.Two : SensorMode.One;
        }

        // Сигналы мышц по режиму: в Two первый ведёт влево, второй вправо.
        public static string[] Signals(SensorMode mode)
        {
            return mode == SensorMode.Two
                ? new[] { NeurotlonProtocol.SignalEmgLeft, NeurotlonProtocol.SignalEmgRight }
                : new[] { NeurotlonProtocol.SignalEmg };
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

    // Один датчик: уровень напряжения задаёт положение (0: левый край, 1: правый).
    public sealed class OneSensorSteering : ISteering
    {
        readonly FootballTuning t;

        public OneSensorSteering(FootballTuning tuning) { t = tuning; }

        public float Step(float x, float dt, Muscles muscles)
        {
            if (!muscles.First.HasValue) return x;
            float level = Math.Max(0f, Math.Min(1f, muscles.First.Value));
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
