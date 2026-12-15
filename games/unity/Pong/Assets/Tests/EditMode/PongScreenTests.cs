using System;
using System.IO;
using System.Reflection;
using Neurotlon.Kit.Editor;
using NUnit.Framework;
using UnityEngine;
using UnityEngine.UI;

namespace Neurotlon.Games.Pong.Tests
{
    // Что видно игрокам и зрителям: кто сделал шаг обучения, чья подача, итоги, паузы и имена на табло.
    public class PongScreenTests
    {
        const string Left = NeurotlonProtocol.SignalEmgLeft;
        const string Right = NeurotlonProtocol.SignalEmgRight;
        const string LongLeft = "Константинопольский Саша";
        const string LongRight = "Христорождественская Аня";

        GameObject root;
        Transform ball, paddleLeft, paddleRight;
        PongGame game;
        NeurotlonGameDriver driver;
        string folder;

        [SetUp]
        public void SetUp()
        {
            root = new GameObject("понг");
            folder = Path.Combine(Path.GetTempPath(), "nt-pong-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(folder);
            game = root.AddComponent<PongGame>();
            driver = new NeurotlonGameDriver(game,
                "{\"protocol\":1,\"session_id\":\"s\",\"discipline\":\"pong\",\"duration_s\":600,"
                + "\"participants\":[{\"code\":\"NT07\",\"display_name\":\"Иван\",\"side\":\"left\"},{\"code\":\"NT08\",\"display_name\":\"Аня\",\"side\":\"right\"}],"
                + "\"bridge\":{\"host\":\"127.0.0.1\",\"port\":8765},\"result_path\":\"" + Path.Combine(folder, "result.json").Replace('\\', '/')
                + "\",\"rules\":{\"points_to_win\":3,\"sets\":3}}");
            ball = Child("мяч");
            paddleLeft = Child("левая");
            paddleRight = Child("правая");
            driver.Set("ball", ball);
            driver.Set("paddleLeft", paddleLeft);
            driver.Set("paddleRight", paddleRight);
            driver.Call("ResolvePlayers");
        }

        [TearDown]
        public void TearDown()
        {
            UnityEngine.Object.DestroyImmediate(root);
            Directory.Delete(folder, true);
        }

        Transform Child(string name)
        {
            var child = new GameObject(name).transform;
            child.SetParent(root.transform, false);
            return child;
        }

        PongTutorial State { get { return driver.Get<PongTutorial>("tutorialState"); } }
        PongRules Rules { get { return driver.Get<PongRules>("rules"); } }
        string Caption { get { return (string)driver.Call("Caption"); } }
        string Hint { get { return (string)driver.Call("Hint"); } }

        string Board(Side side)
        {
            return (string)driver.Call("BoardScore", side);
        }

        void StartMatch()
        {
            driver.Stage = NeurotlonGame.Stage.Countdown;
            driver.Run(NeurotlonGame.CountdownSeconds + 0.1f);
        }

        [Test]
        public void SignalsOnTheStepCardDoNotCountWhenTheAttemptStarts()
        {
            driver.BeginTutorial();
            for (int i = 0; i < 6; i++)
            {
                driver.Levels(i % 2 == 0 ? 1f : 0f);
                driver.Run(0.5f);
            }
            driver.Levels(0.5f);
            driver.StartStep();
            driver.Run(0.5f);
            Assert.AreEqual(0, State.SidesDone(PongTutorial.PaddleStep));
            Assert.IsFalse(State.PaddleDone(Side.Left));
            Assert.AreEqual(NeurotlonTutorial.Phase.Trying, driver.Tutorial.State);
        }

        [Test]
        public void OnePlayerDoneRestartsTheAttemptTimeAndARetryKeepsIt()
        {
            driver.BeginTutorial();
            driver.Levels(0.5f);
            driver.StartStep();
            driver.Run(15f);
            driver.Level(Left, 0f);
            driver.Run(0.1f);
            driver.Level(Left, 1f);
            driver.Run(0.1f);
            Assert.IsTrue(State.SideDone(PongTutorial.PaddleStep, Side.Left));
            Assert.IsFalse(State.SideDone(PongTutorial.PaddleStep, Side.Right));
            Assert.Greater(driver.Tutorial.TimeLeft, 19f, "успех одного отодвигает повтор");

            driver.Run(2.5f * NeurotlonTutorial.StepSeconds);                  // правый так и не справился: два повтора
            Assert.IsTrue(driver.Tutorial.NeedsHelp);
            Assert.IsTrue(State.SideDone(PongTutorial.PaddleStep, Side.Left), "повтор не стирает сделанное");

            driver.Level(Right, 0f);
            driver.Run(0.1f);
            driver.Level(Right, 1f);
            driver.Run(0.1f);
            Assert.AreEqual(NeurotlonTutorial.Phase.Done, driver.Tutorial.State);
        }

        [Test]
        public void ANewStepStartsClean()
        {
            var state = new PongTutorial();
            state.StartStep(PongTutorial.HitStep);
            state.OnRulesEvent(PongEventKind.PaddleHit, Side.Left);
            state.StartStep(PongTutorial.HitStep);
            Assert.AreEqual(1, state.SidesDone(PongTutorial.HitStep), "повтор того же шага");
            state.StartStep(PongTutorial.ScoreStep);
            Assert.IsFalse(state.HitDone(Side.Left));
            state.Reset();
            state.StartStep(PongTutorial.ScoreStep);
            Assert.IsFalse(state.IsDone(PongTutorial.ScoreStep));
        }

        [Test]
        public void TheBallWaitsAtTheServersPaddleDuringTheMatchCard()
        {
            StartMatch();
            driver.Set("zLeft", 0.4f);
            driver.Run(0.5f);
            Assert.AreEqual(Side.Left, Rules.Server);
            Assert.AreEqual(paddleLeft.position.z, ball.position.z, 0.02f);   // поза ракетки чуть сдвигает её вбок
            Assert.Less(Mathf.Abs(ball.position.x - paddleLeft.position.x), 0.25f);
        }

        [Test]
        public void TheServerIsNamedUntilTheNextServe()
        {
            var rules = new PongRules(new PongTuning { SetPoints = 3, Sets = 3 }, () => 0.5f);
            for (int i = 0; i < 100 && rules.Phase != PongPhase.Rally; i++) rules.Step(0.02f, 0f, 0f);
            Assert.AreEqual(PongPhase.Rally, rules.Phase);
            StringAssert.EndsWith("Подаёт A", PongTexts.Hint(rules, false, "A", "B"));
            StringAssert.EndsWith("Подаёт A", PongTexts.PlayerStatus(rules, "A", "B"));
            StringAssert.StartsWith("Сет 1 из 3\nПо сетам 0:0", PongTexts.PlayerStatus(rules, "A", "B"));
            var single = new PongRules(new PongTuning(), () => 0.5f);
            Assert.AreEqual("Подаёт A", PongTexts.PlayerStatus(single, "A", "B"));
        }

        // Каждый розыгрыш выигрывает winner: его ракетка идёт за мячом, соперник стоит в стороне.
        void Win(Side winner)
        {
            var rules = Rules;
            int before = rules.TotalOf(winner);
            for (int i = 0; i < 6000 && rules.TotalOf(winner) == before; i++)
                rules.Step(0.01f, winner == Side.Left ? rules.BallZ : 99f, winner == Side.Right ? rules.BallZ : 99f);
        }

        void PlayTwoSetsToOne()
        {
            StartMatch();
            foreach (Side side in new[] { Side.Left, Side.Left, Side.Left, Side.Right, Side.Right, Side.Right, Side.Left, Side.Left, Side.Left }) Win(side);
            Assert.AreEqual(PongPhase.Over, Rules.Phase);
        }

        [Test]
        public void TheResultNamesTheWinnerWithSetsAndPoints()
        {
            PlayTwoSetsToOne();
            Assert.AreEqual("Победа: Иван\nПо сетам 2:1\nОчки в сете 3:0, 0:3, 3:0", (string)driver.Call("FinishedMessage"));
            driver.Run(6f);                                  // карточка матча и пауза после конца
            Assert.AreEqual(NeurotlonGame.Stage.Finished, driver.Stage);
            Assert.AreEqual("ПОБЕДА: Иван", Caption);
            Assert.AreEqual("По сетам 2:1", Hint);
            Assert.AreEqual("2", Board(Side.Left));
            Assert.AreEqual("1", Board(Side.Right));
        }

        [Test]
        public void ASingleSetResultShowsItsScore()
        {
            var rules = new PongRules(new PongTuning { SetPoints = 1 }, () => 0.5f);
            for (int i = 0; i < 2000 && rules.Phase != PongPhase.Over; i++) rules.Step(0.01f, rules.BallZ, 99f);
            Assert.AreEqual("Победа: Иван\nОчки в сете 1:0", PongTexts.Result(rules, "Иван"));
        }

        [Test]
        public void TheBoardShowsTheCountdownThePauseAndTheAbort()
        {
            driver.Stage = NeurotlonGame.Stage.Countdown;
            driver.Set("countdownLeft", 2.4f);
            Assert.AreEqual("СКОРО МАТЧ\n3", Caption);
            StartMatch();

            driver.Stage = NeurotlonGame.Stage.SensorLost;
            driver.Set("lostNames", new System.Collections.Generic.List<string> { Right });
            Assert.AreEqual("ПАУЗА", Caption);
            Assert.AreEqual("ДАТЧИК ИГРОКА 2\nПозовите волонтёра", Hint);

            driver.Stage = NeurotlonGame.Stage.ConfirmAbort;
            Assert.AreEqual("Прервать игру?", Hint);

            driver.Stage = NeurotlonGame.Stage.Playing;
            driver.Call("Abort", "проверка");
            Assert.AreEqual("ИГРА ПРЕРВАНА", Caption);
            Assert.AreEqual("Позовите волонтёра", Hint);
        }

        [Test]
        public void ScaleFollowsTheHeight()
        {
            Assert.AreEqual(1f, PongScoreLayout.HudScale(1080f), 0.001f);
            Assert.AreEqual(2f, PongScoreLayout.HudScale(2160f), 0.001f);
            Assert.Less(PongScoreLayout.HudScale(768f), 1f);
        }

        [TestCase("МАТЧ", "3 сета по 7 очков\nНужно выиграть 2 сета\nПодаёт Константинопольский Саша")]
        [TestCase("РЕШАЮЩИЙ МЯЧ", "Сет 3 из 3\nПо сетам 1:1\nПодаёт Христорождественская Аня")]
        [TestCase("СЕТ 1 СЫГРАН", "Сет за Христорождественская Аня\nПо сетам 0:1")]
        [TestCase("ПОБЕДА: Константинопольский Саша", "По сетам 2:1")]
        [TestCase("ИГРА ОКОНЧЕНА", "")]
        public void NothingOnTheBoardLeavesItsBoxOrSplitsAWord(string captionText, string hintText)
        {
            var host = new GameObject("табло", typeof(RectTransform));
            host.transform.SetParent(root.transform, false);
            var board = host.AddComponent<PongScoreboard>();
            typeof(PongScoreboard).GetMethod("Awake", BindingFlags.Instance | BindingFlags.NonPublic).Invoke(board, null);
            board.Show(LongLeft, LongRight, "11", "10", captionText, hintText);

            var texts = host.GetComponentsInChildren<Text>();
            Assert.AreEqual(6, texts.Length);
            foreach (var label in texts)
            {
                if (label.text.Length == 0) continue;
                Rect box = label.rectTransform.rect;
                Assert.LessOrEqual(label.preferredWidth, box.width + 1f, label.name + ": " + label.text);
                Assert.LessOrEqual(label.preferredHeight, box.height + 2f, label.name + ": " + label.text);
                Assert.GreaterOrEqual(label.fontSize, 18, label.name + " читается: " + label.text);
            }
            StringAssert.AreEqualIgnoringCase(LongLeft, Array.Find(texts, t => t.name == "ИмяСлева").text.Replace('\n', ' '));
        }
    }
}
