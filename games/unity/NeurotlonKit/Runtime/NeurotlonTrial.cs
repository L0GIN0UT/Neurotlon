using System;
using System.Globalization;

namespace Neurotlon
{
    // Ход пробы возможностей без Unity: тестируется отдельно. Игрок свободно пробует игру, очки не идут. Проба кончается
    // по времени или раньше, когда волонтёр нажал Enter (End). Пока игра на паузе, Update не зовут: время не идёт.
    // С ЭЭГ пробу нельзя закончить раньше EegMinSeconds (или раньше её конца, если она короче): правило docs/rules.md.
    public sealed class NeurotlonTrial
    {
        public const float DefaultSeconds = 60f;
        public const float EegMinSeconds = 30f;
        public const string SecondsArg = "--trial-seconds";

        readonly float minSeconds;
        float elapsed;

        public float TimeLeft { get; private set; }
        public bool Finished { get { return TimeLeft <= 0f; } }

        // Сколько секунд ещё нельзя закончить досрочно; 0: можно.
        public float EndWaitLeft { get { return Finished ? 0f : Math.Max(0f, minSeconds - elapsed); } }

        // usesEeg: eeg есть в launch.signals.
        public NeurotlonTrial(float seconds, bool usesEeg = false)
        {
            TimeLeft = Math.Max(0f, seconds);
            minSeconds = usesEeg ? Math.Min(EegMinSeconds, TimeLeft) : 0f;
        }

        public void Update(float dt)
        {
            float step = Math.Min(TimeLeft, Math.Max(0f, dt));
            elapsed += step;
            TimeLeft -= step;
        }

        // Закончить досрочно. false: ещё рано (EndWaitLeft).
        public bool End()
        {
            if (EndWaitLeft > 0f) return false;
            TimeLeft = 0f;
            return true;
        }

        // «--trial-seconds N» из аргументов запуска; нет параметра или мусор: fallback. 0 и меньше: пробы нет.
        public static float SecondsFromArgs(string[] args, float fallback)
        {
            for (int i = 0; i < args.Length - 1; i++)
            {
                float value;
                if (args[i] == SecondsArg && float.TryParse(args[i + 1], NumberStyles.Float, CultureInfo.InvariantCulture, out value)
                    && !float.IsNaN(value))
                {
                    return Math.Max(0f, value);
                }
            }
            return fallback;
        }
    }
}
