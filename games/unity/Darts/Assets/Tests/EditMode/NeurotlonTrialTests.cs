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

        [Test]
        public void ZeroSecondsIsAlreadyFinished()
        {
            Assert.IsTrue(new NeurotlonTrial(0f).Finished);
        }

        [Test]
        public void TimeLeftTextRoundsUp()
        {
            Assert.AreEqual("Осталось 1:00", NeurotlonTexts.TrialTimeLeft(59.2f));
            Assert.AreEqual("Осталось 0:05", NeurotlonTexts.TrialTimeLeft(4.1f));
            Assert.AreEqual("Осталось 0:00", NeurotlonTexts.TrialTimeLeft(-1f));
        }
    }
}
