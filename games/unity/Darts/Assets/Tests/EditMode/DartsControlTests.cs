using Neurotlon.Kit.Editor;
using NUnit.Framework;
using UnityEngine;
using UnityEngine.TestTools;

namespace Neurotlon.Games.Darts.Tests
{
    // Настоящая DartsGame по всем состояниям: без управления дротик не бросается, а круг от глаз не меняется.
    public class DartsControlTests
    {
        const string Emg = NeurotlonProtocol.SignalEmg;
        const string Eeg = NeurotlonProtocol.SignalEeg;

        GameObject root;
        DartsGame game;
        NeurotlonGameDriver driver;

        [SetUp]
        public void SetUp()
        {
            LogAssert.ignoreFailingMessages = true;          // Destroy вне Play Mode только пишет ошибку в лог
            root = new GameObject("дартс");
            game = root.AddComponent<DartsGame>();
            driver = new NeurotlonGameDriver(game,
                "{\"protocol\":1,\"session_id\":\"s\",\"discipline\":\"darts\",\"duration_s\":600,"
                + "\"participants\":[{\"code\":\"NT07\",\"display_name\":null}],\"bridge\":{\"host\":\"127.0.0.1\",\"port\":8765},"
                + "\"result_path\":\"result.json\"}");
            driver.Set("board", Child("мишень"));
            driver.Set("heldDart", Child("рука"));
            driver.Set("dartTemplate", Child("дротик"));
            driver.Set("viewCamera", Child("камера").gameObject.AddComponent<Camera>());
            var shader = Shader.Find("Sprites/Default");
            driver.Set("reticleMaterial", new Material(shader));
            driver.Set("spotlightMaterial", new Material(shader));
            driver.Call("Awake");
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

        DartsRules Rules { get { return driver.Get<DartsRules>("rules"); } }

        // Глаза закрыты и идёт рывок за рывком: в запрещённом состоянии не должно измениться ничего.
        void AssertNothingHappens(float seconds)
        {
            driver.EyesClosed = true;
            driver.Level(Eeg, 0.9f);
            float radius = Rules.Radius;
            int made = Rules.ThrowsMade;
            for (int i = 0; i < seconds * 2; i++)
            {
                driver.EyesClosed = false;                   // бросок с открытыми глазами
                driver.Frame();
                driver.Burst(Emg);
                driver.Frame();
                driver.EyesClosed = true;
                driver.Run(0.46f);
            }
            Assert.AreEqual(made, Rules.ThrowsMade);
            Assert.AreEqual(DartsPhase.Aiming, Rules.Phase);
            Assert.AreEqual(radius, Rules.Radius, 1e-6f);
            driver.EyesClosed = false;
            driver.Level(Eeg, 0.1f);
        }

        void Throw()
        {
            LogAssert.ignoreFailingMessages = true;          // дротик долетел: Destroy вне Play Mode
            driver.Frame();
            driver.Burst(Emg);
            driver.Run(0.4f);
        }

        void GoToThrowStep()
        {
            driver.BeginTutorial();
            driver.StartStep();
            driver.CompleteStep();
            driver.Run(NeurotlonTutorial.DoneShowSeconds + 0.1f);
            Assert.AreEqual(DartsTutorial.ThrowStep, driver.Tutorial.Index);
        }

        [Test]
        public void TheStepCardAllowsNothingAndForgetsBursts()
        {
            driver.BeginTutorial();
            for (int step = 0; step < DartsTutorial.StepCount; step++)
            {
                AssertNothingHappens(2f);
                driver.Burst(Emg);                          // между последним кадром карточки и Enter
                driver.Run(NeurotlonTutorial.EnterGuardSeconds);
                driver.Burst(Emg);
                Assert.IsTrue(driver.Tutorial.PressEnter());
                driver.Run(0.6f);
                Assert.AreEqual(0, Rules.ThrowsMade, "шаг " + step);
                Assert.AreEqual(DartsPhase.Aiming, Rules.Phase, "шаг " + step);
                driver.CompleteStep();
                if (step + 1 < DartsTutorial.StepCount) driver.Run(NeurotlonTutorial.DoneShowSeconds + 0.1f);
            }
        }

        [Test]
        public void DoneAllowsNothingAndTheNextCardNeither()
        {
            GoToThrowStep();
            driver.StartStep();
            driver.CompleteStep();
            AssertNothingHappens(1f);
            driver.Run(NeurotlonTutorial.DoneShowSeconds);
            Assert.AreEqual(NeurotlonTutorial.Phase.Reading, driver.Tutorial.State);
            AssertNothingHappens(2f);
        }

        [Test]
        public void ANewBurstThrowsInTheAttemptAndTheDartInFlightLandsDuringDone()
        {
            GoToThrowStep();
            driver.StartStep();
            Throw();
            driver.Run(NeurotlonTutorial.DoneShowSeconds - 0.3f);
            Assert.AreEqual(NeurotlonTutorial.Phase.Done, driver.Tutorial.State);
            Assert.AreEqual(1, Rules.ThrowsMade);
        }

        [Test]
        public void CountdownTrialAndGame()
        {
            driver.Stage = NeurotlonGame.Stage.Countdown;
            driver.Frame();
            driver.Burst(Emg);
            driver.Run(NeurotlonGame.CountdownSeconds + 0.1f);
            Assert.AreEqual(NeurotlonGame.Stage.Playing, driver.Stage);
            driver.Run(1f);
            Assert.AreEqual(DartsPhase.Aiming, Rules.Phase, "рывок из отсчёта");
            Throw();
            Assert.AreNotEqual(DartsPhase.Aiming, Rules.Phase, "новый рывок бросает");
        }

        [TestCase(NeurotlonGame.Stage.ConfirmAbort)]
        [TestCase(NeurotlonGame.Stage.SensorLost)]
        public void ABurstOnAPauseDoesNotThrowAfterIt(NeurotlonGame.Stage pause)
        {
            driver.Stage = NeurotlonGame.Stage.Countdown;
            driver.Run(NeurotlonGame.CountdownSeconds + 0.5f);
            driver.Stage = pause;
            driver.Frame();
            driver.Burst(Emg);
            driver.Frame();
            driver.Stage = NeurotlonGame.Stage.Playing;
            driver.Run(1f);
            Assert.AreEqual(DartsPhase.Aiming, Rules.Phase);
            Assert.AreEqual(0, Rules.ThrowsMade);
        }
    }
}
