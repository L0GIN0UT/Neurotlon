using System;
using System.IO;
using System.Reflection;
using System.Text.RegularExpressions;
using Neurotlon.Kit.Editor;
using NUnit.Framework;
using UnityEngine;
using UnityEngine.TestTools;

namespace Neurotlon.Games.Darts.Tests
{
    // Служебные экраны кита: сколько держится сообщение о неудаче, чей датчик потерян, имя без разрыва слов.
    public class NeurotlonScreenTests
    {
        GameObject root;
        string folder;

        [SetUp]
        public void SetUp()
        {
            root = new GameObject("кит");
            folder = Path.Combine(Path.GetTempPath(), "nt-screen-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(folder);
        }

        [TearDown]
        public void TearDown()
        {
            UnityEngine.Object.DestroyImmediate(root);
            Directory.Delete(folder, true);
        }

        string ResultPath { get { return Path.Combine(folder, "result.json"); } }

        NeurotlonGameDriver Driver()
        {
            return new NeurotlonGameDriver(root.AddComponent<NeurotlonGame>(),
                "{\"protocol\":1,\"session_id\":\"s\",\"discipline\":\"darts\",\"duration_s\":60,"
                + "\"participants\":[{\"code\":\"NT07\",\"display_name\":null}],\"signals\":[\"eeg\",\"emg\"],"
                + "\"bridge\":{\"host\":\"127.0.0.1\",\"port\":8765},\"result_path\":\"" + ResultPath.Replace('\\', '/') + "\"}");
        }

        [Test]
        public void AnAbortedGameWritesTheResultAtOnceAndClosesThreeSecondsLater()
        {
            var game = root.AddComponent<NeurotlonGame>();
            var driver = new NeurotlonGameDriver(game,
                "{\"protocol\":1,\"session_id\":\"s\",\"discipline\":\"darts\",\"duration_s\":60,"
                + "\"participants\":[{\"code\":\"NT07\",\"display_name\":null}],\"signals\":[\"eeg\",\"emg\"],"
                + "\"bridge\":{\"host\":\"127.0.0.1\",\"port\":8765},\"result_path\":\"" + ResultPath.Replace('\\', '/') + "\"}");
            driver.Call("Abort", "проверка");
            StringAssert.Contains("aborted", File.ReadAllText(ResultPath));
            Assert.AreEqual(NeurotlonGame.Stage.Finished, driver.Stage);
            driver.Call("TickFinished", 0.02f);
            Assert.IsFalse(game.QuitRequested, "в первом кадре игра не закрывается");
            driver.Call("TickFinished", NeurotlonGame.FailureShowSeconds - 0.1f);
            Assert.IsFalse(game.QuitRequested);
            driver.Call("TickFinished", 0.1f);
            Assert.IsTrue(game.QuitRequested);
        }

        [Test]
        public void TheLaunchFailureStaysOnScreenBeforeClosing()
        {
            var game = root.AddComponent<NeurotlonGame>();
            string keep = Environment.GetEnvironmentVariable("NEUROTLON_LAUNCH");
            Environment.SetEnvironmentVariable("NEUROTLON_LAUNCH", null);
            try
            {
                LogAssert.Expect(LogType.Error, new Regex("launch"));
                Invoke(game, "Start");
            }
            finally
            {
                Environment.SetEnvironmentVariable("NEUROTLON_LAUNCH", keep);
            }
            Assert.IsTrue(game.LaunchFailed);
            Assert.IsFalse(game.QuitRequested);
            Invoke(game, "TickLaunchFailed", NeurotlonGame.FailureShowSeconds - 0.1f);
            Assert.IsFalse(game.QuitRequested);
            Invoke(game, "TickLaunchFailed", 0.2f);
            Assert.IsTrue(game.QuitRequested);
        }

        static void Invoke(NeurotlonGame game, string method, params object[] args)
        {
            typeof(NeurotlonGame).GetMethod(method, BindingFlags.Instance | BindingFlags.NonPublic).Invoke(game, args);
        }

        [Test]
        public void TheQuitTimeDependsOnHowTheGameEnded()
        {
            Assert.IsFalse(NeurotlonGame.QuitDue(true, NeurotlonGame.FailureShowSeconds - 0.01f, 0f));
            Assert.IsTrue(NeurotlonGame.QuitDue(true, NeurotlonGame.FailureShowSeconds, 5f), "прерванная не доигрывается");
            Assert.IsFalse(NeurotlonGame.QuitDue(false, 3f, 2f));
            Assert.IsTrue(NeurotlonGame.QuitDue(false, 2f + NeurotlonGame.FinishShowSeconds, 2f));
        }

        [Test]
        public void TheLostSensorIsNamed()
        {
            var driver = Driver();
            Assert.AreEqual(NeurotlonTexts.SensorHead, driver.Call("SensorName", NeurotlonProtocol.SignalEeg));
            Assert.AreEqual(NeurotlonTexts.SensorMuscle, driver.Call("SensorName", NeurotlonProtocol.SignalEmg));
            Assert.AreEqual(NeurotlonTexts.Sensor1, driver.Call("SensorName", NeurotlonProtocol.SignalEmgLeft));
            Assert.AreEqual(NeurotlonTexts.Sensor2, driver.Call("SensorName", NeurotlonProtocol.SignalEmgRight));
        }

        [TestCase("Иван", "Иван")]
        [TestCase("Константинопольский Саша", "Константинопольский\nСаша")]
        [TestCase("Анна Мария Петрова", "Анна Мария\nПетрова")]
        [TestCase("Христорождественская", "Христорождественская")]
        public void NamesSplitBetweenWordsOnly(string name, string expected)
        {
            Assert.AreEqual(expected, NeurotlonHud.SplitWords(name));
        }

        [Test]
        public void LongLinesWrapByWords()
        {
            Assert.AreEqual("ПОБЕДА:\nКонстантинопольский\nСаша", NeurotlonHud.WrapWords("ПОБЕДА: Константинопольский Саша", 16));
            Assert.AreEqual("РЕШАЮЩИЙ МЯЧ\nСЕТ 1", NeurotlonHud.WrapWords("РЕШАЮЩИЙ МЯЧ\nСЕТ 1", 16));
        }

        // Ширина знака равна кеглю пополам: этого достаточно, чтобы проверить выбор без настоящего шрифта.
        static float Measure(string text, int size)
        {
            return text.Length * size * 0.5f;
        }

        [TestCase("Иван", 300f)]
        [TestCase("Константинопольский Саша", 300f)]
        [TestCase("Константинопольский Саша", 600f)]
        [TestCase("Христорождественская-Анна", 200f)]
        public void AFittedNameStaysInsideAndKeepsItsWords(string name, float width)
        {
            int size;
            string text = NeurotlonHud.FitName(name, width, 40, Measure, out size);
            Assert.AreEqual(name, text.Replace('\n', ' '), "слова не разорваны и не обрезаны");
            Assert.LessOrEqual(size, 40);
            foreach (string line in text.Split('\n')) Assert.LessOrEqual(Measure(line, size), width);
        }
    }
}
