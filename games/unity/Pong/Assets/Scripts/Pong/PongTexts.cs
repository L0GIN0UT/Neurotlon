using System;

namespace Neurotlon.Games.Pong
{
    // Подписи матча для экрана игроков и табло. Без Unity: тестируется отдельно.
    public static class PongTexts
    {
        public const string DecidingBall = "Решающий мяч";
        public const string Match = "МАТЧ";
        public const string MatchStarts = "МАТЧ НАЧИНАЕТСЯ";
        public const string Won = "ПОБЕДА";

        // «1 сет до 5 очков», «3 сета по 7 очков / Нужно выиграть 2 сета».
        public static string MatchFormat(int setPoints, int sets)
        {
            if (sets <= 1) return sets + " " + SetsWord(sets) + " до " + setPoints + " " + PointsWordAfterUpTo(setPoints);
            int wins = sets / 2 + 1;
            return sets + " " + SetsWord(sets) + " по " + setPoints + " " + PointsWord(setPoints)
                + "\nНужно выиграть " + wins + " " + SetsWord(wins);
        }

        public static string SetsScore(PongRules rules)
        {
            return "По сетам " + PongScoreLayout.Text(rules.SetsLeft, rules.SetsRight);
        }

        public static string SetLine(PongRules rules)
        {
            return "Сет " + rules.SetNumber + " из " + rules.Tuning.Sets + "\n" + SetsScore(rules);
        }

        public static string SetPlayed(int number)
        {
            return "СЕТ " + number + " СЫГРАН";
        }

        public static string ServerLine(PongRules rules, string leftName, string rightName)
        {
            return "Подаёт " + (rules.Server == Side.Left ? leftName : rightName);
        }

        // Плашка под счётом на экране игроков: сет и счёт по сетам (если сетов несколько) и чья подача. Подающий виден
        // до следующей подачи; между сетами и после матча подающего нет.
        public static string PlayerStatus(PongRules rules, string leftName, string rightName)
        {
            bool between = rules.Phase == PongPhase.SetPause || rules.Phase == PongPhase.Over;
            string server = between ? "" : ServerLine(rules, leftName, rightName);
            if (rules.Tuning.Sets <= 1) return server;
            return server.Length > 0 ? SetLine(rules) + "\n" + server : SetLine(rules);
        }

        // «Очки в сете 5:3, 3:5, 5:2»: сыгранные сеты по порядку, левый:правый.
        public static string PointsBySet(PongRules rules)
        {
            var scores = new string[rules.SetsPlayed];
            for (int i = 0; i < scores.Length; i++)
            {
                int[] set = rules.SetScore(i, Side.Left);
                scores[i] = PongScoreLayout.Text(set[0], set[1]);
            }
            return "Очки в сете " + string.Join(", ", scores);
        }

        // Итог на экране игроков.
        public static string Result(PongRules rules, string winner)
        {
            string text = "Победа: " + winner;
            if (rules.Tuning.Sets > 1) text += "\n" + SetsScore(rules);
            return text + "\n" + PointsBySet(rules);
        }

        // Подсказка табло на паузе без датчика.
        public static string SensorLostHint(string sensorNames)
        {
            return sensorNames + "\n" + NeurotlonTexts.CallVolunteer;
        }

        // Крупная подпись табло в отсчёте: цифру кита зрители не видят.
        public static string CountdownCaption(float secondsLeft)
        {
            return "СКОРО МАТЧ\n" + Math.Max(1, (int)Math.Ceiling(secondsLeft));
        }

        // Крупная подпись табло во время матча; intro: идёт карточка начала матча.
        public static string Caption(PongRules rules, bool intro)
        {
            if (intro) return Match;
            if (rules.Phase == PongPhase.Over) return Won;
            if (rules.Phase == PongPhase.SetPause) return SetPlayed(rules.SetNumber);
            if (rules.DecidingBall) return DecidingBall.ToUpperInvariant();
            if (rules.Tuning.Sets > 1) return "СЕТ " + rules.SetNumber;
            return "ДО " + rules.Tuning.SetPoints + " " + PointsWordAfterUpTo(rules.Tuning.SetPoints).ToUpperInvariant();
        }

        // Подпись табло после конца игры: победитель остаётся на виду; у прерванной игры победителя нет.
        public static string FinalCaption(bool aborted, string winner)
        {
            if (aborted) return NeurotlonTexts.GameAborted.ToUpperInvariant();
            if (string.IsNullOrEmpty(winner)) return NeurotlonTexts.GameOver.ToUpperInvariant();
            return Won + ": " + winner;
        }

        // Строка под подписью табло. При одном сете счёт по сетам не показывается.
        public static string Hint(PongRules rules, bool intro, string leftName, string rightName)
        {
            bool severalSets = rules.Tuning.Sets > 1;
            string server = ServerLine(rules, leftName, rightName);
            if (intro) return MatchFormat(rules.Tuning.SetPoints, rules.Tuning.Sets) + "\n" + server;
            if (rules.Phase == PongPhase.Over)
            {
                string winner = rules.Winner == Side.Left ? leftName : rightName;
                return severalSets ? winner + "\n" + SetsScore(rules) : winner;
            }
            if (rules.Phase == PongPhase.SetPause)
                return "Сет за " + (rules.LastSetWinner == Side.Left ? leftName : rightName) + "\n" + SetsScore(rules);
            if (!severalSets) return server;                // держится до следующей подачи
            // в решающем мяче номер сета ушёл из крупной подписи, поэтому он здесь
            string sets = rules.DecidingBall ? SetLine(rules) : SetsScore(rules);
            return sets + "\n" + server;
        }

        static string SetsWord(int count)
        {
            int tens = count % 100, ones = count % 10;
            if (ones == 1 && tens != 11) return "сет";
            if (ones >= 2 && ones <= 4 && (tens < 12 || tens > 14)) return "сета";
            return "сетов";
        }

        // После «по»: «по 1 очку», «по 3 очка», «по 7 очков».
        static string PointsWord(int count)
        {
            int tens = count % 100, ones = count % 10;
            if (ones == 1 && tens != 11) return "очку";
            if (ones >= 2 && ones <= 4 && (tens < 12 || tens > 14)) return "очка";
            return "очков";
        }

        // После «до»: «до 1 очка», «до 21 очка», «до 5 очков», «до 11 очков».
        static string PointsWordAfterUpTo(int count)
        {
            return count % 10 == 1 && count % 100 != 11 ? "очка" : "очков";
        }
    }
}
