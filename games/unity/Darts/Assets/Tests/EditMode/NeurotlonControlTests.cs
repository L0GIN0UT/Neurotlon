using NUnit.Framework;

namespace Neurotlon.Games.Darts.Tests
{
    // Правило «когда управление действует» и то, что рывки из запрещённого времени не доживают до разрешённого.
    public class NeurotlonControlTests
    {
        const string Emg = NeurotlonProtocol.SignalEmg;
        const float Step = 0.02f;

        double now;
        long time;
        int seq;
        NeurotlonBridge bridge;
        NeurotlonBridgeStrikeSource source;
        NeurotlonControl control;

        [SetUp]
        public void SetUp()
        {
            now = 0;
            time = 0;
            seq = 0;
            bridge = new NeurotlonBridge("127.0.0.1", 0, () => now);
            Features("\"burst\"");
            source = new NeurotlonBridgeStrikeSource(bridge, 0.5f, 0.3f, Emg);
            control = new NeurotlonControl();
        }

        void Features(string features)
        {
            bridge.ApplyLine("{\"type\":\"hello\",\"protocol\":1,\"signals\":[],\"features\":[" + features + "]}");
        }

        void Level(string value)
        {
            time += 20;
            now += Step;
            bridge.ApplyLine("{\"type\":\"sample\",\"t_ms\":" + time + ",\"signals\":{\"emg\":{\"value\":" + value + ",\"valid\":true}}}");
        }

        void Burst()
        {
            bridge.ApplyLine("{\"type\":\"burst\",\"signal\":\"emg\",\"t_ms\":" + time + ",\"seq\":" + (++seq) + "}");
        }

        // Кадр так, как его ведёт кит: сначала Sync, потом игра опрашивает источник.
        float? Frame(NeurotlonGame.Stage stage, NeurotlonTutorial.Phase phase, bool transition = false, int step = 0, string level = "0.1")
        {
            Level(level);
            bool allowed = NeurotlonControl.Allows(stage, phase, transition);
            if (control.Sync(stage, step, allowed)) bridge.ResetControl(new[] { Emg });
            return source.Poll(Step, allowed);
        }

        // Сколько раз источник отдал силу за секунду игры.
        int Fired(NeurotlonGame.Stage stage, NeurotlonTutorial.Phase phase, string level = "0.1", int step = 0)
        {
            int fired = 0;
            for (int i = 0; i < 50; i++) if (Frame(stage, phase, false, step, level).HasValue) fired++;
            return fired;
        }

        const NeurotlonTutorial.Phase None = NeurotlonTutorial.Phase.Finished;

        [TestCase(NeurotlonGame.Stage.Connecting, None, false, false)]
        [TestCase(NeurotlonGame.Stage.Tutorial, NeurotlonTutorial.Phase.Reading, false, false)]
        [TestCase(NeurotlonGame.Stage.Tutorial, NeurotlonTutorial.Phase.Trying, false, true)]
        [TestCase(NeurotlonGame.Stage.Tutorial, NeurotlonTutorial.Phase.Done, false, false)]
        [TestCase(NeurotlonGame.Stage.Tutorial, NeurotlonTutorial.Phase.Finished, false, false)]
        [TestCase(NeurotlonGame.Stage.Tutorial, NeurotlonTutorial.Phase.Trying, true, false)]
        [TestCase(NeurotlonGame.Stage.Trial, None, false, true)]
        [TestCase(NeurotlonGame.Stage.Trial, None, true, false)]
        [TestCase(NeurotlonGame.Stage.Countdown, None, false, false)]
        [TestCase(NeurotlonGame.Stage.Playing, None, false, true)]
        [TestCase(NeurotlonGame.Stage.Playing, None, true, false)]
        [TestCase(NeurotlonGame.Stage.SensorLost, None, false, false)]
        [TestCase(NeurotlonGame.Stage.ConfirmAbort, None, false, false)]
        [TestCase(NeurotlonGame.Stage.Finished, None, false, false)]
        public void TheRule(NeurotlonGame.Stage stage, NeurotlonTutorial.Phase phase, bool transition, bool allowed)
        {
            Assert.AreEqual(allowed, NeurotlonControl.Allows(stage, phase, transition));
        }

        [TestCase(NeurotlonGame.Stage.Connecting, None)]
        [TestCase(NeurotlonGame.Stage.Tutorial, NeurotlonTutorial.Phase.Reading)]
        [TestCase(NeurotlonGame.Stage.Tutorial, NeurotlonTutorial.Phase.Done)]
        [TestCase(NeurotlonGame.Stage.Countdown, None)]
        [TestCase(NeurotlonGame.Stage.SensorLost, None)]
        [TestCase(NeurotlonGame.Stage.ConfirmAbort, None)]
        [TestCase(NeurotlonGame.Stage.Finished, None)]
        public void ABurstOfAForbiddenStateNeverFires(NeurotlonGame.Stage stage, NeurotlonTutorial.Phase phase)
        {
            Frame(stage, phase);
            Burst();
            Assert.IsNull(Frame(stage, phase), "в самом состоянии");
            Burst();                                    // пришёл между последним запрещённым и первым разрешённым кадром
            Assert.AreEqual(0, Fired(NeurotlonGame.Stage.Playing, None));
            Burst();
            Assert.AreEqual(1, Fired(NeurotlonGame.Stage.Playing, None), "новый рывок действует");
        }

        [Test]
        public void ANewStageOrStepNeedsANewBurst()
        {
            Frame(NeurotlonGame.Stage.Tutorial, NeurotlonTutorial.Phase.Trying);
            Burst();
            Assert.AreEqual(0, Fired(NeurotlonGame.Stage.Tutorial, NeurotlonTutorial.Phase.Trying, step: 1), "другой шаг");
            Burst();
            Assert.AreEqual(0, Fired(NeurotlonGame.Stage.Trial, None), "другой этап");
        }

        // Пауза короче StaleSeconds и без опроса источника: начатый рывок не должен доиграть после неё.
        [Test]
        public void AStrikeStartedBeforeAShortPauseIsForgotten()
        {
            Frame(NeurotlonGame.Stage.Playing, None);
            Burst();
            Assert.IsNull(Frame(NeurotlonGame.Stage.Playing, None, level: "0.9"));
            Level("0.9");
            control.Sync(NeurotlonGame.Stage.ConfirmAbort, 0, false);
            bridge.ResetControl(new[] { Emg });
            Assert.AreEqual(0, Fired(NeurotlonGame.Stage.Playing, None, "0.9"));
        }

        // Мост без burst: напряжение, начатое в запрещённое время и удерживаемое, не рывок.
        [Test]
        public void HeldTensionDoesNotFireWhenControlReturns()
        {
            Features("");
            Frame(NeurotlonGame.Stage.Playing, None);                  // порог взведён
            Level("0.9");                                              // пауза без опроса источника
            control.Sync(NeurotlonGame.Stage.ConfirmAbort, 0, false);
            bridge.ResetControl(new[] { Emg });
            Assert.AreEqual(0, Fired(NeurotlonGame.Stage.Playing, None, "0.9"), "удержание");
            Assert.AreEqual(0, Fired(NeurotlonGame.Stage.Playing, None, "0.1"), "расслабление");
            Assert.AreEqual(1, Fired(NeurotlonGame.Stage.Playing, None, "0.9"), "новое напряжение");
        }

        [Test]
        public void HeldTensionDoesNotFireAfterACard()
        {
            Features("");
            Assert.AreEqual(0, Fired(NeurotlonGame.Stage.Tutorial, NeurotlonTutorial.Phase.Reading, "0.1"));
            Assert.AreEqual(0, Fired(NeurotlonGame.Stage.Tutorial, NeurotlonTutorial.Phase.Reading, "0.9"));
            Assert.AreEqual(0, Fired(NeurotlonGame.Stage.Tutorial, NeurotlonTutorial.Phase.Trying, "0.9"));
        }

        // --- дартс без управления ---

        static DartsRules NewRules()
        {
            var random = new System.Random(2);
            return new DartsRules(new DartsTuning(), () => (float)random.NextDouble());
        }

        [Test]
        public void TheIdleStepKeepsTheAimAndTheCircle()
        {
            var rules = NewRules();
            for (int i = 0; i < 100; i++) rules.Step(Step, 0.8f, true);
            float x = rules.AimX, z = rules.AimZ, radius = rules.Radius;
            for (int i = 0; i < 300; i++) rules.StepIdle(Step);
            Assert.AreEqual(x, rules.AimX);
            Assert.AreEqual(z, rules.AimZ);
            Assert.AreEqual(radius, rules.Radius);
        }

        [Test]
        public void TheIdleStepLandsTheThrownDartAndWaitsForControl()
        {
            var rules = NewRules();
            rules.Throw(0.9f);
            for (int i = 0; i < 300; i++) rules.StepIdle(Step);
            Assert.AreEqual(1, rules.ThrowsMade);
            Assert.AreEqual(DartsPhase.Aiming, rules.Phase);
        }
    }
}
