using System;
using System.Globalization;

namespace Neurotlon.Games.Pong
{
    // Формат матча: из launch.rules (points_to_win, sets); служебные --set-points N и --sets M действуют только при
    // запуске без этих настроек. Единственное место, где формат читается. Без Unity: тестируется отдельно.
    public static class PongMatchArgs
    {
        public const string SetPointsArg = "--set-points";
        public const string SetsArg = "--sets";
        public const int MaxSetPoints = NeurotlonProtocol.SetScoreMax;      // счёт сета должен помещаться в result.sets
        public const int MaxSets = NeurotlonProtocol.SetsMax;

        public static void Apply(NeurotlonLaunch launch, string[] args, PongTuning tuning)
        {
            if (launch.HasPongRules)
            {
                tuning.SetPoints = launch.PongPointsToWin;
                tuning.Sets = launch.PongSets;
                return;
            }
            // чётное, неположительное, слишком большое или не число: остаётся значение по умолчанию из настроек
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
