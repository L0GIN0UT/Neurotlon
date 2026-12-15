using NUnit.Framework;

namespace Neurotlon.Games.Darts.Tests
{
    // launch.signals и launch.rules: разбор и значения по умолчанию (общая логика кита для всех игр).
    public class NeurotlonLaunchRulesTests
    {
        const string Left = NeurotlonProtocol.SignalEmgLeft;
        const string Right = NeurotlonProtocol.SignalEmgRight;

        static NeurotlonLaunch Launch(string discipline, string extra = "")
        {
            string people = discipline == "pong"
                ? "{\"code\":\"NT03\",\"display_name\":null,\"side\":\"left\"},{\"code\":\"NT14\",\"display_name\":null,\"side\":\"right\"}"
                : "{\"code\":\"NT07\",\"display_name\":null}";
            return NeurotlonLaunch.Parse("{\"protocol\":1,\"session_id\":\"7b1d3e00-5a4f-4c2b-8e7a-91c0d2f3a4b5\",\"discipline\":\""
                + discipline + "\",\"duration_s\":60,\"participants\":[" + people
                + "],\"bridge\":{\"host\":\"127.0.0.1\",\"port\":8765},\"result_path\":\"result.json\"" + extra + "}");
        }

        static NeurotlonLaunch Football(string signals)
        {
            return Launch("football", ",\"signals\":" + signals);
        }

        [Test]
        public void WithoutSignalsEveryGameUsesItsOwnSet()
        {
            CollectionAssert.AreEqual(new[] { "eeg", "emg" }, Launch("darts").Signals);
            CollectionAssert.AreEqual(new[] { Left, Right }, Launch("pong").Signals);
            CollectionAssert.AreEqual(new[] { "emg" }, Launch("football").Signals, "футболу eeg не нужен");
        }

        [Test]
        public void FootballTakesTheModeFromSignals()
        {
            CollectionAssert.AreEqual(new[] { Left, Right }, Football("[\"emg_right\",\"emg_left\"]").Signals);
            CollectionAssert.AreEqual(new[] { "emg" }, Football("[\"emg\"]").Signals);
            CollectionAssert.AreEqual(new[] { "emg" }, Football("[\"emg\",\"eeg\"]").Signals);
            CollectionAssert.AreEqual(new[] { "emg" }, Football("[]").Signals);
        }

        [Test]
        public void SignalsWinOverSingleSensor()
        {
            var two = Launch("football", ",\"signals\":[\"emg_left\",\"emg_right\"],\"rules\":{\"single_sensor\":true}");
            Assert.AreEqual(2, two.Signals.Length);
            var one = Launch("football", ",\"signals\":[\"emg\"],\"rules\":{\"single_sensor\":false}");
            Assert.AreEqual(1, one.Signals.Length);
        }

        [TestCase("football", "[\"emg_left\"]")]
        [TestCase("football", "[\"eeg\"]")]
        [TestCase("football", "[\"emg\",\"emg\"]")]
        [TestCase("darts", "[\"emg\"]")]
        [TestCase("darts", "[\"emg_left\",\"emg_right\"]")]
        [TestCase("pong", "[\"emg_left\",\"emg\"]")]
        public void ForbiddenSignalSetsAreRejected(string discipline, string signals)
        {
            Assert.Throws<NeurotlonLaunchException>(() => Launch(discipline, ",\"signals\":" + signals));
        }

        [Test]
        public void ChecksFollowTheSignalsOfTheLaunch()
        {
            var bridge = new NeurotlonBridge("127.0.0.1", 0, () => 0.0);
            bridge.ApplyLine("{\"type\":\"hello\",\"protocol\":1,\"signals\":[{\"name\":\"eeg\",\"state\":\"disconnected\"},"
                + "{\"name\":\"emg\",\"state\":\"connected\"}],\"features\":[\"calibration_state\"],\"calibrated\":[\"emg\"]}");
            string[] signals = Football("[\"eeg\",\"emg\"]").Signals;
            Assert.IsEmpty(NeurotlonReadiness.Uncalibrated(bridge, signals));
            bridge.ApplyLine("{\"type\":\"sample\",\"t_ms\":1,\"signals\":{\"eeg\":{\"value\":0,\"valid\":false,\"reason\":\"not_calibrated\"}}}");
            Assert.IsFalse(NeurotlonReadiness.CalibrationLost(bridge, signals));
        }

        [Test]
        public void MissingRulesMeanDefaults()
        {
            foreach (string extra in new[] { "", ",\"rules\":{}" })
            {
                var pong = Launch("pong", extra);
                Assert.AreEqual(5, pong.PongPointsToWin);
                Assert.AreEqual(1, pong.PongSets);
                Assert.IsFalse(pong.HasPongRules);
                Assert.AreEqual(3, Launch("darts", extra).DartsThrows);
                Assert.AreEqual(3, Launch("football", extra).FootballGoalBalls);
                Assert.AreEqual(90, Launch("football", extra).FootballElementLimitSeconds);
            }
        }

        [Test]
        public void ValidRulesAreApplied()
        {
            var pong = Launch("pong", ",\"rules\":{\"points_to_win\":21,\"sets\":9,\"unknown\":1}");
            Assert.AreEqual(21, pong.PongPointsToWin);
            Assert.AreEqual(9, pong.PongSets);
            Assert.IsTrue(pong.HasPongRules);
            Assert.AreEqual(10, Launch("darts", ",\"rules\":{\"throws\":10}").DartsThrows);
            var football = Launch("football", ",\"rules\":{\"goal_balls\":10,\"element_limit_s\":30}");
            Assert.AreEqual(10, football.FootballGoalBalls);
            Assert.AreEqual(30, football.FootballElementLimitSeconds);
        }

        [TestCase(2, 2)]
        [TestCase(1, 11)]
        [TestCase(22, -1)]
        [TestCase(23, 0)]
        public void BadPongRulesMeanDefaults(int points, int sets)
        {
            var pong = Launch("pong", ",\"rules\":{\"points_to_win\":" + points + ",\"sets\":" + sets + "}");
            Assert.AreEqual(5, pong.PongPointsToWin);
            Assert.AreEqual(1, pong.PongSets);
        }

        [TestCase(-1, 11, 29)]
        [TestCase(11, 0, 301)]
        public void BadDartsAndFootballRulesMeanDefaults(int throws, int balls, int limit)
        {
            Assert.AreEqual(3, Launch("darts", ",\"rules\":{\"throws\":" + throws + "}").DartsThrows);
            var football = Launch("football", ",\"rules\":{\"goal_balls\":" + balls + ",\"element_limit_s\":" + limit + "}");
            Assert.AreEqual(3, football.FootballGoalBalls);
            Assert.AreEqual(90, football.FootballElementLimitSeconds);
        }

        [Test]
        public void TheNumberOfThrowsFollowsTheRules()
        {
            var tuning = new DartsTuning { Throws = Launch("darts", ",\"rules\":{\"throws\":7}").DartsThrows };
            var rules = new DartsRules(tuning, () => 0.5f);
            int made = 0;
            for (int i = 0; i < 20000 && rules.Phase != DartsPhase.Over; i++)
            {
                if (rules.Throw(0.8f)) made++;
                rules.Step(0.01f, 0.5f);
            }
            Assert.AreEqual(7, made);
        }

        // Настоящие строки JSON: JsonUtility не отличает отсутствие числа от 0 без инициализатора поля.
        [TestCase("")]
        [TestCase(",\"rules\":null")]
        [TestCase(",\"rules\":{}")]
        [TestCase(",\"rules\":{\"throws\":3}")]
        [TestCase(",\"rules\":{\"reach_force\":null}")]
        [TestCase(",\"rules\":{\"reach_force\":\"abc\"}")]
        [TestCase(",\"rules\":{\"reach_force\":\"0.8\"}")]
        [TestCase(",\"rules\":{\"reach_force\":true}")]
        [TestCase(",\"rules\":{\"reach_force\":{}}")]
        [TestCase(",\"rules\":{\"reach_force\":[0.8]}")]
        [TestCase(",\"rules\":{\"reach_force\":NaN}")]
        public void WithoutANumberTheReachForceIsTheDefault(string extra)
        {
            Assert.AreEqual(0.6f, Launch("darts", extra).ReachForce);
            Assert.AreEqual(0.6f, Launch("football", extra).ReachForce);
        }

        [TestCase("0.35", 0.35f)]
        [TestCase("0.6", 0.6f)]
        [TestCase("0.72", 0.72f)]
        [TestCase("0.9", 0.9f)]
        [TestCase("0", 0.35f)]
        [TestCase("0.0", 0.35f)]
        [TestCase("-1", 0.35f)]
        [TestCase("0.34", 0.35f)]
        [TestCase("0.91", 0.9f)]
        [TestCase("1", 0.9f)]
        [TestCase("45", 0.9f)]
        public void TheReachForceIsKeptWithinItsLimits(string value, float expected)
        {
            string extra = ",\"rules\":{\"reach_force\":" + value + "}";
            Assert.AreEqual(expected, Launch("darts", extra).ReachForce);
            Assert.AreEqual(expected, Launch("football", extra).ReachForce);
        }

        [TestCase("")]
        [TestCase(",\"rules\":null")]
        [TestCase(",\"rules\":{}")]
        [TestCase(",\"rules\":{\"reach_force\":0.8}")]
        [TestCase(",\"rules\":{\"circle_hold_s\":null,\"circle_expand_s\":null}")]
        [TestCase(",\"rules\":{\"circle_hold_s\":\"abc\",\"circle_expand_s\":\"5\"}")]
        [TestCase(",\"rules\":{\"circle_hold_s\":true,\"circle_expand_s\":{}}")]
        [TestCase(",\"rules\":{\"circle_hold_s\":[2],\"circle_expand_s\":NaN}")]
        public void WithoutANumberTheCircleTimesAreTheDefaults(string extra)
        {
            var launch = Launch("darts", extra);
            Assert.AreEqual(1f, launch.CircleHoldSeconds);
            Assert.AreEqual(3f, launch.CircleExpandSeconds);
        }

        [TestCase("0", 0f, 1f)]
        [TestCase("1", 1f, 1f)]
        [TestCase("3", 3f, 3f)]
        [TestCase("2.5", 2.5f, 2.5f)]
        [TestCase("-1", 0f, 1f)]
        [TestCase("7", 5f, 7f)]
        [TestCase("45", 5f, 10f)]
        public void TheCircleTimesAreKeptWithinTheirLimits(string value, float hold, float expand)
        {
            var launch = Launch("darts", ",\"rules\":{\"circle_hold_s\":" + value + ",\"circle_expand_s\":" + value + "}");
            Assert.AreEqual(hold, launch.CircleHoldSeconds);
            Assert.AreEqual(expand, launch.CircleExpandSeconds);
        }

        [Test]
        public void ABadNumberDoesNotSpoilTheOtherOne()
        {
            var launch = Launch("darts", ",\"rules\":{\"circle_hold_s\":\"x\",\"reach_force\":0.8}");
            Assert.AreEqual(1f, launch.CircleHoldSeconds);
            Assert.AreEqual(0.8f, launch.ReachForce);
            launch = Launch("darts", ",\"rules\":{\"circle_hold_s\":0,\"reach_force\":null}");
            Assert.AreEqual(0f, launch.CircleHoldSeconds);
            Assert.AreEqual(0.6f, launch.ReachForce);
        }

        static ResultEntryData FootballEntry(int snake, int goal)
        {
            var entry = NeurotlonResult.Completed("NT07", snake + goal);
            entry.components = new ResultComponents { snake = snake, goal = goal };
            return entry;
        }

        [Test]
        public void GoalsCannotExceedTheBalls()
        {
            Assert.IsNull(NeurotlonResult.EntriesProblem(Launch("football"), new[] { FootballEntry(1, 3) }));
            StringAssert.Contains("goal_balls", NeurotlonResult.EntriesProblem(Launch("football"), new[] { FootballEntry(1, 4) }));
            var five = Launch("football", ",\"rules\":{\"goal_balls\":5}");
            Assert.IsNull(NeurotlonResult.EntriesProblem(five, new[] { FootballEntry(1, 4) }));
        }

        // Техническая победа: соперник не завершил, сеты победителя не обязаны давать большинство.
        [TestCase(2, 1)]
        [TestCase(0, 2)]
        public void ATechnicalPongWinWithAnUnfinishedSetIsAccepted(int own, int other)
        {
            var winner = NeurotlonResult.Completed("NT03", own, 1);
            winner.sets = new[] { new[] { own, other } };
            var gone = NeurotlonResult.NotCompleted("NT14", NeurotlonProtocol.NotDoneHealth);
            Assert.IsNull(NeurotlonResult.EntriesProblem(Launch("pong"), new[] { winner, gone }));
        }
    }
}
