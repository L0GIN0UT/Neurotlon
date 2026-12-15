using NUnit.Framework;

namespace Neurotlon.Games.Darts.Tests
{
    // Бросок с закрытыми глазами не считается: строки моста, источник рывков и правила вместе, как в игре.
    public class DartsEyesThrowTests
    {
        const float Dt = 0.1f;

        double now;
        long time;
        NeurotlonBridge bridge;
        NeurotlonBridgeStrikeSource strikes;
        DartsRules rules;

        void Setup(string features = "\"burst\",\"strike\",\"eyes_closed\"")
        {
            now = 0;
            time = 0;
            bridge = new NeurotlonBridge("127.0.0.1", 0, () => now);
            bridge.ApplyLine("{\"type\":\"hello\",\"protocol\":1,\"signals\":[],\"features\":[" + features + "]}");
            strikes = new NeurotlonBridgeStrikeSource(bridge, 0.5f, 0.3f, "emg") { IgnoreWithEyesClosed = true };
            rules = new DartsRules(new DartsTuning(), () => 0.5f);
        }

        // Отсчёт моста; eyes: "true", "false" или null (поля eyes_closed нет).
        void Sample(string eyes, string emg = "0.1")
        {
            time += 100;
            bridge.ApplyLine("{\"type\":\"sample\",\"t_ms\":" + time + ",\"signals\":{\"eeg\":{\"value\":0.8,\"valid\":true"
                + (eyes == null ? "" : ",\"eyes_closed\":" + eyes) + "},\"emg\":{\"value\":" + emg + ",\"valid\":true}}}");
        }

        void Burst(int seq)
        {
            bridge.ApplyLine("{\"type\":\"burst\",\"signal\":\"emg\",\"t_ms\":" + time + ",\"seq\":" + seq + "}");
        }

        void Strike(int seq)
        {
            bridge.ApplyLine("{\"type\":\"strike\",\"signal\":\"emg\",\"t_ms\":" + (time + 300) + ",\"seq\":" + seq
                + ",\"force\":0.9}");
        }

        // Кадры игры; true, если за это время был бросок.
        bool Play(int frames = 5)
        {
            bool thrown = false;
            for (int i = 0; i < frames; i++)
            {
                now += Dt;
                rules.Step(Dt, bridge.Value("eeg"), bridge.EyesClosed);
                float? force = strikes.Poll(Dt, rules.ReadyToThrow);
                if (force.HasValue) thrown |= rules.Throw(force.Value, strikes.LagSeconds);
            }
            return thrown;
        }

        [Test]
        public void AThrowWithClosedEyesIsIgnoredAndTheAttemptStays()
        {
            Setup();
            Sample("true");
            Play(1);
            float radius = rules.Radius;
            Burst(1);
            Strike(1);
            Assert.IsFalse(Play(1));
            Assert.AreEqual(DartsPhase.Aiming, rules.Phase);
            Assert.AreEqual(0, rules.ThrowsMade);
            Assert.LessOrEqual(rules.Radius, radius, "круг не замирает: продолжает сужаться");
            Sample("false");
            Burst(2);
            Strike(2);
            Assert.IsTrue(Play());
        }

        [Test]
        public void TheStateAtTheMomentOfTheBurstCounts()
        {
            Setup();
            Sample("true");
            Burst(1);
            Sample("false");
            Strike(1);
            Assert.IsFalse(Play(), "закрыты в момент рывка");
            Burst(2);
            Sample("true");
            Strike(2);
            Assert.IsTrue(Play(1), "открыты в момент рывка");
        }

        [Test]
        public void WithoutTheFieldTheThrowIsNotBlocked()
        {
            Setup("\"burst\",\"strike\"");
            Sample(null);
            Burst(1);
            Strike(1);
            Assert.IsTrue(Play(1));
        }

        [Test]
        public void AnInvalidEegDoesNotBlockTheThrow()
        {
            Setup();
            Sample("true");
            bridge.ApplyLine("{\"type\":\"sample\",\"t_ms\":900,\"signals\":{\"eeg\":{\"value\":0,\"valid\":false,\"reason\":\"artifact\"}}}");
            Burst(1);
            Strike(1);
            Assert.IsTrue(Play(1));
        }

        [Test]
        public void ABridgeWithoutBurstIsBlockedToo()
        {
            Setup("\"eyes_closed\"");
            Sample("true", "0.1");
            Play(1);
            Sample("true", "0.9");
            Assert.IsFalse(Play(2));
            Sample("false", "0.9");
            Assert.IsFalse(Play(5), "напряжение с закрытыми глазами не становится броском после открытия");
            Sample("false", "0.1");
            Play(1);
            Sample("false", "0.9");
            Assert.IsTrue(Play(5));
        }
    }
}
