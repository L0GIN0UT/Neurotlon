using Neurotlon.Kit.Editor;
using NUnit.Framework;
using UnityEngine;

namespace Neurotlon.Games.Football.Tests
{
    // Настоящая FootballGame по всем состояниям: без управления мяч не катится и удара нет.
    public class FootballControlTests
    {
        const string Emg = NeurotlonProtocol.SignalEmg;

        GameObject root;
        FootballGame game;
        NeurotlonGameDriver driver;

        [SetUp]
        public void SetUp()
        {
            root = new GameObject("футбол");
            game = root.AddComponent<FootballGame>();
            driver = new NeurotlonGameDriver(game,
                "{\"protocol\":1,\"session_id\":\"s\",\"discipline\":\"football\",\"duration_s\":600,"
                + "\"participants\":[{\"code\":\"NT07\",\"display_name\":null}],\"bridge\":{\"host\":\"127.0.0.1\",\"port\":8765},"
                + "\"result_path\":\"result.json\",\"signals\":[\"emg\"]}");
        }

        [TearDown]
        public void TearDown()
        {
            Object.DestroyImmediate(root);
        }

        FootballRules Rules { get { return driver.Get<FootballRules>("rules"); } }
        SnakeElement Snake { get { return (SnakeElement)Rules.Current; } }
        GatesElement Gates { get { return (GatesElement)Rules.Current; } }

        void Strike()
        {
            driver.Frame();
            driver.Burst(Emg);
            driver.Run(0.4f);                                // сила без strike: оценка за 0,3 с
        }

        // Мышца напрягается рывками: мяч не катится и не бьётся.
        void AssertFrozen(float seconds)
        {
            var element = Rules.Current;
            var snake = element as SnakeElement;
            var gates = element as GatesElement;
            float x = snake != null ? snake.X : 0f, y = snake != null ? snake.Y : 0f;
            for (int i = 0; i < seconds; i++)
            {
                driver.Level(Emg, 0.9f);
                Strike();
                driver.Level(Emg, 0f);
                driver.Run(0.58f);
            }
            if (snake != null)
            {
                Assert.AreEqual(x, snake.X, "мяч не рулится");
                Assert.AreEqual(y, snake.Y, "мяч не катится");
            }
            else Assert.AreEqual(GatesElement.PhaseKind.Aiming, gates.Phase, "удара нет");
        }

        void NextStep()
        {
            driver.CompleteStep();
            driver.Run(NeurotlonTutorial.DoneShowSeconds + 0.1f);
        }

        [Test]
        public void EveryStepCardAndDoneFreezeTheBall()
        {
            driver.BeginTutorial();
            for (int step = 0; step < FootballTutorial.Steps.Length; step++)
            {
                AssertFrozen(2f);
                driver.StartStep();
                driver.Burst(Emg);                          // между карточкой и первым кадром попытки
                driver.Run(1.2f);
                if (Rules.Current is GatesElement)
                    Assert.AreEqual(GatesElement.PhaseKind.Aiming, Gates.Phase, "рывок с карточки, шаг " + step);
                driver.CompleteStep();
                AssertFrozen(1f);
                if (step + 1 < FootballTutorial.Steps.Length) driver.Run(NeurotlonTutorial.DoneShowSeconds);
            }
        }

        [Test]
        public void TheRetryNoticeForgetsBurstsAndANewBurstKicks()
        {
            driver.BeginTutorial();
            driver.StartStep();
            NextStep();
            driver.StartStep();
            NextStep();
            driver.StartStep();                             // шаг «удар»
            driver.Run(1.2f);
            driver.Set("retryTimer", 0.5f);
            driver.SyncControl();
            driver.Burst(Emg);
            driver.Run(2f);
            Assert.AreEqual(GatesElement.PhaseKind.Aiming, Gates.Phase, "рывок из «Попробуйте ещё раз»");
            Strike();
            Assert.AreNotEqual(GatesElement.PhaseKind.Aiming, Gates.Phase);
        }

        void StartGame()
        {
            driver.Stage = NeurotlonGame.Stage.Countdown;
            driver.Run(NeurotlonGame.CountdownSeconds + 0.1f);
            Assert.AreEqual(NeurotlonGame.Stage.Playing, driver.Stage);
        }

        [Test]
        public void TheElementCardFreezesTheSnake()
        {
            StartGame();
            float y = Snake.Y;
            driver.Levels(1f);
            driver.Run(1.5f);
            Assert.AreEqual(y, Snake.Y);
            driver.Run(1f);
            Assert.Greater(Snake.Y, y);
        }

        [TestCase(NeurotlonGame.Stage.ConfirmAbort)]
        [TestCase(NeurotlonGame.Stage.SensorLost)]
        public void ABurstOfAPauseOrElementCardDoesNotKickAfterIt(NeurotlonGame.Stage pause)
        {
            StartGame();
            driver.Call("StartRules", new FootballRules(driver.Get<FootballTuning>("tuning"),
                Steering.Create(SensorMode.One, driver.Get<FootballTuning>("tuning")), FootballRules.Order("gates")));
            driver.Run(1.5f);
            driver.Burst(Emg);                              // заставка элемента
            driver.Run(1f);
            Assert.AreEqual(GatesElement.PhaseKind.Aiming, Gates.Phase, "рывок с заставки");
            driver.Stage = pause;
            driver.Frame();
            driver.Burst(Emg);
            driver.Frame();
            driver.Stage = NeurotlonGame.Stage.Playing;
            driver.Run(1f);
            Assert.AreEqual(GatesElement.PhaseKind.Aiming, Gates.Phase, "рывок с паузы");
            Strike();
            Assert.AreNotEqual(GatesElement.PhaseKind.Aiming, Gates.Phase, "новый рывок бьёт");
        }

        [TestCase(120, 400f, 500f, 120)]
        [TestCase(38, 600f, 480f, 30)]
        public void ALongNameShrinksToOneLine(int size, float textWidth, float room, int expected)
        {
            Assert.AreEqual(expected, FootballHud.FittedFontSize(size, textWidth, room));
        }

        [TestCase(true, 0f, false)]
        [TestCase(false, 0f, true)]
        [TestCase(true, 1f, true)]
        public void TheTransitions(bool elementRunning, float retryLeft, bool transition)
        {
            Assert.AreEqual(transition, FootballGame.IsTransition(elementRunning, retryLeft));
        }
    }
}
