using System;
using System.Collections.Generic;
using NUnit.Framework;

namespace Neurotlon.Games.Pong.Tests
{
    public class PongRulesTests
    {
        const float Dt = 0.01f;

        static PongRules NewRules(float random = 0.5f, Side firstServer = Side.Left, int setPoints = 5, int sets = 1)
        {
            return new PongRules(new PongTuning { SetPoints = setPoints, Sets = sets }, () => random, firstServer);
        }

        // Шагает, пока не наступит нужная фаза (или не кончится время).
        static void RunUntil(PongRules r, Func<bool> done, Func<float> leftZ, Func<float> rightZ, float maxSeconds = 60f)
        {
            for (float t = 0f; t < maxSeconds && !done(); t += Dt) r.Step(Dt, leftZ(), rightZ());
        }

        // Обе ракетки идут точно за мячом: отбивают всегда.
        static void Track(PongRules r, float seconds)
        {
            for (float t = 0f; t < seconds && r.Phase != PongPhase.Over; t += Dt) r.Step(Dt, r.BallZ, r.BallZ);
        }

        // Один розыгрыш: ракетка winner идёт за мячом, ракетка соперника далеко и пропускает.
        static void Point(PongRules r, Side winner)
        {
            int before = r.TotalOf(winner);
            RunUntil(r, () => r.TotalOf(winner) > before || r.Phase == PongPhase.Over,
                () => winner == Side.Left ? r.BallZ : 99f, () => winner == Side.Right ? r.BallZ : 99f);
        }

        static void Points(PongRules r, Side winner, int count)
        {
            for (int i = 0; i < count; i++) Point(r, winner);
        }

        static float SpeedOf(PongRules r)
        {
            return (float)Math.Sqrt(r.VelX * r.VelX + r.VelZ * r.VelZ);
        }

        [Test]
        public void DefaultMatchIsOneSetToFive()
        {
            var tuning = new PongTuning();
            Assert.AreEqual(5, tuning.SetPoints);
            Assert.AreEqual(1, tuning.Sets);
        }

        [Test]
        public void ServeLaunchesTowardOpponentAfterDelay()
        {
            var r = NewRules();
            Assert.AreEqual(PongPhase.Serving, r.Phase);
            for (float t = 0f; t < 1.1f; t += Dt) r.Step(Dt, 0f, 0f);
            Assert.AreEqual(PongPhase.Rally, r.Phase);
            Assert.Greater(r.VelX, 0f, "первая подача левого летит вправо");
        }

        [Test]
        public void PaddleAtBallHeightReturnsTheBall()
        {
            var r = NewRules();
            RunUntil(r, () => r.VelX < 0f && r.Phase == PongPhase.Rally, () => 0f, () => 0f, 10f);
            Assert.AreEqual(PongPhase.Rally, r.Phase);
            Assert.Less(r.VelX, 0f, "мяч отбит и летит влево");
            Assert.AreEqual(0, r.ScoreLeft + r.ScoreRight);
        }

        [Test]
        public void MissGivesPointToOpponent()
        {
            var r = NewRules();
            Point(r, Side.Left);
            Assert.AreEqual(1, r.ScoreLeft);
            Assert.AreEqual(0, r.ScoreRight);
            Assert.AreEqual(PongPhase.PointPause, r.Phase);
        }

        [Test]
        public void RelaxedPaddleIsAtThePlayersLeftEdgeAndTenseAtTheRight()
        {
            // левый игрок смотрит вдоль +X: его правая сторона -Z; у правого игрока +Z
            Assert.Greater(PongRules.PaddleZ(Side.Left, 0f, 0.6f), 0f);
            Assert.Less(PongRules.PaddleZ(Side.Left, 1f, 0.6f), 0f);
            Assert.Less(PongRules.PaddleZ(Side.Right, 0f, 0.6f), 0f);
            Assert.Greater(PongRules.PaddleZ(Side.Right, 1f, 0.6f), 0f);
            Assert.AreEqual(0f, PongRules.PaddleZ(Side.Left, 0.5f, 0.6f), 0.0001f);
        }

        [Test]
        public void FirstToSetPointsWinsTheSingleSetMatch()
        {
            var r = NewRules();
            Points(r, Side.Left, 5);
            Assert.AreEqual(PongPhase.Over, r.Phase);
            Assert.AreEqual(Side.Left, r.Winner);
            Assert.AreEqual(5, r.ScoreLeft);
            Assert.AreEqual(0, r.ScoreRight);
            Assert.AreEqual(1, r.SetsLeft);
        }

        [Test]
        public void SetLengthIsConfigurable()
        {
            var r = NewRules(setPoints: 7);
            Points(r, Side.Right, 6);
            Assert.AreNotEqual(PongPhase.Over, r.Phase);
            Point(r, Side.Right);
            Assert.AreEqual(Side.Right, r.Winner);
        }

        [Test]
        public void DecidingBallAtFourAllWinsTheSetWithoutTwoPointLead()
        {
            var r = NewRules();
            int announced = 0;
            r.Raised += e => { if (e.Kind == PongEventKind.DecidingBall) announced++; };
            Points(r, Side.Left, 4);
            Points(r, Side.Right, 3);
            Assert.IsFalse(r.DecidingBall);
            Point(r, Side.Right);
            Assert.IsTrue(r.DecidingBall);
            RunUntil(r, () => r.Phase == PongPhase.Rally, () => 0f, () => 0f);
            Assert.IsTrue(r.DecidingBall);
            Assert.AreEqual(1, announced);
            Point(r, Side.Right);
            Assert.AreEqual(PongPhase.Over, r.Phase);
            Assert.AreEqual(Side.Right, r.Winner);
            Assert.AreEqual(5, r.ScoreRight);
            Assert.AreEqual(4, r.ScoreLeft);
            Assert.IsFalse(r.DecidingBall);
        }

        [Test]
        public void WonSetIsAnnouncedAndTheNextOneStartsAfterThePause()
        {
            var r = NewRules(sets: 3);
            var events = new List<PongEventKind>();
            r.Raised += e => events.Add(e.Kind);
            Points(r, Side.Left, 5);
            Assert.AreEqual(PongPhase.SetPause, r.Phase);
            Assert.IsNull(r.Winner);
            Assert.AreEqual(Side.Left, r.LastSetWinner);
            Assert.AreEqual(1, r.SetNumber);
            Assert.AreEqual(5, r.ScoreLeft, "во время объявления виден счёт сыгранного сета");
            CollectionAssert.Contains(events, PongEventKind.SetWon);
            for (float t = 0f; t < 2.9f; t += Dt) r.Step(Dt, 0f, 0f);
            Assert.AreEqual(PongPhase.SetPause, r.Phase);
            for (float t = 0f; t < 0.2f; t += Dt) r.Step(Dt, 0f, 0f);
            Assert.AreEqual(PongPhase.Serving, r.Phase);
            Assert.AreEqual(2, r.SetNumber);
            Assert.AreEqual(0, r.ScoreLeft + r.ScoreRight);
            Assert.AreEqual(1, r.SetsLeft);
            Assert.AreEqual(5, r.TotalLeft);
        }

        [Test]
        public void ThreeSetMatchEndsEarlyAtTwoSetWins()
        {
            var r = NewRules(sets: 3);
            Points(r, Side.Right, 5);
            Points(r, Side.Right, 5);
            Assert.AreEqual(PongPhase.Over, r.Phase);
            Assert.AreEqual(Side.Right, r.Winner);
            Assert.AreEqual(2, r.SetsRight);
            Assert.AreEqual(2, r.SetNumber);
            Assert.AreEqual(10, r.TotalRight);
        }

        [Test]
        public void ThreeSetMatchIsDecidedByTheThirdSet()
        {
            var r = NewRules(sets: 3);
            Points(r, Side.Left, 5);
            Points(r, Side.Right, 5);
            Assert.AreNotEqual(PongPhase.Over, r.Phase);
            Points(r, Side.Right, 2);
            Points(r, Side.Left, 5);
            Assert.AreEqual(PongPhase.Over, r.Phase);
            Assert.AreEqual(Side.Left, r.Winner);
            Assert.AreEqual(2, r.SetsLeft);
            Assert.AreEqual(1, r.SetsRight);
            Assert.AreEqual(10, r.TotalLeft);
            Assert.AreEqual(7, r.TotalRight);
        }

        [Test]
        public void ServeChangesEveryTwoPoints()
        {
            var r = NewRules();
            var servers = new List<Side> { r.Server };   // первая подача началась в конструкторе
            r.Raised += e => { if (e.Kind == PongEventKind.Serve) servers.Add(e.Side); };
            Points(r, Side.Left, 4);
            RunUntil(r, () => servers.Count >= 5, () => 0f, () => 0f);
            // подачи: до очков 0, 1 — левый; 2, 3 — правый; дальше снова левый
            CollectionAssert.AreEqual(new[] { Side.Left, Side.Left, Side.Right, Side.Right, Side.Left }, servers);
        }

        static Side ServerOfNextServe(PongRules r)
        {
            RunUntil(r, () => r.Phase == PongPhase.Serving, () => 0f, () => 0f);
            return r.Server;
        }

        [Test]
        public void EveryNextSetIsOpenedByTheOtherPlayer()
        {
            var r = NewRules(sets: 3);
            Points(r, Side.Left, 5);
            Assert.AreEqual(Side.Right, ServerOfNextServe(r), "второй сет начинает правый");
            Point(r, Side.Right);
            Assert.AreEqual(Side.Right, ServerOfNextServe(r), "внутри сета подача меняется через два очка");
            Point(r, Side.Right);
            Assert.AreEqual(Side.Left, ServerOfNextServe(r));
            Points(r, Side.Right, 3);
            Assert.AreEqual(Side.Left, ServerOfNextServe(r), "третий сет начинает снова левый");
            Assert.AreEqual(3, r.SetNumber);
        }

        [Test]
        public void TheNextSetOpenerDoesNotDependOnThePointsPlayed()
        {
            var r = NewRules(firstServer: Side.Right, sets: 3);
            Points(r, Side.Left, 3);
            Points(r, Side.Right, 5);
            Assert.AreEqual(Side.Left, ServerOfNextServe(r));
            Assert.AreEqual(2, r.SetNumber);
        }

        [Test]
        public void ThereIsNoTimeLimit()
        {
            var r = NewRules();
            Track(r, 600f);
            Assert.AreNotEqual(PongPhase.Over, r.Phase);
            Assert.IsNull(r.Winner);
        }

        [Test]
        public void BallNeverLeavesTableWidth()
        {
            var r = NewRules(1f);   // подача под углом
            float limit = r.Tuning.HalfWidth;
            for (float t = 0f; t < 60f; t += Dt)
            {
                r.Step(Dt, r.BallZ, r.BallZ);
                Assert.LessOrEqual(Math.Abs(r.BallZ), limit);
            }
        }

        [Test]
        public void BallSpeedsUpWithEveryHit()
        {
            var r = NewRules();
            var speeds = new List<float>();
            r.Raised += e => { if (e.Kind == PongEventKind.PaddleHit) speeds.Add(SpeedOf(r)); };
            Track(r, 10f);
            Assert.Greater(speeds.Count, 3);
            for (int i = 1; i < 4; i++) Assert.Greater(speeds[i], speeds[i - 1]);
        }

        [Test]
        public void SpeedStaysWithinMaxBeforeTheRallyDragsOn()
        {
            var r = NewRules();
            for (float t = 0f; t < 15f; t += Dt)
            {
                r.Step(Dt, r.BallZ, r.BallZ);
                Assert.LessOrEqual(SpeedOf(r), r.Tuning.MaxSpeed + 0.001f);
            }
        }

        [Test]
        public void LongRallyByTimeGrowsAboveMaxSpeed()
        {
            var tuning = new PongTuning { LongRallyHits = 100000 };
            var r = new PongRules(tuning, () => 0.5f);
            Track(r, 40f);
            Assert.Greater(SpeedOf(r), tuning.MaxSpeed);
            float before = SpeedOf(r);
            Track(r, 10f);
            Assert.Greater(SpeedOf(r), before);
        }

        [Test]
        public void LongRallyByHitsGrowsAboveMaxSpeed()
        {
            var tuning = new PongTuning { LongRallySeconds = 100000f };
            var r = new PongRules(tuning, () => 0.5f);
            Track(r, 40f);
            Assert.Greater(SpeedOf(r), tuning.MaxSpeed);
        }

        [Test]
        public void NextRallyStartsAtNormalSpeedAgain()
        {
            var r = NewRules();
            Track(r, 40f);
            Point(r, Side.Left);
            RunUntil(r, () => r.Phase == PongPhase.Rally, () => 0f, () => 0f);
            Assert.AreEqual(r.Tuning.StartSpeed, SpeedOf(r), 0.01f);
        }
    }
}
