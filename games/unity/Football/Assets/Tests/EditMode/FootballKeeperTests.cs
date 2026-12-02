using NUnit.Framework;
using UnityEngine;

namespace Neurotlon.Games.Football.Tests
{
    // Модель манекена из примитивов: видимые размеры должны совпадать с тем, обо что бьётся мяч в правилах.
    public class FootballKeeperTests
    {
        FootballTuning tuning;
        FootballKeeper keeper;

        [SetUp]
        public void SetUp()
        {
            tuning = new FootballTuning();
            var template = new Material(Shader.Find("Universal Render Pipeline/Lit"));
            keeper = FootballKeeper.Build(tuning, new KeeperMaterials { Print = template, Rail = template });
        }

        [TearDown]
        public void TearDown()
        {
            Object.DestroyImmediate(keeper.gameObject);
        }

        Bounds FigureBounds()
        {
            var renderers = keeper.Figure.GetComponentsInChildren<Renderer>();
            var bounds = renderers[0].bounds;
            foreach (var r in renderers) bounds.Encapsulate(r.bounds);
            return bounds;
        }

        [Test]
        public void TheFigureIsAsWideAsTheRulesSay()
        {
            var bounds = FigureBounds();
            Assert.AreEqual(tuning.EffectiveKeeperWidth, bounds.size.z, 0.04f);          // поперёк ворот это ось Z мира
            Assert.AreEqual(tuning.KeeperHeight, bounds.max.y, 0.05f);
            Assert.Less(bounds.max.x, FootballLayout.GoalMouth.x, "перед линией ворот");
            Assert.IsEmpty(keeper.GetComponentsInChildren<Collider>());
        }

        [Test]
        public void AnOffsetToTheRightMovesTheFigureToThePlayersRight()
        {
            float before = FigureBounds().center.z;
            keeper.SetOffset(0.5f);
            Assert.AreEqual(before - 0.5f, FigureBounds().center.z, 1e-3f);              // игрок смотрит в +X, справа −Z
        }

        // ---------- обо что бьётся мяч: силуэт щита ----------

        bool Hits(float x, float y)
        {
            KeeperContact contact;
            return KeeperShape.Touches(tuning, x, y, 0f, out contact);
        }

        [Test]
        public void TheBallHitsTheBodyTheLegsAndTheEdges()
        {
            Assert.IsTrue(Hits(0f, 0.70f), "корпус");
            Assert.IsTrue(Hits(0.25f, 0.70f), "край корпуса: мяч задевает его боком");
            Assert.IsTrue(Hits(0f, 0.18f), "ноги");
            Assert.IsTrue(Hits(0.22f, 0.18f), "край ног");
            Assert.IsTrue(Hits(0.33f, 1.10f), "перчатка");
        }

        [Test]
        public void TheBallPassesWhereThePictureIsEmpty()
        {
            Assert.IsFalse(Hits(0.25f, 0.18f), "рядом с ногами");
            Assert.IsFalse(Hits(-0.25f, 0.18f));
            Assert.IsFalse(Hits(0.40f, 0.70f), "под рукой, в стороне от корпуса");
            Assert.IsFalse(Hits(0.28f, 0.45f), "рядом с шортами");
            Assert.IsFalse(Hits(0f, 1.27f), "над головой");
        }

        // Ноги на картинке сомкнуты: прямо по середине мяч не проходит на любой высоте.
        [Test]
        public void ThereIsNoGapBetweenTheLegs()
        {
            for (float y = tuning.BallRadius; y < 0.6f; y += 0.02f) Assert.IsTrue(Hits(0f, y), "высота " + y);
        }

        [Test]
        public void TheNormalPointsAwayFromTheTouchedSide()
        {
            KeeperContact front, right;
            Assert.IsTrue(KeeperShape.Touches(tuning, 0f, 0.7f, -0.1f, out front));
            Assert.Less(front.D, -0.99f, "в плоскость щита: назад к игроку");
            Assert.IsTrue(KeeperShape.Touches(tuning, 0.26f, 0.7f, -0.02f, out right));
            Assert.Greater(right.X, 0.9f, "в правый край: в сторону");
        }

        // Слабый, средний и сильный долетающий удар: по середине и по краю ног отбит, мимо ног гол.
        [TestCase(0.46f)]
        [TestCase(0.72f)]
        [TestCase(1.00f)]
        public void AStandingKeeperStopsExactlyTheBallsThatTouchIt(float force)
        {
            foreach (float offset in new[] { 0f, 0.1f, -0.1f, 0.2f, -0.2f })
                Assert.AreEqual(ShotOutcome.Saved, Shot.Plan(tuning, force, s => offset).Outcome, "манекен в " + offset);
            foreach (float offset in new[] { 0.28f, -0.28f, 0.6f, -0.84f })
                Assert.AreEqual(ShotOutcome.Goal, Shot.Plan(tuning, force, s => offset).Outcome, "манекен в " + offset);
        }

        [TestCase(0.46f)]
        [TestCase(1.00f)]
        public void AKeeperWalkingIntoTheBallInFlightStopsIt(float force)
        {
            var clear = Shot.Plan(tuning, force, s => 0.6f);
            Assert.AreEqual(ShotOutcome.Goal, clear.Outcome);
            float arrival = tuning.KeeperDistance / clear.Speed;
            // стоит в стороне и входит в линию мяча ровно когда тот долетает
            var late = Shot.Plan(tuning, force, s => s < arrival - 0.02f ? 0.6f : 0f);
            Assert.AreEqual(ShotOutcome.Saved, late.Outcome);
            Assert.AreEqual(tuning.KeeperDistance, late.Distance, 0.08f);
        }

        [Test]
        public void TheKeeperWalksAQuarterFaster()
        {
            Assert.AreEqual(0.75f, tuning.KeeperSpeed, 1e-6f);
        }

        [Test]
        public void TheElementParameterPutsTheGatesFirst()
        {
            CollectionAssert.AreEqual(new[] { FootballElement.Snake, FootballElement.Gates }, FootballRules.Order(null));
            CollectionAssert.AreEqual(new[] { FootballElement.Snake, FootballElement.Gates }, FootballRules.Order("snake"));
            CollectionAssert.AreEqual(new[] { FootballElement.Gates, FootballElement.Snake }, FootballRules.Order("gates"));
        }

        // Мяч, отскочивший от сетки и катящийся из ворот, не проходит сквозь манекен, каким бы быстрым ни был.
        [TestCase(0.3f)]
        [TestCase(2f)]
        [TestCase(8f)]
        public void ABallRollingOutOfTheGoalBouncesOffTheKeeper(float speed)
        {
            float plane = FootballLayout.GateBall.x + tuning.KeeperPlaneDistance;
            var position = new Vector3(plane + 0.35f, tuning.BallRadius, FootballLayout.GoalMouth.z);
            var velocity = new Vector3(-speed, 0f, 0f);
            bool touched = false;
            for (int i = 0; i < 600; i++)
            {
                position += velocity * (1f / 120f);
                float into;
                touched |= KeeperCollision.Resolve(tuning, 0f, 0f, 0.35f, ref position, ref velocity, out into);
                Assert.Greater(position.x, plane, "мяч остался за щитом");
            }
            Assert.IsTrue(touched);
            Assert.Greater(velocity.x, 0f, "отскочил обратно к воротам");
        }

        [Test]
        public void TheWalkingKeeperPushesALyingBallAway()
        {
            float plane = FootballLayout.GateBall.x + tuning.KeeperPlaneDistance;
            var position = new Vector3(plane, tuning.BallRadius, FootballLayout.GoalMouth.z);      // мяч у пути манекена
            var velocity = Vector3.zero;
            float offset = -0.4f;
            bool pushed = false;
            for (int i = 0; i < 120; i++)
            {
                offset += tuning.KeeperSpeed / 120f;
                position += velocity / 120f;
                float into;
                pushed |= KeeperCollision.Resolve(tuning, offset, tuning.KeeperSpeed, 0.35f, ref position, ref velocity, out into) && into > 0f;
            }
            Assert.IsTrue(pushed);
            Assert.Greater(velocity.magnitude, 0.1f);
        }

        // Задержка завершения: исход и итог видны 2,5-3 с, и вместе с надписью кита игра выходит раньше предохранителя.
        [Test]
        public void TheGameEndsAfterAShortOutro()
        {
            Assert.GreaterOrEqual(tuning.OutroSeconds, 2.5f);
            Assert.LessOrEqual(tuning.OutroSeconds, 3f);
            Assert.Less(tuning.OutroShotSeconds, tuning.OutroSeconds);
            Assert.Less(NeurotlonGame.HardLimitAfterDurationSeconds + tuning.OutroSeconds + NeurotlonGame.FinishShowSeconds, 420f);
        }

        [Test]
        public void TheKeeperClockGoesOnWithTheGates()
        {
            var gates = new GatesElement(tuning);
            gates.Step(1.5f, default(Muscles), null);
            Assert.AreEqual(1.5f, gates.Clock, 1e-5f);
        }
    }
}
