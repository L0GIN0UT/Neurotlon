using System;
using Neurotlon.Kit.Editor;
using NUnit.Framework;
using UnityEngine;

namespace Neurotlon.Games.Football.Tests
{
    // Рывки манекена: ход остаётся функцией времени при заданном зерне, скорость непрерывна, ворота проходимы.
    public class FootballKeeperMotionTests
    {
        const float Dt = 1f / 240f;
        const float Horizon = 120f;
        static readonly int[] Seeds = { 0, 1, 7, 12345, -98765, int.MaxValue };

        FootballTuning tuning;

        [SetUp]
        public void SetUp()
        {
            tuning = new FootballTuning();
        }

        // Самый быстрый и частый вариант из разрешённых настройками.
        static FootballTuning Fastest(float ramp)
        {
            var t = new FootballTuning();
            t.KeeperBurstSpeedMin = t.KeeperBurstSpeedMax;
            t.KeeperBurstHoldMin = t.KeeperBurstHoldMax;
            t.KeeperBurstPauseMax = t.KeeperBurstPauseMin;
            t.KeeperBurstRampMin = t.KeeperBurstRampMax = ramp;
            return t;
        }

        [Test]
        public void TheSettingsStayInTheAllowedRanges()
        {
            Assert.AreEqual(0.75f, tuning.KeeperSpeed);
            Assert.AreEqual(2f, tuning.KeeperBurstSpeedMin);
            Assert.AreEqual(3f, tuning.KeeperBurstSpeedMax);
            Assert.AreEqual(0.3f, tuning.KeeperBurstHoldMin);
            Assert.AreEqual(0.8f, tuning.KeeperBurstHoldMax);
            Assert.AreEqual(0.8f, tuning.KeeperBurstPauseMin);
            Assert.AreEqual(2f, tuning.KeeperBurstPauseMax);
            Assert.AreEqual(1.5f, tuning.KeeperFirstBurstBy);
            Assert.AreEqual(0.08f, tuning.KeeperBurstRampMin);
            Assert.AreEqual(0.15f, tuning.KeeperBurstRampMax);
        }

        [Test]
        public void TheSpeedStaysBoundedAndChangesSmoothly()
        {
            float low = tuning.KeeperSpeed, high = tuning.KeeperSpeed * tuning.KeeperBurstSpeedMax;
            // наибольшее ускорение сглаженного разгона: 1,5 · прибавка скорости / время разгона
            float acceleration = 1.5f * (high - low) / tuning.KeeperBurstRampMin;
            foreach (int seed in Seeds)
            {
                var motion = new KeeperMotion(tuning, seed);
                float previous = motion.SpeedAt(0f), fastest = 0f;
                for (float s = Dt; s < Horizon; s += Dt)
                {
                    float speed = motion.SpeedAt(s);
                    Assert.GreaterOrEqual(speed, low - 1e-5f);
                    Assert.LessOrEqual(speed, high + 1e-5f);
                    Assert.LessOrEqual(Math.Abs(speed - previous), acceleration * Dt * 1.02f, "скачок скорости в " + s);
                    fastest = Math.Max(fastest, speed);
                    previous = speed;
                }
                Assert.Greater(fastest, low * tuning.KeeperBurstSpeedMin - 1e-3f, "рывки были");
            }
        }

        // Положение: в пределах штанги и движется ровно с той скоростью, которую называет SpeedAt (кроме разворотов у краёв).
        [Test]
        public void TheOffsetMovesAtThatSpeedWithinTheRail()
        {
            float amplitude = tuning.EffectiveKeeperAmplitude;
            foreach (int seed in Seeds)
            {
                var motion = new KeeperMotion(tuning, seed);
                float previous = motion.OffsetAt(0f);
                for (float s = Dt; s < Horizon; s += Dt)
                {
                    float offset = motion.OffsetAt(s);
                    Assert.LessOrEqual(Math.Abs(offset), amplitude + 1e-4f);
                    float moved = Math.Abs(offset - previous) / Dt, speed = motion.SpeedAt(s - Dt * 0.5f);
                    Assert.LessOrEqual(moved, speed + 0.02f);
                    if (Math.Abs(offset) < amplitude - 0.02f) Assert.AreEqual(speed, moved, 0.02f, "время " + s);
                    previous = offset;
                }
            }
        }

        [Test]
        public void TheSameSeedRepeatsAndAnotherSeedDiffers()
        {
            var first = new KeeperMotion(tuning, 42);
            var again = new KeeperMotion(tuning, 42);
            var other = new KeeperMotion(tuning, 43);
            float late = again.OffsetAt(80f);                                  // порядок запросов не важен
            float difference = 0f;
            for (float s = 0f; s <= 80f; s += 0.05f)
            {
                Assert.AreEqual(first.OffsetAt(s), again.OffsetAt(s));
                difference = Math.Max(difference, Math.Abs(first.OffsetAt(s) - other.OffsetAt(s)));
            }
            Assert.AreEqual(late, first.OffsetAt(80f));
            Assert.Greater(difference, 0.5f);
        }

        [Test]
        public void TheScheduleIsWithinTheSettings()
        {
            foreach (int seed in Seeds)
            {
                var bursts = new KeeperMotion(tuning, seed).BurstsUntil(600f);
                Assert.Greater(bursts.Count, 150);
                Assert.LessOrEqual(bursts[0].Start, tuning.KeeperFirstBurstBy + 1e-3f, "первый рывок");
                float end = 0f;
                foreach (var b in bursts)
                {
                    Assert.That(b.Start - end, Is.InRange(tuning.KeeperBurstPauseMin - 1e-3f, tuning.KeeperBurstPauseMax + 1e-3f));
                    Assert.That(b.Multiplier, Is.InRange(tuning.KeeperBurstSpeedMin, tuning.KeeperBurstSpeedMax));
                    Assert.That(b.Hold, Is.InRange(tuning.KeeperBurstHoldMin, tuning.KeeperBurstHoldMax));
                    Assert.That(b.RampUp, Is.InRange(tuning.KeeperBurstRampMin, tuning.KeeperBurstRampMax));
                    Assert.That(b.RampDown, Is.InRange(tuning.KeeperBurstRampMin, tuning.KeeperBurstRampMax));
                    end = b.End;
                }
            }
        }

        [Test]
        public void TheFirstBurstOfTheGateComesSoon()
        {
            for (int session = 0; session < 500; session++)
            {
                var motion = new KeeperMotion(tuning, KeeperMotion.SeedFrom("session-" + session));
                Assert.IsNotEmpty(motion.BurstsUntil(tuning.KeeperFirstBurstBy), "сессия " + session);
            }
        }

        [Test]
        public void WithoutASeedTheSpeedIsConstant()
        {
            var motion = new KeeperMotion(tuning);
            Assert.IsEmpty(motion.BurstsUntil(Horizon));
            for (float s = 0f; s < Horizon; s += 0.1f)
            {
                Assert.AreEqual(tuning.KeeperSpeed, motion.SpeedAt(s));
                Assert.AreEqual(KeeperPath.OffsetAt(s, tuning.EffectiveKeeperAmplitude, tuning.KeeperSpeed), motion.OffsetAt(s), 1e-4f);
            }
        }

        [Test]
        public void TheSeedOfASessionDoesNotDependOnTheRun()
        {
            Assert.AreEqual(unchecked((int)0xE40C292Cu), KeeperMotion.SeedFrom("a"));          // FNV-1a
            Assert.AreNotEqual(KeeperMotion.SeedFrom("session-1"), KeeperMotion.SeedFrom("session-2"));
        }

        // Удар посчитан наперёд; элемент, идущий по кадрам, видит то же: забитый мяч манекена не касается, отбитый касается.
        [Test]
        public void ThePlannedShotAgreesWithTheKeeperDuringTheFlight()
        {
            const float step = 0.001f;
            int goals = 0, saves = 0;
            for (int i = 0; i < 80; i++)
            {
                var motion = new KeeperMotion(tuning, i);
                var gates = new GatesElement(tuning, motion);
                float force = i % 2 == 0 ? tuning.MinForce : 1f;
                gates.Step(1.5f + i * 0.13f, default(Muscles), null);
                gates.Step(step, default(Muscles), force);
                float struck = gates.Clock;
                Shot shot = gates.LastShot;
                Assert.AreEqual(Shot.Plan(tuning, force, struck, new KeeperMotion(tuning, i)).Outcome, shot.Outcome);
                KeeperContact contact;
                while (gates.Phase == GatesElement.PhaseKind.Flying)
                {
                    gates.Step(step, default(Muscles), null);
                    float travelled = shot.Speed * (gates.Clock - struck);
                    if (travelled > shot.Distance - 0.02f) continue;
                    bool touched = KeeperShape.Touches(tuning, -gates.KeeperOffset, shot.HeightAt(tuning, travelled),
                        travelled - tuning.KeeperPlaneDistance, out contact);
                    Assert.IsFalse(touched && contact.Depth > 0.02f, "мяч внутри щита раньше удара о него, удар " + i);
                }
                if (shot.Outcome == ShotOutcome.Goal) { goals++; continue; }
                saves++;
                Assert.IsTrue(KeeperShape.Touches(tuning, -motion.OffsetAt(struck + shot.Duration),
                    shot.HeightAt(tuning, shot.Distance), shot.Distance - tuning.KeeperPlaneDistance, out contact), "удар " + i);
            }
            Assert.Greater(goals, 0);
            Assert.Greater(saves, 0);
        }

        // Подсказка идёт по текущему положению: при самом быстром ходе красное не мигает.
        [Test]
        public void TheRedArrowsDoNotFlickerAtTheFastestSpeed()
        {
            var t = Fastest(tuning.KeeperBurstRampMin);
            var motion = new KeeperMotion(t, 5);
            bool blocked = FootballAim.Blocked(t, motion.OffsetAt(0f));
            float since = 0f;
            int changes = 0;
            for (float s = 1f / 60f; s < 60f; s += 1f / 60f)
            {
                bool now = FootballAim.Blocked(t, motion.OffsetAt(s));
                if (now == blocked) continue;
                if (changes > 0) Assert.Greater(s - since, 0.15f, "время " + s);
                blocked = now;
                since = s;
                changes++;
            }
            Assert.Greater(changes, 10);
        }

        // --- проходимость ---

        // «Идеальный» ударяющий: видит, где манекен, куда и с какой скоростью идёт, считает, что так и будет дальше
        // (будущих рывков не знает), и бьёт в первый же момент, когда гол получается с запасом 0,1 м хода в обе стороны.
        // С какого момента он готов бить, случайно.
        static bool IdealStrikeScores(FootballTuning t, KeeperMotion motion, float ready, float force)
        {
            const float margin = 0.1f;
            float a = t.EffectiveKeeperAmplitude;
            for (float now = ready; now < ready + 15f; now += 1f / 60f)
            {
                float offset = motion.OffsetAt(now), speed = motion.SpeedAt(now);
                bool right = motion.OffsetAt(now + 0.001f) > offset;
                float way = right ? offset : 2f * a - offset;                    // пройдено от середины по кругу 4a
                bool clear = true;
                foreach (float shift in new[] { 0f, -margin, margin })
                {
                    float from = way + shift + 4f * a;
                    clear &= Shot.Plan(t, force, s => KeeperPath.OffsetAt(from + speed * s, a, 1f)).Outcome == ShotOutcome.Goal;
                    if (!clear) break;
                }
                if (clear) return Shot.Plan(t, force, now, motion).Outcome == ShotOutcome.Goal;
            }
            return false;
        }

        static float GoalShare(FootballTuning t, float force, bool bursting)
        {
            const int tries = 400;
            var random = new System.Random(1);
            int goals = 0;
            for (int seed = 0; seed < tries; seed++)
            {
                var motion = new KeeperMotion(t, bursting ? KeeperMotion.SeedFrom("session-" + seed) : (int?)null);
                if (IdealStrikeScores(t, motion, (float)random.NextDouble() * 30f, force)) goals++;
            }
            return goals / (float)tries;
        }

        [TestCase(0.08f)]
        [TestCase(0.15f)]
        public void TheGatesStayPassableAtTheFastestSettings(float ramp)
        {
            var t = Fastest(ramp);
            foreach (float force in new[] { t.MinForce, 0.7f, 0.85f, 1f })
            {
                float share = GoalShare(t, force, true);
                Debug.Log("Доля голов, самый быстрый вариант, разгон " + ramp + " с, сила " + force + ": " + share);
                Assert.GreaterOrEqual(share, 0.6f, "сила " + force);
            }
        }

        [Test]
        public void TheGatesArePassableWithTheDefaultSettings()
        {
            foreach (float force in new[] { tuning.MinForce, 0.7f, 0.85f, 1f })
            {
                float share = GoalShare(tuning, force, true);
                float calm = GoalShare(tuning, force, false);
                Debug.Log("Доля голов, обычные настройки, сила " + force + ": " + share + ", без рывков: " + calm);
                Assert.GreaterOrEqual(share, 0.6f, "сила " + force);
                Assert.AreEqual(1f, calm, 1e-5f, "без рывков расчёт идеального точен");
            }
        }

        // --- где рывки есть, а где нет ---

        [Test]
        public void OnlyTheRealGameHasBursts()
        {
            var root = new GameObject("футбол");
            try
            {
                var driver = new NeurotlonGameDriver(root.AddComponent<FootballGame>(),
                    "{\"protocol\":1,\"session_id\":\"s\",\"discipline\":\"football\",\"duration_s\":600,"
                    + "\"participants\":[{\"code\":\"NT07\",\"display_name\":null}],\"bridge\":{\"host\":\"127.0.0.1\",\"port\":8765},"
                    + "\"result_path\":\"result.json\",\"signals\":[\"emg\"]}");
                driver.BeginTutorial();
                for (int step = 0; step < FootballTutorial.Steps.Length; step++)
                {
                    Assert.IsFalse(driver.Get<FootballRules>("rules").Keeper.Bursting, "обучение, шаг " + step);
                    driver.StartStep();
                    driver.CompleteStep();
                    driver.Run(NeurotlonTutorial.DoneShowSeconds + 0.1f);
                }
                driver.Call("OnTrialStart");
                Assert.IsFalse(driver.Get<FootballRules>("rules").Keeper.Bursting, "тренировка");
                driver.Call("OnTrialEnd");
                driver.Stage = NeurotlonGame.Stage.Countdown;
                driver.Run(NeurotlonGame.CountdownSeconds + 0.1f);
                var keeper = driver.Get<FootballRules>("rules").Keeper;
                Assert.IsTrue(keeper.Bursting, "зачёт");
                Assert.AreEqual(new KeeperMotion(tuning, KeeperMotion.SeedFrom("s")).OffsetAt(50f), keeper.OffsetAt(50f));
            }
            finally
            {
                UnityEngine.Object.DestroyImmediate(root);
            }
        }
    }
}
