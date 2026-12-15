using System.Collections.Generic;
using NUnit.Framework;
using UnityEngine;

namespace Neurotlon.Games.Football.Tests
{
    // Стрелки перед ударом: лежат на пути мяча, краснеют за манекеном, есть только в ожидании удара.
    public class FootballAimTests
    {
        FootballTuning tuning;
        GatesElement gates;
        readonly List<AimArrow> arrows = new List<AimArrow>();

        [SetUp]
        public void SetUp()
        {
            tuning = new FootballTuning();
            gates = new GatesElement(tuning);
        }

        void Plan(float keeperOffset, bool allowed = true)
        {
            FootballAim.Plan(tuning, gates, allowed, keeperOffset, arrows);
        }

        void Step(float seconds, float? strike = null)
        {
            gates.Step(seconds, new Muscles(0f, 0f), strike);
        }

        [Test]
        public void ArrowsRunFromTheBallToTheGoal()
        {
            Plan(0f);
            float goal = FootballLayout.GoalMouth.x - FootballLayout.GateBall.x;
            Assert.GreaterOrEqual(arrows.Count, 6);
            Assert.Greater(arrows[0].Tail, tuning.BallRadius, "не на мяче");
            Assert.Less(arrows[arrows.Count - 1].Tip, goal, "до линии ворот");
            Assert.Greater(arrows[arrows.Count - 1].Tip, goal - FootballAim.ArrowPitch, "доходят до ворот");
            for (int i = 1; i < arrows.Count; i++) Assert.Greater(arrows[i].Tail, arrows[i - 1].Tip, "пунктир с просветами");
        }

        [Test]
        public void ThePathIsTheStraightLineTheShotFlies()
        {
            Vector3 point = FootballAim.Point(tuning.ShotDistance, tuning.BallRadius);
            Assert.AreEqual(FootballLayout.GoalMouth.z, point.z, 1e-5f);
            Assert.AreEqual(FootballLayout.GoalMouth.x - FootballLayout.GoalLineGap, point.x, 1e-4f);
        }

        [Test]
        public void TheKeeperOnThePathBlocksTheArrowsFromHimOn()
        {
            Plan(0f);
            int red = 0;
            foreach (var arrow in arrows)
            {
                Assert.AreEqual(arrow.Tip >= tuning.KeeperDistance, arrow.Blocked);
                if (arrow.Blocked) red++;
            }
            Assert.Greater(red, 0);
            Assert.Less(red, arrows.Count, "перед манекеном путь белый");
            Assert.IsTrue(arrows.Exists(a => a.Blocked && a.Tail < tuning.KeeperDistance), "красное видно перед фигурой");
        }

        [Test]
        public void TheKeeperAsideBlocksNothing()
        {
            foreach (float offset in new[] { -tuning.EffectiveKeeperAmplitude, -0.4f, 0.4f, tuning.EffectiveKeeperAmplitude })
            {
                Plan(offset);
                Assert.IsFalse(arrows.Exists(a => a.Blocked), "манекен в стороне: " + offset);
            }
        }

        [Test]
        public void BlockedAgreesWithTheShotAgainstAStandingKeeper()
        {
            foreach (float offset in new[] { -0.8f, -0.35f, -0.15f, 0f, 0.15f, 0.35f, 0.8f })
                foreach (float force in new[] { tuning.MinForce, 0.7f, 1f })
                {
                    var shot = Shot.Plan(tuning, force, seconds => offset);
                    Assert.AreEqual(shot.Outcome == ShotOutcome.Saved, FootballAim.Blocked(tuning, offset), offset + " / " + force);
                }
        }

        [Test]
        public void WithoutTheKeeperAllArrowsAreClear()
        {
            tuning.KeeperEnabled = false;
            Plan(0f);
            Assert.IsNotEmpty(arrows);
            Assert.IsFalse(arrows.Exists(a => a.Blocked));
        }

        [Test]
        public void NoArrowsWhenControlIsNotAllowed()
        {
            Plan(0f);
            Plan(0f, false);
            Assert.IsEmpty(arrows);
        }

        [Test]
        public void NoArrowsInFlightOrBetweenShotsAndTheyReturn()
        {
            Step(0.02f, 1f);
            Assert.AreEqual(GatesElement.PhaseKind.Flying, gates.Phase);
            Plan(0f);
            Assert.IsEmpty(arrows, "мяч в полёте");
            Step(gates.LastShot.Duration + 0.01f);
            Assert.AreEqual(GatesElement.PhaseKind.Settling, gates.Phase);
            Plan(0f);
            Assert.IsEmpty(arrows, "пауза между ударами");
            Step(tuning.AttemptPauseSeconds + 0.01f);
            Plan(0f);
            Assert.IsNotEmpty(arrows, "следующий мяч");
        }

        [Test]
        public void NoArrowsAfterTheElementOrOnTheSnake()
        {
            Step(tuning.GateSeconds + 1f);
            Assert.IsTrue(gates.Finished);
            Plan(0f);
            Assert.IsEmpty(arrows);
            FootballAim.Plan(tuning, new SnakeElement(tuning, Steering.Create(SensorMode.Two, tuning)), true, 0f, arrows);
            Assert.IsEmpty(arrows);
        }
    }
}
