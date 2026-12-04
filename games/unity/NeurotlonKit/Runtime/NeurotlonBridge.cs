using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using UnityEngine;

namespace Neurotlon
{
    // Сообщения протокола моста (shared/bridge-protocol.md). Поля — как в схеме.
    [Serializable]
    public class BridgeEnvelope
    {
        public string type;
    }

    [Serializable]
    public class HelloSignal
    {
        public string name;
        public string state;
    }

    [Serializable]
    public class HelloMessage
    {
        public string type;
        public int protocol;
        public HelloSignal[] signals;
        public string[] features;
        public string eeg_method;
        public string eeg_task;
        public string[] calibrated;
        public string[] focused;
    }

    [Serializable]
    public class ReadingData
    {
        public float value;
        public bool valid;
        public string reason;
    }

    // JsonUtility не читает словари, поэтому четыре известных сигнала — отдельные поля.
    // Сигнала нет в сообщении, если valid == false и reason пустой.
    [Serializable]
    public class SampleSignals
    {
        public ReadingData eeg;
        public ReadingData emg;
        public ReadingData emg_left;
        public ReadingData emg_right;
    }

    [Serializable]
    public class SampleMessage
    {
        public string type;
        public long t_ms;
        public SampleSignals signals;
    }

    [Serializable]
    public class SensorMessage
    {
        public string type;
        public string signal;
        public string state;
        public int battery;
        public string quality; // null или пусто: замечаний нет
        public float delivery = float.NaN; // NaN: не передано
        public bool gave_up;
    }

    [Serializable]
    public class BurstMessage
    {
        public string type;
        public string signal;
        public long t_ms;
        public int seq;
        public float rise;
    }

    [Serializable]
    public class StrikeMessage
    {
        public string type;
        public string signal;
        public long t_ms;
        public int seq;
        public float force;
    }

    // Последнее значение сигнала. Использовать можно, только если Valid.
    public struct SignalReading
    {
        public float Value;
        public bool Valid;
        public string Reason;
    }

    // Событие резкого сокращения в очереди игры.
    struct QueuedBurst
    {
        public int Seq;
        public double ReceivedAt;
    }

    // Сила сокращения из сообщения strike; seq тот же, что у его burst.
    struct StoredStrike
    {
        public int Seq;
        public float Force;
    }

    // Клиент BCI-моста: TCP + NDJSON в фоновом потоке, разбор — в главном (Pump). Игра шлёт мосту только trial.
    // Вызывайте Pump() каждый кадр (NeurotlonGame делает это сам).
    public class NeurotlonBridge : IDisposable
    {
        public const float StaleSeconds = 0.5f;
        public const float ReconnectSeconds = 1f;
        public const int MaxLineBytes = 64 * 1024;
        public const int MaxBursts = 8;
        public const int SendTimeoutMs = 200;     // отправка не задерживает кадр дольше
        const int MaxQueued = 2000;
        const string ConnectedMarker = "\u0001connected";
        // Служебная строка очереди «связь оборвалась»; ApplyLine понимает её так же, как строки моста.
        public const string DisconnectedMarker = "\u0001disconnected";

        readonly string host;
        readonly int port;
        readonly ConcurrentQueue<string> lines = new ConcurrentQueue<string>();
        readonly object sendLock = new object();
        readonly Func<double> clock;
        readonly Dictionary<string, SignalReading> readings = new Dictionary<string, SignalReading>();
        readonly Dictionary<string, double> receivedAt = new Dictionary<string, double>();
        readonly Dictionary<string, string> states = new Dictionary<string, string>();
        readonly NeurotlonSensorLink link = new NeurotlonSensorLink();
        readonly Dictionary<string, Queue<QueuedBurst>> bursts = new Dictionary<string, Queue<QueuedBurst>>();
        readonly Dictionary<string, int> lastBurstSeq = new Dictionary<string, int>();
        readonly Dictionary<string, long> lastBurstTime = new Dictionary<string, long>();
        readonly Dictionary<string, Queue<StoredStrike>> strikes = new Dictionary<string, Queue<StoredStrike>>();
        readonly Dictionary<string, int> lastStrikeSeq = new Dictionary<string, int>();
        int burstGeneration;
        string[] features = new string[0];
        string eegMethod;
        string eegTask;
        string[] calibrated = new string[0];
        TcpClient client;
        Thread thread;
        volatile bool stopping;
        volatile bool connected;

        public NeurotlonBridge(string host, int port) : this(host, port, null)
        {
        }

        // clock — секунды монотонного времени; в тестах подменяется, чтобы не ждать по-настоящему.
        public NeurotlonBridge(string host, int port, Func<double> clock)
        {
            this.host = host;
            this.port = port;
            if (clock == null)
            {
                var watch = Stopwatch.StartNew();
                clock = () => watch.Elapsed.TotalSeconds;
            }
            this.clock = clock;
        }

        public bool Connected { get { return connected; } }

        double Now { get { return clock(); } }

        // Секунды по часам клиента (те же, по которым устаревают данные): чтобы заметить перерыв в опросе.
        public double ClockSeconds { get { return clock(); } }

        // Мост объявил функцию в hello.features; у старого моста (нет поля) всегда false.
        public bool Supports(string feature)
        {
            return Array.IndexOf(features, feature) >= 0;
        }

        // Мост присылает событие burst: игра запускает бросок или удар по нему, а не по уровню сигнала.
        public bool BurstSupported { get { return Supports(NeurotlonProtocol.FeatureBurst); } }

        // Мост присылает силу сокращения сообщением strike после burst с тем же seq.
        public bool StrikeSupported { get { return Supports(NeurotlonProtocol.FeatureStrike); } }

        // Растёт при каждом hello и обрыве связи: seq событий начинается заново, ждать strike прежнего burst незачем.
        public int BurstGeneration { get { return burstGeneration; } }

        // Метод ЭЭГ из hello (emotions / alpha), только для отладки; null, если мост не сообщил.
        public string EegMethod { get { return eegMethod; } }

        // Задача шкалы ЭЭГ из hello.eeg_task (attention / count); null, если мост не сообщил.
        public string EegTask { get { return eegTask; } }

        // Шкала сигнала готова по hello.calibrated; у старого моста (нет calibration_state) всегда false.
        // Эмулируемый сигнал здесь не числится: его состояние датчика emulated.
        public bool Calibrated(string signal)
        {
            return Supports(NeurotlonProtocol.FeatureCalibrationState)
                && Array.IndexOf(calibrated, signal) >= 0;
        }

        public void Start()
        {
            if (thread != null) return;
            thread = new Thread(Run) { IsBackground = true, Name = "neurotlon-bridge" };
            thread.Start();
        }

        // Разобрать пришедшие строки. Только из главного потока.
        public void Pump()
        {
            string line;
            while (lines.TryDequeue(out line)) ApplyLine(line);
        }

        // Разобрать одну строку (сообщение моста или служебный маркер). Pump зовёт её для каждой строки очереди;
        // тесты подают JSON напрямую, без сокета.
        public void ApplyLine(string line)
        {
            if (line == ConnectedMarker) return;
            if (line == DisconnectedMarker)
            {
                readings.Clear();
                receivedAt.Clear();
                states.Clear();
                link.Clear();
                features = new string[0];
                eegMethod = null;
                eegTask = null;
                calibrated = new string[0];
                ClearBursts();
                return;
            }
            Apply(line);
        }

        // --- чтение состояния ---

        public SignalReading? Reading(string signal)
        {
            SignalReading reading;
            double at;
            if (!readings.TryGetValue(signal, out reading) || !receivedAt.TryGetValue(signal, out at))
            {
                return null;
            }
            if (Now - at > StaleSeconds)
            {
                return new SignalReading { Value = 0f, Valid = false, Reason = NeurotlonProtocol.InvalidStale };
            }
            return reading;
        }

        // Значение 0..1 или null: артефакт, нет контакта, данные старше 500 мс, нет связи.
        public float? Value(string signal)
        {
            var reading = Reading(signal);
            if (reading == null || !reading.Value.Valid) return null;
            return reading.Value.Value;
        }

        // Строка игроку о датчиках мышцы из signals по качеству их потока (sensor.quality, gave_up) или null.
        public string SensorWarning(string[] signals)
        {
            return link.Warning(signals);
        }

        public string State(string signal)
        {
            string state;
            return states.TryGetValue(signal, out state) ? state : null;
        }

        // Забрать ОДНО свежее необработанное событие burst сигнала. Событие старше StaleSeconds по времени
        // получения устарело и выбрасывается.
        public bool TryTakeBurst(string signal)
        {
            int seq;
            return TryTakeBurst(signal, out seq);
        }

        // То же и номер взятого события: по нему StrikeForce отдаёт силу.
        public bool TryTakeBurst(string signal, out int seq)
        {
            seq = 0;
            Queue<QueuedBurst> queue;
            if (!bursts.TryGetValue(signal, out queue)) return false;
            while (queue.Count > 0 && Now - queue.Peek().ReceivedAt > StaleSeconds) queue.Dequeue();
            if (queue.Count == 0) return false;
            seq = queue.Dequeue().Seq;
            return true;
        }

        // Сила 0..1 сокращения с номером seq или null, пока strike не пришёл.
        public float? StrikeForce(string signal, int seq)
        {
            Queue<StoredStrike> queue;
            if (!strikes.TryGetValue(signal, out queue)) return null;
            foreach (var strike in queue)
            {
                if (strike.Seq == seq) return strike.Force;
            }
            return null;
        }

        // Выбросить накопленные события сигнала: игра зовёт каждый кадр, пока не готова к броску или удару.
        public void DiscardBursts(string signal)
        {
            Queue<QueuedBurst> queue;
            if (bursts.TryGetValue(signal, out queue)) queue.Clear();
        }

        // Связь есть и пришли состояния всех нужных датчиков (сообщение hello).
        public bool IsReady(string[] signals)
        {
            if (!connected) return false;
            foreach (var name in signals)
            {
                if (State(name) == null) return false;
            }
            return true;
        }

        // Сигналы, которых нет: мост не отвечает, датчик отключён или данные устарели.
        public List<string> LostSignals(string[] signals)
        {
            var lost = new List<string>();
            foreach (var name in signals)
            {
                var reading = Reading(name);
                bool staleOrGone = reading != null && !reading.Value.Valid
                    && (reading.Value.Reason == NeurotlonProtocol.InvalidDisconnected
                        || reading.Value.Reason == NeurotlonProtocol.InvalidStale);
                if (!connected || State(name) == NeurotlonProtocol.SensorStateDisconnected || staleOrGone)
                {
                    lost.Add(name);
                }
            }
            return lost;
        }

        // --- отправка ---

        // Строка сообщения trial без перевода строки (shared/bridge-protocol.schema.json, Trial).
        public static string EegTrialJson(string trialEvent)
        {
            return "{\"type\":\"" + NeurotlonProtocol.MessageTrial + "\",\"signal\":\"" + NeurotlonProtocol.SignalEeg
                + "\",\"event\":\"" + trialEvent + "\"}";
        }

        // Начало или конец пробы (TrialEventStart / TrialEventEnd). Мост без eeg_trial сообщения не получает.
        // Ответ не ждётся; неудача только пишется в журнал.
        public void SendEegTrial(string trialEvent)
        {
            if (Supports(NeurotlonProtocol.FeatureEegTrial)) Send(EegTrialJson(trialEvent));
        }

        void Send(string line)
        {
            var bytes = Encoding.UTF8.GetBytes(line + "\n");
            lock (sendLock)
            {
                try
                {
                    if (client == null || !connected) throw new InvalidOperationException("нет связи с мостом");
                    client.GetStream().Write(bytes, 0, bytes.Length);
                }
                catch (Exception e)
                {
                    UnityEngine.Debug.LogWarning("Нейротлон: мосту не отправлено " + line + ": " + e.Message);
                }
            }
        }

        public void Dispose()
        {
            stopping = true;
            lock (sendLock)
            {
                if (client != null) client.Close();
            }
            if (thread != null) thread.Join(2000);
        }

        // --- разбор ---

        void Apply(string line)
        {
            try
            {
                string type = JsonUtility.FromJson<BridgeEnvelope>(line).type;
                switch (type)
                {
                    case NeurotlonProtocol.MessageHello: ApplyHello(JsonUtility.FromJson<HelloMessage>(line)); break;
                    case NeurotlonProtocol.MessageSample: ApplySample(JsonUtility.FromJson<SampleMessage>(line)); break;
                    case NeurotlonProtocol.MessageSensor: ApplySensor(JsonUtility.FromJson<SensorMessage>(line)); break;
                    case NeurotlonProtocol.MessageBurst: ApplyBurst(JsonUtility.FromJson<BurstMessage>(line)); break;
                    case NeurotlonProtocol.MessageStrike: ApplyStrike(JsonUtility.FromJson<StrikeMessage>(line)); break;
                    // неизвестные сообщения игра игнорирует, как и ответ моста trial (applied / kept): на ход игры он не влияет
                }
            }
            catch (ArgumentException)
            {
                // битая строка: пропускаем, как и клиент на Python
            }
        }

        void ApplyHello(HelloMessage hello)
        {
            // новое подключение: seq событий начинается заново, прежние события недействительны;
            // замечания о потоке мост пришлёт заново сообщениями sensor
            ClearBursts();
            link.Clear();
            features = hello.features ?? new string[0];
            eegMethod = string.IsNullOrEmpty(hello.eeg_method) ? null : hello.eeg_method;
            eegTask = string.IsNullOrEmpty(hello.eeg_task) ? null : hello.eeg_task;
            calibrated = hello.calibrated ?? new string[0];
            if (hello.signals == null) return;
            states.Clear();
            foreach (var s in hello.signals) states[s.name] = s.state;
        }

        void ClearBursts()
        {
            bursts.Clear();
            lastBurstSeq.Clear();
            lastBurstTime.Clear();
            strikes.Clear();
            lastStrikeSeq.Clear();
            burstGeneration++;
        }

        // Принимаем только seq больше последнего и t_ms не меньше последнего: дубль и старое событие отбрасываются.
        void ApplyBurst(BurstMessage burst)
        {
            if (string.IsNullOrEmpty(burst.signal)) return;
            int seq;
            long time;
            if (lastBurstSeq.TryGetValue(burst.signal, out seq) && burst.seq <= seq) return;
            if (lastBurstTime.TryGetValue(burst.signal, out time) && burst.t_ms < time) return;
            lastBurstSeq[burst.signal] = burst.seq;
            lastBurstTime[burst.signal] = burst.t_ms;
            Queue<QueuedBurst> queue;
            if (!bursts.TryGetValue(burst.signal, out queue))
            {
                queue = new Queue<QueuedBurst>();
                bursts[burst.signal] = queue;
            }
            queue.Enqueue(new QueuedBurst { Seq = burst.seq, ReceivedAt = Now });
            while (queue.Count > MaxBursts) queue.Dequeue();
        }

        // Дубль и старый seq отбрасываются; хранятся силы последних MaxBursts событий сигнала.
        void ApplyStrike(StrikeMessage strike)
        {
            if (string.IsNullOrEmpty(strike.signal)) return;
            int seq;
            if (lastStrikeSeq.TryGetValue(strike.signal, out seq) && strike.seq <= seq) return;
            lastStrikeSeq[strike.signal] = strike.seq;
            Queue<StoredStrike> queue;
            if (!strikes.TryGetValue(strike.signal, out queue))
            {
                queue = new Queue<StoredStrike>();
                strikes[strike.signal] = queue;
            }
            queue.Enqueue(new StoredStrike { Seq = strike.seq, Force = Mathf.Clamp01(strike.force) });
            while (queue.Count > MaxBursts) queue.Dequeue();
        }

        void ApplySample(SampleMessage sample)
        {
            if (sample.signals == null) return;
            Store(NeurotlonProtocol.SignalEeg, sample.signals.eeg);
            Store(NeurotlonProtocol.SignalEmg, sample.signals.emg);
            Store(NeurotlonProtocol.SignalEmgLeft, sample.signals.emg_left);
            Store(NeurotlonProtocol.SignalEmgRight, sample.signals.emg_right);
        }

        void Store(string name, ReadingData data)
        {
            if (data == null) return;
            bool absent = !data.valid && string.IsNullOrEmpty(data.reason);
            if (absent) return;
            readings[name] = new SignalReading
            {
                Value = Mathf.Clamp01(data.value),
                Valid = data.valid,
                Reason = data.valid ? null : data.reason,
            };
            receivedAt[name] = Now;
        }

        void ApplySensor(SensorMessage sensor)
        {
            if (string.IsNullOrEmpty(sensor.signal)) return;
            states[sensor.signal] = sensor.state;
            link.Apply(sensor.signal, sensor.quality, sensor.gave_up);
        }

        // --- фоновый поток ---

        void Run()
        {
            while (!stopping)
            {
                TcpClient current = null;
                try
                {
                    current = new TcpClient { NoDelay = true, SendTimeout = SendTimeoutMs };
                    current.Connect(host, port);
                    lock (sendLock) { client = current; }
                    connected = true;
                    Enqueue(ConnectedMarker);
                    ReadLoop(current);
                }
                catch (Exception)
                {
                    // мост не запущен или связь оборвалась: ниже пауза и новая попытка
                }
                finally
                {
                    bool was = connected;
                    connected = false;
                    lock (sendLock) { client = null; }
                    if (current != null) current.Close();
                    if (was) Enqueue(DisconnectedMarker);
                }
                for (float waited = 0f; waited < ReconnectSeconds && !stopping; waited += 0.1f)
                {
                    Thread.Sleep(100);
                }
            }
        }

        void ReadLoop(TcpClient current)
        {
            var socket = current.Client;
            var stream = current.GetStream();
            var chunk = new byte[4096];
            var pending = new List<byte>();
            while (!stopping)
            {
                if (!socket.Poll(200000, SelectMode.SelectRead)) continue;
                int count = stream.Read(chunk, 0, chunk.Length);
                if (count == 0) return; // мост закрыл соединение
                for (int i = 0; i < count; i++)
                {
                    if (chunk[i] == (byte)'\n')
                    {
                        if (pending.Count > 0) Enqueue(Encoding.UTF8.GetString(pending.ToArray()));
                        pending.Clear();
                    }
                    else
                    {
                        pending.Add(chunk[i]);
                        if (pending.Count > MaxLineBytes) return; // защита от мусора
                    }
                }
            }
        }

        void Enqueue(string line)
        {
            lines.Enqueue(line);
            string dropped;
            while (lines.Count > MaxQueued) lines.TryDequeue(out dropped);
        }
    }
}
