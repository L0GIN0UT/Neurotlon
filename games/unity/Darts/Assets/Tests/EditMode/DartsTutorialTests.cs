using System;
using NUnit.Framework;

namespace Neurotlon.Games.Darts.Tests
{
    public class DartsTutorialTests
    {
        const float Dt = 0.01f;

        static DartsRules Practice()
        {
            var random = new Random(1);
            return new DartsRules(new DartsTuning(), () => (float)random.NextDouble(), true);
        }

        static void Fly(DartsRules rules)
        {
            for (float time = 0f; time < 5f && rules.Phase == DartsPhase.Flying; time += Dt) rules.Step(Dt, 0.5f);
        }

        // Бросок на тренировочных правилах до приземления.
        static void ThrowAndLand(DartsRules rules, float force)
        {
            for (float time = 0f; time < 5f && !rules.ReadyToThrow; time += Dt) rules.Step(Dt, 0.5f);
            Assert.IsTrue(rules.Throw(force));
            Fly(rules);
        }

        [Test]
        public void OneStepPerMechanicEyesThrowThenStrong()
        {
            Assert.AreEqual(0, DartsTutorial.EyesStep);
            Assert.AreEqual(1, DartsTutorial.ThrowStep);
            Assert.AreEqual(2, DartsTutorial.StrongStep);
            Assert.AreEqual(3, DartsTutorial.StepCount);
        }

        [Test]
        public void TheEyesStepIsDoneWhenTheCircleBecomesNarrow()
        {
            var t = new DartsTutorial();
            var rules = Practice();
            bool passed = false;
            for (int i = 0; i < 100; i++) rules.Step(Dt, 0.9f);
            Assert.IsFalse(t.Update(DartsTutorial.EyesStep, rules.Circle.IsNarrow), "глаза открыты");
            float time = 0f;
            for (; time < NeurotlonTutorial.StepSeconds && !passed; time += Dt)
            {
                rules.Step(Dt, 0.7f, true);
                passed = t.Update(DartsTutorial.EyesStep, rules.Circle.IsNarrow);
            }
            Assert.IsTrue(passed);
            Assert.Greater(time, 0.5f, "круг сужается постепенно");
            Assert.IsTrue(t.Update(DartsTutorial.EyesStep, false), "засчитанное остаётся");
        }

        // Value при закрытых глазах качается вокруг порога: шаг проходит по среднему.
        [TestCase(0.55f, 0.75f, true)]
        [TestCase(0.6f, 0.6f, true)]
        [TestCase(0.45f, 0.65f, false)]
        public void TheEyesStepGoesByTheMeanValue(float low, float high, bool expected)
        {
            var t = new DartsTutorial();
            var rules = Practice();
            bool passed = false;
            for (int i = 0; i < 600; i++)
            {
                rules.Step(Dt, i % 2 == 0 ? low : high, true);
                passed = t.Update(DartsTutorial.EyesStep, rules.Circle.IsNarrow);
            }
            Assert.AreEqual(expected, passed);
        }

        [Test]
        public void ThrowIsNotDoneWithoutAThrowEvent()
        {
            var t = new DartsTutorial();
            Assert.IsFalse(t.Update(DartsTutorial.ThrowStep, true));
        }

        [Test]
        public void AnyThrowCompletesTheThrowStep()
        {
            var t = new DartsTutorial();
            var rules = Practice();
            rules.Raised += t.NoteEvent;
            Assert.IsTrue(rules.Throw(0.1f));
            Assert.IsTrue(t.Update(DartsTutorial.ThrowStep, false));
        }

        [Test]
        public void WeakThrowsDoNotCompleteTheStrongStep()
        {
            var t = new DartsTutorial();
            var rules = Practice();
            rules.Raised += t.NoteEvent;
            ThrowAndLand(rules, 0.1f);
            ThrowAndLand(rules, 0.2f);
            Assert.IsFalse(t.Update(DartsTutorial.StrongStep, true));
        }

        [Test]
        public void AStrongThrowCompletesTheStrongStepWhenItLands()
        {
            var t = new DartsTutorial();
            var rules = Practice();
            rules.Raised += t.NoteEvent;
            Assert.IsTrue(rules.Throw(0.9f));
            Assert.IsFalse(t.Update(DartsTutorial.StrongStep, false), "дротик ещё летит");
            Fly(rules);
            Assert.IsTrue(t.Update(DartsTutorial.StrongStep, false));
        }

        [Test]
        public void ResetClearsTheStep()
        {
            var t = new DartsTutorial();
            t.NoteEvent(new DartsEvent(DartsEventKind.Throw, 0));
            t.NoteEvent(new DartsEvent(DartsEventKind.Hit, 2));
            t.Update(DartsTutorial.ThrowStep, false);
            t.Reset();
            Assert.IsFalse(t.Done);
            Assert.IsFalse(t.Update(DartsTutorial.ThrowStep, false));
            Assert.IsFalse(t.Update(DartsTutorial.StrongStep, false));
        }

        [Test]
        public void DebugScoreArgumentIsParsed()
        {
            Assert.AreEqual(100, DartsArgs.IntValue(new[] { "game.exe", "--debug-score", "100" }, DartsArgs.DebugScore));
            Assert.AreEqual(25, DartsArgs.IntValue(new[] { "--debug-score=25" }, DartsArgs.DebugScore));
            Assert.IsNull(DartsArgs.IntValue(new[] { "--launch", "x.json" }, DartsArgs.DebugScore));
            Assert.IsNull(DartsArgs.IntValue(new[] { "--debug-score", "abc" }, DartsArgs.DebugScore));
        }

        [TestCase(0)]
        [TestCase(9)]
        [TestCase(10)]
        [TestCase(25)]
        [TestCase(100)]
        public void ScoreLabelFitsItsFieldAndKeepsTheRightEdge(int score)
        {
            string text = NeurotlonHud.ScoreText(score);
            float fontSize = 52f;
            float width = NeurotlonHud.TextWidth(text, fontSize);
            var rect = NeurotlonHud.RightAligned(1000f, 0f, 90f, text, fontSize, 200f);
            Assert.AreEqual(1000f, rect.xMax, 1e-3f);
            Assert.GreaterOrEqual(rect.width, width);
        }
    }
}
