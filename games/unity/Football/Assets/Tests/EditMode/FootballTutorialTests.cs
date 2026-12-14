using NUnit.Framework;
using UnityEngine;

namespace Neurotlon.Games.Football.Tests
{
    public class FootballTutorialTests
    {
        static FootballTutorial At(TutorialStep step)
        {
            var tutorial = new FootballTutorial();
            tutorial.Begin(step);
            return tutorial;
        }

        static FootballEvent Event(FootballEventKind kind, int points = 0)
        {
            return new FootballEvent(kind, FootballElement.Snake, points);
        }

        // Прогнать песочницу шага: правила одного элемента, события идут в обучение.
        static FootballTutorial Play(TutorialStep step, float x, float? force)
        {
            var tutorial = At(step);
            var sandbox = FootballTutorial.Sandbox(new FootballTuning { KeeperSpeed = 0f }, step);
            var rules = new FootballRules(sandbox, new Hold(x), new[] { FootballTutorial.ElementOf(step) });
            rules.Raised += tutorial.ObserveEvent;
            for (int i = 0; i < 2000 && !rules.Over && !tutorial.Done && !tutorial.Retry; i++)
                rules.Step(0.02f, default(Muscles), rules.Current.ReadyForStrike ? force : null);
            return tutorial;
        }

        sealed class Hold : ISteering
        {
            readonly float at;
            public Hold(float x) { at = x; }
            public float Step(float x, float dt, Muscles muscles) { return at; }
        }

        [Test]
        public void OneStepPerMechanic()
        {
            CollectionAssert.AreEqual(new[] { TutorialStep.Steer, TutorialStep.Cone, TutorialStep.Strike, TutorialStep.Goal }, FootballTutorial.Steps);
        }

        [Test]
        public void SteeringNeedsBothSides()
        {
            var tutorial = At(TutorialStep.Steer);
            tutorial.ObserveBall(-FootballTutorial.SteerGoal);
            tutorial.ObserveBall(-FootballTutorial.SteerGoal - 0.2f);
            Assert.IsTrue(tutorial.WentLeft);
            Assert.IsFalse(tutorial.Done);
            tutorial.ObserveBall(FootballTutorial.SteerGoal);
            Assert.IsTrue(tutorial.Done);
        }

        // Два датчика поровну: мяч уходит влево и возвращается только к середине (так было с эмулятором и «Позовите
        // волонтёра»). Это тоже движение в обе стороны.
        [Test]
        public void ComingBackFromTheLeftCountsAsSteeringRight()
        {
            var tutorial = At(TutorialStep.Steer);
            foreach (float x in new[] { -0.3f, -0.8f, -0.5f }) tutorial.ObserveBall(x);
            Assert.IsFalse(tutorial.Done);
            tutorial.ObserveBall(-0.05f);
            Assert.IsTrue(tutorial.Done);
        }

        // Ход шага руления с настоящим рулением: мышца держится на level, мяч едет, шаг смотрит на мяч.
        static float HoldMuscle(FootballTutorial tutorial, ISteering steering, float x, float level)
        {
            for (int i = 0; i < 100; i++)
            {
                x = steering.Step(x, 0.02f, new Muscles(level));
                tutorial.ObserveBall(x);
            }
            return x;
        }

        [Test]
        public void WithOneSensorInactivityCountsNeitherSide()
        {
            var tutorial = At(TutorialStep.Steer);
            HoldMuscle(tutorial, new OneSensorSteering(new FootballTuning()), 0f, 0f);
            Assert.IsFalse(tutorial.WentLeft);
            Assert.IsFalse(tutorial.WentRight);
        }

        [Test]
        public void WithOneSensorTensingThenRelaxingCountsBothSides()
        {
            var tutorial = At(TutorialStep.Steer);
            var steering = new OneSensorSteering(new FootballTuning());
            float x = HoldMuscle(tutorial, steering, 0f, 1f);
            Assert.IsTrue(tutorial.WentRight);
            Assert.IsFalse(tutorial.WentLeft);
            HoldMuscle(tutorial, steering, x, 0f);
            Assert.IsTrue(tutorial.Done);
        }

        [Test]
        public void SmallWobblesAreNotSteering()
        {
            var tutorial = At(TutorialStep.Steer);
            foreach (float x in new[] { 0.2f, -0.2f, 0.25f, -0.2f, 0.2f }) tutorial.ObserveBall(x);
            Assert.AreEqual(0, tutorial.Progress);
        }

        [Test]
        public void ARetryKeepsTheDoneSideAndANewStepForgetsIt()
        {
            var tutorial = At(TutorialStep.Steer);
            tutorial.ObserveBall(-1f);
            tutorial.Begin(TutorialStep.Steer);
            Assert.IsTrue(tutorial.WentLeft);
            tutorial.ObserveBall(1f);
            Assert.IsTrue(tutorial.Done);
            tutorial.Begin(TutorialStep.Cone);
            Assert.AreEqual(0, tutorial.Progress);
        }

        [Test]
        public void TheConeStepPassesOnAConeLeftStanding()
        {
            Assert.IsTrue(Play(TutorialStep.Cone, -0.7f, null).Done);
            Assert.IsTrue(Play(TutorialStep.Cone, 0.7f, null).Done);
            Assert.IsTrue(Play(TutorialStep.Cone, 0f, null).Retry, "сбитый конус: заново");
        }

        [Test]
        public void TheStrikeStepNeedsABallThatReachesTheGoal()
        {
            Assert.IsTrue(Play(TutorialStep.Strike, 0f, 0.8f).Done);
            Assert.IsTrue(Play(TutorialStep.Strike, 0f, 0.1f).Retry);
        }

        [Test]
        public void TheGoalStepDoesNotDependOnLuck()
        {
            var saved = Play(TutorialStep.Goal, 0f, 0.8f);                    // манекен стоит в середине: гола не будет
            Assert.IsTrue(saved.Done);
            Assert.AreEqual(FootballTutorial.SavedBallsEnough, saved.SavedBalls);
            var scored = At(TutorialStep.Goal);
            scored.ObserveEvent(Event(FootballEventKind.Goal, 1));
            Assert.IsTrue(scored.Done);
        }

        [Test]
        public void OneSavedBallIsNotEnoughAndSurvivesARetry()
        {
            var tutorial = At(TutorialStep.Goal);
            tutorial.ObserveEvent(Event(FootballEventKind.Saved));
            Assert.IsFalse(tutorial.Done);
            Assert.IsFalse(tutorial.Retry, "следующий мяч, без перезапуска песочницы");
            tutorial.Begin(TutorialStep.Goal);
            Assert.AreEqual(1, tutorial.SavedBalls);
        }

        [Test]
        public void WeakBallsDoNotPassTheGoalStep()
        {
            var weak = Play(TutorialStep.Goal, 0f, 0.1f);
            Assert.IsFalse(weak.Done);
            Assert.IsTrue(weak.Retry, "мячи песочницы кончились");
        }

        [Test]
        public void AFinishedSandboxAsksForARetryUnlessTheStepIsDone()
        {
            var tutorial = At(TutorialStep.Steer);
            tutorial.ObserveEvent(Event(FootballEventKind.ElementFinished));
            Assert.IsTrue(tutorial.Retry);
            var done = At(TutorialStep.Strike);
            done.ObserveEvent(Event(FootballEventKind.Goal, 1));
            done.MarkRetry();
            Assert.IsFalse(done.Retry);
        }

        [Test]
        public void SandboxesAreShortAndDoNotChangeTheRealSettings()
        {
            var t = new FootballTuning();
            Assert.AreEqual(0, FootballTutorial.Sandbox(t, TutorialStep.Steer).ConeY.Length);
            Assert.AreEqual(1, FootballTutorial.Sandbox(t, TutorialStep.Cone).ConeY.Length);
            Assert.IsFalse(FootballTutorial.Sandbox(t, TutorialStep.Strike).KeeperEnabled);
            Assert.IsTrue(FootballTutorial.Sandbox(t, TutorialStep.Goal).KeeperEnabled);
            Assert.AreEqual(1, FootballTutorial.Sandbox(t, TutorialStep.Strike).Balls);
            Assert.AreEqual(FootballTutorial.GoalStepBalls, FootballTutorial.Sandbox(t, TutorialStep.Goal).Balls);
            Assert.AreEqual(5, t.ConeY.Length);
            Assert.AreEqual(3, t.Balls);
            Assert.IsTrue(t.KeeperEnabled);
        }

        [Test]
        public void TheSteeringTrackOutlastsTheStep()
        {
            var t = new FootballTuning();
            Assert.Greater(t.FreeTrackLength / t.ForwardSpeed, NeurotlonTutorial.StepSeconds);
        }

        [Test]
        public void HintsNameTheSensorsAndNoBodyParts()
        {
            string two = FootballTutorial.TextFor(TutorialStep.Steer, SensorMode.Two);
            StringAssert.Contains(NeurotlonTexts.SensorLeft, two);
            StringAssert.Contains(NeurotlonTexts.SensorRight, two);
            StringAssert.StartsWith("Напрягите мышцу", FootballTutorial.TextFor(TutorialStep.Steer, SensorMode.One));
            StringAssert.StartsWith(NeurotlonTexts.TenseSharply, FootballTutorial.TextFor(TutorialStep.Strike, SensorMode.One));
            foreach (var mode in new[] { SensorMode.One, SensorMode.Two })
                foreach (var step in FootballTutorial.Steps)
                {
                    string text = FootballTutorial.TextFor(step, mode).ToLowerInvariant();
                    StringAssert.DoesNotContain("рук", text);
                    StringAssert.DoesNotContain("ног", text);
                    Assert.LessOrEqual(text.Split('\n').Length, 3);
                    StringAssert.DoesNotContain("датчик 1", text);
                    StringAssert.DoesNotContain("датчик 2", text);
                }
        }

        [Test]
        public void TheScoreLabelGrowsLeftAndStaysClearOfTheTimer()
        {
            var top = new Rect(130f, 20f, 1180f, 88f);
            const float s = 1f;
            var timer = FootballHud.TimerRect(top, s);
            float edge = FootballHud.ScoreRightEdge(top, s);
            float previousLeft = float.MaxValue;
            foreach (int score in new[] { 0, 9, 10, 25, 100 })
            {
                var rect = FootballHud.ScoreRect(top, s, score, 48f * s);
                Assert.AreEqual(edge, rect.xMax, 0.01f, "правый край неподвижен при счёте " + score);
                Assert.LessOrEqual(rect.xMin, previousLeft + 0.01f, "число растёт влево");
                Assert.GreaterOrEqual(rect.xMin, timer.xMax, "не наезжает на таймер при счёте " + score);
                previousLeft = rect.xMin;
            }
        }
    }
}
