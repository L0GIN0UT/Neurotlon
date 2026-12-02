using System.Collections.Generic;

namespace Neurotlon.Games.Pong
{
    // Результат матча для result.json. Без Unity: тестируется отдельно.
    public static class PongMatchResult
    {
        // Поле points: пока в контракте нет счёта по сетам, это все очки участника за матч. Менять только здесь.
        public static int Points(PongRules rules, Side side)
        {
            return rules.TotalOf(side);
        }

        // wins: 1 победителю матча, 0 проигравшему. Только для законченного матча.
        public static IList<ResultEntryData> Entries(PongRules rules, string leftCode, string rightCode)
        {
            if (!rules.Winner.HasValue) throw new NeurotlonResultException("матч не закончен: победителя нет");
            int winsLeft = rules.Winner.Value == Side.Left ? 1 : 0;
            return new List<ResultEntryData>
            {
                NeurotlonResult.Completed(leftCode, Points(rules, Side.Left), winsLeft),
                NeurotlonResult.Completed(rightCode, Points(rules, Side.Right), 1 - winsLeft),
            };
        }
    }
}
