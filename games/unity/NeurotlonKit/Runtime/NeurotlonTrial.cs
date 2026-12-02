using System;
using System.Globalization;

namespace Neurotlon
{
    // Ход пробы возможностей без Unity: тестируется отдельно. Игрок свободно пробует игру, очки не идут. Проба кончается
    // по времени или раньше, когда волонтёр нажал Enter (End). Пока игра на паузе, Update не зовут: время не идёт.
    public sealed class NeurotlonTrial
    {
        public const float DefaultSeconds = 60f;
        public const string SecondsArg = "--trial-seconds";

        public float TimeLeft { get; private set; }
        public bool Finished { get { return TimeLeft <= 0f; } }

        public NeurotlonTrial(float seconds)
        {
            TimeLeft = Math.Max(0f, seconds);
        }

        public void Update(float dt)
        {
            TimeLeft = Math.Max(0f, TimeLeft - Math.Max(0f, dt));
        }

        // Закончить досрочно.
        public void End()
        {
            TimeLeft = 0f;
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
