using System;
using NUnit.Framework;

namespace Neurotlon.Games.Darts.Tests
{
    public class DartsTutorialTests
    {
        const float Dt = 0.01f;

        // Шагает seconds секунд с постоянным сосредоточением; возвращает последний результат.
        static bool Run(DartsTutorial t, int step, float concentration, float seconds)
        {
            bool result = false;
            for (float time = 0f; time < seconds; time += Dt) result = t.Update(step, Dt, concentration);
            return result;
        }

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
        public void OneStepPerMechanicFocusThrowThenStrong()
        {
            Assert.AreEqual(0, DartsTutorial.FocusStep);
            Assert.AreEqual(1, DartsTutorial.ThrowStep);
            Assert.AreEqual(2, DartsTutorial.StrongStep);
            Assert.AreEqual(3, DartsTutorial.StepCount);
        }

        [Test]
        public void FocusIsNotDoneWhileConcentrationIsLow()
        {
            var t = new DartsTutorial();
            Assert.IsFalse(Run(t, DartsTutorial.FocusStep, 0.39f, 5f));
            Assert.AreEqual(0f, t.FocusHeld, 1e-6f);
        }

        [Test]
        public void FocusIsDoneAfterHalfASecondAtOrAboveTheLevel()
        {
            var t = new DartsTutorial();
            Assert.IsFalse(Run(t, DartsTutorial.FocusStep, 0.4f, 0.4f));
            Assert.IsTrue(Run(t, DartsTutorial.FocusStep, 0.4f, 0.2f));
        }

        // Слабый участник: сигнал ходит от 0,2 до 0,55 с периодом 6 с и до 0,6 не доходит. Через сглаживание правил
        // шаг всё равно проходится за одну попытку.
        [Test]
        public void AWeakEegSignalPassesTheFocusStepThroughTheRules()
        {
            var t = new DartsTutorial();
            var rules = Practice();
            bool passed = false;
            for (float time = 0f; time < NeurotlonTutorial.StepSeconds && !passed; time += Dt)
            {
                rules.Step(Dt, 0.375f - 0.175f * (float)Math.Cos(time * Math.PI / 3.0));
                passed = t.Update(DartsTutorial.FocusStep, Dt, rules.Concentration);
            }
            Assert.IsTrue(passed);
        }

        [Test]
        public void ARestingEegSignalDoesNotPassTheFocusStep()
        {
            var t = new DartsTutorial();
            Assert.IsFalse(Run(t, DartsTutorial.FocusStep, 0.15f, NeurotlonTutorial.StepSeconds));
        }

        [Test]
        public void FocusResetsWhenConcentrationDropsBelowTheLevel()
        {
            var t = new DartsTutorial();
            Run(t, DartsTutorial.FocusStep, 0.9f, 0.4f);
            t.Update(DartsTutorial.FocusStep, Dt, 0.3f);
            Assert.AreEqual(0f, t.FocusHeld, 1e-6f);
            Assert.IsFalse(Run(t, DartsTutorial.FocusStep, 0.9f, 0.4f));        // накопление началось заново
            Assert.IsTrue(Run(t, DartsTutorial.FocusStep, 0.9f, 0.2f));
        }

        [Test]
        public void FocusStaysDoneOnceCounted()
        {
            var t = new DartsTutorial();
            Assert.IsTrue(Run(t, DartsTutorial.FocusStep, 0.9f, 0.7f));
            Assert.IsTrue(t.Update(DartsTutorial.FocusStep, Dt, 0f));
        }

        [Test]
        public void ThrowIsNotDoneWithoutAThrowEvent()
        {
            var t = new DartsTutorial();
            Assert.IsFalse(Run(t, DartsTutorial.ThrowStep, 1f, 3f));
        }

        [Test]
        public void AnyThrowCompletesTheThrowStep()
        {
            var t = new DartsTutorial();
            var rules = Practice();
            rules.Raised += t.NoteEvent;
            Assert.IsTrue(rules.Throw(0.1f));
            Assert.IsTrue(t.Update(DartsTutorial.ThrowStep, Dt, 0f));
        }

        [Test]
        public void WeakThrowsDoNotCompleteTheStrongStep()
        {
            var t = new DartsTutorial();
            var rules = Practice();
            rules.Raised += t.NoteEvent;
            ThrowAndLand(rules, 0.1f);
            ThrowAndLand(rules, 0.2f);
            Assert.IsFalse(t.Update(DartsTutorial.StrongStep, Dt, 1f));
        }

        [Test]
        public void AStrongThrowCompletesTheStrongStepWhenItLands()
        {
            var t = new DartsTutorial();
            var rules = Practice();
            rules.Raised += t.NoteEvent;
            Assert.IsTrue(rules.Throw(0.9f));
            Assert.IsFalse(t.Update(DartsTutorial.StrongStep, Dt, 0f), "дротик ещё летит");
            Fly(rules);
            Assert.IsTrue(t.Update(DartsTutorial.StrongStep, Dt, 0f));
        }

        [Test]
        public void ResetClearsTheStep()
        {
            var t = new DartsTutorial();
            t.NoteEvent(new DartsEvent(DartsEventKind.Throw, 0));
            t.NoteEvent(new DartsEvent(DartsEventKind.Hit, 2));
            t.Update(DartsTutorial.ThrowStep, Dt, 0f);
            t.Reset();
            Assert.IsFalse(t.Done);
            Assert.IsFalse(t.Update(DartsTutorial.ThrowStep, Dt, 0f));
            Assert.IsFalse(t.Update(DartsTutorial.StrongStep, Dt, 0f));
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
