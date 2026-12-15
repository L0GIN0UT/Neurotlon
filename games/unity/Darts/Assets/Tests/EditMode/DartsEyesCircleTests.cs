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

        [TestCase(0.95f)]
        [TestCase(0.97f)]
        [TestCase(1f)]
        public void AValueCloseToOneCountsAsTheMaximum(float value)
        {
            var c = Closed(value);
            Assert.AreEqual(1f, c.Narrowness);
            Assert.AreEqual(new DartsTuning().TwoPointRadius, c.Radius);
        }

        [Test]
        public void ALowerValueDoesNotReachTheGreenZone()
        {
            Assert.AreEqual(0.94f, Closed(0.94f).Narrowness, 1e-5f);
        }

        [Test]
        public void ItShrinksSmoothly()
        {
            var c = NewCircle();
            c.Step(Dt, 1f, true);
            Assert.Greater(c.Narrowness, 0f);
            Assert.Less(c.Narrowness, 0.1f);
        }

        // К моменту открытия value уже упал (гистерезис моста): держится самый узкий круг.
        [Test]
        public void AFallingValueDoesNotWidenItWhileTheEyesAreClosed()
        {
            var c = Closed(0.9f);
            Run(c, 2f, 0.45f, true);
            Assert.AreEqual(0.9f, c.Narrowness, 1e-5f);
            c.Step(Dt, 0.4f, false);
            Assert.AreEqual(0.9f, c.Narrowness, 1e-5f);
        }

        [Test]
        public void AValueRightAtTheThresholdMakesItNarrow()
        {
            Assert.IsTrue(Closed(0.6f).IsNarrow);
            Assert.IsFalse(Closed(0.59f).IsNarrow);
        }

        [Test]
        public void AfterOpeningItHoldsOneSecondAndGrowsForThree()
        {
            var c = Closed();
            Run(c, 1f, 0.2f, false);
            Assert.AreEqual(1f, c.Narrowness, 1e-3f, "1 с держится");
            Run(c, 1.5f, 0.2f, false);
            Assert.AreEqual(0.5f, c.Narrowness, 0.01f, "половина расхождения");
            Run(c, 1.5f, 0.2f, false);
            Assert.AreEqual(0f, c.Narrowness, 0.01f);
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
            Run(c, 3f, 0.4f, true);
            Assert.AreEqual(size, c.Narrowness, 1e-5f, "слабый value не расширяет");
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
