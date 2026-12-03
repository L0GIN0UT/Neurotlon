using System.Collections.Generic;
using NUnit.Framework;

namespace Neurotlon.Games.Darts.Tests
{
    public class NeurotlonTrialTests
    {
        [Test]
        public void LastsGivenSecondsAndThenFinishes()
        {
            var trial = new NeurotlonTrial(NeurotlonGame.TrialSeconds);
            Assert.AreEqual(60f, trial.TimeLeft);
            trial.Update(59f);
            Assert.IsFalse(trial.Finished);
            trial.Update(2f);
            Assert.IsTrue(trial.Finished);
            Assert.AreEqual(0f, trial.TimeLeft);
        }

        [Test]
        public void TimeDoesNotRunWithoutUpdates()
        {
            var trial = new NeurotlonTrial(10f);
            trial.Update(0f);
            trial.Update(-5f);
            Assert.AreEqual(10f, trial.TimeLeft);
        }

        [Test]
        public void VolunteerEndsEarly()
        {
            var trial = new NeurotlonTrial(60f);
            trial.Update(3f);
            trial.End();
            Assert.IsTrue(trial.Finished);
        }

        [Test]
        public void SecondsComeFromServiceArgument()
        {
            Assert.AreEqual(5f, NeurotlonTrial.SecondsFromArgs(new[] { "game.exe", "--trial-seconds", "5" }, 60f));
            Assert.AreEqual(0f, NeurotlonTrial.SecondsFromArgs(new[] { "--trial-seconds", "-3" }, 60f));
            Assert.AreEqual(60f, NeurotlonTrial.SecondsFromArgs(new[] { "game.exe" }, 60f));
            Assert.AreEqual(60f, NeurotlonTrial.SecondsFromArgs(new[] { "--trial-seconds", "abc" }, 60f));
            Assert.AreEqual(60f, NeurotlonTrial.SecondsFromArgs(new[] { "--trial-seconds" }, 60f));
        }

        static NeurotlonTrial Eeg(float seconds, List<string> sent)
        {
            return new NeurotlonTrial(seconds, true, sent.Add);
        }

        [Test]
        public void WithEegTheVolunteerCannotEndBeforeThirtySeconds()
        {
            var sent = new List<string>();
            var trial = Eeg(60f, sent);
            trial.Update(29.5f);
            Assert.AreEqual(0.5f, trial.EndWaitLeft, 1e-4f);
            Assert.IsFalse(trial.End());
            Assert.IsFalse(trial.Finished);
            Assert.AreEqual(30.5f, trial.TimeLeft, 1e-4f);
            trial.Update(0.5f);
            Assert.AreEqual(0f, trial.EndWaitLeft);
            Assert.IsTrue(trial.End());
            Assert.IsTrue(trial.Finished);
            CollectionAssert.AreEqual(new[] { "start", "end" }, sent);
        }

        [Test]
        public void AShortEegTrialLastsWhole()
        {
            var sent = new List<string>();
            var trial = Eeg(20f, sent);
            trial.Update(19f);
            Assert.AreEqual(1f, trial.EndWaitLeft, 1e-4f);
            Assert.IsFalse(trial.End());
            trial.Update(2f);
            Assert.IsTrue(trial.Finished);
            CollectionAssert.AreEqual(new[] { "start", "end" }, sent);
        }

        [Test]
        public void WithoutEegTheTrialEndsAtOnceAndReportsNothing()
        {
            var sent = new List<string>();
            var trial = new NeurotlonTrial(60f, false, sent.Add);
            Assert.AreEqual(0f, trial.EndWaitLeft);
            Assert.IsTrue(trial.End());
            CollectionAssert.IsEmpty(sent);
        }

        // Пауза (потерян датчик) и прерывание: Update и End не зовут, значит end не уходит.
        [Test]
        public void TheEndIsReportedOnceAndOnlyWhenTheTrialReallyEnds()
        {
            var sent = new List<string>();
            var trial = Eeg(40f, sent);
            trial.Update(10f);
            trial.Update(0f);
            CollectionAssert.AreEqual(new[] { "start" }, sent);
            trial.Update(30f);
            trial.Update(1f);
            trial.End();
            CollectionAssert.AreEqual(new[] { "start", "end" }, sent);
        }

        [Test]
        public void AZeroLengthEegTrialReportsNothing()
        {
            var sent = new List<string>();
            var trial = Eeg(0f, sent);
            trial.Update(1f);
            trial.End();
            CollectionAssert.IsEmpty(sent);
        }

        [Test]
        public void TheBannerCountsDownUntilTheTrialMayBeEnded()
        {
            Assert.AreEqual("осталось 55 с · Закончить можно через 25 с", NeurotlonTexts.TrialLine(55f, false, 24.2f));
            Assert.AreEqual("Очки не идут · осталось 55 с · Закончить можно через 25 с", NeurotlonTexts.TrialLine(55f, true, 25f));
            Assert.AreEqual("осталось 30 с · Enter: начать игру", NeurotlonTexts.TrialLine(30f, false, 0f));
        }

        [Test]
        public void ZeroSecondsIsAlreadyFinished()
        {
            Assert.IsTrue(new NeurotlonTrial(0f).Finished);
        }

        [Test]
        public void TimeLeftTextRoundsUp()
        {
            Assert.AreEqual("осталось 60 с", NeurotlonTexts.TrialTimeLeft(59.2f));
            Assert.AreEqual("осталось 5 с", NeurotlonTexts.TrialTimeLeft(4.1f));
            Assert.AreEqual("осталось 0 с", NeurotlonTexts.TrialTimeLeft(-1f));
            Assert.AreEqual("осталось 5 с · Enter: начать игру", NeurotlonTexts.TrialLine(5f, false));
            Assert.AreEqual("Очки не идут · осталось 5 с · Enter: начать игру", NeurotlonTexts.TrialLine(5f, true));
            StringAssert.StartsWith("ТРЕНИРОВКА", NeurotlonTexts.TrialTitle);
        }

        [Test]
        public void AGameWithATimeLimitHasBothFuses()
        {
            Assert.AreEqual(NeurotlonGame.Fuse.None, NeurotlonGame.FuseFor(true, true, 359f, 60f));
            Assert.AreEqual(NeurotlonGame.Fuse.PrepTooLong, NeurotlonGame.FuseFor(true, true, 361f, 60f));
            Assert.AreEqual(NeurotlonGame.Fuse.None, NeurotlonGame.FuseFor(true, false, 465f, 60f));
            Assert.AreEqual(NeurotlonGame.Fuse.TimeIsUp, NeurotlonGame.FuseFor(true, false, 466f, 60f));
        }

        // Понг: ни лимита подготовки, ни предохранителя после duration_s.
        [Test]
        public void AGameWithoutATimeLimitIsNeverCutByTime()
        {
            foreach (bool preparing in new[] { true, false })
                Assert.AreEqual(NeurotlonGame.Fuse.None, NeurotlonGame.FuseFor(false, preparing, 100000f, 10f));
        }

        // Конец игры: сначала доигрывание без надписи, потом надпись, потом выход.
        [Test]
        public void TheEndIsPlayedOutBeforeTheMessageAndTheExit()
        {
            Assert.AreEqual(NeurotlonGame.EndStage.Outro, NeurotlonGame.EndStageAt(2.7f, 2.8f));
            Assert.AreEqual(NeurotlonGame.EndStage.Message, NeurotlonGame.EndStageAt(2.9f, 2.8f));
            Assert.AreEqual(NeurotlonGame.EndStage.Quit, NeurotlonGame.EndStageAt(2.8f + NeurotlonGame.FinishShowSeconds, 2.8f));
            Assert.AreEqual(NeurotlonGame.EndStage.Message, NeurotlonGame.EndStageAt(0f, 0f), "без доигрывания всё как раньше");
        }
    }
}
