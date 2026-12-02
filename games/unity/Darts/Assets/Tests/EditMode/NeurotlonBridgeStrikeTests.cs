using NUnit.Framework;

namespace Neurotlon.Games.Darts.Tests
{
    // Сообщение strike: разбор в клиенте моста и сила рывка в источнике. Строки моста подаются прямо в разбор.
    public class NeurotlonBridgeStrikeTests
    {
        const string Emg = NeurotlonProtocol.SignalEmg;
        const string Left = NeurotlonProtocol.SignalEmgLeft;
        const string Right = NeurotlonProtocol.SignalEmgRight;
        const float Step = 0.1f;

        double now;
        NeurotlonBridge bridge;
        long time;

        void Connect(string features = "\"burst\",\"strike\"")
        {
            bridge.ApplyLine("{\"type\":\"hello\",\"protocol\":1,\"signals\":[],\"features\":[" + features + "]}");
        }

        NeurotlonBridgeStrikeSource NewSource(params string[] signals)
        {
            now = 0;
            time = 0;
            bridge = new NeurotlonBridge("127.0.0.1", 0, () => now);
            Connect();
            return new NeurotlonBridgeStrikeSource(bridge, 0.5f, 0.3f, signals);
        }

        void Level(string signal, string value)
        {
            time += 100;
            bridge.ApplyLine("{\"type\":\"sample\",\"t_ms\":" + time + ",\"signals\":{\"" + signal + "\":{\"value\":" + value
                + ",\"valid\":true}}}");
        }

        void Burst(int seq, string signal = Emg)
        {
            bridge.ApplyLine("{\"type\":\"burst\",\"signal\":\"" + signal + "\",\"t_ms\":" + time + ",\"seq\":" + seq + "}");
        }

        void Strike(int seq, string force, string signal = Emg)
        {
            bridge.ApplyLine("{\"type\":\"strike\",\"signal\":\"" + signal + "\",\"t_ms\":" + (time + 300) + ",\"seq\":" + seq
                + ",\"force\":" + force + "}");
        }

        static void AssertNothingFor(IStrikeSource source, int frames)
        {
            for (int i = 0; i < frames; i++) Assert.IsNull(source.Poll(Step, true), "кадр " + i);
        }

        // --- клиент моста ---

        [Test]
        public void TheFeatureIsReadFromHello()
        {
            NewSource(Emg);
            Assert.IsTrue(bridge.StrikeSupported);
            Connect("\"burst\"");
            Assert.IsFalse(bridge.StrikeSupported);
        }

        [Test]
        public void ForceIsFoundBySignalAndSeq()
        {
            NewSource(Emg);
            Strike(1, "0.4");
            Strike(2, "0.8");
            Assert.AreEqual(0.4f, bridge.StrikeForce(Emg, 1).Value, 1e-5f);
            Assert.AreEqual(0.8f, bridge.StrikeForce(Emg, 2).Value, 1e-5f);
            Assert.IsNull(bridge.StrikeForce(Emg, 3));
            Assert.IsNull(bridge.StrikeForce(Left, 1));
        }

        [Test]
        public void DuplicateAndOldSeqAreIgnored()
        {
            NewSource(Emg);
            Strike(5, "0.4");
            Strike(5, "0.9");
            Strike(4, "0.9");
            Assert.AreEqual(0.4f, bridge.StrikeForce(Emg, 5).Value, 1e-5f);
            Assert.IsNull(bridge.StrikeForce(Emg, 4));
        }

        [Test]
        public void HelloAndConnectionLossForgetStrikes()
        {
            NewSource(Emg);
            Strike(5, "0.4");
            int generation = bridge.BurstGeneration;
            Connect();
            Assert.IsNull(bridge.StrikeForce(Emg, 5));
            Assert.Greater(bridge.BurstGeneration, generation);
            Strike(1, "0.7");
            Assert.AreEqual(0.7f, bridge.StrikeForce(Emg, 1).Value, 1e-5f, "seq начался заново");
            bridge.ApplyLine(NeurotlonBridge.DisconnectedMarker);
            Assert.IsNull(bridge.StrikeForce(Emg, 1));
            Assert.IsFalse(bridge.StrikeSupported);
        }

        [Test]
        public void TheTakenBurstReportsItsSeq()
        {
            NewSource(Emg);
            Burst(7);
            int seq;
            Assert.IsTrue(bridge.TryTakeBurst(Emg, out seq));
            Assert.AreEqual(7, seq);
        }

        // --- источник силы ---

        [Test]
        public void TheForceComesFromTheStrikeWithTheSameSeq()
        {
            var source = NewSource(Emg);
            Level(Emg, "0.9");
            Burst(1);
            AssertNothingFor(source, 3);
            Strike(1, "0.4");
            Assert.AreEqual(0.4f, source.Poll(Step, true).Value, 1e-5f);
            Assert.AreEqual(0.3f, source.LagSeconds, 1e-4f);
            AssertNothingFor(source, 12);
        }

        [Test]
        public void TheSourceWaitsForTheStrikeLongerThanTheEstimateWindow()
        {
            var source = NewSource(Emg);
            Level(Emg, "0.9");
            Burst(1);
            AssertNothingFor(source, 7);
            Strike(1, "0.5");
            Assert.AreEqual(0.5f, source.Poll(Step, true).Value, 1e-5f);
        }

        [Test]
        public void WithoutTheStrikeTheEstimateIsUsedAfterTheTimeout()
        {
            var source = NewSource(Emg);
            Level(Emg, "0.7");
            Burst(1);
            AssertNothingFor(source, 2);
            Level(Emg, "0.1");
            AssertNothingFor(source, 8);
            Assert.AreEqual(0.7f, source.Poll(Step, true).Value, 1e-5f);
            Assert.AreEqual(1f, source.LagSeconds, 1e-4f);
        }

        [Test]
        public void TheTimeoutIsASetting()
        {
            var source = NewSource(Emg);
            source.StrikeTimeoutSeconds = 0.5f;
            Level(Emg, "0.6");
            Burst(1);
            AssertNothingFor(source, 5);
            Assert.AreEqual(0.6f, source.Poll(Step, true).Value, 1e-5f);
        }

        [Test]
        public void AStrikeOfAnotherSeqIsNotTaken()
        {
            var source = NewSource(Emg);
            source.StrikeTimeoutSeconds = 0.5f;
            Strike(1, "0.2");
            Level(Emg, "0.6");
            Burst(2);
            AssertNothingFor(source, 5);
            Assert.AreEqual(0.6f, source.Poll(Step, true).Value, 1e-5f);
        }

        [Test]
        public void AfterAReconnectTheNewSeqIsNotMistakenForTheOldOne()
        {
            var source = NewSource(Emg);
            Level(Emg, "0.6");
            Burst(1);
            AssertNothingFor(source, 1);
            Connect();
            Strike(1, "0.1");
            AssertNothingFor(source, 2);
            Assert.AreEqual(0.6f, source.Poll(Step, true).Value, 1e-5f, "действие не теряется: оценка");
        }

        [Test]
        public void ABridgeWithoutTheFeatureGivesTheEstimateAfterTheWindow()
        {
            var source = NewSource(Emg);
            Connect("\"burst\"");
            Level(Emg, "0.6");
            Burst(1);
            Strike(1, "0.1");
            AssertNothingFor(source, 3);
            Assert.AreEqual(0.6f, source.Poll(Step, true).Value, 1e-5f);
        }

        [Test]
        public void NotReadyDropsTheAwaitedStrike()
        {
            var source = NewSource(Emg);
            Level(Emg, "0.6");
            Burst(1);
            AssertNothingFor(source, 2);
            Assert.IsNull(source.Poll(Step, false));
            Strike(1, "0.9");
            AssertNothingFor(source, 12);
        }

        [Test]
        public void WithTwoSensorsTheStrongestOfTheStruckOnesCounts()
        {
            var source = NewSource(Left, Right);
            Burst(1, Left);
            Burst(1, Right);
            AssertNothingFor(source, 1);
            Strike(1, "0.3", Left);
            AssertNothingFor(source, 1);
            Strike(1, "0.8", Right);
            Assert.AreEqual(0.8f, source.Poll(Step, true).Value, 1e-5f);
        }

        [Test]
        public void EitherOfTwoSensorsStrikesAlone()
        {
            var source = NewSource(Left, Right);
            Burst(1, Right);
            AssertNothingFor(source, 3);
            Strike(1, "0.6", Right);
            Assert.AreEqual(0.6f, source.Poll(Step, true).Value, 1e-5f);
        }

        [Test]
        public void TheOldBridgeThresholdIsAQuarter()
        {
            Assert.AreEqual(0.25f, NeurotlonStrike.DefaultOnLevel);
            Assert.Less(NeurotlonStrike.DefaultOffLevel, NeurotlonStrike.DefaultOnLevel);
            var tuning = new DartsTuning();
            Assert.AreEqual(NeurotlonStrike.DefaultOnLevel, tuning.StrikeOnLevel);
            Assert.AreEqual(NeurotlonStrike.DefaultOffLevel, tuning.StrikeOffLevel);
            Assert.AreEqual(NeurotlonBridgeStrikeSource.DefaultStrikeTimeoutSeconds, tuning.StrikeTimeoutSeconds);
        }
    }
}
