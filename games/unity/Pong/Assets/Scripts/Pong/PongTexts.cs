namespace Neurotlon.Games.Pong
{
    // Подписи матча для экрана игроков и табло. Без Unity: тестируется отдельно.
    public static class PongTexts
    {
        public const string Practice = "Тренировка";
        public const string DecidingBall = "Решающий мяч";

        // «1 сет до 5 очков», «3 сета до 7 очков, матч до 2 побед».
        public static string MatchFormat(int setPoints, int sets)
        {
            string text = sets + " " + SetsWord(sets) + " до " + setPoints + " " + PointsWordAfterUpTo(setPoints);
            if (sets > 1) text += ", матч до " + (sets / 2 + 1) + " побед";
            return text;
        }

        public static string SetsScore(PongRules rules)
        {
            return "по сетам " + PongScoreLayout.Text(rules.SetsLeft, rules.SetsRight);
        }

        public static string SetLine(PongRules rules)
        {
            return "Сет " + rules.SetNumber + " из " + rules.Tuning.Sets + ",  " + SetsScore(rules);
        }

        // Крупная подпись табло во время матча; intro: идёт карточка начала матча.
        public static string Caption(PongRules rules, bool intro)
        {
            if (intro) return "МАТЧ";
            if (rules.Phase == PongPhase.Over) return "ПОБЕДА";
            if (rules.Phase == PongPhase.SetPause) return "СЕТ " + rules.SetNumber + " СЫГРАН";
            if (rules.DecidingBall) return DecidingBall.ToUpperInvariant();
            if (rules.Tuning.Sets > 1) return "СЕТ " + rules.SetNumber;
            return "ДО " + rules.Tuning.SetPoints;
        }

        // Строка под подписью табло. При одном сете счёт по сетам не показывается.
        public static string Hint(PongRules rules, bool intro, string leftName, string rightName)
        {
            bool severalSets = rules.Tuning.Sets > 1;
            string server = "подача: " + (rules.Server == Side.Left ? leftName : rightName);
            if (intro) return MatchFormat(rules.Tuning.SetPoints, rules.Tuning.Sets) + "\n" + server;
            if (rules.Phase == PongPhase.Over)
            {
                string winner = rules.Winner == Side.Left ? leftName : rightName;
                return severalSets ? winner + "\n" + SetsScore(rules) : winner;
            }
            if (rules.Phase == PongPhase.SetPause)
                return "сет выиграл: " + (rules.LastSetWinner == Side.Left ? leftName : rightName) + "\n" + SetsScore(rules);
            string serving = rules.Phase == PongPhase.Serving ? server : "";
            if (!severalSets) return serving;
            // в решающем мяче номер сета ушёл из крупной подписи, поэтому он здесь
            string sets = rules.DecidingBall ? SetLine(rules) : SetsScore(rules);
            return serving.Length > 0 ? sets + "\n" + serving : sets;
        }

        static string SetsWord(int count)
        {
            int tens = count % 100, ones = count % 10;
            if (ones == 1 && tens != 11) return "сет";
            if (ones >= 2 && ones <= 4 && (tens < 12 || tens > 14)) return "сета";
            return "сетов";
        }

        // После «до»: «до 1 очка», «до 21 очка», «до 5 очков», «до 11 очков».
        static string PointsWordAfterUpTo(int count)
        {
            return count % 10 == 1 && count % 100 != 11 ? "очка" : "очков";
        }
    }
}
