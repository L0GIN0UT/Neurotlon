using System;
using NUnit.Framework;

namespace Neurotlon.Games.Darts.Tests
{
    // Точка прицела внутри окружности: радиус, границы, плавность. Случайность задаётся зерном.
    public class DartsAimCircleTests
    {
        const float Dt = 1f / 60f;

        static Func<float> Seeded(int seed)
        {
            var random = new Random(seed);
            return () => (float)random.NextDouble();
        }

        static DartsAimCircle NewAim(int seed = 7, DartsTuning tuning = null)
        {
            return new DartsAimCircle(tuning ?? new DartsTuning(), Seeded(seed));
        }

        static void Run(DartsAimCircle aim, float seconds, float? eeg)
        {
            for (float t = 0f; t < seconds; t += Dt) aim.Step(Dt, eeg);
        }

        static float Distance(float x, float z)
        {
            return (float)Math.Sqrt(x * x + z * z);
        }

        [Test]
        public void WithoutConcentrationTheCircleIsSlightlyBiggerThanTheBoard()
        {
            var tuning = new DartsTuning();
            var aim = NewAim();
            Assert.AreEqual(tuning.BoardRadius * 1.10f, aim.Radius, 1e-5f);
            Run(aim, 3f, 0f);
            Assert.AreEqual(tuning.BoardRadius * 1.10f, aim.Radius, 1e-5f);
        }

        [Test]
        public void AtFullConcentrationTheCircleIsTheSmallest()
        {
            var aim = NewAim();
            Run(aim, 10f, 1f);
            Assert.AreEqual(0.12f, new DartsTuning().CircleMinRadius, 1e-6f);
            Assert.AreEqual(0.12f, aim.Radius, 1e-4f);
        }

        [Test]
        public void RadiusShrinksLinearlyWithConcentration()
        {
            var tuning = new DartsTuning();
            var aim = NewAim();
            Run(aim, 10f, 0.5f);
            Assert.AreEqual((tuning.CircleMaxRadius + tuning.CircleMinRadius) * 0.5f, aim.Radius, 1e-4f);
        }

        [Test]
        public void WithoutEegTheRadiusDoesNotChange()
        {
            var aim = NewAim();
            Run(aim, 2f, 0.8f);
            float radius = aim.Radius;
            Run(aim, 2f, null);
            Assert.AreEqual(radius, aim.Radius, 1e-6f);
        }

        [Test]
        public void ThePointNeverLeavesTheCircle()
        {
            for (int seed = 1; seed <= 5; seed++)
            {
                var aim = NewAim(seed);
                for (int i = 0; i < 20000; i++)
                {
                    aim.Step(Dt, (i / 200) % 2 == 0 ? 0f : 1f);
                    Assert.LessOrEqual(Distance(aim.X, aim.Z), aim.Radius + 1e-5f);
                }
            }
        }

        [Test]
        public void ThePointStaysInsideEvenWithExtremeRandomValues()
        {
            foreach (float value in new[] { 0f, 0.5f, 1f })
            {
                float v = value;
                var aim = new DartsAimCircle(new DartsTuning(), () => v);
                for (int i = 0; i < 600; i++)
                {
                    aim.Step(Dt, 0f);
                    Assert.LessOrEqual(Distance(aim.X, aim.Z), aim.Radius + 1e-5f);
                }
            }
        }

        [Test]
        public void TheMotionHasNoJerks()
        {
            var tuning = new DartsTuning();
            var aim = NewAim(3);
            float segment = tuning.AimSegmentSeconds;
            // пределы сплайна: скорость не больше 2R/T, ускорение не больше 4R/T²
            float maxStep = 2f * tuning.CircleMaxRadius / segment * Dt;
            float maxBend = 4f * tuning.CircleMaxRadius / (segment * segment) * Dt * Dt;
            float x1 = aim.X, z1 = aim.Z, x0 = x1, z0 = z1;
            for (int i = 0; i < 6000; i++)
            {
                aim.Step(Dt, 0f);
                Assert.LessOrEqual(Distance(aim.X - x1, aim.Z - z1), maxStep + 1e-5f);
                if (i > 1) Assert.LessOrEqual(Distance(aim.X - 2f * x1 + x0, aim.Z - 2f * z1 + z0), maxBend * 1.1f + 1e-5f);
                x0 = x1;
                z0 = z1;
                x1 = aim.X;
                z1 = aim.Z;
            }
        }

        [Test]
        public void AJumpOfTheEegSignalDoesNotJumpThePoint()
        {
            var aim = NewAim(11);
            float x = aim.X, z = aim.Z;
            for (int i = 0; i < 3000; i++)
            {
                aim.Step(Dt, (i / 90) % 2 == 0 ? 0f : 1f);
                Assert.Less(Distance(aim.X - x, aim.Z - z), 0.03f);
                x = aim.X;
                z = aim.Z;
            }
        }

        [Test]
        public void ThePointWandersAllOverTheCircle()
        {
            var aim = NewAim(5);
            float far = 0f;
            var quadrants = new bool[4];
            for (int i = 0; i < 6000; i++)
            {
                aim.Step(Dt, 0f);
                far = Math.Max(far, Distance(aim.X, aim.Z) / aim.Radius);
                quadrants[(aim.X > 0f ? 1 : 0) + (aim.Z > 0f ? 2 : 0)] = true;
            }
            Assert.Greater(far, 0.8f);
            CollectionAssert.DoesNotContain(quadrants, false);
        }

        [Test]
        public void TheSameRandomGivesTheSamePath()
        {
            var a = NewAim(9);
            var b = NewAim(9);
            Run(a, 5f, 0.3f);
            Run(b, 5f, 0.3f);
            Assert.AreEqual(a.X, b.X);
            Assert.AreEqual(a.Z, b.Z);
        }

        static int Bits(float value)
        {
            return BitConverter.ToInt32(BitConverter.GetBytes(value), 0);
        }

        // Эталон снят до появления aim_speed: при 1,0 путь точки тот же до бита.
        [Test]
        public void AtTheDefaultAimSpeedThePathIsBitForBitAsBefore()
        {
            int[] golden =
            {
                -1106827059, 1036974363, 1037741250, -1123675948, -1122296497, -1118527487,
                -1104523409, -1113729945, 1036902921, -1133983528, 1042278009, -1106347642,
            };
            var aim = NewAim(21, new DartsTuning { AimSpeed = 1f });
            var path = new System.Collections.Generic.List<int>();
            for (int i = 1; i <= 600; i++)
            {
                aim.Step(Dt, (i / 90) % 2 == 0 ? 0.2f : 0.9f);
                if (i % 100 != 0) continue;
                path.Add(Bits(aim.X));
                path.Add(Bits(aim.Z));
            }
            Assert.AreEqual(1f, new DartsTuning().AimSpeed);
            CollectionAssert.AreEqual(golden, path);
        }

        [TestCase(1.25f)]
        [TestCase(1.5f)]
        public void AimSpeedMovesThePointFasterAlongTheSamePath(float speed)
        {
            var fast = NewAim(8, new DartsTuning { AimSpeed = speed });
            var usual = NewAim(8);
            for (int i = 0; i < 600; i++)
            {
                fast.Step(Dt, null);
                usual.Step(Dt * speed, null);
                Assert.AreEqual(usual.X, fast.X, 2e-3f);
                Assert.AreEqual(usual.Z, fast.Z, 2e-3f);
            }
        }

        [Test]
        public void AimSpeedDoesNotChangeTheCircle()
        {
            var fast = NewAim(8, new DartsTuning { AimSpeed = 1.5f });
            var usual = NewAim(8);
            for (int i = 0; i < 3000; i++)
            {
                float eeg = (i / 90) % 2 == 0 ? 0f : 1f;
                fast.Step(Dt, eeg);
                usual.Step(Dt, eeg);
                Assert.AreEqual(usual.Radius, fast.Radius);
                Assert.AreEqual(usual.Concentration, fast.Concentration);
                Assert.LessOrEqual(Distance(fast.X, fast.Z), fast.Radius + 1e-5f);
            }
        }

        [Test]
        public void ThePastPositionIsRememberedAtTheHighestAimSpeed()
        {
            var aim = NewAim(4, new DartsTuning { AimSpeed = 1.5f });
            Run(aim, 2f, 0f);
            float x = aim.X, z = aim.Z;
            for (int i = 0; i < 18; i++) aim.Step(Dt, 0f);      // 0,3 с настоящего времени, скорость на него не влияет
            float px, pz;
            aim.PointAgo(0.3f, out px, out pz);
            Assert.AreEqual(x, px, 3e-3f);
            Assert.AreEqual(z, pz, 3e-3f);
        }

        [Test]
        public void ThePastPositionIsRemembered()
        {
            var aim = NewAim(4);
            Run(aim, 2f, 0f);
            float x = aim.X, z = aim.Z;
            for (int i = 0; i < 18; i++) aim.Step(Dt, 0f);      // 0,3 с
            float px, pz;
            aim.PointAgo(0.3f, out px, out pz);
            Assert.AreEqual(x, px, 2e-3f);
            Assert.AreEqual(z, pz, 2e-3f);
            aim.PointAgo(0f, out px, out pz);
            Assert.AreEqual(aim.X, px, 1e-6f);
            Assert.AreEqual(aim.Z, pz, 1e-6f);
        }
    }
}
