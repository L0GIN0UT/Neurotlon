using NUnit.Framework;
using UnityEngine;

namespace Neurotlon.Games.Darts.Tests
{
    // Строка о плохом потоке датчика мышцы: сообщения sensor моста настоящими строками JSON (общая логика кита).
    public class NeurotlonSensorLinkTests
    {
        static readonly string[] Darts = { NeurotlonProtocol.SignalEeg, NeurotlonProtocol.SignalEmg };
        static readonly string[] Two = { NeurotlonProtocol.SignalEmgLeft, NeurotlonProtocol.SignalEmgRight };

        const string Hello = "{\"type\":\"hello\",\"protocol\":1,\"signals\":[{\"name\":\"eeg\",\"state\":\"connected\"},"
            + "{\"name\":\"emg\",\"state\":\"connected\"}]}";

        static NeurotlonBridge NewBridge()
        {
            var bridge = new NeurotlonBridge("127.0.0.1", 0, () => 0.0);
            bridge.ApplyLine(Hello);
            return bridge;
        }

        static string Sensor(string signal, string extra = "", string state = "connected")
        {
            return "{\"type\":\"sensor\",\"signal\":\"" + signal + "\",\"state\":\"" + state + "\"" + extra + "}";
        }

        static string Quality(string quality)
        {
            return ",\"quality\":\"" + quality + "\"";
        }

        [TestCase("bad")]
        [TestCase("flat")]
        [TestCase("rail")]
        public void ABadMuscleStreamShowsTheLine(string quality)
        {
            var bridge = NewBridge();
            Assert.IsNull(bridge.SensorWarning(Darts));
            bridge.ApplyLine(Sensor("emg", Quality(quality) + ",\"delivery\":0.5"));
            Assert.AreEqual("Плохой сигнал датчика мышцы: позовите волонтёра", bridge.SensorWarning(Darts));
        }

        [TestCase("")]
        [TestCase(",\"quality\":\"ok\"")]
        [TestCase(",\"quality\":\"poor\",\"delivery\":0.85")]
        public void TheLineGoesAwayWhenTheStreamIsGoodAgain(string good)
        {
            var bridge = NewBridge();
            bridge.ApplyLine(Sensor("emg", Quality("bad")));
            bridge.ApplyLine(Sensor("emg", good));
            Assert.IsNull(bridge.SensorWarning(Darts));
        }

        [TestCase("")]
        [TestCase(",\"quality\":\"ok\"")]
        [TestCase(",\"quality\":\"poor\"")]
        [TestCase(",\"quality\":\"recovering\"")]
        public void AWarningOrARecoveryAloneShowsNothing(string extra)
        {
            var bridge = NewBridge();
            bridge.ApplyLine(Sensor("emg", extra));
            Assert.IsNull(bridge.SensorWarning(Darts));
        }

        [Test]
        public void ARecoveryKeepsTheLineUntilTheStreamIsGood()
        {
            var bridge = NewBridge();
            bridge.ApplyLine(Sensor("emg", Quality("flat")));
            bridge.ApplyLine(Sensor("emg", Quality("recovering"), "disconnected"));
            Assert.AreEqual(NeurotlonTexts.MuscleSignalBad, bridge.SensorWarning(Darts));
            bridge.ApplyLine(Sensor("emg", Quality("ok")));
            Assert.IsNull(bridge.SensorWarning(Darts));
        }

        [Test]
        public void GivingUpHasItsOwnLineWhileTheBridgeRepeatsIt()
        {
            var bridge = NewBridge();
            bridge.ApplyLine(Sensor("emg", Quality("recovering") + ",\"gave_up\":true", "disconnected"));
            Assert.AreEqual("Связь с датчиком не восстановилась: позовите волонтёра", bridge.SensorWarning(Darts));
            bridge.ApplyLine(Sensor("emg", Quality("bad") + ",\"gave_up\":true"));
            Assert.AreEqual(NeurotlonTexts.MuscleLinkGaveUp, bridge.SensorWarning(Darts));
            bridge.ApplyLine(Sensor("emg", Quality("bad")));            // данные пошли: gave_up снят
            Assert.AreEqual(NeurotlonTexts.MuscleSignalBad, bridge.SensorWarning(Darts));
            bridge.ApplyLine(Sensor("emg", Quality("ok")));
            Assert.IsNull(bridge.SensorWarning(Darts));
        }

        [Test]
        public void ANewHelloAndALostBridgeForgetTheLine()
        {
            foreach (string line in new[] { Hello, NeurotlonBridge.DisconnectedMarker })
            {
                var bridge = NewBridge();
                bridge.ApplyLine(Sensor("emg", Quality("bad") + ",\"gave_up\":true"));
                bridge.ApplyLine(line);
                Assert.IsNull(bridge.SensorWarning(Darts));
            }
        }

        [Test]
        public void OnlyTheMuscleSensorsOfTheGameCount()
        {
            var bridge = NewBridge();
            bridge.ApplyLine(Sensor("eeg", Quality("bad") + ",\"gave_up\":true"));
            bridge.ApplyLine(Sensor("emg_left", Quality("bad")));
            Assert.IsNull(bridge.SensorWarning(Darts));
            Assert.AreEqual(NeurotlonTexts.MuscleSignalBad, bridge.SensorWarning(Two));
            bridge.ApplyLine(Sensor("emg_right", Quality("rail")));
            bridge.ApplyLine(Sensor("emg_left", Quality("ok")));
            Assert.AreEqual(NeurotlonTexts.MuscleSignalBad, bridge.SensorWarning(Two), "второй датчик всё ещё плох");
        }

        [Test]
        public void ABadStreamDoesNotCountAsALostSensor()
        {
            var bridge = NewBridge();
            bridge.ApplyLine(Sensor("emg", Quality("bad")));
            Assert.AreEqual("connected", bridge.State("emg"));
            Assert.IsNull(bridge.Reading("emg"));
        }

        [Test]
        public void TheOptionalFieldsOfSensorAreRead()
        {
            var full = JsonUtility.FromJson<SensorMessage>(Sensor("emg", Quality("poor") + ",\"delivery\":0.85,\"gave_up\":true"));
            Assert.AreEqual("poor", full.quality);
            Assert.AreEqual(0.85f, full.delivery);
            Assert.IsTrue(full.gave_up);
            var plain = JsonUtility.FromJson<SensorMessage>(Sensor("emg"));
            Assert.IsTrue(string.IsNullOrEmpty(plain.quality));
            Assert.IsTrue(float.IsNaN(plain.delivery));
            Assert.IsFalse(plain.gave_up);
        }

        [Test]
        public void TheElectrodesMessageIsIgnored()
        {
            var bridge = NewBridge();
            bridge.ApplyLine(Sensor("emg", Quality("bad")));
            bridge.ApplyLine("{\"type\":\"" + NeurotlonProtocol.MessageElectrodes + "\",\"signal\":\"eeg\",\"items\":["
                + "{\"name\":\"O1\",\"quality\":\"good\"},{\"name\":\"O2\",\"quality\":\"bad\",\"reason\":\"mains\"}]}");
            Assert.AreEqual("connected", bridge.State("eeg"));
            Assert.AreEqual(NeurotlonTexts.MuscleSignalBad, bridge.SensorWarning(Darts));
        }
    }
}
