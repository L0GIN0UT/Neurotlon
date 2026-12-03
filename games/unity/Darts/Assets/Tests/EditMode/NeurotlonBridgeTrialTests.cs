using System;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using NUnit.Framework;
using UnityEngine;
using UnityEngine.TestTools;

namespace Neurotlon.Games.Darts.Tests
{
    // Пробу с ЭЭГ кит сообщает мосту сообщением trial; здесь вместо моста настоящий сокет. Эти же строки
    // проверяются схемой в games/tests/test_unity_kit.py.
    public class NeurotlonBridgeTrialTests
    {
        const string ExpectedTrialStartJson = "{\"type\":\"trial\",\"signal\":\"eeg\",\"event\":\"start\"}";
        const string ExpectedTrialEndJson = "{\"type\":\"trial\",\"signal\":\"eeg\",\"event\":\"end\"}";

        TcpListener listener;
        NeurotlonBridge bridge;
        TcpClient game;
        StreamReader received;

        static string Hello(string features, string extra = "")
        {
            return "{\"type\":\"hello\",\"protocol\":1,\"signals\":[{\"name\":\"eeg\",\"state\":\"connected\"}],\"features\":["
                + features + "]" + extra + "}";
        }

        void Connect()
        {
            listener = new TcpListener(IPAddress.Loopback, 0);
            listener.Start();
            bridge = new NeurotlonBridge("127.0.0.1", ((IPEndPoint)listener.LocalEndpoint).Port);
            bridge.Start();
            var accept = listener.AcceptTcpClientAsync();
            Assert.IsTrue(accept.Wait(5000), "кит не подключился");
            game = accept.Result;
            game.ReceiveTimeout = 5000;
            received = new StreamReader(game.GetStream(), new UTF8Encoding(false));
            for (int i = 0; i < 500 && !bridge.Connected; i++) Thread.Sleep(10);
            Assert.IsTrue(bridge.Connected);
        }

        [TearDown]
        public void Close()
        {
            if (bridge != null) bridge.Dispose();
            if (game != null) game.Close();
            if (listener != null) listener.Stop();
            bridge = null;
            game = null;
            listener = null;
        }

        [Test]
        public void TheTrialGoesToTheBridgeAsTwoLines()
        {
            Connect();
            bridge.ApplyLine(Hello("\"eeg_blocks\",\"eeg_trial\""));
            var trial = new NeurotlonTrial(1f, true, bridge.SendEegTrial);
            trial.Update(2f);
            Assert.AreEqual(ExpectedTrialStartJson, received.ReadLine());
            Assert.AreEqual(ExpectedTrialEndJson, received.ReadLine());
        }

        [Test]
        public void ABridgeWithoutTheFeatureGetsNothing()
        {
            Connect();
            bridge.ApplyLine(Hello("\"eeg_blocks\""));
            bridge.SendEegTrial(NeurotlonProtocol.TrialEventStart);
            bridge.ApplyLine(Hello("\"eeg_trial\""));
            bridge.SendEegTrial(NeurotlonProtocol.TrialEventEnd);
            Assert.AreEqual(ExpectedTrialEndJson, received.ReadLine(), "первым пришло только то, что отправлено с eeg_trial");
        }

        [Test]
        public void SendingWithoutALinkOnlyWarns()
        {
            bridge = new NeurotlonBridge("127.0.0.1", 1);          // Start не зовётся: связи нет
            bridge.ApplyLine(Hello("\"eeg_trial\""));
            LogAssert.Expect(LogType.Warning, new Regex("мосту не отправлено"));
            Assert.DoesNotThrow(() => bridge.SendEegTrial(NeurotlonProtocol.TrialEventStart));
        }

        [Test]
        public void TheEegTaskComesFromTheLastHelloAndIsForgottenWithTheLink()
        {
            bridge = new NeurotlonBridge("127.0.0.1", 1);
            Assert.IsNull(bridge.EegTask);
            bridge.ApplyLine(Hello("", ",\"eeg_task\":\"count\""));
            Assert.AreEqual(NeurotlonProtocol.EegTaskCount, bridge.EegTask);
            bridge.ApplyLine(Hello(""));
            Assert.IsNull(bridge.EegTask, "новый hello без поля");
            bridge.ApplyLine(Hello("", ",\"eeg_task\":\"count\""));
            bridge.ApplyLine(NeurotlonBridge.DisconnectedMarker);
            Assert.IsNull(bridge.EegTask);
        }

        [Test]
        public void TheBridgeAnswerToTheTrialIsIgnored()
        {
            bridge = new NeurotlonBridge("127.0.0.1", 1);
            bridge.ApplyLine(Hello("\"eeg_trial\""));
            bridge.ApplyLine("{\"type\":\"trial\",\"signal\":\"eeg\",\"event\":\"kept\",\"reason\":\"мало сигнала\"}");
            Assert.IsTrue(bridge.Supports(NeurotlonProtocol.FeatureEegTrial));
            Assert.AreEqual("connected", bridge.State(NeurotlonProtocol.SignalEeg));
        }

        [Test]
        public void TheEegHintFollowsTheTaskAndNamesNeitherSubtractionNorBrain()
        {
            Assert.AreEqual("Внимательно следите глазами за точкой прицела: круг сужается", NeurotlonTexts.EegHint(null));
            Assert.AreEqual(NeurotlonTexts.EegHintAttention, NeurotlonTexts.EegHint(NeurotlonProtocol.EegTaskAttention));
            Assert.AreEqual("Считайте в уме, как на калибровке: круг сужается", NeurotlonTexts.EegHint(NeurotlonProtocol.EegTaskCount));
            Assert.AreEqual("ВНИМАНИЕ", NeurotlonTexts.AttentionBar);
        }
    }
}
