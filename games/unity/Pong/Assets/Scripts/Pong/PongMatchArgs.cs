using System;
using System.Globalization;

namespace Neurotlon.Games.Pong
{
    // Формат матча из параметров запуска: --set-points N (очков в сете) и --sets M (сетов). Единственное место, где
    // он читается: когда формат придёт из настроек запуска по контракту, меняется только оно. Без Unity: тестируется отдельно.
    public static class PongMatchArgs
    {
        public const string SetPointsArg = "--set-points";
        public const string SetsArg = "--sets";
        public const int MaxSetPoints = 99;      // вместе с MaxSets очки матча укладываются в лимит результата (1000)
        public const int MaxSets = 9;

        // Чётное, неположительное, слишком большое или не число: остаётся значение по умолчанию из настроек.
        public static void Apply(string[] args, PongTuning tuning)
        {
            tuning.SetPoints = ReadOdd(args, SetPointsArg, MaxSetPoints, tuning.SetPoints);
            tuning.Sets = ReadOdd(args, SetsArg, MaxSets, tuning.Sets);
        }

        static int ReadOdd(string[] args, string name, int max, int fallback)
        {
            if (args == null) return fallback;
            for (int i = 0; i < args.Length; i++)
            {
                string text = null;
                if (args[i] == name && i + 1 < args.Length) text = args[i + 1];
                else if (args[i].StartsWith(name + "=", StringComparison.Ordinal)) text = args[i].Substring(name.Length + 1);
                if (text == null) continue;
                int value;
                bool valid = int.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out value)
                    && value % 2 == 1 && value <= max;
                return valid ? value : fallback;
            }
            return fallback;
        }
    }
}
