using NUnit.Framework;

namespace Neurotlon.Games.Darts.Tests
{
    // Окружность прицела по глазам: сужение, удержание и расхождение.
    public class DartsEyesCircleTests
    {
        const float Dt = 0.01f;

        static DartsEyesCircle NewCircle(float hold = 1f, float expand = 3f)
        {
            return new DartsEyesCircle(new DartsTuning { CircleHoldSeconds = hold, CircleExpandSeconds = expand });
        }

        static void Run(DartsEyesCircle c, float seconds, float? value, bool closed)
        {
            for (int i = 0, n = (int)System.Math.Round(seconds / Dt); i < n; i++) c.Step(Dt, value, closed);
        }

        // Круг, суженный до value.
        static DartsEyesCircle Closed(float value = 1f, float hold = 1f, float expand = 3f)
        {
            var c = NewCircle(hold, expand);
            Run(c, 8f, value, true);
            return c;
        }

        [Test]
        public void ItStartsAsTheBiggestCircle()
        {
            var t = new DartsTuning();
            var c = NewCircle();
            Assert.AreEqual(t.BoardRadius * 1.10f, c.Radius, 1e-5f);
            Assert.AreEqual(0f, c.Narrowness);
            Assert.IsFalse(c.IsNarrow);
        }

        [Test]
        public void WithOpenEyesTheValueDoesNotShrinkIt()
        {
            var c = NewCircle();
            Run(c, 5f, 1f, false);
            Assert.AreEqual(0f, c.Narrowness);
        }

        [Test]
        public void ClosedEyesShrinkItByTheValue()
        {
            Assert.AreEqual(new DartsTuning().TwoPointRadius, Closed(1f).Radius);
            var t = new DartsTuning();
            Assert.AreEqual((t.CircleMaxRadius + t.CircleMinRadius) * 0.5f, Closed(0.5f).Radius, 1e-5f);
        }

        // Самый узкий круг это ровно зелёная зона: из любой его точки, включая край, бросок даёт 2 очка.
        [Test]
        public void TheSmallestCircleIsTheGreenZone()
        {
            var t = new DartsTuning();
            Assert.AreEqual(t.TwoPointRadius, t.CircleMinRadius);
            Assert.AreEqual(2, DartsRules.PointsFor(t, Closed().Radius, 0f));
            Assert.AreEqual(2, DartsRules.PointsFor(t, 0f, -Closed().Radius));
            Assert.AreEqual(1, DartsRules.PointsFor(t, Closed().Radius + 0.001f, 0f));
        }

        [TestCase(0f)]
        [TestCase(0.25f)]
        [TestCase(0.75f)]
        [TestCase(0.95f)]
        [TestCase(0.97f)]
        [TestCase(1f)]
        public void TheRadiusIsLinearInTheValue(float value)
        {
            var t = new DartsTuning();
            var c = Closed(value);
            Assert.AreEqual(value, c.Narrowness, 1e-5f);
            Assert.AreEqual(t.CircleMaxRadius + (t.CircleMinRadius - t.CircleMaxRadius) * value, c.Radius, 1e-5f);
        }

        // Value качается: круг идёт к среднему за секунду, а не к наибольшему.
        [Test]
        public void TheTargetIsTheMeanOfTheLastSecond()
        {
            var c = NewCircle();
            for (int i = 0; i < 1600; i++) c.Step(Dt, i % 2 == 0 ? 0.5f : 0.9f, true);
            Assert.AreEqual(0.7f, c.Narrowness, 0.01f);
        }

        [Test]
        public void OlderThanASecondIsForgotten()
        {
            var c = Closed(1f);
            Run(c, 8f, 0.6f, true);
            Assert.AreEqual(0.6f, c.Narrowness, 1e-5f);
        }

        [Test]
        public void TheWindowIsASetting()
        {
            var t = new DartsTuning { EegAverageSeconds = 4f, CircleTailSeconds = 0f, EegSmoothSeconds = 0.001f };
            var c = new DartsEyesCircle(t);
            Run(c, 4f, 0.4f, true);
            Run(c, 1f, 0.8f, true);
            Assert.AreEqual(0.5f, c.Narrowness, 0.01f);
        }

        // Открытые глаза и недействительные отсчёты в среднее не входят.
        [Test]
        public void OpenEyesAndInvalidSamplesAreNotAveraged()
        {
            var c = NewCircle();
            Run(c, 3f, 0.1f, false);
            Run(c, 0.5f, 0.8f, true);
            Run(c, 3f, null, false);
            Run(c, 8f, 0.8f, true);
            Assert.AreEqual(0.8f, c.Narrowness, 1e-5f);
        }

        // Открывание глаз: value падает раньше, чем eyes_closed становится false. Круг от этого не расширяется.
        [TestCase(0.3f)]
        [TestCase(0.9f)]
        public void TheFallBeforeTheEyesOpenDoesNotWidenTheHeldCircle(float tail)
        {
            var c = Closed(0.9f);
            int n = (int)System.Math.Round(tail / Dt);
            for (int i = 1; i <= n; i++) c.Step(Dt, 0.9f - 0.49f * i / n, true);
            Run(c, 0.9f, 0.1f, false);
            Assert.AreEqual(0.9f, c.Narrowness, 1e-5f);
        }

        [Test]
        public void ItShrinksSmoothly()
        {
            var c = NewCircle();
            c.Step(Dt, 1f, true);
            Assert.Greater(c.Narrowness, 0f);
            Assert.Less(c.Narrowness, 0.1f);
        }

        [Test]
        public void ALowerValueWidensItSmoothlyWhileTheEyesAreClosed()
        {
            var c = Closed(0.9f);
            Run(c, 0.9f, 0.45f, true);
            Assert.AreEqual(0.9f, c.Narrowness, 1e-5f, "расширение запаздывает на секунду");
            float before = c.Narrowness;
            for (int i = 0; i < 800; i++)
            {
                c.Step(Dt, 0.45f, true);
                Assert.That(before - c.Narrowness, Is.InRange(-1e-6f, 0.02f), "без скачков");
                before = c.Narrowness;
            }
            Assert.AreEqual(0.45f, c.Narrowness, 1e-5f);
        }

        [Test]
        public void AValueRightAtTheThresholdMakesItNarrow()
        {
            Assert.IsTrue(Closed(0.6f).IsNarrow);
            Assert.IsFalse(Closed(0.59f).IsNarrow);
        }

        [Test]
        public void AfterOpeningItHoldsAndGrows()
        {
            var c = Closed();
            Run(c, 1f, 0.2f, false);
            Assert.AreEqual(1f, c.Narrowness, 1e-3f, "1 с держится");
            Run(c, 1.5f, 0.2f, false);
            Assert.AreEqual(0.5f, c.Narrowness, 0.01f, "половина расхождения");
            Run(c, 1.5f, 0.2f, false);
            Assert.AreEqual(0f, c.Narrowness, 0.01f);
        }

        [Test]
        public void ByDefaultItHoldsTwoSeconds()
        {
            var c = new DartsEyesCircle(new DartsTuning());
            Run(c, 8f, 1f, true);
            Run(c, 2f, 0.2f, false);
            Assert.AreEqual(1f, c.Narrowness, 5e-3f);
            Run(c, 1.5f, 0.2f, false);
            Assert.AreEqual(0.5f, c.Narrowness, 0.01f);
        }

        [TestCase(0f, 3f)]
        [TestCase(1f, 3f)]
        [TestCase(3f, 1f)]
        [TestCase(5f, 10f)]
        public void HoldAndExpandFollowTheSettings(float hold, float expand)
        {
            var c = Closed(1f, hold, expand);
            if (hold > 0f)
            {
                Run(c, hold, 0f, false);
                Assert.AreEqual(1f, c.Narrowness, 5e-3f, "пока держит");
            }
            Run(c, expand * 0.5f, 0f, false);
            Assert.AreEqual(0.5f, c.Narrowness, 0.02f);
            Run(c, expand * 0.5f + 0.05f, 0f, false);
            Assert.AreEqual(0f, c.Narrowness, 1e-5f);
        }

        [Test]
        public void ClosingAgainShrinksFromTheCurrentSize()
        {
            var c = Closed();
            Run(c, 2.5f, 0.2f, false);
            float size = c.Narrowness;
            c.Step(Dt, 0.8f, true);
            Assert.AreEqual(size, c.Narrowness, 0.01f, "без скачка");
            Run(c, 8f, 0.8f, true);
            Assert.AreEqual(0.8f, c.Narrowness, 1e-5f);
            Run(c, 0.9f, 0.2f, false);
            Assert.AreEqual(0.8f, c.Narrowness, 1e-5f, "удержание начинается заново");
        }

        [Test]
        public void AnInvalidSampleDoesNotResetAClosedPeriod()
        {
            var c = Closed(0.9f);
            Run(c, 5f, null, false);
            Assert.IsTrue(c.EyesClosed);
            Assert.AreEqual(0.9f, c.Narrowness, 1e-5f);
            Run(c, 0.9f, 0.1f, false);
            Assert.AreEqual(0.9f, c.Narrowness, 1e-5f, "удержание идёт от действительного открытия");
        }

        [Test]
        public void AnInvalidSampleDoesNotJumpTheExpansion()
        {
            var c = Closed();
            Run(c, 2.5f, 0.1f, false);
            float before = c.Narrowness;
            c.Step(Dt, null, false);
            Assert.Less(c.Narrowness, before + 1e-6f);
            Assert.AreEqual(before, c.Narrowness, 0.01f);
        }

        [Test]
        public void WithoutTheEyesClosedFieldTheCircleStaysBig()
        {
            var c = NewCircle();
            Run(c, 5f, 0.9f, false);
            Assert.AreEqual(0f, c.Narrowness);
        }
    }
}
