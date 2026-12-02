using NUnit.Framework;

namespace Neurotlon.Games.Pong.Tests
{
    public class PongMatchTests
    {
        const float Dt = 0.01f;

        // Один розыгрыш: ракетка winner идёт за мячом, ракетка соперника далеко и пропускает.
        static void Point(PongRules r, Side winner)
        {
            int before = r.TotalOf(winner);
            for (float t = 0f; t < 60f && r.TotalOf(winner) == before; t += Dt)
                r.Step(Dt, winner == Side.Left ? r.BallZ : 99f, winner == Side.Right ? r.BallZ : 99f);
        }

        static void Points(PongRules r, Side winner, int count)
        {
            for (int i = 0; i < count; i++) Point(r, winner);
        }

        static PongTuning Parsed(params string[] args)
        {
            var tuning = new PongTuning();
            PongMatchArgs.Apply(args, tuning);
            return tuning;
        }

        [Test]
        public void FormatIsReadFromArguments()
        {
            PongTuning tuning = Parsed("Pong.exe", "--set-points", "7", "--sets", "3");
            Assert.AreEqual(7, tuning.SetPoints);
            Assert.AreEqual(3, tuning.Sets);
            tuning = Parsed("--set-points=11", "--sets=5");
            Assert.AreEqual(11, tuning.SetPoints);
            Assert.AreEqual(5, tuning.Sets);
        }

        [Test]
        public void NoArgumentsMeanDefaults()
        {
            PongTuning tuning = Parsed("Pong.exe", "--launch", "x.json");
            Assert.AreEqual(5, tuning.SetPoints);
            Assert.AreEqual(1, tuning.Sets);
            PongMatchArgs.Apply(null, tuning);
            Assert.AreEqual(5, tuning.SetPoints);
        }

        [TestCase("6")]
        [TestCase("0")]
        [TestCase("-3")]
        [TestCase("abc")]
        [TestCase("")]
        [TestCase("101")]
        public void EvenOrBadValuesMeanDefaults(string value)
        {
            PongTuning tuning = Parsed("--set-points", value, "--sets", value);
            Assert.AreEqual(5, tuning.SetPoints);
            Assert.AreEqual(1, tuning.Sets);
        }

        [Test]
        public void MissingValueMeansDefault()
        {
            Assert.AreEqual(1, Parsed("--sets").Sets);
        }

        [Test]
        public void ResultGivesTheWinAndAllMatchPoints()
        {
            var r = new PongRules(new PongTuning { Sets = 3 }, () => 0.5f);
            Points(r, Side.Left, 5);
            Points(r, Side.Right, 5);
            Points(r, Side.Right, 2);
            Points(r, Side.Left, 5);
            var entries = PongMatchResult.Entries(r, "L", "R");
            Assert.AreEqual("L", entries[0].participant_code);
            Assert.AreEqual(1, entries[0].wins);
            Assert.AreEqual(10, entries[0].points);
            Assert.AreEqual("R", entries[1].participant_code);
            Assert.AreEqual(0, entries[1].wins);
            Assert.AreEqual(7, entries[1].points);
        }

        [Test]
        public void UnfinishedMatchHasNoResult()
        {
            var r = new PongRules(new PongTuning(), () => 0.5f);
            Assert.Throws<NeurotlonResultException>(() => PongMatchResult.Entries(r, "L", "R"));
        }

        [Test]
        public void TrialDoesNotAffectTheMatchOrItsResult()
        {
            var tuning = new PongTuning();
            var trial = new PongRules(tuning.Practice(), () => 0.5f);
            Points(trial, Side.Right, 8);
            Assert.AreEqual(8, trial.ScoreRight);
            Assert.IsNull(trial.Winner, "в пробе сет не заканчивается");
            Assert.AreEqual(5, tuning.SetPoints, "настройки матча пробой не меняются");

            var match = new PongRules(tuning, () => 0.5f);
            Assert.AreEqual(0, match.TotalLeft + match.TotalRight);
            Points(match, Side.Left, 5);
            var entries = PongMatchResult.Entries(match, "L", "R");
            Assert.AreEqual(5, entries[0].points);
            Assert.AreEqual(0, entries[1].points);
        }

        [TestCase(5, 1, "1 сет до 5 очков")]
        [TestCase(7, 3, "3 сета до 7 очков, матч до 2 побед")]
        [TestCase(1, 5, "5 сетов до 1 очка, матч до 3 побед")]
        public void MatchFormatText(int setPoints, int sets, string expected)
        {
            Assert.AreEqual(expected, PongTexts.MatchFormat(setPoints, sets));
        }

        [Test]
        public void SingleSetBoardDoesNotShowSetScore()
        {
            var r = new PongRules(new PongTuning(), () => 0.5f);
            Assert.AreEqual("ДО 5", PongTexts.Caption(r, false));
            Assert.AreEqual("подача: A", PongTexts.Hint(r, false, "A", "B"));
        }

        [Test]
        public void BoardShowsSetNumberWonSetAndDecidingBall()
        {
            var r = new PongRules(new PongTuning { SetPoints = 3, Sets = 3 }, () => 0.5f);
            Assert.AreEqual("СЕТ 1", PongTexts.Caption(r, false));
            StringAssert.Contains("по сетам 0:0", PongTexts.Hint(r, false, "A", "B"));
            Points(r, Side.Left, 3);
            Assert.AreEqual("СЕТ 1 СЫГРАН", PongTexts.Caption(r, false));
            Assert.AreEqual("сет выиграл: A\nпо сетам 1:0", PongTexts.Hint(r, false, "A", "B"));
            Points(r, Side.Left, 2);
            Points(r, Side.Right, 2);
            Assert.AreEqual("РЕШАЮЩИЙ МЯЧ", PongTexts.Caption(r, false));
            StringAssert.Contains("Сет 2 из 3", PongTexts.Hint(r, false, "A", "B"));
        }
    }
}
