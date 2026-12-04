using System;
using System.Globalization;
using NUnit.Framework;

namespace Neurotlon.Games.Darts.Tests
{
    public class DartsRulesTests
    {
        const float Dt = 0.01f;

        static Func<float> Seeded(int seed)
        {
            var random = new Random(seed);
            return () => (float)random.NextDouble();
        }

        static DartsRules NewRules(bool practice = false)
        {
            return new DartsRules(new DartsTuning(), Seeded(2), practice);
        }

        // Окружность с точку: любой долетевший бросок попадает в центр.
        static DartsRules Bullseye(bool practice = false)
        {
            var tuning = new DartsTuning { CircleMaxFactor = 0.01f, CircleMinRadius = 0.001f };
            return new DartsRules(tuning, Seeded(2), practice);
        }

        // Шагает, пока не выполнится условие (или не кончится время). Возвращает прошедшее время.
        static float RunUntil(DartsRules r, Func<bool> done, float? eeg = 0.5f, float maxSeconds = 30f)
        {
            float t = 0f;
            for (; t < maxSeconds && !done(); t += Dt) r.Step(Dt, eeg);
            return t;
        }

        // Бросить и дождаться готовности к следующему броску (или конца игры).
        static void ThrowOnce(DartsRules r, float force = 0.8f)
        {
            Assert.IsTrue(r.Throw(force));
            RunUntil(r, () => r.Phase == DartsPhase.Aiming || r.Phase == DartsPhase.Over);
        }

        [Test]
        public void PointsFollowTheRings()
        {
            var t = new DartsTuning();
            Assert.AreEqual(2, DartsRules.PointsFor(t, 0f, 0f));
            Assert.AreEqual(2, DartsRules.PointsFor(t, t.TwoPointRadius - 0.001f, 0f));
            Assert.AreEqual(1, DartsRules.PointsFor(t, t.TwoPointRadius + 0.001f, 0f));
            Assert.AreEqual(1, DartsRules.PointsFor(t, 0f, -(t.OnePointRadius - 0.001f)));
            Assert.AreEqual(0, DartsRules.PointsFor(t, t.OnePointRadius + 0.001f, 0f));
            Assert.AreEqual(0, DartsRules.PointsFor(t, 1f, 1f));
        }

        [Test]
        public void GameEndsAfterThreeThrowsWithTheSumOfPoints()
        {
            var r = NewRules();
            Assert.AreEqual(3, r.Tuning.Throws);
            for (int i = 0; i < 3; i++) ThrowOnce(r);
            Assert.AreEqual(DartsPhase.Over, r.Phase);
            Assert.AreEqual(3, r.ThrowsMade);
            Assert.AreEqual(r.ResultOf(0) + r.ResultOf(1) + r.ResultOf(2), r.Score);
            Assert.LessOrEqual(r.Score, 6, "максимум за секцию 6");
            Assert.IsFalse(r.Throw(1f));
        }

        [Test]
        public void StrongThrowLandsAtTheAimPointOfTheJerk()
        {
            var r = NewRules();
            RunUntil(r, () => false, 0.5f, 2f);
            float x = r.AimX, z = r.AimZ;                                   // момент рывка
            for (int i = 0; i < 30; i++) r.Step(Dt, 0.5f);                  // сила известна через 0,3 с
            Assert.IsTrue(r.Throw(0.9f));
            Assert.IsFalse(r.ShortThrow);
            Assert.AreEqual(1f, r.Reach);
            Assert.AreEqual(x, r.HitX, 3e-3f);
            Assert.AreEqual(z, r.HitZ, 3e-3f);
            int expected = DartsRules.PointsFor(r.Tuning, r.HitX, r.HitZ);
            RunUntil(r, () => r.ThrowsMade == 1);
            Assert.AreEqual(expected, r.LastPoints);
            Assert.AreEqual(expected, r.Score);
            Assert.AreEqual(expected, r.ResultOf(0));
        }

        [TestCase(1f)]
        [TestCase(1.5f)]
        public void AtAnyAimSpeedTheThrowGoesToTheAimPointOfTheJerk(float speed)
        {
            var r = new DartsRules(new DartsTuning { AimSpeed = speed }, Seeded(2));
            RunUntil(r, () => false, 0.5f, 2f);
            float x = r.AimX, z = r.AimZ;                                   // момент рывка
            for (int i = 0; i < 30; i++) r.Step(Dt, 0.5f);                  // сила известна через 0,3 с
            Assert.IsTrue(r.Throw(0.9f, 0.3f));
            Assert.AreEqual(x, r.HitX, 5e-3f);
            Assert.AreEqual(z, r.HitZ, 5e-3f);
            int expected = DartsRules.PointsFor(r.Tuning, r.HitX, r.HitZ);
            RunUntil(r, () => r.ThrowsMade == 1);
            Assert.AreEqual(expected, r.Score);
        }

        [Test]
        public void WeakThrowFallsShortAndSpendsTheAttempt()
        {
            var r = Bullseye();
            bool shortHit = false;
            r.Raised += e => { if (e.Kind == DartsEventKind.Hit) shortHit = e.Short; };
            Assert.IsTrue(r.Throw(0.4f));
            Assert.IsTrue(r.ShortThrow);
            Assert.Less(r.Reach, 1f);
            RunUntil(r, () => r.ThrowsMade == 1);
            Assert.IsTrue(shortHit);
            Assert.AreEqual(0, r.Score, "даже при прицеле в центр");
            Assert.AreEqual(0, r.ResultOf(0));
            RunUntil(r, () => r.ReadyToThrow);
            ThrowOnce(r, 0.1f);
            ThrowOnce(r, 0f);
            Assert.AreEqual(DartsPhase.Over, r.Phase);
            Assert.AreEqual(0, r.Score);
        }

        [Test]
        public void ForceAtTheThresholdReachesTheBoard()
        {
            var r = Bullseye();
            Assert.AreEqual(0.6f, r.Tuning.MinForce);
            ThrowOnce(r, 0.6f);
            Assert.IsFalse(r.ShortThrow);
            Assert.AreEqual(2, r.Score);
        }

        [TestCase(0.35f)]
        [TestCase(0.6f)]
        [TestCase(0.9f)]
        public void TheReachForceMovesTheThresholdAndTheSpeedScale(float reach)
        {
            var tuning = new DartsTuning { MinForce = reach, CircleMaxFactor = 0.01f, CircleMinRadius = 0.001f };
            var weak = new DartsRules(tuning, Seeded(2));
            Assert.IsTrue(weak.Throw(reach - 0.01f));
            Assert.IsTrue(weak.ShortThrow);
            Assert.Less(weak.Reach, 1f);
            Assert.LessOrEqual(weak.Reach, tuning.ShortReachMax);
            var edge = new DartsRules(tuning, Seeded(2));
            Assert.IsTrue(edge.Throw(reach));
            Assert.IsFalse(edge.ShortThrow);
            Assert.AreEqual(tuning.FlightSecondsWeak, edge.FlightSeconds, 1e-5f, "на пороге самый медленный");
            RunUntil(edge, () => edge.ThrowsMade == 1);
            Assert.AreEqual(2, edge.Score);
            var middle = new DartsRules(tuning, Seeded(2));
            Assert.IsTrue(middle.Throw((1f + reach) * 0.5f));
            Assert.AreEqual((tuning.FlightSecondsWeak + tuning.FlightSecondsStrong) * 0.5f, middle.FlightSeconds, 1e-4f);
            var full = new DartsRules(tuning, Seeded(2));
            Assert.IsTrue(full.Throw(1f));
            Assert.AreEqual(tuning.FlightSecondsStrong, full.FlightSeconds, 1e-5f, "при максимуме самый быстрый");
        }

        [Test]
        public void StrongerThrowFliesFaster()
        {
            var slow = NewRules();
            var fast = NewRules();
            slow.Throw(0.65f);
            fast.Throw(1f);
            Assert.Less(fast.FlightSeconds, slow.FlightSeconds);
            Assert.AreEqual(fast.Tuning.FlightSecondsStrong, fast.FlightSeconds, 1e-5f);
            float slowTime = RunUntil(slow, () => slow.ThrowsMade == 1);
            float fastTime = RunUntil(fast, () => fast.ThrowsMade == 1);
            Assert.Less(fastTime, slowTime);
        }

        [Test]
        public void ThrowIsIgnoredWhileFlyingAndShowing()
        {
            var r = NewRules();
            int throws = 0;
            r.Raised += e => { if (e.Kind == DartsEventKind.Throw) throws++; };
            Assert.IsTrue(r.Throw(0.8f));
            Assert.IsFalse(r.Throw(0.8f));
            RunUntil(r, () => r.Phase == DartsPhase.Showing);
            Assert.IsFalse(r.ReadyToThrow);
            Assert.IsFalse(r.Throw(0.8f));
            RunUntil(r, () => r.ReadyToThrow);
            Assert.AreEqual(1, throws);
        }

        [Test]
        public void ConcentrationShrinksTheCircle()
        {
            var focused = NewRules();
            var calm = NewRules();
            RunUntil(focused, () => false, 1f, 6f);
            RunUntil(calm, () => false, 0f, 6f);
            Assert.AreEqual(calm.Tuning.CircleMaxRadius, calm.Radius, 1e-5f);
            Assert.AreEqual(focused.Tuning.CircleMinRadius, focused.Radius, 1e-3f);
            Assert.Greater(focused.Concentration, 0.99f);
        }

        [Test]
        public void PracticeThrowsAreUnlimitedAndDoNotGoIntoTheResult()
        {
            var r = Bullseye(true);
            for (int i = 0; i < 10; i++) ThrowOnce(r);
            Assert.AreEqual(2, r.LastPoints, "попадание показывается");
            Assert.AreEqual(10, r.ThrowsMade);
            Assert.AreEqual(DartsPhase.Aiming, r.Phase);
            Assert.AreEqual(0, r.Score);
            Assert.AreEqual(0, r.ResultPoints(0));
            Assert.AreEqual(-1, r.ResultOf(0));
            var scored = Bullseye();
            Assert.AreEqual(0, scored.ResultPoints(0));
            Assert.AreEqual(0, scored.ThrowsMade);
        }

        [Test]
        public void ResultRespectsTheLaunchLimit()
        {
            var r = Bullseye();
            for (int i = 0; i < 3; i++) ThrowOnce(r);
            Assert.AreEqual(6, r.ResultPoints(0), "0: лимита нет");
            Assert.AreEqual(4, r.ResultPoints(4));
            Assert.AreEqual(6, r.ResultPoints(10));
        }

        [Test]
        public void StrongBurstFromTheBridgeFliesToTheAim()
        {
            ThrowByBridgeBurst(0.9f, false);
        }

        [Test]
        public void WeakBurstFromTheBridgeFallsShort()
        {
            ThrowByBridgeBurst(0.55f, true);
        }

        [Test]
        public void ALateThrowStillAimsWhereTheBurstWas()
        {
            var r = NewRules();
            for (int i = 0; i < 100; i++) r.Step(Dt, 0.5f);
            float x = r.AimX, z = r.AimZ;
            for (int i = 0; i < 100; i++) r.Step(Dt, 0.5f);       // сила пришла через секунду
            Assert.IsTrue(r.Throw(0.8f, 1f));
            Assert.AreEqual(x, r.HitX, 6e-3f);
            Assert.AreEqual(z, r.HitZ, 6e-3f);
        }

        // Весь путь: строки моста, источник рывков, правила. Бросок идёт туда, где прицел был в момент burst.
        static void ThrowByBridgeBurst(float level, bool expectShort)
        {
            double now = 0;
            var bridge = new NeurotlonBridge("127.0.0.1", 0, () => now);
            bridge.ApplyLine("{\"type\":\"hello\",\"protocol\":1,\"signals\":[],\"features\":[\"burst\"]}");
            var r = NewRules();
            var source = new NeurotlonBridgeStrikeSource(bridge, r.Tuning.StrikeOnLevel, r.Tuning.StrikeOffLevel, NeurotlonProtocol.SignalEmg);
            float aimX = 0f, aimZ = 0f;
            bool thrown = false;
            for (int i = 0; i < 300 && !thrown; i++)
            {
                now += Dt;
                bridge.ApplyLine("{\"type\":\"sample\",\"t_ms\":" + (i * 10) + ",\"signals\":{\"emg\":{\"value\":"
                    + level.ToString(CultureInfo.InvariantCulture) + ",\"valid\":true}}}");
                if (i == 100) bridge.ApplyLine("{\"type\":\"burst\",\"signal\":\"emg\",\"t_ms\":1000,\"seq\":1,\"rise\":0.8}");
                r.Step(Dt, 0.5f);
                if (i == 100)
                {
                    aimX = r.AimX;
                    aimZ = r.AimZ;
                }
                float? force = source.Poll(Dt, r.ReadyToThrow);
                if (force.HasValue) thrown = r.Throw(force.Value, source.LagSeconds);
            }
            Assert.IsTrue(thrown);
            Assert.AreEqual(expectShort, r.ShortThrow);
            Assert.AreEqual(aimX, r.HitX, 6e-3f);
            Assert.AreEqual(aimZ, r.HitZ, 6e-3f);
        }
    }
}
