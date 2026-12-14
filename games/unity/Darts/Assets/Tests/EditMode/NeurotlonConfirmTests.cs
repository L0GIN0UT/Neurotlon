using System;
using System.IO;
using Neurotlon.Kit.Editor;
using NUnit.Framework;
using UnityEngine;

namespace Neurotlon.Games.Darts.Tests
{
    // «Прервать игру?»: Enter играет дальше, Esc прерывает; двойное нажатие Esc игру не прерывает.
    public class NeurotlonConfirmTests
    {
        const float Dt = NeurotlonGameDriver.Dt;

        GameObject root;
        string folder;
        NeurotlonGameDriver driver;

        [SetUp]
        public void SetUp()
        {
            root = new GameObject("кит");
            folder = Path.Combine(Path.GetTempPath(), "nt-confirm-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(folder);
            driver = new NeurotlonGameDriver(root.AddComponent<NeurotlonGame>(),
                "{\"protocol\":1,\"session_id\":\"s\",\"discipline\":\"darts\",\"duration_s\":60,"
                + "\"participants\":[{\"code\":\"NT07\",\"display_name\":null}],\"signals\":[\"eeg\",\"emg\"],"
                + "\"bridge\":{\"host\":\"127.0.0.1\",\"port\":8765},\"result_path\":\"" + ResultPath.Replace('\\', '/') + "\"}");
            driver.Stage = NeurotlonGame.Stage.Playing;
        }

        [TearDown]
        public void TearDown()
        {
            UnityEngine.Object.DestroyImmediate(root);
            Directory.Delete(folder, true);
        }

        string ResultPath { get { return Path.Combine(folder, "result.json"); } }

        bool Press(bool escape, bool enter, float dt = Dt)
        {
            return (bool)driver.Call("HandleConfirmKeys", escape, enter, dt);
        }

        void Open()
        {
            Assert.IsFalse(Press(true, false), "открывающий кадр этапы ведут как обычно");
            Assert.AreEqual(NeurotlonGame.Stage.ConfirmAbort, driver.Stage);
        }

        [Test]
        public void TheTextNamesTheNewKeys()
        {
            Assert.AreEqual("Enter — играть дальше\nEsc — прервать", NeurotlonTexts.ConfirmAbortKeys);
        }

        [Test]
        public void EnterResumesAndTakesTheFrame()
        {
            Open();
            Press(false, false, NeurotlonGame.ConfirmGuardSeconds);
            Assert.IsTrue(Press(false, true), "этот Enter этапу не достаётся");
            Assert.AreEqual(NeurotlonGame.Stage.Playing, driver.Stage);
            Assert.IsFalse(File.Exists(ResultPath));
        }

        [Test]
        public void EscapeAborts()
        {
            Open();
            Press(false, false, NeurotlonGame.ConfirmGuardSeconds);
            Press(true, false);
            Assert.AreEqual(NeurotlonGame.Stage.Finished, driver.Stage);
            StringAssert.Contains("игра прервана оператором", File.ReadAllText(ResultPath));
        }

        [TestCase(true, false)]
        [TestCase(false, true)]
        public void KeysRightAfterOpeningDoNothing(bool escape, bool enter)
        {
            Open();
            Press(escape, enter);
            Press(escape, enter, NeurotlonGame.ConfirmGuardSeconds - 3f * Dt);
            Assert.AreEqual(NeurotlonGame.Stage.ConfirmAbort, driver.Stage);
            Assert.IsFalse(File.Exists(ResultPath));
            Press(escape, enter, 3f * Dt);
            Assert.AreNotEqual(NeurotlonGame.Stage.ConfirmAbort, driver.Stage);
        }

        void Sensor(string state)
        {
            driver.Bridge.ApplyLine("{\"type\":\"sensor\",\"signal\":\"emg\",\"state\":\"" + state + "\"}");
        }

        void LoseSensorThenOpenAndCloseTheWindow()
        {
            Sensor("disconnected");
            driver.Call("TickPlaying", Dt);
            Assert.AreEqual(NeurotlonGame.Stage.SensorLost, driver.Stage);
            Open();
            Press(false, true, NeurotlonGame.ConfirmGuardSeconds);
            Assert.AreEqual(NeurotlonGame.Stage.SensorLost, driver.Stage);
        }

        [Test]
        public void EnterOverSensorLossStillResumesTheGame()
        {
            LoseSensorThenOpenAndCloseTheWindow();
            Sensor("connected");
            driver.Call("TickLost", Dt);
            Assert.AreEqual(NeurotlonGame.Stage.Playing, driver.Stage);
        }

        [Test]
        public void EnterOverSensorLossKeepsTheThirtySecondAbort()
        {
            LoseSensorThenOpenAndCloseTheWindow();
            driver.Call("TickLost", NeurotlonGame.LostAbortSeconds);
            Assert.AreEqual(NeurotlonGame.Stage.Finished, driver.Stage);
            StringAssert.Contains("датчик не вернулся", File.ReadAllText(ResultPath));
        }

        [TestCase(false)]
        [TestCase(true)]
        public void AbortingAnUnpassedTestGivesTheSameReasonOverSensorLoss(bool sensorLost)
        {
            driver.Set("tutorial", new NeurotlonTutorial(1, i => false, null));
            driver.Stage = NeurotlonGame.Stage.Tutorial;
            if (sensorLost)
            {
                Sensor("disconnected");
                driver.Call("TickTutorial", Dt);
                Assert.AreEqual(NeurotlonGame.Stage.SensorLost, driver.Stage);
            }
            Open();
            Press(true, false, NeurotlonGame.ConfirmGuardSeconds);
            StringAssert.Contains("демо-проверка не пройдена", File.ReadAllText(ResultPath));
        }

        [Test]
        public void TheGuardStartsAgainEveryTimeTheWindowOpens()
        {
            Open();
            Press(false, true, 1f);
            Open();
            Press(true, false);
            Assert.AreEqual(NeurotlonGame.Stage.ConfirmAbort, driver.Stage);
        }
    }
}
