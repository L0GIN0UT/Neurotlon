using Neurotlon.Kit.Editor;
using NUnit.Framework;
using UnityEngine;

namespace Neurotlon.Games.Pong.Tests
{
    // Настоящая PongGame по всем состояниям: без управления ракетки стоят, мяч не подаётся и не летит в розыгрыше.
    public class PongControlTests
    {
        const string Left = NeurotlonProtocol.SignalEmgLeft;
        const string Right = NeurotlonProtocol.SignalEmgRight;

        GameObject root;
        Transform ball, paddleLeft, paddleRight;
        PongGame game;
        NeurotlonGameDriver driver;

        [SetUp]
        public void SetUp()
        {
            root = new GameObject("понг");
            game = root.AddComponent<PongGame>();
            driver = new NeurotlonGameDriver(game,
                "{\"protocol\":1,\"session_id\":\"s\",\"discipline\":\"pong\",\"duration_s\":600,"
                + "\"participants\":[{\"code\":\"NT07\",\"display_name\":null,\"side\":\"left\"},{\"code\":\"NT08\",\"display_name\":null,\"side\":\"right\"}],"
                + "\"bridge\":{\"host\":\"127.0.0.1\",\"port\":8765},\"result_path\":\"result.json\",\"rules\":{\"points_to_win\":3,\"sets\":3}}");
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
            Object.DestroyImmediate(root);
        }

        Transform Child(string name)
        {
            var child = new GameObject(name).transform;
            child.SetParent(root.transform, false);
            return child;
        }

        PongRules Rules { get { return driver.Get<PongRules>("rules"); } }

        // Игроки напрягают и расслабляют мышцу: ракетки стоят, мяч не подаётся, счёт не меняется.
        void AssertFrozen(float seconds)
        {
            float left = driver.Get<float>("zLeft"), right = driver.Get<float>("zRight");
            var rules = Rules;
            PongPhase? phase = rules == null ? (PongPhase?)null : rules.Phase;
            float x = rules == null ? 0f : rules.BallX;
            for (int i = 0; i < seconds; i++)
            {
                driver.Levels(i % 2 == 0 ? 1f : 0f);
                driver.Run(1f);
                Assert.AreEqual(left, driver.Get<float>("zLeft"), "левая ракетка");
                Assert.AreEqual(right, driver.Get<float>("zRight"), "правая ракетка");
                if (phase == PongPhase.Serving || phase == PongPhase.Rally)
                {
                    Assert.AreEqual(phase, rules.Phase, "подачи и отбитий нет");
                    Assert.AreEqual(x, rules.BallX, "мяч стоит");
                }
            }
        }

        void AssertPaddlesFollow()
        {
            float left = driver.Get<float>("zLeft");
            driver.Level(Left, 1f);
            driver.Level(Right, 1f);
            driver.Run(1f);
            Assert.AreNotEqual(left, driver.Get<float>("zLeft"));
        }

        void NextStep()
        {
            driver.CompleteStep();
            driver.Run(NeurotlonTutorial.DoneShowSeconds + 0.1f);
        }

        [Test]
        public void EveryStepCardFreezesThePaddlesAndTheBall()
        {
            driver.BeginTutorial();
            for (int step = 0; step < PongTutorial.StepCount; step++)
            {
                Assert.AreEqual(NeurotlonTutorial.Phase.Reading, driver.Tutorial.State);
                AssertFrozen(5f);
                driver.StartStep();
                driver.Levels(0.5f);
                driver.Run(0.2f);
                Assert.AreEqual(NeurotlonTutorial.Phase.Trying, driver.Tutorial.State, "сделанное на карточке не в счёт, шаг " + step);
                NextStep();
            }
        }

        // Переход 2 → 3: на карточке «Счёт» мяч не играется, и очко не засчитывается заранее.
        [Test]
        public void DoneAfterTheHitStepAndTheScoreCardAreFrozen()
        {
            driver.BeginTutorial();
            driver.StartStep();
            NextStep();
            driver.StartStep();
            driver.Run(1.5f);
            driver.CompleteStep();
            AssertFrozen(1f);
            driver.Run(NeurotlonTutorial.DoneShowSeconds);
            Assert.AreEqual(PongTutorial.ScoreStep, driver.Tutorial.Index);
            AssertFrozen(30f);
            Assert.AreEqual(PongPhase.Serving, Rules.Phase);
            driver.StartStep();
            driver.Run(0.2f);
            Assert.AreEqual(NeurotlonTutorial.Phase.Trying, driver.Tutorial.State);
            driver.Run(1f);
            Assert.AreNotEqual(PongPhase.Serving, Rules.Phase, "в попытке мяч подаётся");
        }

        [Test]
        public void TheTrialIsPlayedAndTheCountdownIsNot()
        {
            driver.Call("BeginTrial");
            driver.SyncControl();
            AssertPaddlesFollow();
            driver.Stage = NeurotlonGame.Stage.Countdown;
            float left = driver.Get<float>("zLeft");
            driver.Levels(0f);
            driver.Run(NeurotlonGame.CountdownSeconds - 0.2f);
            Assert.AreEqual(left, driver.Get<float>("zLeft"));
        }

        void StartMatch()
        {
            driver.Stage = NeurotlonGame.Stage.Countdown;
            driver.Run(NeurotlonGame.CountdownSeconds + 0.1f);
            Assert.AreEqual(NeurotlonGame.Stage.Playing, driver.Stage);
        }

        [Test]
        public void TheMatchCardFreezesAndThenTheGameGoes()
        {
            StartMatch();
            AssertFrozen(2f);
            driver.Run(1.2f);
            AssertPaddlesFollow();
        }

        [Test]
        public void TheSetAnnouncementFreezesThePaddlesUntilTheNextSet()
        {
            StartMatch();
            driver.Level(Left, 0.5f);
            driver.Level(Right, 0f);                        // правый в стороне: пропустит подачу
            driver.Run(3f);
            for (int i = 0; i < 3000 && Rules.Phase != PongPhase.SetPause; i++) driver.Frame();
            Assert.AreEqual(PongPhase.SetPause, Rules.Phase);
            AssertFrozen(2f);
            driver.Run(1.2f);
            Assert.AreEqual(2, Rules.SetNumber, "пауза сета отсчиталась сама");
            AssertPaddlesFollow();
        }

        [TestCase(NeurotlonGame.Stage.ConfirmAbort)]
        [TestCase(NeurotlonGame.Stage.SensorLost)]
        [TestCase(NeurotlonGame.Stage.Finished)]
        public void PausesAndTheEndAreFrozen(NeurotlonGame.Stage stage)
        {
            StartMatch();
            driver.Run(4f);
            driver.Stage = stage;
            AssertFrozen(3f);
        }

        [Test]
        public void TheIdleStepServesNothingButFinishesThePauses()
        {
            var tuning = new PongTuning();
            tuning.SetPoints = 3;
            var rules = new PongRules(tuning, () => 0.5f);
            for (int i = 0; i < 500; i++) rules.StepIdle(0.02f);
            Assert.AreEqual(PongPhase.Serving, rules.Phase);
            Assert.IsFalse(rules.BetweenSets);
            for (int i = 0; i < 500 && rules.Phase != PongPhase.PointPause; i++) rules.Step(0.02f, 0f, 5f);
            Assert.IsFalse(rules.BetweenSets, "пауза после очка: ракетки двигаются");
            for (int i = 0; i < 500; i++) rules.StepIdle(0.02f);
            Assert.AreEqual(PongPhase.Serving, rules.Phase);
        }
    }
}
