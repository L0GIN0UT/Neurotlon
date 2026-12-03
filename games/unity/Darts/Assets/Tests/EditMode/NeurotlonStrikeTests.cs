using System.Globalization;
using NUnit.Framework;

namespace Neurotlon.Games.Darts.Tests
{
    // Сила рывка у моста без strike (оценка по уровню) на строках моста без сокета и чистые помощники.
    public class NeurotlonStrikeTests
    {
        const string Emg = NeurotlonProtocol.SignalEmg;
        const string Left = NeurotlonProtocol.SignalEmgLeft;
        const string Right = NeurotlonProtocol.SignalEmgRight;
        const float Step = 0.1f;

        double now;
        NeurotlonBridge bridge;
        long time;
        int seq;

        NeurotlonBridgeStrikeSource NewSource(bool burst, params string[] signals)
        {
            now = 0;
            time = 0;
            seq = 0;
            bridge = new NeurotlonBridge("127.0.0.1", 0, () => now);
            string features = burst ? "\"burst\"" : "";
            bridge.ApplyLine("{\"type\":\"hello\",\"protocol\":1,\"signals\":[],\"features\":[" + features + "]}");
            return new NeurotlonBridgeStrikeSource(bridge, 0.5f, 0.3f, signals);
        }

        void Level(string signal, float value)
        {
            time += 100;
            bridge.ApplyLine("{\"type\":\"sample\",\"t_ms\":" + time + ",\"signals\":{\"" + signal + "\":{\"value\":"
                + value.ToString(CultureInfo.InvariantCulture) + ",\"valid\":true}}}");
        }

        void Burst(string signal)
        {
            seq++;
            bridge.ApplyLine("{\"type\":\"burst\",\"signal\":\"" + signal + "\",\"t_ms\":" + time + ",\"seq\":" + seq + ",\"rise\":0.8}");
        }

        // Кадры по Step секунд, пока источник не отдаст силу.
        static float? Wait(IStrikeSource source, int frames)
        {
            for (int i = 0; i < frames; i++)
            {
                float? force = source.Poll(Step, true);
                if (force.HasValue) return force;
            }
            return null;
        }

        [Test]
        public void ForceIsPeakOfLevelAfterBurst()
        {
            var source = NewSource(true, Emg);
            Level(Emg, 0.4f);
            Burst(Emg);
            Assert.IsNull(source.Poll(Step, true), "рывок ещё не обработан");
            Level(Emg, 0.9f);
            Assert.IsNull(source.Poll(Step, true));
            Level(Emg, 0.2f);
            Assert.IsNull(source.Poll(Step, true));
            Assert.AreEqual(0.9f, source.Poll(Step, true).Value, 1e-4f);
            Assert.IsNull(Wait(source, 10), "один рывок отдаётся один раз");
        }

        [Test]
        public void WithBurstSupportLevelAloneIsNotAStrike()
        {
            var source = NewSource(true, Emg);
            Level(Emg, 0.1f);
            Assert.IsNull(source.Poll(Step, true));
            Level(Emg, 0.9f);
            Assert.IsNull(Wait(source, 4));
        }

        [Test]
        public void NotReadyDiscardsBurstAndAccumulation()
        {
            var source = NewSource(true, Emg);
            Level(Emg, 0.8f);
            Burst(Emg);
            Assert.IsNull(source.Poll(Step, false));
            Assert.IsNull(Wait(source, 4), "событие, пришедшее до готовности, выброшено");
            Burst(Emg);
            Assert.IsNull(source.Poll(Step, true));
            Assert.IsNull(source.Poll(Step, false));
            Assert.IsNull(Wait(source, 4), "начатое накопление сброшено");
        }

        [Test]
        public void BurstsDuringWindowDoNotQueueSecondStrike()
        {
            var source = NewSource(true, Emg);
            Level(Emg, 0.7f);
            Burst(Emg);
            Assert.IsNull(source.Poll(Step, true));
            Burst(Emg);
            Assert.IsTrue(Wait(source, 4).HasValue);
            Assert.IsNull(Wait(source, 4));
        }

        [Test]
        public void WithoutBurstCrossingTheThresholdStarts()
        {
            var source = NewSource(false, Emg);
            Level(Emg, 0.1f);
            Assert.IsNull(source.Poll(Step, true));
            Level(Emg, 0.6f);
            Assert.IsNull(source.Poll(Step, true));
            Level(Emg, 0.8f);
            Assert.AreEqual(0.8f, Wait(source, 4).Value, 1e-4f);
            Assert.IsNull(Wait(source, 4), "удержание напряжения не повторяет рывок");
            Level(Emg, 0.4f);
            Assert.IsNull(source.Poll(Step, true));
            Level(Emg, 0.7f);
            Assert.IsNull(Wait(source, 4), "уровень не опускался до off");
            Level(Emg, 0.2f);
            Assert.IsNull(source.Poll(Step, true));
            Level(Emg, 0.7f);
            Assert.AreEqual(0.7f, Wait(source, 4).Value, 1e-4f);
        }

        [Test]
        public void WithoutBurstTensionHeldBeforeReadyIsNotAStrike()
        {
            var source = NewSource(false, Emg);
            Level(Emg, 0.1f);
            source.Poll(Step, false);
            Level(Emg, 0.9f);
            source.Poll(Step, false);
            Assert.IsNull(Wait(source, 5));
        }

        [Test]
        public void AnyOfTwoSensorsStrikes()
        {
            var source = NewSource(true, Left, Right);
            Level(Left, 0.9f);
            Level(Right, 0.6f);
            Burst(Right);
            Assert.AreEqual(0.6f, Wait(source, 5).Value, 1e-4f, "сила берётся с датчика, на котором был рывок");
            Burst(Left);
            Assert.AreEqual(0.9f, Wait(source, 5).Value, 1e-4f);
        }

        [Test]
        public void AnyOfTwoSensorsStrikesWithoutBurst()
        {
            var source = NewSource(false, Left, Right);
            Level(Left, 0.1f);
            Level(Right, 0.1f);
            source.Poll(Step, true);
            Level(Right, 0.75f);
            Assert.AreEqual(0.75f, Wait(source, 5).Value, 1e-4f);
        }

        [Test]
        public void PauseInPollingDropsStartedStrikeAndArming()
        {
            var source = NewSource(true, Emg);
            Level(Emg, 0.8f);
            Burst(Emg);
            Assert.IsNull(source.Poll(Step, true));
            now += 5;                               // пауза: источник не опрашивали
            Level(Emg, 0.8f);
            Assert.IsNull(Wait(source, 5), "рывок до паузы не срабатывает после неё");

            source = NewSource(false, Emg);
            Level(Emg, 0.1f);
            source.Poll(Step, true);
            now += 5;
            Level(Emg, 0.9f);
            Assert.IsNull(Wait(source, 5), "напряжение после паузы без расслабления не рывок");
        }

        [Test]
        public void ReachesAndPower()
        {
            float min = NeurotlonProtocol.ReachForceDefault;
            Assert.AreEqual(0.6f, min);
            Assert.IsFalse(NeurotlonStrike.Reaches(0.59f, min));
            Assert.IsTrue(NeurotlonStrike.Reaches(0.6f, min));
            Assert.AreEqual(0f, NeurotlonStrike.Power01(0.1f, min), 1e-5f);
            Assert.AreEqual(0.5f, NeurotlonStrike.Power01(0.8f, min), 1e-5f);
            foreach (float edge in new[] { NeurotlonProtocol.ReachForceMin, NeurotlonProtocol.ReachForceMax })
            {
                Assert.AreEqual(0f, NeurotlonStrike.Power01(edge, edge), 1e-5f);
                Assert.AreEqual(1f, NeurotlonStrike.Power01(1f, edge), 1e-5f);
                Assert.AreEqual(0.5f, NeurotlonStrike.Power01((1f + edge) * 0.5f, edge), 1e-5f);
            }
            Assert.AreEqual(0.25f, NeurotlonStrike.DefaultOnLevel, "рывок без burst срабатывает раньше: бывает и слабый бросок");
            Assert.AreEqual(0.2f, NeurotlonStrike.DefaultOffLevel);
            Assert.AreEqual(1f, NeurotlonStrike.Power01(1f, min), 1e-5f);
            Assert.AreEqual(1f, NeurotlonStrike.Power01(1f, 1f), 1e-5f);
        }
    }
}
