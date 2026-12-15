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

        // Строка result.json матча из примера контракта. Её же проверяет по схеме games/tests/test_unity_kit.py.
        const string ExpectedResultJson = "{\"protocol\":1,\"session_id\":\"7b1d3e00-5a4f-4c2b-8e7a-91c0d2f3a4b5\",\"status\":\"finished\",\"entries\":[{\"participant_code\":\"NT03\",\"outcome\":\"completed\",\"points\":13,\"wins\":1,\"sets\":[[5,3],[3,5],[5,2]]},{\"participant_code\":\"NT14\",\"outcome\":\"completed\",\"points\":10,\"wins\":0,\"sets\":[[3,5],[5,3],[2,5]]}]}";

        static NeurotlonLaunch Launch(string extra = "", string resultPath = "result.json")
        {
            return NeurotlonLaunch.Parse("{\"protocol\":1,\"session_id\":\"7b1d3e00-5a4f-4c2b-8e7a-91c0d2f3a4b5\",\"discipline\":\"pong\","
                + "\"duration_s\":60,\"participants\":[{\"code\":\"NT03\",\"display_name\":null,\"side\":\"left\"},"
                + "{\"code\":\"NT14\",\"display_name\":null,\"side\":\"right\"}],\"bridge\":{\"host\":\"127.0.0.1\",\"port\":8765},"
                + "\"result_path\":\"" + resultPath.Replace('\\', '/') + "\"" + extra + "}");
        }

        static PongTuning Parsed(params string[] args)
        {
            var tuning = new PongTuning();
            PongMatchArgs.Apply(Launch(), args, tuning);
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
            PongMatchArgs.Apply(Launch(), null, tuning);
            Assert.AreEqual(5, tuning.SetPoints);
        }

        [Test]
        public void LaunchRulesWinOverTheArguments()
        {
            var tuning = new PongTuning();
            string[] args = { "--set-points", "11", "--sets", "5" };
            PongMatchArgs.Apply(Launch(",\"rules\":{\"points_to_win\":7,\"sets\":3}"), args, tuning);
            Assert.AreEqual(7, tuning.SetPoints);
            Assert.AreEqual(3, tuning.Sets);
            PongMatchArgs.Apply(Launch(",\"rules\":{\"points_to_win\":9}"), args, tuning);
            Assert.AreEqual(9, tuning.SetPoints);
            Assert.AreEqual(1, tuning.Sets, "при переданных rules служебные параметры не действуют");
            PongMatchArgs.Apply(Launch(",\"rules\":{\"points_to_win\":8,\"sets\":4}"), args, tuning);
            Assert.AreEqual(5, tuning.SetPoints);
            Assert.AreEqual(1, tuning.Sets);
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
        public void TheResultHasMirroredSetsAndIsWrittenAsJson()
        {
            var r = new PongRules(new PongTuning { Sets = 3 }, () => 0.5f);
            Points(r, Side.Right, 3);
            Points(r, Side.Left, 5);
            Points(r, Side.Left, 3);
            Points(r, Side.Right, 5);
            Points(r, Side.Right, 2);
            Points(r, Side.Left, 5);
            string path = System.IO.Path.Combine(UnityEngine.Application.temporaryCachePath, "pong-result.json");
            NeurotlonResult.WriteFinished(Launch("", path), PongMatchResult.Entries(r, "NT03", "NT14"));
            Assert.AreEqual(ExpectedResultJson, System.IO.File.ReadAllText(path));
            System.IO.File.Delete(path);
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
            Assert.AreEqual(1, entries[0].wins);
            CollectionAssert.AreEqual(new[] { 0, 5 }, entries[1].sets[0]);
        }

        [TestCase(5, 1, "1 сет до 5 очков")]
        [TestCase(7, 3, "3 сета по 7 очков\nНужно выиграть 2 сета")]
        [TestCase(1, 5, "5 сетов по 1 очку\nНужно выиграть 3 сета")]
        [TestCase(21, 1, "1 сет до 21 очка")]
        public void MatchFormatText(int setPoints, int sets, string expected)
        {
            Assert.AreEqual(expected, PongTexts.MatchFormat(setPoints, sets));
        }

        [Test]
        public void SingleSetBoardDoesNotShowSetScore()
        {
            var r = new PongRules(new PongTuning(), () => 0.5f);
            Assert.AreEqual("ДО 5 ОЧКОВ", PongTexts.Caption(r, false));
            Assert.AreEqual("Подаёт A", PongTexts.Hint(r, false, "A", "B"));
        }

        [Test]
        public void TheBoardKeepsTheWinnerAndNamesAnAbortedGame()
        {
            Assert.AreEqual("ПОБЕДА: A", PongTexts.FinalCaption(false, "A"));
            Assert.AreEqual("ИГРА ПРЕРВАНА", PongTexts.FinalCaption(true, "A"));
            Assert.AreEqual("ИГРА ОКОНЧЕНА", PongTexts.FinalCaption(false, null));
        }

        [Test]
        public void BoardShowsSetNumberWonSetAndDecidingBall()
        {
            var r = new PongRules(new PongTuning { SetPoints = 3, Sets = 3 }, () => 0.5f);
            Assert.AreEqual("СЕТ 1", PongTexts.Caption(r, false));
            StringAssert.Contains("По сетам 0:0", PongTexts.Hint(r, false, "A", "B"));
            Points(r, Side.Left, 3);
            Assert.AreEqual("СЕТ 1 СЫГРАН", PongTexts.Caption(r, false));
            Assert.AreEqual("Сет за A\nПо сетам 1:0", PongTexts.Hint(r, false, "A", "B"));
            Points(r, Side.Left, 2);
            Points(r, Side.Right, 2);
            Assert.AreEqual("РЕШАЮЩИЙ МЯЧ", PongTexts.Caption(r, false));
            StringAssert.Contains("Сет 2 из 3\nПо сетам", PongTexts.Hint(r, false, "A", "B"));
        }
    }
}
