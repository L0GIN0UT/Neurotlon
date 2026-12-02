using System.Collections.Generic;

namespace Neurotlon.Games.Pong
{
    // Результат матча для result.json. Без Unity: тестируется отдельно.
    public static class PongMatchResult
    {
        // sets: {свои, соперника} по порядку сетов, у двух участников зеркально; points: свои очки по всем сетам;
        // wins: 1 победителю матча (у него больше сетов), 0 проигравшему. Только для законченного матча.
        public static IList<ResultEntryData> Entries(PongRules rules, string leftCode, string rightCode)
        {
            if (!rules.Winner.HasValue) throw new NeurotlonResultException("матч не закончен: победителя нет");
            return new List<ResultEntryData>
            {
                Entry(rules, Side.Left, leftCode),
                Entry(rules, Side.Right, rightCode),
            };
        }

        static ResultEntryData Entry(PongRules rules, Side side, string code)
        {
            var entry = NeurotlonResult.Completed(code, rules.TotalOf(side), rules.Winner == side ? 1 : 0);
            entry.sets = new int[rules.SetsPlayed][];
            for (int i = 0; i < entry.sets.Length; i++) entry.sets[i] = rules.SetScore(i, side);
            return entry;
        }
    }
}
