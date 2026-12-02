using NUnit.Framework;

namespace Neurotlon.Games.Football.Tests
{
    // Футболу нужны только мышцы: emg или emg_left и emg_right по launch.signals, eeg не нужен.
    // Общая логика проверена в Darts.Tests.
    public class FootballReadinessTests
    {
        static NeurotlonBridge BridgeWith(string calibrated)
        {
            var bridge = new NeurotlonBridge("127.0.0.1", 0, () => 0.0);
            bridge.ApplyLine("{\"type\":\"hello\",\"protocol\":1,\"signals\":[{\"name\":\"emg_left\",\"state\":\"connected\"},{\"name\":\"emg_right\",\"state\":\"connected\"},"
                + "{\"name\":\"eeg\",\"state\":\"connected\"},{\"name\":\"emg\",\"state\":\"connected\"}],"
                + "\"features\":[\"burst\",\"emg_cycle\",\"calibration_state\"],\"calibrated\":" + calibrated + "}");
            return bridge;
        }

        static string[] Signals(string extra)
        {
            return NeurotlonLaunch.Parse("{\"protocol\":1,\"session_id\":\"s\",\"discipline\":\"football\",\"duration_s\":60,"
                + "\"participants\":[{\"code\":\"NT07\",\"display_name\":null}],\"bridge\":{\"host\":\"127.0.0.1\",\"port\":8765},"
                + "\"result_path\":\"result.json\"" + extra + "}").Signals;
        }

        const string TwoSensors = ",\"signals\":[\"emg_left\",\"emg_right\"]";

        [Test]
        public void TheOldSetNeedsOnlyTheMuscle()
        {
            CollectionAssert.AreEqual(new[] { "emg" }, Signals(""));
            CollectionAssert.AreEqual(new[] { "emg" }, Signals(",\"signals\":[\"eeg\",\"emg\"]"));
            Assert.IsEmpty(NeurotlonReadiness.Uncalibrated(BridgeWith("[\"emg\"]"), Signals("")));
        }

        [Test]
        public void TwoSensorsMustBothBeCalibrated()
        {
            Assert.IsEmpty(NeurotlonReadiness.Uncalibrated(BridgeWith("[\"emg_left\",\"emg_right\"]"), Signals(TwoSensors)));
            var missing = NeurotlonReadiness.Uncalibrated(BridgeWith("[\"emg_left\"]"), Signals(TwoSensors));
            CollectionAssert.AreEqual(new[] { "emg_right" }, missing);
        }

        [Test]
        public void WithoutCalibrationTheGameStopsWithTheLauncherHint()
        {
            CollectionAssert.AreEqual(new[] { "emg" }, NeurotlonReadiness.Uncalibrated(BridgeWith("[\"eeg\"]"), Signals("")));
            StringAssert.Contains("калибровку в лаунчере", NeurotlonReadiness.NotCalibratedReason);
        }

        [Test]
        public void ALostElectroencephalogramDoesNotPauseTheGame()
        {
            var bridge = BridgeWith("[\"emg\"]");
            bridge.ApplyLine("{\"type\":\"sensor\",\"signal\":\"eeg\",\"state\":\"disconnected\"}");
            CollectionAssert.DoesNotContain(bridge.LostSignals(Signals("")), "eeg");
        }

        // Режим одного датчика задаёт только лаунчер: signals ["emg"] в launch.json.
        [Test]
        public void TheLaunchSignalsChooseTheSensorMode()
        {
            const string single = ",\"rules\":{\"single_sensor\":true}";
            Assert.AreEqual(SensorMode.One, SensorSetup.ModeFor(Signals(",\"signals\":[\"emg\"]" + single)));
            Assert.AreEqual(SensorMode.One, SensorSetup.ModeFor(Signals(",\"signals\":[\"emg\"]")));
            Assert.AreEqual(SensorMode.Two, SensorSetup.ModeFor(Signals(TwoSensors)));
            Assert.AreEqual(SensorMode.Two, SensorSetup.ModeFor(Signals(TwoSensors + single)), "signals главнее rules");
        }
    }
}
