using System;
using System.Collections.Generic;
using NUnit.Framework;

namespace Neurotlon.Games.Football.Tests
{
    public class FootballRulesTests
    {
        const float Dt = 0.02f;

        // Руление «по заданию»: тест сам ставит положение мяча.
        sealed class Placed : ISteering
        {
            public float Next;
            public float Step(float x, float dt, Muscles muscles) { return Next; }
        }

        // Пройти змейку, держа мяч у конуса i на положении sides[i] (по X).
        static SnakeElement Snake(FootballTuning t, params float[] sides)
        {
            var steering = new Placed();
            var snake = new SnakeElement(t, steering);
            while (!snake.Finished)
            {
                int cone = 0;
                while (cone < t.ConeY.Length - 1 && snake.Y > t.ConeY[cone] + 0.8f) cone++;
                steering.Next = sides[Math.Min(cone, sides.Length - 1)];
                snake.Step(Dt, default(Muscles), null);
            }
            return snake;
        }

        static int KeeperlessGoals(FootballTuning t, params float[] forces)
        {
            t.KeeperEnabled = false;
            var gates = new GatesElement(t);
            foreach (float force in forces) Kick(gates, force);
            return gates.Points;
        }

        // Ударить, когда элемент готов, и дождаться конца полёта.
        static void Kick(GatesElement gates, float force)
        {
            for (int i = 0; i < 1000 && !gates.ReadyForStrike && !gates.Finished; i++) gates.Step(Dt, default(Muscles), null);
            gates.Step(Dt, default(Muscles), force);
            for (int i = 0; i < 1000 && gates.Phase == GatesElement.PhaseKind.Flying && !gates.Finished; i++) gates.Step(Dt, default(Muscles), null);
        }

        // Момент удара, при котором манекен окажется в положении offsetPhase (доля периода), когда мяч долетит.
        static float ClockFor(FootballTuning t, float force, float offsetPhase)
        {
            float speed = Shot.Plan(t, force, 0f).Speed;
            float period = 4f * t.EffectiveKeeperAmplitude / t.KeeperSpeed;
            return period * (1f + offsetPhase) - t.KeeperDistance / speed;
        }

        // --- змейка: счёт ---

        [Test]
        public void AlternatingSidesScoreEveryCone()
        {
            Assert.AreEqual(5, Snake(new FootballTuning(), -0.7f, 0.7f, -0.7f, 0.7f, -0.7f).Points);
        }

        [Test]
        public void TheFirstConeMayBePassedOnEitherSide()
        {
            Assert.AreEqual(5, Snake(new FootballTuning(), 0.7f, -0.7f, 0.7f, -0.7f, 0.7f).Points);
        }

        [Test]
        public void TheSameSideAsThePreviousConeGivesNothingButBecomesTheReference()
        {
            var snake = Snake(new FootballTuning(), -0.7f, -0.7f, 0.7f, -0.7f, 0.7f);
            Assert.AreEqual(ConeMark.Lost, snake.MarkOf(1));
            Assert.AreEqual(ConeMark.Scored, snake.MarkOf(2));
            Assert.AreEqual(4, snake.Points);
        }

        [Test]
        public void GoingAlongOneSideScoresOnlyTheFirstCone()
        {
            Assert.AreEqual(1, Snake(new FootballTuning(), -0.7f).Points);
        }

        [Test]
        public void AKnockedConeGivesNothingButItsSideCounts()
        {
            var snake = Snake(new FootballTuning(), -0.7f, 0.1f, -0.7f, 0.7f, -0.7f);
            Assert.AreEqual(ConeMark.Lost, snake.MarkOf(1));
            Assert.AreEqual(ConeMark.Scored, snake.MarkOf(2));
            Assert.AreEqual(4, snake.Points);
        }

        [Test]
        public void EveryKnockedConeIsReportedOnce()
        {
            var t = new FootballTuning();
            var snake = new SnakeElement(t, new Placed());
            var touched = new List<int>();
            snake.Raised += e => { if (e.Kind == FootballEventKind.Touch) touched.Add(e.Points); };
            while (!snake.Finished) snake.Step(Dt, default(Muscles), null);
            CollectionAssert.AreEqual(new[] { 0, 1, 2, 3, 4 }, touched);
            Assert.AreEqual(0, snake.Points);
        }

        [Test]
        public void ConesNotReachedByTheTimeLimitAreZero()
        {
            var t = new FootballTuning { SnakeSeconds = 7f };            // мяч успевает пройти два конуса из пяти
            var snake = Snake(t, -0.7f, 0.7f, -0.7f, 0.7f, -0.7f);
            Assert.AreEqual(2, snake.Points);
            Assert.AreEqual(ConeMark.Pending, snake.MarkOf(2));
        }

        [Test]
        public void TheBallRollsForwardAtAConstantSpeed()
        {
            var t = new FootballTuning();
            var snake = new SnakeElement(t, new TwoSensorSteering(t));
            for (int i = 0; i < 100; i++) snake.Step(Dt, new Muscles(1f, 0f), null);
            Assert.AreEqual(t.StartY + 2f * t.ForwardSpeed, snake.Y, 1e-3f);
        }

        // --- два режима управления ---

        [Test]
        public void WithTwoSensorsTheFirstSteersLeftAndTheSecondRight()
        {
            var t = new FootballTuning();
            var steering = new TwoSensorSteering(t);
            Assert.Less(steering.Step(0f, 0.5f, new Muscles(1f, 0f)), -0.3f);
            Assert.Greater(steering.Step(0f, 0.5f, new Muscles(0f, 1f)), 0.3f);
            Assert.AreEqual(0.4f, steering.Step(0.4f, 0.5f, new Muscles(0.05f, 0.08f)), 1e-6f, "расслабленные мышцы не рулят");
            Assert.AreEqual(0.4f, steering.Step(0.4f, 0.5f, new Muscles(null, null)), 1e-6f);
        }

        [Test]
        public void WithOneSensorInactivityLeavesTheBallInTheMiddle()
        {
            var t = new FootballTuning();
            var steering = new OneSensorSteering(t);
            float x = 0f;
            foreach (float level in new[] { 0f, 0.1f, OneSensorSteering.TenseLevel - 0.05f, 0f })
                for (int i = 0; i < 100; i++) x = steering.Step(x, Dt, new Muscles(level));
            Assert.AreEqual(0f, x);
        }

        [Test]
        public void AnIdlePlayerWithOneSensorScoresNoConeInTheSnake()
        {
            var t = new FootballTuning();
            var snake = new SnakeElement(t, Steering.Create(SensorMode.One, t));
            while (!snake.Finished) snake.Step(Dt, new Muscles(0.05f), null);
            Assert.AreEqual(0, snake.Points);
        }

        [Test]
        public void WithOneSensorTensingLeadsRightAndRelaxingAfterItLeft()
        {
            var t = new FootballTuning();
            var steering = new OneSensorSteering(t);
            float x = 0f;
            for (int i = 0; i < 200; i++) x = steering.Step(x, Dt, new Muscles(1f));
            Assert.AreEqual(t.LateralMax, x, 1e-3f);
            for (int i = 0; i < 200; i++) x = steering.Step(x, Dt, new Muscles(0f));
            Assert.AreEqual(-t.LateralMax, x, 1e-3f);
            Assert.AreEqual(x, steering.Step(x, Dt, new Muscles(null)), 1e-6f, "нет сигнала: мяч не рулится");
        }

        [Test]
        public void TheBallStaysInsideTheCorridor()
        {
            var t = new FootballTuning();
            var snake = new SnakeElement(t, new TwoSensorSteering(t));
            for (int i = 0; i < 300; i++) snake.Step(Dt, new Muscles(0f, 1f), null);
            Assert.AreEqual(t.LateralMax, snake.X, 1e-4f);
        }

        [Test]
        public void BothSteeringModesCanPassAllCones()
        {
            foreach (var mode in new[] { SensorMode.One, SensorMode.Two })
            {
                var t = new FootballTuning();
                var snake = new SnakeElement(t, Steering.Create(mode, t));
                while (!snake.Finished)
                {
                    int cone = 0;
                    while (cone < t.ConeY.Length - 1 && snake.Y > t.ConeY[cone] + 0.4f) cone++;
                    float target = cone % 2 == 0 ? 0.7f : -0.7f;          // с одним датчиком первое действие: напрячь
                    Muscles muscles = mode == SensorMode.One
                        ? new Muscles(target / (2f * t.LateralMax) + 0.5f)
                        : new Muscles(snake.X > target + 0.05f ? 1f : 0f, snake.X < target - 0.05f ? 1f : 0f);
                    snake.Step(Dt, muscles, null);
                }
                Assert.AreEqual(5, snake.Points, "режим " + mode);
            }
        }

        [Test]
        public void TheModeFollowsTheSignalsOfTheLaunch()
        {
            Assert.AreEqual(SensorMode.Two, SensorSetup.ModeFor(new[] { "emg_left", "emg_right" }));
            Assert.AreEqual(SensorMode.One, SensorSetup.ModeFor(new[] { "emg" }));
        }

        // --- удар ---

        [Test]
        public void AWeakKickDoesNotRollUpToTheKeeper()
        {
            var t = new FootballTuning();
            foreach (float force in new[] { 0f, 0.1f, t.MinForce - 0.01f })
            {
                var shot = Shot.Plan(t, force, 0f);
                Assert.AreEqual(ShotOutcome.Short, shot.Outcome, "сила " + force);
                Assert.Less(shot.Distance, t.KeeperDistance);
            }
        }

        [Test]
        public void AWeakKickSpendsTheBallAndScoresNothing()
        {
            var t = new FootballTuning { KeeperEnabled = false };
            var gates = new GatesElement(t);
            Kick(gates, 0.1f);
            Assert.AreEqual(1, gates.BallsTaken);
            Assert.AreEqual(ShotOutcome.Short, gates.OutcomeOf(0));
            Assert.AreEqual(0, gates.Points);
        }

        [Test]
        public void AStrongerKickIsFasterAndReachesTheGoalSooner()
        {
            var t = new FootballTuning { KeeperEnabled = false };
            var soft = Shot.Plan(t, t.MinForce, 0f);
            var hard = Shot.Plan(t, 1f, 0f);
            Assert.AreEqual(ShotOutcome.Goal, soft.Outcome);
            Assert.AreEqual(t.MinShotSpeed, soft.Speed, 1e-4f);
            Assert.AreEqual(t.MaxShotSpeed, hard.Speed, 1e-4f);
            Assert.Less(hard.Duration, soft.Duration);
            Assert.Greater(soft.Distance, Shot.Plan(t, t.MinForce - 0.01f, 0f).Distance);
        }

        [TestCase(0.35f)]
        [TestCase(0.6f)]
        [TestCase(0.9f)]
        public void TheReachForceMovesTheThresholdAndTheSpeedScale(float reach)
        {
            var t = new FootballTuning { MinForce = reach, KeeperEnabled = false };
            var weak = Shot.Plan(t, reach - 0.01f, 0f);
            Assert.AreEqual(ShotOutcome.Short, weak.Outcome);
            Assert.Less(weak.Distance, t.KeeperDistance);
            Assert.Greater(weak.Duration, 0f);
            var edge = Shot.Plan(t, reach, 0f);
            Assert.AreEqual(ShotOutcome.Goal, edge.Outcome);
            Assert.AreEqual(0f, edge.Power, 1e-5f);
            Assert.AreEqual(t.MinShotSpeed, edge.Speed, 1e-4f);
            var full = Shot.Plan(t, 1f, 0f);
            Assert.AreEqual(1f, full.Power, 1e-5f);
            Assert.AreEqual(t.MaxShotSpeed, full.Speed, 1e-4f);
            var middle = Shot.Plan(t, (1f + reach) * 0.5f, 0f);
            Assert.AreEqual((t.MinShotSpeed + t.MaxShotSpeed) * 0.5f, middle.Speed, 1e-3f);
        }

        [Test]
        public void TheTutorialSandboxKeepsTheReachForce()
        {
            var t = new FootballTuning { MinForce = 0.9f };
            foreach (var step in FootballTutorial.Steps)
                Assert.AreEqual(0.9f, FootballTutorial.Sandbox(t, step).MinForce);
        }

        // --- манекен ---

        [Test]
        public void TheKeeperWalksEvenlyWithinItsAmplitude()
        {
            var t = new FootballTuning();
            float amplitude = t.EffectiveKeeperAmplitude;
            float previous = KeeperPath.OffsetAt(0f, amplitude, t.KeeperSpeed), lowest = 0f, highest = 0f;
            int turns = 0;
            Assert.AreEqual(0f, previous, 1e-5f);
            for (int i = 1; i <= 2000; i++)
            {
                float offset = KeeperPath.OffsetAt(i * 0.01f, amplitude, t.KeeperSpeed);
                float step = Math.Abs(offset - previous);
                Assert.LessOrEqual(Math.Abs(offset), amplitude + 1e-4f);
                Assert.LessOrEqual(step, t.KeeperSpeed * 0.01f + 1e-4f);
                if (step < t.KeeperSpeed * 0.01f - 1e-4f) turns++;               // медленнее только шаг, на котором разворот
                lowest = Math.Min(lowest, offset);
                highest = Math.Max(highest, offset);
                previous = offset;
            }
            Assert.LessOrEqual(turns, 8);
            Assert.AreEqual(-amplitude, lowest, 0.01f);
            Assert.AreEqual(amplitude, highest, 0.01f);
        }

        [Test]
        public void TheKeeperIsNarrowEnoughAndStaysBetweenThePosts()
        {
            var t = new FootballTuning { KeeperWidth = 3f, KeeperAmplitude = 5f };
            Assert.LessOrEqual(t.EffectiveKeeperWidth, 0.4f * 2f * t.GoalHalfWidth + 1e-5f);
            Assert.LessOrEqual(t.EffectiveKeeperAmplitude + t.EffectiveKeeperWidth * 0.5f, t.GoalHalfWidth + 1e-5f);
        }

        [Test]
        public void ABallThatHitsTheKeeperIsNotAGoal()
        {
            var t = new FootballTuning();
            var shot = Shot.Plan(t, 0.8f, ClockFor(t, 0.8f, 0f));                 // манекен в середине
            Assert.AreEqual(ShotOutcome.Saved, shot.Outcome);
            Assert.AreEqual(t.KeeperDistance, shot.Distance, 5e-3f);                 // с точностью до шага проверки
            Assert.Less(shot.Distance, t.ShotDistance);
        }

        [Test]
        public void ABallPastTheKeeperIsAGoal()
        {
            var t = new FootballTuning();
            foreach (float phase in new[] { 0.25f, 0.75f })                       // манекен у края
                Assert.AreEqual(ShotOutcome.Goal, Shot.Plan(t, 0.8f, ClockFor(t, 0.8f, phase)).Outcome);
        }

        [Test]
        public void ASavedBallRaisesSavedAndScoresNothing()
        {
            var t = new FootballTuning { KeeperSpeed = 0f };                      // стоит в середине
            var gates = new GatesElement(t);
            var kinds = new List<FootballEventKind>();
            gates.Raised += e => kinds.Add(e.Kind);
            Kick(gates, 0.8f);
            CollectionAssert.Contains(kinds, FootballEventKind.Saved);
            CollectionAssert.DoesNotContain(kinds, FootballEventKind.Goal);
            Assert.AreEqual(0, gates.Points);
        }

        // --- мячи, время, результат ---

        [Test]
        public void ThreeBallsAndTheElementIsOver()
        {
            var t = new FootballTuning();
            Assert.AreEqual(3, KeeperlessGoals(t, 0.9f, 0.9f, 0.9f));
            var gates = new GatesElement(t);
            Kick(gates, 0.9f);
            Kick(gates, 0.1f);
            Assert.IsFalse(gates.Finished);
            Kick(gates, 0.9f);
            Assert.IsTrue(gates.Finished);
            Kick(gates, 0.9f);
            Assert.AreEqual(3, gates.BallsTaken);
            Assert.AreEqual(2, gates.Points);
        }

        [Test]
        public void AKickDuringTheFlightOrThePauseIsIgnored()
        {
            var gates = new GatesElement(new FootballTuning());
            gates.Step(Dt, default(Muscles), 0.9f);
            int kicks = 0;
            gates.Raised += e => { if (e.Kind == FootballEventKind.Kick) kicks++; };
            for (int i = 0; i < 20; i++) gates.Step(Dt, default(Muscles), 0.9f);
            Assert.AreEqual(0, kicks);
            Assert.IsFalse(gates.ReadyForStrike);
        }

        [Test]
        public void EachElementHasItsOwnNinetySeconds()
        {
            var t = new FootballTuning();
            Assert.AreEqual(90f, new SnakeElement(t, new Placed()).TimeLeft);
            var gates = new GatesElement(t);
            for (int i = 0; i < 899; i++) gates.Step(0.1f, default(Muscles), null);
            Assert.IsFalse(gates.Finished);
            for (int i = 0; i < 3; i++) gates.Step(0.1f, default(Muscles), null);
            Assert.IsTrue(gates.Finished);
            Assert.AreEqual(0, gates.Points);
        }

        [Test]
        public void AnElementNeverShowsMoreThanTheTimeLeftForTheWholeGame()
        {
            var rules = new FootballRules(new FootballTuning(), new Placed());
            Assert.AreEqual(90f, rules.ElementTimeLeft(180f));
            Assert.AreEqual(40f, rules.ElementTimeLeft(40f));
            Assert.AreEqual(0f, rules.ElementTimeLeft(-1f));
        }

        [Test]
        public void TheResultIsSnakePlusGates()
        {
            var t = new FootballTuning { KeeperEnabled = false };
            var steering = new Placed();
            var rules = new FootballRules(t, steering);
            while (rules.Current is SnakeElement)
            {
                var snake = (SnakeElement)rules.Current;
                int cone = 0;
                while (cone < t.ConeY.Length - 1 && snake.Y > t.ConeY[cone] + 0.8f) cone++;
                steering.Next = cone % 2 == 0 ? -0.7f : 0.7f;
                rules.Step(Dt, default(Muscles), null);
            }
            Assert.AreEqual(5, rules.SnakePoints);
            for (int i = 0; i < 2000 && !rules.Over; i++) rules.Step(Dt, default(Muscles), rules.Current.ReadyForStrike ? 0.9f : (float?)null);
            Assert.IsTrue(rules.Over);
            Assert.AreEqual(3, rules.GatePoints);
            Assert.AreEqual(8, rules.Score);
            var entry = rules.ResultFor("NT01");
            Assert.AreEqual(8, entry.points);
            Assert.AreEqual(NeurotlonProtocol.OutcomeCompleted, entry.outcome);
            Assert.AreEqual(5, entry.components.snake);
            Assert.AreEqual(3, entry.components.goal);
            rules.MaxPoints = 6;
            var cut = rules.ResultFor("NT01");
            Assert.AreEqual(6, cut.points);
            Assert.AreEqual(5, cut.components.snake, "лимит снимается сначала с ворот");
            Assert.AreEqual(1, cut.components.goal);
            rules.MaxPoints = 4;
            cut = rules.ResultFor("NT01");
            Assert.AreEqual(4, cut.components.snake);
            Assert.AreEqual(0, cut.components.goal);
        }

        [Test]
        public void TheDefaultsOfTheRulesMatchTheContract()
        {
            var t = new FootballTuning();
            Assert.AreEqual(3, t.Balls);
            Assert.AreEqual(90f, t.SnakeSeconds);
            Assert.AreEqual(90f, t.GateSeconds);
            Assert.AreEqual(0.25f, t.StrikeOnLevel);
            Assert.AreEqual(0.6f, t.MinForce);
        }

        // Строка result.json футбола из примера контракта. Её же проверяет по схеме games/tests/test_unity_kit.py.
        const string ExpectedResultJson = "{\"protocol\":1,\"session_id\":\"2c9e4f61-8d0a-4b3c-a1e2-f3d4c5b6a7e8\",\"status\":\"finished\",\"entries\":[{\"participant_code\":\"NT07\",\"outcome\":\"completed\",\"points\":6,\"components\":{\"snake\":4,\"goal\":2}}]}";

        [Test]
        public void TheResultWithComponentsIsWrittenAsJson()
        {
            var t = new FootballTuning { KeeperEnabled = false };
            var steering = new Placed();
            var rules = new FootballRules(t, steering);
            float[] sides = { -0.7f, -0.7f, 0.7f, -0.7f, 0.7f };          // второй конус обойдён не с той стороны
            while (rules.Current is SnakeElement)
            {
                var snake = (SnakeElement)rules.Current;
                int cone = 0;
                while (cone < t.ConeY.Length - 1 && snake.Y > t.ConeY[cone] + 0.8f) cone++;
                steering.Next = sides[cone];
                rules.Step(Dt, default(Muscles), null);
            }
            float[] forces = { 0.9f, 0.1f, 0.9f };
            int ball = 0;
            for (int i = 0; i < 2000 && !rules.Over; i++)
                rules.Step(Dt, default(Muscles), rules.Current.ReadyForStrike ? forces[ball++] : (float?)null);
            string path = System.IO.Path.Combine(UnityEngine.Application.temporaryCachePath, "football-result.json");
            var launch = NeurotlonLaunch.Parse("{\"protocol\":1,\"session_id\":\"2c9e4f61-8d0a-4b3c-a1e2-f3d4c5b6a7e8\",\"discipline\":\"football\","
                + "\"duration_s\":180,\"participants\":[{\"code\":\"NT07\",\"display_name\":null}],\"bridge\":{\"host\":\"127.0.0.1\",\"port\":8765},"
                + "\"result_path\":\"" + path.Replace('\\', '/') + "\"}");
            NeurotlonResult.WriteFinished(launch, new[] { rules.ResultFor("NT07") });
            Assert.AreEqual(ExpectedResultJson, System.IO.File.ReadAllText(path));
            System.IO.File.Delete(path);
        }

        [Test]
        public void PointsOfAnUnfinishedElementAreKeptWhenTheGameTimeRunsOut()
        {
            var steering = new Placed { Next = -0.7f };
            var rules = new FootballRules(new FootballTuning(), steering);
            for (int i = 0; i < 250; i++) rules.Step(Dt, default(Muscles), null);          // 5 с: первый конус позади
            Assert.AreEqual(1, rules.Score);
            Assert.AreEqual(0, rules.GatePoints);
        }
    }
}
