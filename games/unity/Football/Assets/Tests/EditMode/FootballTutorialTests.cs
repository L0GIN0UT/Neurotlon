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
            tutorial.ObserveBall(0f);
            Assert.IsFalse(tutorial.Done);
            tutorial.ObserveBall(FootballTutorial.SteerGoal);
            Assert.IsTrue(tutorial.Done);
        }

        [Test]
        public void BeginForgetsThePreviousTry()
        {
            var tutorial = At(TutorialStep.Steer);
            tutorial.ObserveBall(-1f);
            tutorial.Begin(TutorialStep.Steer);
            tutorial.ObserveBall(1f);
            Assert.IsFalse(tutorial.Done);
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
        public void TheGoalStepIsNotPassedByASavedBall()
        {
            var tutorial = Play(TutorialStep.Goal, 0f, 0.8f);                    // манекен стоит в середине
            Assert.IsFalse(tutorial.Done);
            Assert.IsTrue(tutorial.Retry);
            var scored = At(TutorialStep.Goal);
            scored.ObserveEvent(Event(FootballEventKind.Goal, 1));
            Assert.IsTrue(scored.Done);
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
            Assert.AreEqual(1, FootballTutorial.Sandbox(t, TutorialStep.Goal).Balls);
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
            StringAssert.Contains(NeurotlonTexts.Sensor1Left, two);
            StringAssert.Contains(NeurotlonTexts.Sensor2Right, two);
            StringAssert.StartsWith(NeurotlonTexts.Tense, FootballTutorial.TextFor(TutorialStep.Steer, SensorMode.One));
            StringAssert.StartsWith(NeurotlonTexts.TenseSharply, FootballTutorial.TextFor(TutorialStep.Strike, SensorMode.One));
            foreach (var mode in new[] { SensorMode.One, SensorMode.Two })
                foreach (var step in FootballTutorial.Steps)
                {
                    string text = FootballTutorial.TextFor(step, mode).ToLowerInvariant();
                    StringAssert.DoesNotContain("рук", text);
                    StringAssert.DoesNotContain("ног", text);
                    Assert.LessOrEqual(text.Split('\n').Length, 2);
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
